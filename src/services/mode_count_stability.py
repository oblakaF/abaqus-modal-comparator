"""ABM-PLATE-H-01: how an estimate depends on the number of frequencies in the FIT (no Qt).

Nested sets of the confirmed FIT records, lowest first, are fitted again with the same form, range and search rules. The ranks keep
their numbers, a gap in the numbering stays a gap, and the HOLDOUT records are the same in every row and never fitted. Two things are
stated apart: where the shown solution moves (its continuation) and which solution fits best with that many frequencies."""

from __future__ import annotations

from dataclasses import replace
import math
from typing import Optional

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
    return math.sqrt(sum((math.log(a[k] / b[k]) if a[k] > 0.0 < b[k] else a[k] - b[k]) ** 2 for k in a))


def _blank(count: int, reason: str) -> dict:
    return {"fit_records": count, "status": NOT_ASSESSED, "reason": reason, "candidate": None, "best": None, "rank": None,
            "condition": None, "at_bound": [], "solutions": 0}


def _rms(hz, rows) -> Optional[float]:
    return math.sqrt(sum(math.log(hz[o.surrogate_rank - 1] / o.hz) ** 2 for o in rows) / len(rows)) if rows else None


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
            rows.append(_blank(count, "No start converged."))
            continue
        row = {**_blank(count, ""), "rank": result.practical_rank, "condition": result.condition_number,
               "at_bound": list(result.active_bounds), "solutions": len(result.minima)}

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

        nearest = min(result.minima, key=lambda m: _distance({n: float(m["values"][n]) for n in names}, target))
        row["best"], row["candidate"] = described(result.minima[0]), described(nearest)
        row["candidate_is_best"] = nearest is result.minima[0]
        if result.practical_rank < len(names):
            row["reason"] = f"Practical rank {result.practical_rank} of {len(names)}: the parameters cannot be separated."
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
            for key in ("candidate", "best"):
                if row[key] is None and row["status"] == ASSESSED:
                    raise ValueError("a row has no values")
                if row[key] is not None:
                    [float(row[key]["values"][n]) for n in found["parameters"]], float(row[key]["fit_rms_ln"])
        return found
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise rft.TuningRefused(f"The saved mode-count check is damaged ({error}).") from None


__all__ = ["ASSESSED", "NOT_ASSESSED", "from_document", "run_fixed", "run_isotropic", "subsets"]
