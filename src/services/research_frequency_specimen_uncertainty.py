"""MAT-6: what the stated +/- of the specimen inputs changes in the exploratory moduli of a Research Tuning (no Qt).

One input is changed at a time to value - u and value + u, everything else as in the fit:

* mass and thickness follow exactly from the homogeneous Kirchhoff plate at fixed frequencies and plan. f^2 ~ D / (rho t)
  with D ~ E t^3 gives E ~ m / t^3 for a held mass and E ~ rho / t^2 for a held density. One factor applies to E1, E2 and
  G12 and to every minimum, so nothing is fitted. The bending stiffness D ~ E t^3 follows: D ~ m for the mass, D unchanged
  for the thickness at a held mass, D ~ t at a held density;
* length and width change the mode ratios. They are refitted by ``run_tuning`` itself with the same observations, roles
  and ranks, at most four fits, and only when the caller asks for them.

A stated +/- is a perturbation the user entered: no standard uncertainty, no confidence interval, never combined with
another one. The ends of a dimension are two evaluated scenarios, not bounds. No E1/E2 assignment is chosen: every minimum
is listed, and where the minima of two fits cannot be told apart no change is given. Research only, no material property.
"""

from __future__ import annotations

from dataclasses import replace
import math
import threading
from typing import Callable, Mapping, Optional, Sequence

from services import research_frequency_tuning as rft

SCHEMA = "research-frequency-specimen-uncertainty/1"
MODULI = ("E1", "E2", "G12")
STIFFNESSES = ("D11", "D22", "D12", "D66")
DIMENSIONS = ("length", "width")
AS_ENTERED, ALTERNATIVE = "AS_ENTERED", "ALTERNATIVE_ASSUMPTION"
NOT_CALCULATED, CALCULATED, NOTHING_TO_CALCULATE = "NOT_CALCULATED", "CALCULATED", "NOTHING_TO_CALCULATE"
NOT_ASSESSED, INVALID_END, UNRESOLVED, COMPARED = "NOT_ASSESSED", "INVALID_ENDPOINT", "UNRESOLVED", "COMPARED"
MEANING = ("Each stated ± is one perturbation, as entered: not a standard uncertainty and not a confidence interval. One input "
           "is changed at a time; the contributions are not combined, because no uncertainty model of the inputs is given. "
           "The ends of length and width are evaluated scenarios, not guaranteed bounds.")
MODE_CORRESPONDENCE = ("UNRESOLVED: every fit keeps the declared records, roles and ranks. No mode shape is compared, so it is not "
                       "shown that a rank names the same mode at both dimensions; a small frequency residual does not show it.")
AXIS_NOTE = ("Alternatives of two fits are compared by which plate axis is the stiff one. That is a label of the values, not a "
             "proof that they are the same solution, and it selects neither.")
ALWAYS_OPEN = (
    ("nu12", "held at the INP value, an assumption; its uncertainty is not known here"),
    ("Measured frequencies", "their measurement uncertainty is not entered here"),
    ("Mode correspondence and E1/E2 axis", "a rank hypothesis; no assignment is chosen"),
    ("Model form", "Kirchhoff plate, one homogeneous layer, free edges; support and transverse shear are not in the model"),
    ("Combined effect", "not calculated: the ± values have no stated distribution or dependence"),
)


def _with_stiffness(item: Mapping, nu12: float, thickness: float) -> dict:
    d = rft.bending_stiffness(item["E1"], item["E2"], rft.minimum_nu(item, nu12), item["G12"], thickness)
    return {**item, **{name: getattr(d, name) for name in STIFFNESSES}}


def _percent(nominal: float, value: float) -> Optional[float]:
    """The relative change; None where it is not defined: a nominal value of zero (D12 at nu12 = 0) has none."""
    change = 100.0 * (value / nominal - 1.0) if nominal else math.nan
    return change if math.isfinite(change) else None


def _change(nominal: Mapping, found: Mapping) -> dict:
    """Moduli in MPa and stiffnesses in N m: nominal value, value, change and change in per cent (None: not defined)."""
    return {"alternative": nominal["alternative"], **{name: {
        f"nominal_{unit}": nominal[name], f"value_{unit}": found[name], f"change_{unit}": found[name] - nominal[name],
        "change_percent": _percent(nominal[name], found[name])}
        for names, unit in ((MODULI, "mpa"), (STIFFNESSES, "nm")) for name in names}}


def _ends(value: float, spread: float) -> tuple:
    return ("-", value - spread), ("+", value + spread)


def _valid(value: float, spread: float) -> bool:
    return all(math.isfinite(end) and end > 0.0 for _sign, end in _ends(value, spread))


def _entered(result: rft.TuningResult) -> dict:
    return {o["quantity"]: o for o in result.specimen.get("overrides", ())}


def _scaling(name: str, item: Mapping, nominal: Sequence[Mapping], held: str, rule: str, exponent: int, basis: str,
             stiffness_rule: str, stiffness_exponent: int) -> dict:
    ends = []
    for sign, end in _ends(item["value"], item["uncertainty"]):
        ratio = end / item["value"]
        factor, stiffness = ratio ** exponent, ratio ** stiffness_exponent
        ends.append({"end": sign, "input": end, "factor": factor, "stiffness_factor": stiffness, "changes": [
            _change(n, {**{m: n[m] * factor for m in MODULI}, **{d: n[d] * stiffness for d in STIFFNESSES}}) for n in nominal]})
    return {"quantity": name, "value": item["value"], "uncertainty": item["uncertainty"], "unit": item["unit"], "held": held,
            "rule": rule, "stiffness_rule": stiffness_rule, "basis": basis, "ends": ends}


def planned_ends(result: rft.TuningResult) -> list:
    """(quantity, sign, value) of the length and width scenarios this result allows: at most four, none without a stated ±."""
    entered = _entered(result)
    if not rft.numerical_alternatives(result.status, result.minima):
        return []
    return [(name, sign, end) for name in DIMENSIONS if name in entered and entered[name]["uncertainty"] is not None
            and _valid(entered[name]["value"], entered[name]["uncertainty"])
            for sign, end in _ends(entered[name]["value"], entered[name]["uncertainty"])]


def assess(result: rft.TuningResult) -> dict:
    """The exact part for a finished result, from its own numbers; {} when the fit used no specimen input. No solve."""
    if not result.specimen or result.status == rft.CANCELLED:
        return {}
    entered, nominal = _entered(result), [dict(item) for item in rft.bending_estimates(result)["alternatives"]]
    scaling, open_items = [], []
    if not nominal:
        open_items.append({"contribution": "All specimen inputs", "status": NOT_ASSESSED,
                           "reason": f"the optimizer status {result.status} gives no estimate to compare with"})
    for name, (_key, unit, caption) in rft.SPECIMEN_QUANTITIES.items():
        item = entered.get(name)
        if item is None:
            why = ("no mass was entered: the density is held at the INP value, an assumption of unknown uncertainty; the moduli "
                   "are proportional to it" if name == "mass" else "the INP value is used, an assumption of unknown uncertainty")
            open_items.append({"contribution": caption, "status": NOT_ASSESSED, "reason": why})
        elif item["uncertainty"] is None:
            open_items.append({"contribution": caption, "status": rft.NOT_AVAILABLE, "reason": "no uncertainty was entered"})
        elif not _valid(item["value"], item["uncertainty"]):
            open_items.append({"contribution": caption, "status": INVALID_END, "reason":
                               f"{item['value']:g} ± {item['uncertainty']:g} {unit} reaches zero or below; nothing is calculated"})
        elif nominal and name == "mass":
            scaling.append(_scaling(name, item, nominal, "plan and thickness", "m / m0", 1, AS_ENTERED, "m / m0", 1))
        elif nominal and name == "thickness":
            weighed = "mass" in entered
            mass = _scaling(name, item, nominal, "plan and mass", "(t0 / t)^3", -3, AS_ENTERED if weighed else ALTERNATIVE,
                            "1 (unchanged)", 0)
            density = _scaling(name, item, nominal, "plan and density", "(t0 / t)^2", -2, ALTERNATIVE if weighed else AS_ENTERED,
                               "t / t0", 1)
            scaling += [mass, density] if weighed else [density, mass]
    open_items += [{"contribution": name, "status": NOT_ASSESSED, "reason": why} for name, why in ALWAYS_OPEN]
    return {"schema": SCHEMA, "label": rft.RESULT_LABEL, "meaning": MEANING, "nominal": nominal, "nominal_status": result.status,
            "diagnostic_only": result.fit_quality.get("verdict") != rft.FIT_WITHIN or result.status == rft.STARTS_DISAGREE,
            "scaling": scaling, "dimensions": {"status": NOT_CALCULATED if planned_ends(result) else NOTHING_TO_CALCULATE,
                                               "mode_correspondence": MODE_CORRESPONDENCE, "axis_note": AXIS_NOTE, "ends": []},
            "not_assessed": open_items}


def _paired(nominal: Sequence[Mapping], found: Sequence[Mapping]) -> Optional[list]:
    """The alternatives of an end in the order of the nominal ones, or None when they cannot be told apart. Two mirror
    alternatives are matched by their stiff axis, and only when that is also the closer of the two matchings."""
    if len(nominal) != len(found):
        return None
    if len(nominal) == 1:
        return list(found)

    def stiff_x(item) -> bool:
        return item["E1"] > item["E2"]

    def distance(pairs) -> float:
        return sum(abs(math.log(a[m] / b[m])) for a, b in pairs for m in MODULI)

    if len(nominal) != 2 or stiff_x(nominal[0]) == stiff_x(nominal[1]) or stiff_x(found[0]) == stiff_x(found[1]):
        return None
    matched = list(found) if stiff_x(found[0]) == stiff_x(nominal[0]) else list(found)[::-1]
    return matched if distance(zip(nominal, matched)) < distance(zip(nominal, matched[::-1])) else None


def _end(result: rft.TuningResult, nominal, name: str, sign: str, value: float, status: str, minima, fit_rms) -> dict:
    """One refit against the nominal alternatives; ``result`` gives the thickness, nu12 and status of the nominal fit."""
    nominal_status, nu12 = result.status, result.fitted["nu12"]
    thickness = result.specimen["used_values"]["thickness_mm"]
    found = [_with_stiffness(item, nu12, thickness) for item in rft.numerical_alternatives(status, minima)]
    paired = _paired(nominal, found) if status == nominal_status and status in (rft.SUPPORTED, rft.MIRROR) else None
    reason = ("" if paired is not None else
              f"the fit at this end is {status}, the nominal fit is {nominal_status}" if status != nominal_status else
              "several competing minima: which belongs to which is not known" if status == rft.STARTS_DISAGREE else
              "the two axis assignments of the fits cannot be told apart")
    return {"quantity": name, "end": sign, "input": value, "status": status, "fit_rms_ln": fit_rms,
            "fit_quality": rft.fit_verdict(fit_rms), "minima": [dict(m["values"]) for m in minima], "minima_nu12": [m.get("nu12") for m in minima], "alternatives": found,
            "comparison": COMPARED if paired is not None else UNRESOLVED, "reason": reason,
            "changes": [] if paired is None else [_change(n, p) for n, p in zip(nominal, paired)]}


def run_dimension_ends(inputs: rft.AbaqusPlateInputs, request: rft.TuningRequest, result: rft.TuningResult,
                       cancel: Optional[threading.Event] = None, progress: Optional[Callable[[int], None]] = None) -> Optional[dict]:
    """The assessment of ``result`` with its length and width scenarios. ``inputs``: the INP as read; ``request``: the one of
    the result, of which only the varied dimension is replaced. None when cancelled: a part of the scenarios is not kept."""
    if rft.specimen_record(inputs, request.specimen) != result.specimen:
        raise rft.TuningRefused("The scenarios need the specimen inputs that produced this result.")
    recorded = [(o["record"], o["role"], o["surrogate_rank"]) for o in result.request.get("observations", [])]
    if recorded != [(o.record, o.role, o.surrogate_rank) for o in request.observations]:
        raise rft.TuningRefused("The scenarios need the request that produced this result.")
    planned = planned_ends(result)
    if not planned:
        raise rft.TuningRefused("No length or width with a usable stated uncertainty: there is no scenario to calculate.")
    block, ends, solves = assess(result), [], 0
    for name, sign, value in planned:
        specimen = tuple(replace(o, value=value) if o.quantity == name else o for o in request.specimen)
        base = solves
        fit = rft.run_tuning(inputs, replace(request, specimen=specimen), (), cancel,
                             None if progress is None else lambda count, base=base: progress(base + count))
        if fit.status == rft.CANCELLED:
            return None
        solves += fit.evaluations
        ends.append(_end(result, block["nominal"], name, sign, value, fit.status, fit.minima, fit.rms_fit_after))
    block["dimensions"].update(status=CALCULATED, ends=ends)
    return block


def _same(a, b) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(_same, a, b))
    if isinstance(a, float) or isinstance(b, float):
        number = (int, float)
        return isinstance(a, number) and isinstance(b, number) and math.isclose(a, b, rel_tol=1.0e-9, abs_tol=1.0e-9)
    return a == b


def check_saved(result: rft.TuningResult) -> None:
    """A saved assessment must follow from the saved result; the refits themselves are not repeated. An export without one
    (an earlier version, or a fit at the INP values) stays without."""
    saved = result.specimen_uncertainty
    if not saved:
        return
    try:
        expected = assess(result)
        ends = saved["dimensions"]["ends"]
        if expected and ends:
            expected["dimensions"].update(status=CALCULATED, ends=[
                _end(result, expected["nominal"], name, sign, value, e["status"], [{"values": m, "nu12": nu} for m, nu in zip(e["minima"], e.get("minima_nu12") or [None] * len(e["minima"]))],
                     e["fit_rms_ln"]) for (name, sign, value), e in zip(planned_ends(result), ends, strict=True)])
        good = _same(saved, expected)
    except (KeyError, TypeError, ValueError, AttributeError, ZeroDivisionError):
        good = False
    if not good:
        raise rft.TuningRefused("The export is damaged: its specimen uncertainty part does not follow from its own result.")


__all__ = ["ALTERNATIVE", "AS_ENTERED", "CALCULATED", "COMPARED", "INVALID_END", "MEANING", "MODULI", "NOTHING_TO_CALCULATE",
           "NOT_ASSESSED", "NOT_CALCULATED", "SCHEMA", "STIFFNESSES", "UNRESOLVED", "assess", "check_saved", "planned_ends", "run_dimension_ends"]
