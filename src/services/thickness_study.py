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
from scipy.optimize import linear_sum_assignment

from domain.plate_thickness import ThicknessShape
from services import orthotropic_nu_profile as onp
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft
from services import standalone_isotropic_plate as sip
from services import standalone_plate_estimation as spe
from services import thickness_distribution as td

SCHEMA = "plate-thickness-study/1"
LABEL = ("UNIFORM_AND_VARIABLE_THICKNESS_RESEARCH_COMPARISON — KIRCHHOFF_RITZ — SAME_MASS_AND_RECORDS — "
         "NO_METHOD_SELECTED — NOT_A_MATERIAL_PROPERTY — NOT_PRODUCTION_AUTO_ID")
UNIFORM, CONTROL, VARIABLE = "U", "U_A", "V"
COMPARE = "COMPARE"
METHODS = (UNIFORM, CONTROL, VARIABLE)
METHOD_NAMES = {UNIFORM: "Uniform thickness", CONTROL: "Uniform, area mean", VARIABLE: "Variable thickness"}
FIXED_FORM, NU_FORM, ISOTROPIC_FORM = "FIXED_NU12", "ESTIMATED_NU12", "ISOTROPIC"
FOLLOWED, AMBIGUOUS, CLUSTERED = "FOLLOWED", "AMBIGUOUS", "CLOSE_GROUP"
SMALLEST_STEP = 1.0 / 64.0
NO_HOLDOUT = "Independent check not performed"
NO_WINNER = ("No method is selected. A lower FIT residual is not a proof of a better model; compare the HOLDOUT errors, the "
             "identifiability and the measured shapes.")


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


def _path_plate(uniform: rre.Plate, terms, t: float) -> rre.Plate:
    """h_t = (1 - t) h_U + t h(x, y) with the mass unchanged."""
    mixed = {(0, 0): (1.0 - t) * uniform.thickness_mm}
    for i, j, v in terms:
        mixed[i, j] = mixed.get((i, j), 0.0) + t * v
    return td.plate_of_terms(uniform, tuple((i, j, v) for (i, j), v in mixed.items()))


def _mac(a, b) -> np.ndarray:
    """Mass-weighted MAC between the modes of two plates on one basis, in the mass of the first."""
    cross = a.coefficients.T @ a.mass @ b.coefficients
    return cross ** 2 / np.sum(b.coefficients * (a.mass @ b.coefficients), axis=0)


def follow_modes(uniform: rre.Plate, terms, values: Mapping, degree: int, top: int) -> dict:
    """{rank in U: {"rank", "status", "mac", "step_mac"}}: every mode of U followed to V along h_t at constant mass. A mode is
    AMBIGUOUS when a step cannot be resolved at the tracking level, or when the mode of V most like it is another one; inside
    a close group only the group is followed."""
    count = rre._window(top, degree)
    start = _solve(uniform, values, degree, count)
    current, index, place, step, solves = start, np.arange(top), 0.0, 0.25, 1
    lowest, lost = np.ones(top), set()
    while place < 1.0:
        step = min(step, 1.0 - place)
        solution = _solve(_path_plate(uniform, terms, place + step), values, degree, count)
        solves += 1
        mac = _mac(current, solution)[index]
        rows, columns = linear_sum_assignment(-mac)
        found = mac[rows, columns]
        if np.any(found < rre.TRACKING_MINIMUM_MAC) and step > SMALLEST_STEP:
            step *= 0.5
            continue
        lost.update(int(k) for k in np.flatnonzero(found < rre.TRACKING_MINIMUM_MAC))
        lowest, current, index, place = np.minimum(lowest, found), solution, columns, place + step
        step *= 2.0
    ends = _mac(start, current)
    groups = {int(k) for solution in (start,) for cluster in solution.clusters for k in cluster}
    return {"ranks": {k + 1: {"rank": int(index[k]) + 1, "mac": float(ends[k, index[k]]), "step_mac": float(lowest[k]),
                              "status": CLUSTERED if k in groups else AMBIGUOUS if k in lost or int(np.argmax(ends[k])) != int(
                                  index[k]) else FOLLOWED} for k in range(top)}, "solves": solves}


def direct(plates: Mapping, terms, values: Mapping, observations: Sequence[rft.Observation], degree: int, name: str) -> dict:
    """The three models at ONE set of constants and one mass: only the thickness differs."""
    included = [o for o in observations if o.role in (rft.FIT, rft.HOLDOUT)]
    top = max(o.surrogate_rank for o in included)
    follow = follow_modes(plates[UNIFORM], terms, values, degree, top)
    count = rre._window(max([top] + [m["rank"] for m in follow["ranks"].values()]), degree)
    hz = {method: np.asarray(_solve(plates[method], values, degree, count).frequencies_hz, dtype=float) for method in METHODS}
    rows = []
    for o in sorted(included, key=lambda item: item.surrogate_rank):
        link = follow["ranks"][o.surrogate_rank]
        rows.append({"record": int(o.record), "role": o.role, "exp_hz": float(o.hz), "rank_u": int(o.surrogate_rank),
                     "rank_v": link["rank"], "link": link["status"], "link_mac": link["mac"],
                     "u_hz": float(hz[UNIFORM][o.surrogate_rank - 1]), "u_a_hz": float(hz[CONTROL][o.surrogate_rank - 1]),
                     "v_hz": float(hz[VARIABLE][link["rank"] - 1])})
    return {"name": name, "values": dict(values), "rows": rows, "solves": follow["solves"] + 3}


def _minima(form: str, payload) -> list:
    return list((payload[1] if form == FIXED_FORM else payload)["minima"])


def _fit_sensitivity(request: rft.TuningRequest, plates: Mapping, terms, facts: Mapping, minimum: Mapping, held: float,
                     ranges, cancel) -> list:
    """How the thickness profile itself moves the first V solution: the profile without the points of one side, refitted."""
    rows, tied = [], request.parameterization == rft.TIED
    names = rft.PARAMETERIZATIONS[request.parameterization]
    values = _values(minimum, FIXED_FORM, tied, held)
    top = max(o.surrogate_rank for o in request.observations if o.role != rft.EXCLUDED)
    base = np.asarray(_solve(plates[VARIABLE], values, request.degree, rre._window(top, request.degree)).frequencies_hz)[:top]
    for left in facts["left_out"]:
        row = {"scenario": f"without the {left['places']} points on {left['edge']}", "frequency_change": None, "values": None,
               "status": "", "area_mean_mm": left["area_mean_mm"]}
        rows.append(row)
        if left["terms"] is None:
            row["status"] = "The remaining points do not determine the profile."
            continue
        try:
            plate = td.plate_of_terms(plates[UNIFORM], left["terms"])
        except ValueError as error:
            row["status"] = f"Not usable: {error}."
            continue
        hz = np.asarray(_solve(plate, values, request.degree, rre._window(top, request.degree)).frequencies_hz)[:top]
        row["frequency_change"] = float(np.max(np.abs(hz / base - 1.0)))
        found = rft.refine_from(rre.plate_inputs(plate), request, {"values": {n: values[n] for n in names}, "nu12": values["nu12"]},
                                held, ranges, cancel)
        if found is None:
            raise _Cancelled
        if found["success"]:
            row["values"], row["status"] = {**found["values"], "nu12": values["nu12"]}, "refitted from this solution"
        else:
            row["status"] = "The refit did not converge: " + found["message"]
    return rows


def check(plate: rre.Plate, profile: td.Profile, form: str, tracked: bool = False) -> dict:
    """Every refusal before anything is solved; the facts of the profile."""
    if tracked:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The comparison of both thickness methods uses the fixed ranks. A fit that "
                                                       "follows reviewed branches is available for one method at a time.")
    if form not in (FIXED_FORM, NU_FORM, ISOTROPIC_FORM):
        raise rre.EstimationRefused(rre.INVALID_INPUT, "This estimation has no comparison of thickness methods.")
    facts = td.evaluate(profile, plate.thickness_mm)
    td.variable_plate(plate, profile, facts)
    return facts


def run(pset, plate: rre.Plate, profile: td.Profile, form: str, request, estimate: Callable, mapping=None, statement=None,
        cancel=None, progress=None) -> Optional[dict]:
    """The study, or None when cancelled. ``estimate(plate, request, progress)`` runs the ordinary estimation of ``form`` and
    gives its ordinary result: (TuningResult, block) for FIXED_NU12, else the block. ``plate`` is the entered uniform plate.

    When V cannot be finished the uniform result is kept and ``incomplete`` says why."""
    facts = check(plate, profile, form)
    terms = facts["terms"]
    plates = {UNIFORM: replace(plate, thickness_shape=None), CONTROL: td.area_plate(plate, profile, facts),
              VARIABLE: td.variable_plate(plate, profile, facts)}
    observations, degree = request.observations, int(request.degree)
    fixed = form == FIXED_FORM
    done = [0]

    def told(count: int) -> None:
        if progress is not None:
            progress(done[0] + count)

    def stop() -> None:
        if cancel is not None and cancel.is_set():
            raise _Cancelled

    study = {"form": form, "profile": profile, "facts": facts, "plates": plates, "degree": degree, "ranges": None,
             "observations": observations, "results": {}, "comparisons": {}, "extras": {}, "direct": [], "influence": [], "incomplete": "",
             "source": dict(pset.source), "search_range_common": False}
    try:
        if fixed and not request.bounds:
            found = [rft.search_range(rre.plate_inputs(plates[m]), request, cancel) for m in (UNIFORM, VARIABLE)]
            if None in found:
                raise _Cancelled
            ranges = tuple((a[0], min(a[1], b[1]), max(a[2], b[2])) for a, b in zip(*found))
            request = replace(request, bounds=ranges)  # one search range for both methods
            study["search_range_common"] = True
        if fixed:
            study["ranges"] = [list(item) for item in request.bounds]
        for method in (UNIFORM, VARIABLE):
            stop()
            try:
                payload = estimate(plates[method], request, told)
            except (rft.TuningRefused, ValueError) as error:
                if method == UNIFORM:
                    raise
                study["incomplete"] = f"The variable-thickness estimation did not finish: {error}"
                return study
            if payload is None or fixed and payload[0].status == rft.CANCELLED:
                raise _Cancelled
            study["results"][method] = payload
            done[0] += int(payload[0].evaluations if fixed else payload["solves"])
        tied = fixed and request.parameterization == rft.TIED
        for method in (UNIFORM, VARIABLE):
            solutions = [{"number": k, "values": _values(m, form, tied, plate.nu12), "ranks": _ranks(form, m, observations)}
                         for k, m in enumerate(_minima(form, study["results"][method]), start=1)]
            if solutions:
                study["comparisons"][method] = spe.compare_solutions(
                    pset, plates[method], _comparison_form(form, tied, study["results"][method]), solutions, observations, degree,
                    mapping, statement, cancel)
                if study["comparisons"][method] is None:
                    raise _Cancelled
                study["direct"].append(direct(plates, terms, solutions[0]["values"], observations, degree,
                                              f"Solution 1 of {METHOD_NAMES[method].lower()}"))
                told(0)
        if fixed and _minima(form, study["results"][VARIABLE]):
            study["influence"] = _fit_sensitivity(request, plates, terms, facts, _minima(form, study["results"][VARIABLE])[0],
                                                  plate.nu12, request.bounds, cancel)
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
    """{role: {"count", "u_rms", "v_rms", "u_max", "v_max"}}: RMS of ln(f_calc / f_exp) and the largest |error| in per cent."""
    out = {}
    for role in (rft.FIT, rft.HOLDOUT):
        kept = [r for r in rows if r["role"] == role and r["u_hz"] is not None]
        item = {"count": len(kept)}
        for key in ("u", "v"):
            values = [r[f"{key}_hz"] / r["exp_hz"] for r in kept if r[f"{key}_hz"] is not None]
            item[f"{key}_rms"] = math.sqrt(sum(math.log(v) ** 2 for v in values) / len(values)) if values else None
            item[f"{key}_max"] = 100.0 * max(abs(v - 1.0) for v in values) if values else None
        out[role] = item
    return out


def parameter_rows(study: Mapping, number_u: int = 1, number_v: int = 1) -> list:
    """Every constant and bending stiffness of the two chosen solutions; the relative change is None for a zero base."""
    u, v = solution(study, UNIFORM, number_u), solution(study, VARIABLE, number_v)
    if u is None or v is None:
        return []
    part = study["comparisons"][UNIFORM]
    pairs = [(name, "" if name.startswith("nu") else "MPa", "fixed" if name in part["held"] else "fitted", u["values"][name],
              v["values"][name]) for name in part["parameters"]]
    pairs += [(name, "N m", "from the constants", u["stiffness"][name], v["stiffness"][name]) for name in ("D11", "D22", "D12", "D66")]
    return [{"name": name, "unit": unit, "kind": kind, "u": a, "v": b, "change": b - a, "percent": 100.0 * (b - a) / a if a else None}
            for name, unit, kind, a, b in pairs]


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
                "assignments": [[o.record, float(o.hz), o.role, int(o.surrogate_rank or 0)] for o in study["observations"]],
                "ranges": study["ranges"], "search_range_common": study["search_range_common"], "results": results,
                "direct": study["direct"], "influence": study["influence"], "incomplete": study["incomplete"]}
    return rre._plain(document)


def study_from_document(document, open_part: Callable) -> dict:
    """A saved study; nothing is solved. ``open_part(form, document)`` opens one ordinary export by its ordinary checks and
    gives (payload, comparison, extras), the extras being whatever the page keeps beside a result."""
    if not isinstance(document, Mapping) or document.get("schema") != SCHEMA or document.get("label") != LABEL:
        raise rft.TuningRefused("The file is not a thickness comparison of this version; it is not opened.")
    try:
        form, profile = document["form"], td.profile_from_document(document[td.EXPORT_KEY])
        plates = {m: rre.plate_from_document(document["plates"][m]) for m in METHODS}
        facts = check(plates[UNIFORM], profile, form)
        for method, expected in ((VARIABLE, td.variable_plate(plates[UNIFORM], profile, facts)),
                                 (CONTROL, td.area_plate(plates[UNIFORM], profile, facts))):
            if abs(plates[method].thickness_mm / expected.thickness_mm - 1.0) > 1.0e-9:
                raise ValueError("a plate does not follow from the thickness measurements")
        study = {"form": form, "profile": profile, "facts": facts, "plates": plates, "degree": int(document["degree"]),
                 "ranges": document["ranges"], "search_range_common": bool(document["search_range_common"]),
                 "observations": tuple(rft.Observation(int(r), float(hz), role, int(rank)) for r, hz, role, rank in
                                       document["assignments"]),
                 "results": {}, "comparisons": {}, "extras": {}, "direct": [], "influence": [dict(r) for r in document["influence"]],
                 "incomplete": str(document["incomplete"]), "source": dict(document["source"]), "saved": True}
        if UNIFORM not in document["results"] or (VARIABLE in document["results"]) == bool(study["incomplete"]):
            raise ValueError("a result is missing")
        for method, part in document["results"].items():
            payload, comparison, study["extras"][method] = open_part(form, part)
            plate = (onp.plate_from_inputs if form == NU_FORM else rre.plate_from_document)(
                (payload[1] if form == FIXED_FORM else payload)["plate"])
            if method not in (UNIFORM, VARIABLE) or abs(plate.thickness_mm / plates[method].thickness_mm - 1.0) > 1.0e-9 or (
                    plate.thickness_shape is None) != (method == UNIFORM):
                raise ValueError("a result belongs to another plate")
            if plate.thickness_shape is not None:
                td.profile_of_export(document, plate)
            study["results"][method], study["comparisons"][method] = payload, comparison
        for item in document["direct"]:
            for row in item["rows"]:
                if not all(float(row[key]) > 0.0 for key in ("exp_hz", "u_hz", "u_a_hz", "v_hz")) or row["link"] not in (
                        FOLLOWED, AMBIGUOUS, CLUSTERED) or row["role"] not in (rft.FIT, rft.HOLDOUT):
                    raise ValueError("a row of the direct comparison is damaged")
                int(row["record"]), int(row["rank_u"]), int(row["rank_v"])
            study["direct"].append({"name": str(item["name"]), "values": dict(item["values"]), "rows": [dict(r) for r in item["rows"]]})
        for row in study["influence"]:
            str(row["scenario"]), str(row["status"]), row["frequency_change"], row["values"], row["area_mean_mm"]
        return study
    except rft.TuningRefused:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise rft.TuningRefused(f"The saved thickness comparison is damaged ({type(error).__name__}: {error}).") from None


__all__ = ["COMPARE", "CONTROL", "METHOD_NAMES", "UNIFORM", "VARIABLE", "check", "direct", "export_document", "follow_modes",
           "method_rows", "parameter_rows", "run", "solution", "study_from_document", "summary"]
