"""ABM-PLATE-H-01: how an estimate depends on the number of frequencies in the FIT (no Qt).

Nested sets of the confirmed FIT records, lowest first, are fitted again with the same form, range and search rules. The ranks keep
their numbers, a gap in the numbering stays a gap, and the HOLDOUT records are the same in every row and never fitted. Two things are
stated apart: where the shown solution moves (its continuation) and which solution fits best with that many frequencies."""

from __future__ import annotations

from dataclasses import replace
import math
from typing import Optional

from services import orthotropic_nu_profile as onp
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft
from services import standalone_isotropic_plate as sip

SCHEMA = "plate-mode-count-stability/1"
COUNTS = (4, 6, 8, 10, 12)
ASSESSED, NOT_ASSESSED = "ASSESSED", "NOT_ASSESSED"
NOTE = ("Nested sets of the confirmed FIT records, lowest frequency first; the HOLDOUT records are the same in every row and are "
        "never fitted. A stable curve is no proof that the value is right.")


def subsets(observations) -> list:
    """[(number of FIT records, observations)]: the later FIT records are left out, no rank changes."""
    fit = sorted((o for o in observations if o.role == rft.FIT), key=lambda o: (o.surrogate_rank, o.hz))
    out = []
    for count in [c for c in COUNTS if c < len(fit)] + [len(fit)]:
        kept = {o.record for o in fit[:count]}
        out.append((count, tuple(replace(o, role=rft.EXCLUDED) if o.role == rft.FIT and o.record not in kept else o
                                 for o in observations)))
    return out


def _distance(a: dict, b: dict) -> float:
    """Moduli by their logarithm, a Poisson ratio by its own difference (it can be zero or negative)."""
    return math.sqrt(sum((a[k] - b[k] if k.startswith("nu") else math.log(a[k] / b[k])) ** 2 for k in a))


def _blank(count: int, reason: str) -> dict:
    return {"fit_records": count, "status": NOT_ASSESSED, "reason": reason, "candidate": None, "best": None, "rank": None,
            "condition": None, "at_bound": [], "solutions": 0, "attempts": []}


def _rms(hz, rows) -> Optional[float]:
    return math.sqrt(sum(math.log(hz[o.surrogate_rank - 1] / o.hz) ** 2 for o in rows) / len(rows)) if rows else None


def _attempts(result) -> list:
    """Every attempt of this row's search, the unsuccessful ones with their reason."""
    return [{"source": str(a.get("source", "")), "orientation": rft.TURNED if a.get("rotated") else rft.AS_STATED, "start": dict(a["start"]),
             "values": dict(a["values"]), "nu12": a.get("nu12"), "cost": a["cost"] if math.isfinite(a["cost"]) else None,
             "success": bool(a["success"]), "message": str(a["message"])} for a in result.starts]


def run_nu(request: onp.ProfileRequest, candidate: dict, cancel=None, progress=None) -> Optional[dict]:
    """The form that estimates E, G12 and nu12. The branches are followed over the grid of (nu12, G12 / E) once; every set of records
    is then estimated on that one field by the form's own rules. ``candidate``: {"E", "G12", "nu"}; None when cancelled."""
    onp.check_request(request)
    names = ("E", "G12", "nu12")
    target = {"E": float(candidate["E"]), "G12": float(candidate["G12"]), "nu12": float(candidate["nu"])}
    included = [o for o in request.observations if o.role != rft.EXCLUDED]
    top, thickness = max(o.surrogate_rank for o in included), request.plate.thickness_mm
    nu_grid, ln_grid = onp.grids(request)
    fit_ranks = [o.surrogate_rank for o in included if o.role == rft.FIT]
    rows = []
    try:
        fields = []
        for order in onp.PATHS if request.tracking_check else onp.PATHS[:1]:
            fields.append(onp.Field(request.plate, request.reference_nu, request.reference_ratio, top, request.degree, fit_ranks, nu_grid,
                                    ln_grid, cancel, progress, order))
            fields[-1].solves += fields[0].solves if len(fields) > 1 else 0
            fields[-1].build()
        field = fields[0]
        for count, observations in subsets(request.observations):
            if count < onp.MINIMUM_FIT:
                rows.append(_blank(count, f"{count} frequencies cannot determine {len(names)} parameters with one to spare."))
                continue
            field.fit_branches = onp.np.array(sorted({o.surrogate_rank - 1 for o in observations if o.role == rft.FIT}), dtype=int)
            if len(fields) > 1:
                field.compare(fields[1])
            minima, rejected = onp.local_minima(field, observations, thickness, onp.cost_grid(field, observations, thickness))
            if not minima:
                rows.append(_blank(count, "No admissible solution: a fitted branch is lost" + (" at every local minimum." if rejected else ".")))
                continue

            def described(m) -> dict:
                return {"values": {"E": float(m["E"]), "G12": float(m["G12"]), "nu12": float(m["nu"])}, "fit_rms_ln": m["fit_rms_ln"],
                        "holdout_rms_ln": m.get("holdout_rms_ln")}

            nearest = min(minima, key=lambda m: _distance(described(m)["values"], target))
            facts = onp.identifiability(onp.jacobian(field.solution_at(nearest["state"]), nearest["state"], nearest, observations))
            rank = facts["practical_rank"] or 0
            row = {**_blank(count, ""), "rank": rank, "condition": facts["condition_number"], "at_bound": list(nearest["boundary"]),
                   "solutions": len(minima), "best": described(minima[0]), "candidate": described(nearest),
                   "candidate_is_best": nearest is minima[0]}
            if rank < len(names):
                row["reason"] = f"Practical rank {rank} of {len(names)}: the parameters cannot be separated."
            else:
                row["status"] = ASSESSED
            rows.append(row)
    except onp._Cancelled:
        return None
    return {"schema": SCHEMA, "note": NOTE, "parameters": list(names), "holdout_records": [o.record for o in included if o.role == rft.HOLDOUT],
            "rows": rows, "solves": max(f.solves for f in fields)}


def run_fixed(plate: rre.Plate, request: rft.TuningRequest, candidate: dict, ranges, cancel=None, progress=None) -> Optional[dict]:
    """The forms with a held nu12. ``candidate``: {"values", "nu12"} of the solution that is followed; None when cancelled."""
    if request.tracked_spectrum is not None:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "A fit that follows reviewed branches has no mode-count check here.")
    inputs, names = rre.plate_inputs(plate), rft.PARAMETERIZATIONS[request.parameterization]
    holdout = [o for o in request.observations if o.role == rft.HOLDOUT]
    target, rows, solves = {name: float(candidate["values"][name]) for name in names}, [], 0
    for count, observations in subsets(request.observations):
        if count <= len(names):
            rows.append(_blank(count, f"{count} frequencies cannot determine {len(names)} parameters with one to spare."))
            continue
        try:
            result = rft.run_tuning(inputs, replace(request, observations=observations, bounds=tuple(tuple(r) for r in ranges or ())),
                                    (), cancel, None if progress is None else lambda n, base=solves: progress(base + n))
        except rft.TuningRefused as error:
            rows.append(_blank(count, str(error)))
            continue
        if result.status == rft.CANCELLED:
            return None
        solves += result.evaluations
        if not result.minima:
            rows.append({**_blank(count, "No start converged."), "attempts": _attempts(result)})
            continue
        row = {**_blank(count, ""), "solutions": len(result.minima), "attempts": _attempts(result)}

        def described(minimum) -> dict:
            nu = rft.minimum_nu(minimum, plate.nu12)
            try:
                top = max(o.surrogate_rank for o in request.observations if o.role != rft.EXCLUDED)
                v = minimum["values"]
                hz = rft.Surrogate(replace(inputs, nu12=nu), request.degree, top + 2).frequencies(
                    v.get("E1", v.get("E")), v.get("E2", v.get("E")), v["G12"])
                error = _rms(hz, holdout)
            except rft.TuningRefused:
                error = None
            return {"values": {**{n: float(minimum["values"][n]) for n in names}, "nu12": float(nu)},
                    "fit_rms_ln": math.sqrt(2.0 * minimum["cost"] / count), "holdout_rms_ln": error}

        turned = rft.is_turned(candidate, plate.nu12)
        alike = [m for m in result.minima if rft.is_turned(m, plate.nu12) == turned]
        row["best"] = described(result.minima[0])
        if not alike:  # never another material orientation in the place of this solution
            row["reason"] = "No solution with the material orientation of this one was found."
            rows.append(row)
            continue
        nearest = min(alike, key=lambda m: _distance({n: float(m["values"][n]) for n in names}, target))
        facts = nearest.get("diagnostics") or {}
        rank = facts.get("practical_rank", 0)
        row["candidate"], row["candidate_is_best"] = described(nearest), nearest is result.minima[0]
        row.update(rank=rank, condition=facts.get("condition_number"), at_bound=list(facts.get("active_bounds") or ()))
        if rank < len(names):
            row["reason"] = f"Practical rank {rank} of {len(names)}: the parameters cannot be separated."
        else:
            row["status"] = ASSESSED
        rows.append(row)
    return {"schema": SCHEMA, "note": NOTE, "parameters": list(names), "holdout_records": [o.record for o in holdout], "rows": rows,
            "solves": solves}


def run_isotropic(pset, plate: rre.Plate, request, nu_mode: str, nu: float, candidate: dict, cancel=None, progress=None
                  ) -> Optional[dict]:
    """The same for the isotropic plate: E with a held nu, or E and nu."""
    names = ("E",) if nu_mode == sip.NU_FIXED else ("E", "nu")
    holdout = [o for o in request.observations if o.role == rft.HOLDOUT]
    target, rows, solves = {name: float(candidate[name]) for name in names}, [], 0
    for count, observations in subsets(request.observations):
        try:
            block = sip.run_estimation(pset, plate, observations, nu_mode, nu, request.degree, cancel=cancel,
                                       progress=None if progress is None else lambda n, base=solves: progress(base + n))
        except rft.TuningRefused as error:
            rows.append(_blank(count, str(error)))
            continue
        if block is None:
            return None
        solves += block["solves"]
        facts = block["identifiability"] or {"practical_rank": 1, "of": 1, "condition_number": None}

        def described(m) -> dict:
            return {"values": {"E": float(m["E"]), "nu": float(m["nu"])}, "fit_rms_ln": m["fit_rms_ln"],
                    "holdout_rms_ln": m.get("holdout_rms_ln")}

        nearest = min(block["minima"], key=lambda m: _distance({n: float(m[n]) for n in names}, target))
        row = {**_blank(count, ""), "rank": facts["practical_rank"], "condition": facts["condition_number"],
               "at_bound": [nearest["boundary"]] if nearest.get("boundary") else [], "solutions": len(block["minima"]),
               "best": described(block["minima"][0]), "candidate": described(nearest),
               "candidate_is_best": nearest is block["minima"][0]}
        if nearest["lost_fit_records"]:
            row["reason"] = "A fitted branch was lost: record " + ", ".join(map(str, nearest["lost_fit_records"])) + "."
        elif facts["practical_rank"] < facts["of"]:
            row["reason"] = f"Practical rank {facts['practical_rank']} of {facts['of']}: E and nu cannot be separated."
        else:
            row["status"] = ASSESSED
        rows.append(row)
    return {"schema": SCHEMA, "note": NOTE, "parameters": list(names), "holdout_records": [o.record for o in holdout], "rows": rows,
            "solves": solves}


def from_document(saved) -> dict:
    """A saved check, its numbers as they were calculated."""
    try:
        if saved["schema"] != SCHEMA:
            raise ValueError("another version")
        found = dict(saved, note=NOTE)
        for row in found["rows"]:
            if row["status"] not in (ASSESSED, NOT_ASSESSED) or int(row["fit_records"]) < 1:
                raise ValueError("a row is not admissible")
            row.setdefault("attempts", [])
            for key in ("candidate", "best"):
                if row[key] is None and row["status"] == ASSESSED:
                    raise ValueError("a row has no values")
                if row[key] is not None:
                    numbers = [float(row[key]["values"][n]) for n in found["parameters"]] + [float(row[key]["fit_rms_ln"])]
                    if not all(math.isfinite(v) for v in numbers):
                        raise ValueError("a number is not finite")
        return found
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise rft.TuningRefused(f"The saved mode-count check is damaged ({error}).") from None


__all__ = ["ASSESSED", "NOT_ASSESSED", "from_document", "run_fixed", "run_nu", "run_isotropic", "subsets"]
