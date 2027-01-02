"""ABM-PLATE-H-01: one measured plate under a uniform and under a spatially variable thickness, side by side (no Qt).

U: uniform with the entered thickness. U_A: uniform with the area mean of the profile, a control. V: the measured profile in
the stiffness and in the mass matrix. All three have the entered mass, length and width and the same material hypothesis.

Two different questions are kept apart: how the frequencies differ at ONE set of constants (``direct``), and which constants each
method finds from the SAME records, roles, parameters, ranges and search rules (``results``). Nothing here selects a method: a
smaller FIT residual is no proof of a better model. The extension of this program's Kirchhoff-Ritz plate by the measured thickness
is motivated by Missoum, Lacaze, Amabili and Alijani (2017), doi 10.1016/j.compstruct.2017.07.020; it is a separate adaptation for
one thin plate and reproduces neither their laminate model nor their probability model."""

from __future__ import annotations

from dataclasses import replace
import math
from typing import Callable, Mapping, Optional, Sequence

import numpy as np

from services import mode_continuation as mc
from services import orthotropic_nu_profile as onp
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft
from services import standalone_isotropic_plate as sip
from services import standalone_plate_estimation as spe
from services import thickness_distribution as td

SCHEMA = "plate-thickness-study/1"
LINKS_VERSION = 2  # ABM-PLATE-H-01-F1: links of ``mode_continuation``; a file without it holds the earlier, weaker ones
LABEL = ("UNIFORM_AND_VARIABLE_THICKNESS_RESEARCH_COMPARISON — KIRCHHOFF_RITZ — SAME_MASS_AND_RECORDS — "
         "NO_METHOD_SELECTED — NOT_A_MATERIAL_PROPERTY — NOT_PRODUCTION_AUTO_ID")
UNIFORM, CONTROL, VARIABLE = "U", "U_A", "V"
COMPARE = "COMPARE"
METHODS = (UNIFORM, CONTROL, VARIABLE)
METHOD_NAMES = {UNIFORM: "Uniform thickness", CONTROL: "Uniform, area mean", VARIABLE: "Variable thickness"}
FIXED_FORM, NU_FORM, ISOTROPIC_FORM = "FIXED_NU12", "ESTIMATED_NU12", "ISOTROPIC"
FOLLOWED, AMBIGUOUS, CLUSTERED, LOST = mc.FOLLOWED, mc.AMBIGUOUS, mc.GROUP, mc.LOST
CONVERGENCE_DEGREES = onp.CONVERGENCE_DEGREES  # the existing step of the basis check
NO_HOLDOUT = "Independent check not performed"
NO_WINNER = ("No method is selected. A lower FIT residual is not a proof of a better model; compare the HOLDOUT errors, the "
             "identifiability and the measured shapes.")
ORDERED_SPECTRUM = ("Ordered-spectrum comparison: each method is compared with the same fixed rank of its own spectrum. Equal ranks are "
                    "not a proof of the same mode; only the comparison at the same constants follows modes by shape.")
BRANCH_COMPARISON = "Each method is compared with the modes it followed by shape from the reviewed or reference point."
EARLIER_LINKS = ("The mode links of this file were made by an earlier version, which checked groups of equal frequencies at the start "
                 "only. Calculate the comparison again for the full check.")
CONTROL_NOTE = ("U_A is the uniform plate with the area mean thickness, a control. At the same mass its constants follow exactly from "
                "those of U: E and G change by (h_U / h_A)³, Poisson ratios, D, every frequency and every error stay the same.")
NOT_TRACKED_REFIT = ("frequencies only: a fit that follows reviewed branches is not repeated here, because every changed profile would "
                     "need its own shape review")
NOT_FIXED_REFIT = "frequencies only: this form is not estimated again for a changed profile"


class _Cancelled(Exception):
    pass


def _values(minimum: Mapping, form: str, tied: bool, held: float) -> dict:
    if form == ISOTROPIC_FORM:
        return {"E": float(minimum["E"]), "nu": float(minimum["nu"])}
    if form == NU_FORM:
        return {"E": float(minimum["E"]), "G12": float(minimum["G12"]), "nu12": float(minimum["nu"])}
    moduli = {"E": float(minimum["E1"])} if tied else {"E1": float(minimum["E1"]), "E2": float(minimum["E2"])}
    return {**moduli, "G12": float(minimum["G12"]), "nu12": float(rft.minimum_nu(minimum, held))}


def _solve(plate: rre.Plate, values: Mapping, degree: int, count: int):
    at = spe._solution_plate(plate, values)
    return rre._solve(rre.plate_inputs(at), degree, count, at.reference)


def _path_plate(uniform: rre.Plate, before, after, t: float) -> rre.Plate:
    """h_t = (1 - t) h_before + t h_after, both as terms, with the mass unchanged."""
    mixed: dict = {}
    for terms, share in ((before, 1.0 - t), (after, t)):
        for i, j, v in terms:
            mixed[i, j] = mixed.get((i, j), 0.0) + share * v
    return td.plate_of_terms(replace(uniform, thickness_shape=None), tuple((i, j, v) for (i, j), v in mixed.items()))


def _constant(plate: rre.Plate) -> tuple:
    return ((0, 0, float(plate.thickness_mm)),)


def _check_cancel(cancel) -> None:
    if cancel is not None and cancel.is_set():
        raise _Cancelled


def follow_modes(uniform: rre.Plate, terms, values: Mapping, degree: int, top: int, ranks: Optional[Sequence[int]] = None, cancel=None,
                 tell: Optional[Callable] = None, before=None, first_step: float = 0.25) -> dict:
    """Every wanted mode followed from the plate of ``before`` (by default the uniform one) to the plate of ``terms`` along a
    straight path of thickness fields at constant mass and constants: the links of ``mode_continuation.follow``, in the mass
    metric of the uniform plate. A rank of the result is never the identity of a mode unless its link is FOLLOWED."""
    begin = _constant(uniform) if before is None else before
    count = rre._window(top + mc.EXTRA_MODES, degree)
    metric = []

    def solve(t: float):
        _check_cancel(cancel)
        plate = replace(uniform, thickness_shape=None) if t == 0.0 and before is None else _path_plate(uniform, begin, terms, t)
        found = _solve(plate, values, degree, count)
        if not metric:
            metric.append(found.mass if before is None else _solve(replace(uniform, thickness_shape=None), values, degree, count).mass)
        if tell is not None:
            tell(1)
        return found

    first = solve(0.0)  # its mass is the metric of the whole path
    return mc.follow(lambda t: first if t == 0.0 else solve(t), metric[0], top, ranks, first_step)


def direct(plates: Mapping, terms, values: Mapping, ranks: Mapping, observations: Sequence[rft.Observation], degree: int, name: str,
           start: str = UNIFORM, cancel=None, tell: Optional[Callable] = None) -> dict:
    """The three models at ONE set of constants and one mass: only the thickness differs. ``ranks``: {record: its mode in the plate
    ``start``}; the other two are found by following that mode. A frequency is given only for a mode that was followed; for a
    group the range of its frequencies, and no difference of single modes."""
    included = [o for o in observations if o.role in (rft.FIT, rft.HOLDOUT) and ranks.get(o.record)]
    uniform, wanted = plates[UNIFORM], sorted({int(ranks[o.record]) for o in included})
    area = _constant(plates[CONTROL])
    flat = _constant(uniform)
    solves = [0]

    def count(number: int) -> None:
        solves[0] += number
        if tell is not None:
            tell(number)

    def follow(before, after, which, first_step=0.25) -> tuple:
        top = max(which)
        found = follow_modes(uniform, after, values, degree, top, which, cancel, count, before, first_step)
        return found["ranks"], np.asarray(found["end"].frequencies_hz, dtype=float)

    first_terms, other_terms = (flat, terms) if start == UNIFORM else (terms, flat)
    links, other_hz = follow(first_terms, other_terms, wanted)
    own_hz = np.asarray(_solve(plates[start], values, degree, rre._window(max(wanted), degree)).frequencies_hz, dtype=float)
    # the control is a uniform plate too: its modes are followed on their own from the modes that are known in U
    in_u = {rank: rank if start == UNIFORM else links[rank]["rank"] for rank in wanted}
    known = sorted({r for r in in_u.values() if r is not None})
    control, control_hz = follow(flat, area, known, 1.0) if known else ({}, None)

    def span(hz, group) -> Optional[list]:
        return [float(hz[group[0] - 1]), float(hz[group[-1] - 1])] if group else None

    rows = []
    for o in sorted(included, key=lambda item: int(ranks[item.record])):
        rank = int(ranks[o.record])
        link, rank_u = links[rank], in_u[rank]
        rank_v = link["rank"] if start == UNIFORM else rank
        beside = control.get(rank_u) if rank_u is not None else None
        rank_a = None if beside is None else beside["rank"]
        groups = (link["group"], link["end_group"]) if start == UNIFORM else (link["end_group"], link["group"])
        hz = {UNIFORM: own_hz if start == UNIFORM else other_hz, VARIABLE: other_hz if start == UNIFORM else own_hz}
        rows.append({"record": int(o.record), "role": o.role, "exp_hz": float(o.hz), "rank_u": rank_u, "rank_v": rank_v, "rank_a": rank_a,
                     "link": link["status"], "link_mac": link["mac"], "step_mac": link["step_mac"], "why": link["why"],
                     "link_a": AMBIGUOUS if beside is None else beside["status"], "group_u": list(groups[0]), "group_v": list(groups[1]),
                     "u_hz": None if rank_u is None else float(hz[UNIFORM][rank_u - 1]),
                     "v_hz": None if rank_v is None else float(hz[VARIABLE][rank_v - 1]),
                     "u_a_hz": None if rank_a is None else float(control_hz[rank_a - 1]),
                     "u_range_hz": span(hz[UNIFORM], groups[0]), "v_range_hz": span(hz[VARIABLE], groups[1])})
    return {"name": name, "start": start, "values": dict(values), "rows": rows, "solves": solves[0]}


def _minima(form: str, payload) -> list:
    return list((payload[1] if form == FIXED_FORM else payload)["minima"])


def controls(study: Mapping) -> list:
    """U_A, the uniform plate of the area mean thickness, for every listed solution of U: the inverse estimate by exact scaling at
    fixed mass. A scaled constant outside a range of the search is not presented: the control is then unavailable, with the reason."""
    compared = study["comparisons"].get(UNIFORM)
    if not compared:
        return []
    factor = (study["plates"][UNIFORM].thickness_mm / study["plates"][CONTROL].thickness_mm) ** 3
    limits = {name: (float(low), float(high)) for name, low, high in study["ranges"] or ()}
    out = []
    for item in compared["solutions"]:
        values = {name: value if name.startswith("nu") else value * factor for name, value in item["values"].items()}
        beyond = [f"{name} {values[name]:.5g} MPa is outside its range {low:.5g} to {high:.5g} MPa" for name, (low, high) in
                  limits.items() if name in values and not low * (1.0 - 1e-9) <= values[name] <= high * (1.0 + 1e-9)]
        out.append({"number": int(item["number"]), "available": not beyond, "reason": "; ".join(beyond), "factor": factor,
                    "values": None if beyond else values, "stiffness": dict(item["stiffness"])})
    return out


def _solution_values(study: Mapping, method: str, number: int) -> dict:
    minima = _minima(study["form"], study["results"][method])
    if not 1 <= number <= len(minima):
        raise rre.EstimationRefused(rre.INVALID_INPUT, f"There is no solution {number} of {METHOD_NAMES[method].lower()}.")
    return dict(solution(study, method, number)["values"])


def _included_ranks(study: Mapping, method: str, number: int) -> dict:
    return {row["record"]: int(row["rank"]) for row in solution(study, method, number)["rows"]
            if row["rank"] is not None and row["role"] != rft.EXCLUDED}


def influence(study: Mapping, number: int, cancel=None, tell: Optional[Callable] = None) -> Optional[list]:
    """How the thickness profile itself moves solution ``number`` of V: the profile without the points of one side. The change of a
    frequency is that of one mode followed by shape; the constants are refitted from this solution inside the same range, where
    the form allows it. None when cancelled."""
    form, plates, facts, degree = study["form"], study["plates"], study["facts"], study["degree"]
    values, ranks = _solution_values(study, VARIABLE, number), _included_ranks(study, VARIABLE, number)
    request = (study.get("requests") or {}).get(VARIABLE)
    tracked = form == FIXED_FORM and spe.is_tracked(study["results"][VARIABLE][1])
    rows, wanted = [], sorted(set(ranks.values()))
    try:
        base = np.asarray(_solve(plates[VARIABLE], values, degree, rre._window(max(wanted), degree)).frequencies_hz)
        for left in facts["left_out"]:
            _check_cancel(cancel)
            row = {"scenario": f"without the {left['places']} points on {left['edge']}", "frequency_change": None, "values": None,
                   "status": "", "area_mean_mm": left["area_mean_mm"], "unresolved_records": [], "attempt": None}
            rows.append(row)
            if left["terms"] is None:
                row["status"] = "The remaining points do not determine the profile."
                continue
            try:
                plate = td.plate_of_terms(replace(plates[UNIFORM], thickness_shape=None), left["terms"])
            except ValueError as error:
                row["status"] = f"Not usable: {error}."
                continue
            found = follow_modes(plates[UNIFORM], left["terms"], values, degree, max(wanted), wanted, cancel, tell, facts["terms"], 1.0)
            hz = np.asarray(found["end"].frequencies_hz)
            changes = [abs(hz[link["rank"] - 1] / base[rank - 1] - 1.0) for rank, link in found["ranks"].items() if link["rank"]]
            row["frequency_change"] = float(max(changes)) if changes else None
            row["unresolved_records"] = sorted(r for r, rank in ranks.items() if found["ranks"][rank]["rank"] is None)
            if form != FIXED_FORM or tracked or request is None:
                row["status"] = NOT_TRACKED_REFIT if tracked else NOT_FIXED_REFIT
                continue
            minimum = study["results"][VARIABLE][0].minima[number - 1]
            refit = rft.refine_from(rre.plate_inputs(plate), request, minimum, plates[VARIABLE].nu12, study["ranges"], cancel,
                                    study["stated"])
            if refit is None:
                raise _Cancelled
            row["attempt"] = {key: refit[key] for key in ("source", "start", "values", "nu12", "orientation", "range", "success", "message",
                                                          "solves", "at_bound")} | {
                "cost": refit["cost"] if math.isfinite(refit["cost"]) else None}
            if refit["success"]:
                row["values"] = {**refit["values"], "nu12": refit["nu12"]}
                row["status"] = "refitted from this solution" + (": at a limit, " + ", ".join(refit["at_bound"]) if refit["at_bound"] else "")
            else:
                row["status"] = "The refit did not converge: " + refit["message"]
    except _Cancelled:
        return None
    return rows


def convergence(study: Mapping, method: str, number: int, cancel=None, tell: Optional[Callable] = None) -> Optional[dict]:
    """The Ritz basis check of one solution: its modes again with ``CONVERGENCE_DEGREES`` more degrees, matched by shape. The
    constants are not fitted again. None when cancelled."""
    values, ranks = _solution_values(study, method, number), _included_ranks(study, method, number)
    return basis_check(study["plates"][method], values, ranks, study["degree"], cancel, tell)


def basis_check(plate: rre.Plate, values: Mapping, ranks: Mapping, degree: int, cancel=None, tell: Optional[Callable] = None
                ) -> Optional[dict]:
    finer, wanted = degree + CONVERGENCE_DEGREES, sorted(set(ranks.values()))
    count = rre._window(max(wanted) + mc.EXTRA_MODES, degree)
    found = []
    for at in (degree, finer):
        if cancel is not None and cancel.is_set():
            return None
        found.append(_solve(plate, values, at, count))
        if tell is not None:
            tell(1)
    coarse, fine = found
    embedded = replace(coarse, coefficients=rre.prf._embed(coarse, fine))
    links = mc.match(embedded, fine, fine.mass, wanted)
    rows = []
    for record, rank in sorted(ranks.items()):
        link = links[rank]
        a, b = float(coarse.frequencies_hz[rank - 1]), None if link["rank"] is None else float(fine.frequencies_hz[link["rank"] - 1])
        rows.append({"record": int(record), "rank": int(rank), "hz": a, "finer_hz": b, "link": link["status"],
                     "change": None if b is None else a / b - 1.0})
    changes = [abs(r["change"]) for r in rows if r["change"] is not None]
    return {"degrees": [int(degree), int(finer)], "rows": rows, "largest_change": max(changes) if changes else None,
            "note": "The constants are not fitted again; a larger basis can only lower the frequencies."}


def check(plate: rre.Plate, profile: td.Profile, form: str) -> dict:
    """Every refusal before anything is solved; the facts of the profile."""
    if form not in (FIXED_FORM, NU_FORM, ISOTROPIC_FORM):
        raise rre.EstimationRefused(rre.INVALID_INPUT, "This estimation has no comparison of thickness methods.")
    facts = td.evaluate(profile, plate.thickness_mm)
    td.variable_plate(plate, profile, facts)
    return facts


def _carried(plates: Mapping, terms, request: rft.TuningRequest, cancel, tell) -> tuple:
    """(the request of V, {record: [rank in U, rank in V]} of the moved ones): the reviewed branches of U recognised on V by shape at
    the reference constants. A branch that is not followed is a refusal, never the mode with its old rank."""
    plate = plates[UNIFORM]
    E1, E2, G12 = plate.reference
    included = {o.record: int(o.surrogate_rank) for o in request.observations if o.role != rft.EXCLUDED}
    links = follow_modes(plate, terms, {"E1": E1, "E2": E2, "G12": G12, "nu12": plate.nu12}, int(request.degree), max(included.values()),
                         sorted(set(included.values())), cancel, tell)["ranks"]
    weak = [f"{record} ({links[rank]['status'].lower().replace('_', ' ')})" for record, rank in sorted(included.items())
            if links[rank]["status"] != FOLLOWED]
    if weak:
        raise rre.EstimationRefused(spe.BRANCH_NOT_CARRIED, (
            "The reviewed branch of record(s) " + ", ".join(weak) + " cannot be recognised on the plate of measured thickness, so V was not "
            "estimated. The record is not compared with whatever mode has its old rank. Exclude it, or compare by fixed ranks."))
    moved = {record: [rank, links[rank]["rank"]] for record, rank in included.items() if links[rank]["rank"] != rank}
    observations = tuple(replace(o, surrogate_rank=links[included[o.record]]["rank"]) if o.record in included else o
                         for o in request.observations)
    return replace(request, observations=observations, tracked_spectrum=None,
                   correspondence=rft.DECLARED if moved else request.correspondence), moved


def run(pset, plate: rre.Plate, profile: td.Profile, form: str, request, estimate: Callable, mapping=None, statement=None,
        cancel=None, progress=None, review=None, tracking: Optional[tuple] = None) -> Optional[dict]:
    """The study, or None when cancelled. ``estimate(plate, request, progress)`` runs the ordinary estimation of ``form`` and
    gives its ordinary result: (TuningResult, block) for FIXED_NU12, else the block. ``plate`` is the entered uniform plate.

    ``tracking`` (point mapping, statement) with the current ``review`` of ``plate``: both fits follow the reviewed branches. They
    are recognised on the plate of measured thickness by shape, and that plate gets its own shape review.

    When V cannot be finished the uniform result is kept and ``incomplete`` says why."""
    facts = check(plate, profile, form)
    terms = facts["terms"]
    uniform = replace(plate, thickness_shape=None)
    plates = {UNIFORM: uniform, CONTROL: td.area_plate(plate, profile, facts), VARIABLE: td.variable_plate(plate, profile, facts)}
    degree, fixed = int(request.degree), form == FIXED_FORM
    done, steps = [0], [0]

    def told(count: int) -> None:
        if progress is not None:
            progress(done[0] + steps[0] + count)

    def tell(count: int) -> None:
        steps[0] += count
        told(0)

    requests, reviews, moved, incomplete = {UNIFORM: request, VARIABLE: request}, {UNIFORM: review, VARIABLE: None}, {}, ""
    study = {"form": form, "profile": profile, "facts": facts, "plates": plates, "degree": degree, "ranges": None, "stated": [],
             "observations": request.observations, "observations_v": request.observations, "ranks_moved": {}, "results": {},
             "comparisons": {}, "extras": {}, "direct": [], "influence": {}, "convergence": {}, "controls": [], "incomplete": "",
             "source": dict(pset.source), "search_range_common": False, "requests": requests, "reviews": reviews, "tracking": tracking, "links_note": ""}
    try:
        if tracking is not None:
            try:
                requests[VARIABLE], moved = _carried(plates, terms, request, cancel, tell)
                _check_cancel(cancel)
                reviews[VARIABLE] = spe.shape_review(pset, tracking[0], tracking[1], plates[VARIABLE], degree)
            except (rft.TuningRefused, ValueError) as error:
                incomplete = f"The variable-thickness estimation was not started: {error}"
        usable = (UNIFORM,) if incomplete else (UNIFORM, VARIABLE)
        if fixed:
            stated = [name for name, _low, _high in request.bounds]
            study["stated"] = stated
            if len(stated) < len(rft.PARAMETERIZATIONS[request.parameterization]):
                found = []
                for m in usable:
                    _check_cancel(cancel)
                    asked = requests[m] if tracking is None else spe.tracked_request(pset, tracking[0], tracking[1], plates[m], requests[m],
                                                                                     reviews[m])[0]
                    found.append(rft.search_range(rre.plate_inputs(plates[m]), asked, cancel))
                if None in found:
                    raise _Cancelled
                # one range for both methods; a stated range is the user's own in both and stays as it is
                ranges = tuple((same[0][0], min(r[1] for r in same), max(r[2] for r in same)) for same in zip(*found))
                given = {name: (name, low, high) for name, low, high in request.bounds}
                ranges = tuple(given.get(item[0], item) for item in ranges)
            else:
                ranges = tuple(request.bounds)
            for m in requests:
                requests[m] = replace(requests[m], bounds=ranges)
            study["search_range_common"], study["ranges"] = len(usable) == 2, [list(item) for item in ranges]
        study["observations_v"], study["ranks_moved"] = requests[VARIABLE].observations, moved
        for method in usable:
            _check_cancel(cancel)
            try:
                payload = (estimate(plates[method], requests[method], told) if tracking is None else spe.run_estimation(
                    pset, plates[method], requests[method], cancel, told, review=reviews[method], tracking=tracking))
            except (rft.TuningRefused, ValueError) as error:
                if method == UNIFORM:
                    raise
                incomplete = f"The variable-thickness estimation did not finish: {error}"
                break
            if payload is None or fixed and payload[0].status == rft.CANCELLED:
                raise _Cancelled
            if fixed:  # the common range is passed on as a request; only the user's own ranges are named as stated
                payload[0].initialization.get("domain", {})["stated"] = sorted(study["stated"])
            study["results"][method] = payload
            done[0] += int(payload[0].evaluations if fixed else payload["solves"])
        study["incomplete"] = incomplete
        for method in study["results"]:
            minima = _minima(form, study["results"][method])
            if not minima:
                continue
            observations = requests[method].observations
            tied = fixed and request.parameterization == rft.TIED
            ranks = ([_ranks(form, m, observations) for m in minima] if tracking is None else spe.solution_ranks(
                pset, plates[method], requests[method], minima, reviews[method], tracking))
            solutions = [{"number": k, "values": _values(m, form, tied, plate.nu12), "ranks": r, "turned": fixed and rft.is_turned(
                m, plate.nu12)} for k, (m, r) in enumerate(zip(minima, ranks), start=1)]
            _check_cancel(cancel)
            study["comparisons"][method] = spe.compare_solutions(
                pset, plates[method], _comparison_form(form, tied, study["results"][method]), solutions, observations, degree, mapping,
                statement, cancel, lambda _count: told(0))
            if study["comparisons"][method] is None:
                raise _Cancelled
            study["direct"].append(direct(plates, terms, solutions[0]["values"], solutions[0]["ranks"], observations, degree,
                                          f"Solution 1 of {METHOD_NAMES[method].lower()}", method, cancel, tell))
        study["controls"] = controls(study)
        if study["comparisons"].get(VARIABLE):
            rows = influence(study, 1, cancel, tell)
            if rows is None:
                raise _Cancelled
            study["influence"] = {1: rows}
    except _Cancelled:
        return None
    return study


def _ranks(form: str, minimum: Mapping, observations) -> dict:
    if form == FIXED_FORM:
        return {o.record: int(o.surrogate_rank) for o in observations if o.role != rft.EXCLUDED}
    return {int(record): int(rank) for record, rank in minimum["rank_now"].items()}


def _comparison_form(form: str, tied: bool, payload) -> str:
    if form == FIXED_FORM:
        return "E_G12" if tied else "E1_E2_G12"
    if form == NU_FORM:
        return "E_G12_NU12"
    return "ISOTROPIC_NU_HELD" if payload["nu_mode"] == sip.NU_FIXED else "ISOTROPIC"


# ------------------------------------------------------------------------------------------------ what is read from a study


def solution(study: Mapping, method: str, number: int) -> Optional[dict]:
    return next((item for item in (study["comparisons"].get(method) or {"solutions": ()})["solutions"]
                 if item["number"] == number), None)


def _percent(value, measured) -> Optional[float]:
    return None if value is None else 100.0 * (value / measured - 1.0)


def method_rows(study: Mapping, number_u: int = 1, number_v: int = 1) -> list:
    """The separate identification: every record with each method's frequency at that method's own constants."""
    u, v = solution(study, UNIFORM, number_u), solution(study, VARIABLE, number_v)
    other = {row["record"]: row for row in (v or {"rows": ()})["rows"]}
    rows = []
    for row in (u or {"rows": ()})["rows"]:
        beside = other.get(row["record"], {"rank": None, "model_hz": None})
        rows.append({"record": row["record"], "role": row["role"], "exp_hz": row["exp_hz"], "rank_u": row["rank"],
                     "rank_v": beside["rank"], "u_hz": row["model_hz"], "v_hz": beside["model_hz"],
                     "u_percent": _percent(row["model_hz"], row["exp_hz"]), "v_percent": _percent(beside["model_hz"], row["exp_hz"]),
                     "u_mac": _shape_mac(u, row), "v_mac": None if v is None else _shape_mac(v, {**row, "rank": beside["rank"]})})
    return rows


def _shape_mac(item: Mapping, row: Mapping) -> Optional[float]:
    shapes = item.get("shapes")
    records = [int(record) for record, _hz in shapes["records"]] if shapes else []
    if row["rank"] is None or row["record"] not in records or row["rank"] not in shapes["ranks"]:
        return None
    return shapes["mac"][records.index(row["record"])][list(shapes["ranks"]).index(row["rank"])]


def summary(rows: Sequence[Mapping]) -> dict:
    """{role: {"count_u", "count_v", "count_common", "u_rms", "v_rms", "u_max", "v_max"}}: RMS of ln(f_calc / f_exp) and the largest
    |error| in per cent. Both methods are measured over the SAME records: those that have a frequency in both."""
    out = {}
    for role in (rft.FIT, rft.HOLDOUT):
        of = [r for r in rows if r["role"] == role]
        kept = [r for r in of if r["u_hz"] is not None and r["v_hz"] is not None]
        item = {"count_u": sum(r["u_hz"] is not None for r in of), "count_v": sum(r["v_hz"] is not None for r in of),
                "count_common": len(kept)}
        for key in ("u", "v"):
            values = [r[f"{key}_hz"] / r["exp_hz"] for r in kept]
            item[f"{key}_rms"] = math.sqrt(sum(math.log(v) ** 2 for v in values) / len(values)) if values else None
            item[f"{key}_max"] = 100.0 * max(abs(v - 1.0) for v in values) if values else None
        out[role] = item
    return out


def control(study: Mapping, number: int) -> Optional[dict]:
    return next((c for c in study.get("controls") or () if c["number"] == number), None)


def correspondence_text(study: Mapping) -> str:
    """Whether the separate identifications are compared by the order of the spectrum or by followed modes."""
    ordered = study["form"] == FIXED_FORM and not any(spe.is_tracked(payload[1]) for payload in study["results"].values())
    return ORDERED_SPECTRUM if ordered else BRANCH_COMPARISON


def parameter_rows(study: Mapping, number_u: int = 1, number_v: int = 1) -> list:
    """Every constant and bending stiffness of the two chosen solutions and of the control U_A; the relative change is None for a
    zero base, and U_A is None where the control is not available."""
    u, v = solution(study, UNIFORM, number_u), solution(study, VARIABLE, number_v)
    if u is None or v is None:
        return []
    part, own = study["comparisons"][UNIFORM], control(study, number_u)
    scaled, flat = (own or {}).get("values") or {}, (own or {}).get("stiffness") if (own or {}).get("values") else {}
    pairs = [(name, "" if name.startswith("nu") else "MPa", "fixed" if name in part["held"] else "fitted", u["values"][name],
              v["values"][name], scaled.get(name)) for name in part["parameters"]]
    pairs += [(name, "N m", "from the constants", u["stiffness"][name], v["stiffness"][name], flat.get(name))
              for name in ("D11", "D22", "D12", "D66")]
    return [{"name": name, "unit": unit, "kind": kind, "u": a, "v": b, "u_a": c, "change": b - a,
             "percent": 100.0 * (b - a) / a if a else None} for name, unit, kind, a, b, c in pairs]


def payload_block(study: Mapping, method: str):
    payload = study["results"][method]
    return payload[1] if study["form"] == FIXED_FORM else payload


# ------------------------------------------------------------------------------------------------ saving


def export_document(study: Mapping, export_part: Callable) -> dict:
    """One document: both ordinary exports (``export_part(method)``; each opens by the ordinary checks), the thickness
    measurements, the comparison and the refusals."""
    form, results = study["form"], {}
    for method in study["results"]:
        part = export_part(method)
        if study["comparisons"].get(method):
            part = dict(part, **{spe.COMPARISON_KEY: study["comparisons"][method]})
        results[method] = part
    document = {"schema": SCHEMA, "label": LABEL, "form": form, "statement": NO_WINNER, "degree": study["degree"],
                "source": study["source"], td.EXPORT_KEY: td.document(study["profile"], study["plates"][UNIFORM].thickness_mm),
                "plates": {m: rre.plate_document(p) for m, p in study["plates"].items()},
                "physical": {m: td.physical(p) for m, p in study["plates"].items()},
                "assignments": _assignments(study["observations"]), "assignments_v": _assignments(study["observations_v"]),
                "ranks_moved": {str(k): list(v) for k, v in study["ranks_moved"].items()},
                "ranges": study["ranges"], "stated_ranges": list(study["stated"]), "search_range_common": study["search_range_common"],
                "results": results, "links": LINKS_VERSION, "direct": study["direct"], "controls": study["controls"],
                "influence": {str(k): v for k, v in study["influence"].items()},
                "convergence": {m: {str(k): v for k, v in part.items()} for m, part in study["convergence"].items()},
                "incomplete": study["incomplete"]}
    return rre._plain(document)


def _assignments(observations) -> list:
    return [[o.record, float(o.hz), o.role, int(o.surrogate_rank or 0)] for o in observations]


def _finite(value, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or positive and not value > 0.0:
        raise ValueError(f"{value!r} is not a {'positive ' if positive else ''}finite number")
    return float(value)


def _all_finite(value) -> None:
    """Every number of a saved part is finite."""
    if isinstance(value, Mapping):
        for item in value.values():
            _all_finite(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _all_finite(item)
    elif isinstance(value, float):
        _finite(value)


def _observations(rows) -> tuple:
    found = tuple(rft.Observation(int(r), _finite(hz, True), role, int(rank)) for r, hz, role, rank in rows)
    if not found or len({o.record for o in found}) != len(found) or any(o.role not in (rft.FIT, rft.HOLDOUT, rft.EXCLUDED) for o in found):
        raise ValueError("its records or their use are not admissible")
    return found


def _same_plate(a: rre.Plate, b: rre.Plate, held: bool = True) -> bool:
    """One plate within the rounding of a file: size, mass, thickness, the whole thickness field and, where it is held, nu12."""
    names = ("length_mm", "width_mm", "mass_g", "thickness_mm") + (("nu12",) if held else ())
    if any(abs(getattr(a, n) - getattr(b, n)) > 1.0e-9 * max(abs(getattr(b, n)), 1.0e-12) for n in names):
        return False
    first, second = a.thickness_shape, b.thickness_shape
    if first is None or second is None:
        return first is second
    return len(first.terms) == len(second.terms) and all(p[:2] == q[:2] and abs(p[2] - q[2]) <= 1.0e-9 for p, q in zip(first.terms, second.terms))


def _close(a, b) -> bool:
    """Two saved structures with the same numbers within the rounding of a recalculation."""
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return a.keys() == b.keys() and all(_close(a[k], b[k]) for k in a)
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        return abs(a - b) <= 1.0e-8 * max(abs(a), abs(b), 1.0e-300)
    return a == b or a in ("", None) and b in ("", None)


def _payload_observations(form: str, payload) -> dict:
    """{record: (Hz, role, rank)} of an opened result."""
    if form == FIXED_FORM:
        return {int(o["record"]): (float(o["hz"]), o["role"], int(o["surrogate_rank"] or 0)) for o in payload[0].request["observations"]}
    hz = {int(r): float(v) for r, v in payload.get("records", ())}
    return {int(a[0]): (float(a[3]) if form == NU_FORM else hz[int(a[0])], a[1], int(a[2] or 0)) for a in payload["assignments"]}


def _same_numbers(comparison: Mapping, plate: rre.Plate) -> bool:
    """The saved stiffnesses of every solution follow from its constants and the plate."""
    for item in comparison["solutions"]:
        E1, E2, G12, nu = spe.constants_of(item["values"])
        expected = rft.bending_stiffness(E1, E2, nu, G12, float(plate.thickness_mm))
        if any(abs(_finite(item["stiffness"][n]) - getattr(expected, n)) > 1.0e-6 * max(abs(expected.D11), abs(expected.D22))
               for n in ("D11", "D22", "D12", "D66")):
            return False
    return True


def _opened_direct(item: Mapping, records: Mapping, current: bool) -> dict:
    """One saved comparison at the same constants. A link that was not resolved carries no frequency of a single mode, also in a
    file of an earlier version, which wrote one."""
    _all_finite(item)
    rows = []
    for saved in item["rows"]:
        row = {"why": "", "step_mac": None, "link_a": FOLLOWED, "rank_a": saved["rank_u"], "group_u": [], "group_v": [], "u_range_hz": None,
               "v_range_hz": None, **saved}
        if row["link"] not in mc.STATUSES or row["link_a"] not in mc.STATUSES or records.get(int(row["record"])) != (row["exp_hz"], row["role"]):
            raise ValueError("a row of the direct comparison is damaged")
        if not current and row["link"] != FOLLOWED:
            row.update(rank_v=None, v_hz=None)
        for hz, rank, what in (("u_hz", "rank_u", "link"), ("v_hz", "rank_v", "link"), ("u_a_hz", "rank_a", "link_a")):
            if (row[hz] is None) != (row[rank] is None):
                raise ValueError("a mode of the direct comparison has no frequency")
            if row[hz] is not None:
                _finite(row[hz], True)
        if current and row["link"] != FOLLOWED and row["u_hz"] is not None and row["v_hz"] is not None:
            raise ValueError("an unresolved mode carries a frequency difference")
        rows.append(row)
    return {"name": str(item["name"]), "start": str(item.get("start", UNIFORM)), "values": dict(item["values"]), "rows": rows}


def study_from_document(document, open_part: Callable) -> dict:
    """A saved study; nothing is solved. ``open_part(form, document)`` opens one ordinary export by its ordinary checks and
    gives (payload, comparison, extras), the extras being whatever the page keeps beside a result."""
    if not isinstance(document, Mapping) or document.get("schema") != SCHEMA or document.get("label") != LABEL:
        raise rft.TuningRefused("The file is not a thickness comparison of this version; it is not opened.")
    try:
        form, profile = document["form"], td.profile_from_document(document[td.EXPORT_KEY])
        plates = {m: rre.plate_from_document(document["plates"][m]) for m in METHODS}
        facts = check(plates[UNIFORM], profile, form)
        if plates[UNIFORM].thickness_shape is not None:
            raise ValueError("the uniform plate has a thickness field")
        for method, expected in ((VARIABLE, td.variable_plate(plates[UNIFORM], profile, facts)),
                                 (CONTROL, td.area_plate(plates[UNIFORM], profile, facts))):
            if not _same_plate(plates[method], expected):
                raise ValueError("a plate does not follow from the entered plate and the thickness measurements")
        if "physical" in document and not _close(document["physical"], rre._plain({m: td.physical(p) for m, p in plates.items()})):
            raise ValueError("a mass or a density does not follow from its plate")
        observations = _observations(document["assignments"])
        other = _observations(document.get("assignments_v", document["assignments"]))
        if [(o.record, o.hz, o.role) for o in other] != [(o.record, o.hz, o.role) for o in observations]:
            raise ValueError("the two methods do not have the same records")
        ranges = document["ranges"]
        for _name, low, high in ranges or ():
            if not _finite(low, True) < _finite(high, True):
                raise ValueError("a search range is not admissible")
        current = document.get("links") == LINKS_VERSION
        study = {"form": form, "profile": profile, "facts": facts, "plates": plates, "degree": int(document["degree"]),
                 "ranges": ranges, "search_range_common": bool(document["search_range_common"]),
                 "stated": [str(n) for n in document.get("stated_ranges", ())], "observations": observations, "observations_v": other,
                 "ranks_moved": {int(k): [int(x) for x in v] for k, v in (document.get("ranks_moved") or {}).items()},
                 "results": {}, "comparisons": {}, "extras": {}, "direct": [], "influence": {}, "convergence": {}, "controls": [],
                 "incomplete": str(document["incomplete"]), "source": dict(document["source"]), "saved": True,
                 "links_note": "" if current else EARLIER_LINKS}
        if UNIFORM not in document["results"] or (VARIABLE in document["results"]) == bool(study["incomplete"]):
            raise ValueError("a result is missing")
        for method, part in document["results"].items():
            payload, comparison, study["extras"][method] = open_part(form, part)
            plate = (onp.plate_from_inputs if form == NU_FORM else rre.plate_from_document)(
                (payload[1] if form == FIXED_FORM else payload)["plate"])
            if method not in (UNIFORM, VARIABLE) or not _same_plate(plate, plates[method], form == FIXED_FORM):
                raise ValueError("a result belongs to another plate")
            if plate.thickness_shape is not None:
                td.profile_of_export(document, plate)
            own = {o.record: (o.hz, o.role, o.surrogate_rank) for o in (other if method == VARIABLE else observations)}
            if _payload_observations(form, payload) != own:
                raise ValueError("a result was made from other records, uses or ranks")
            if comparison is not None and not _same_numbers(comparison, plates[method]):
                raise ValueError("the stiffnesses of a solution do not follow from its constants")
            study["results"][method], study["comparisons"][method] = payload, comparison
        records = {o.record: (o.hz, o.role) for o in observations}
        study["direct"] = [_opened_direct(item, records, current) for item in document["direct"]]
        study["controls"] = controls(study)  # follows from the solutions; a saved one must agree
        if "controls" in document and not _close(document["controls"], rre._plain(study["controls"])):
            raise ValueError("the control U_A does not follow from the solutions of U")
        saved = document["influence"]
        saved = {"1": saved} if isinstance(saved, list) else saved  # an earlier file: solution 1 only
        _all_finite(saved)
        for number, rows in saved.items():
            for row in rows:
                str(row["scenario"]), str(row["status"]), row["frequency_change"], row["values"], row["area_mean_mm"]
            if rows:
                study["influence"][int(number)] = [{"unresolved_records": [], "attempt": None, **row} for row in rows]
        for method, part in (document.get("convergence") or {}).items():
            _all_finite(part)
            study["convergence"][method] = {int(k): dict(v, rows=[dict(r) for r in v["rows"]]) for k, v in part.items()}
        return study
    except rft.TuningRefused:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise rft.TuningRefused(f"The saved thickness comparison is damaged ({type(error).__name__}: {error}).") from None


__all__ = ["COMPARE", "CONTROL", "CONTROL_NOTE", "METHOD_NAMES", "UNIFORM", "VARIABLE", "basis_check", "check", "control", "controls",
           "convergence", "correspondence_text", "direct", "export_document", "follow_modes", "influence", "method_rows",
           "parameter_rows", "run", "solution", "study_from_document", "summary"]
