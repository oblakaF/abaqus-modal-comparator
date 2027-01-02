"""ABM-AUD-6: how a registered Ritz research estimate moves with its declared inputs (no Qt, no Abaqus).

Nothing here is a new identification: every number comes from repeating the SAME fit of
``registered_ritz_estimation.run_estimation`` (the same records, roles, fixed correspondence and reference constants)
with ONE declared input changed, or from the exact scaling of the homogeneous Kirchhoff plate.

Two things are reported, and kept apart:

* SENSITIVITY: for the length, the width, the mass and the thickness the local exponent d ln q / d ln x of every
  estimate q. For the length and the width it is a central difference of two refits at x (1 -/+ STEP). For nu12, a
  dimensionless number that may be zero or negative, it is the ABSOLUTE derivative d ln q / d nu12 (PMI-01B), from two
  refits at nu12 -/+ an absolute step and divided by the actual distance between them. For the mass and the thickness
  it is exact: the frequencies fix D / (surface mass), so with the MEASURED MASS held every D is proportional to the
  mass and does not depend on the thickness, and E = 12 D (1 - nu12 nu21) / h^3 goes as h^-3; if instead the VOLUME
  DENSITY were held, the mass would grow with h, D would go as h and E as h^-2. The two thickness assumptions are
  different statements and are shown as such.
* RANGES: for an input whose range the user stated, the estimates at its two ends, the other inputs at their nominal
  values. A range is a deterministic interval of one input. It is not a confidence interval, the inputs are not
  combined, and no accuracy of the estimate is derived from it. An input without a stated range is NOT_ASSESSED.
  What the two ends say about the values BETWEEN them differs (PMI-01C3). The exact scalings with the mass and the
  thickness, q = q0 (x / x0)^p with a fixed p, are monotonic (or constant), so their extrema over the whole range lie at
  its ends. A refit at another length, width or nu12 has no such property: its response may have an extremum inside the
  range, and the two refits are endpoint evaluations only, no bound over the range.

Every value belongs to ONE minimum of the fit (PMI-01C1). A search returns its lowest-cost minimum, and a changed input
can make another minimum the lowest one. Each minimum of the nominal result (the hypothesis A, and B when the axes are
exchanged) is therefore followed to every changed plate (``_Follower``): by local least squares from its own point, with
the way back, and through the middle of the step. What cannot be followed is NOT_ASSESSED; A and B have separate tables.
This is the identity of a point in the space of the PARAMETERS. Which Ritz mode a record is compared with (the modal
branches of ``registered_ritz_estimation``) is another question; it is recorded beside it and never decides it.

Not quantified here, and said so in every result: the suspension, the difference between the Ritz plate and an FE or
real plate (model form), a wrong correspondence or registration, and the errors of the measured frequencies.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Callable, Mapping, Optional, Sequence

import numpy as np
from scipy.optimize import least_squares

from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft

SCHEMA = "registered-ritz-uncertainty/2"
# /1 (before PMI-01B) held the relative exponent d ln q / d ln nu12 for nu12; it is opened and named as what it was
EARLIER_SCHEMA = "registered-ritz-uncertainty/1"
LOGARITHMIC, ABSOLUTE = "d ln q / d ln input", "d ln q / d nu12 (absolute)"
ASSESSED, NOT_ASSESSED = "ASSESSED", "NOT_ASSESSED"
STEP = 0.01  # the relative step of the central differences (a numerical step, not a tolerance of any input)
NU12_STEP = 0.003  # the absolute step of nu12 (numerical, as above); smaller only where the admissible range ends
NU12_SMALLEST_STEP = 1.0e-5  # below it the difference of two refits is not resolved: NOT_ASSESSED
INPUTS = (("length", "length_mm", "mm"), ("width", "width_mm", "mm"), ("thickness", "thickness_mm", "mm"),
          ("mass", "mass_g", "g"), ("nu12", "nu12", ""))
QUANTITIES = ("D11", "D22", "D66", "E_x", "E_y", "G12")
EXACT, REFIT = "exact scaling of the homogeneous plate", "the same fit repeated with this one input changed"
MASS_HELD = "the measured mass is held (this route: the mass is an input)"
DENSITY_HELD = "the volume density is held instead (the mass then changes with the thickness)"
NOT_QUANTIFIED = (
    "The suspension: the model is free on all edges; no support stiffness or added mass is estimated, and none is "
    "inferred from the frequencies.",
    "Model form: the difference between this Kirchhoff-Ritz plate and an FE model (Abaqus) or the real plate - "
    "transverse shear, rotary inertia, thickness and density variation, layup coupling - is not quantified.",
    "The surrounding air: it vibrates with a thin light plate and lowers its frequencies, so moduli fitted without it come out "
    "low. No correction is made, because none was verified here.",
    "The correspondence and the registration: a wrong mode pairing or a wrong placement of the measurement is not "
    "covered by any range below.",
    "The measured frequencies and shapes: their own errors are not propagated.",
)
# what the "low", "high" and "largest_change" of an envelope entry stand for (PMI-01C3)
MONOTONIC_SCALING, ENDPOINTS_ONLY = "EXTREMA_OVER_THE_RANGE_BY_EXACT_MONOTONIC_SCALING", "ENDPOINT_EVALUATIONS_ONLY"
SCOPES = {
    MONOTONIC_SCALING: ("exact monotonic scaling: the extrema over the whole stated range lie at its ends (for the "
                        "homogeneous plate and what is held)"),
    ENDPOINTS_ONLY: ("the lowest and the highest of the two estimates at the ends of the stated range; nothing between the ends was "
                     "evaluated, so they are no bound over the range"),
}
STATEMENT = ("Deterministic estimates at the stated ends of one input at a time, and local sensitivities, of a research "
             "estimate. Only the exact mass and thickness scalings bound the values between the ends. They are not "
             "statistical confidence intervals, they are not combined into one accuracy, and they do not establish any "
             "material property.")


HYPOTHESES = ("A", "B")
NO_SEARCH = "the given fit is a function of the plate without a search: it has one value and no minima to tell apart"
TRACKING_STATEMENT = (
    "Every value belongs to one minimum of the nominal fit, followed to the changed input by local least squares of the "
    "same frequency residuals, with the way back to the start and through the middle of the step. Two points are the same "
    "minimum by the rule of the search itself (relative agreement within {agreement:g}). A lower cost of another minimum "
    "never replaces the followed one, and the values of different minima are never combined. The followed Ritz modal "
    "branches are a separate diagnostic.").format(agreement=rft.START_AGREEMENT)


class _Cancelled(Exception):
    pass


class _Lost(Exception):
    """The minimum was not followed; the text says why."""


# ---------------------------------------------------------------------------- PMI-01C1: one minimum, followed


@dataclass
class _Case:
    """The objective of one plate: the residuals ``run_tuning`` minimizes there, with their correspondence."""
    problem: rft._Problem
    observations: tuple
    tracker: Optional[rre.BranchTracker]


def _bounds(result, names) -> tuple:
    pairs = [result.initialization["bounds"][name] for name in names]
    return np.log([low for low, _high in pairs]), np.log([high for _low, high in pairs])


def _limits(case: _Case, x: np.ndarray, names, lower: np.ndarray, upper: np.ndarray) -> str:
    """Why the point gives no estimate by the tuning service's own rules (range, practical rank, condition), or ""."""
    if np.any(x < lower) or np.any(x > upper) or rft._at_bound(names, x, lower, upper):
        return "the followed minimum is at or outside the end of the search range"
    singular = np.linalg.svd(case.problem.jacobian(x), compute_uv=False)
    if (int(np.sum(singular > rft.PRACTICAL_RANK_RATIO * singular[0])) < len(names)
            or not singular[0] <= rft.CONDITION_LIMIT * singular[-1]):
        return "the FIT frequencies do not separate the parameters at the followed minimum"
    return ""


class _Follower:
    """Follows the minima of one nominal result to changed plates.

    A step from plate s to plate t takes the minimum x of s as the start of ONE local fit on t (the residuals, Jacobian
    and settings of the search), which ends at y, and starts a local fit on s from y: it must return to x. So x and y
    lie in each other's basin. The step counts only when the way through its middle ends at the same y; otherwise it is
    halved, down to the smallest step of the branch tracker. Costs of other minima take no part."""

    def __init__(self, plate: rre.Plate, request: rft.TuningRequest, result, tracked: bool, gate: bool, cancel,
                 rotated: bool = False):
        self.rotated = rotated  # ABM-PLATE-H-01: the followed minimum has nu12 along y (the axes turned by 90 degrees)
        self.plate, self.request, self.tracked, self.gate, self.cancel = plate, request, tracked, gate, cancel
        self.names = rft.PARAMETERIZATIONS[request.parameterization]
        self.lower, self.upper = _bounds(result, self.names)
        self.nominal = self.case(plate, tuple(request.observations))
        self._checked, self._reference = {}, None

    def case(self, plate: rre.Plate, observations: tuple) -> _Case:
        inputs = rre.plate_inputs(plate)
        tracker = None
        if self.tracked:
            included = [o for o in observations if o.role in (rft.FIT, rft.HOLDOUT)]
            tracker = rre.BranchTracker(inputs, plate.reference, max(o.surrogate_rank for o in included),
                                        self.request.degree, [o.surrogate_rank for o in included if o.role == rft.FIT])
        rows = tuple(o for o in observations if o.role == rft.FIT)
        return _Case(rft._Problem(inputs, self.names, rows, self.request.degree, self.cancel, None, tracker, self.rotated),
                     observations, tracker)

    def between(self, plate: rre.Plate, end: _Case) -> _Case:
        """The objective of a plate inside a step. When the route recognised the fixed reference modes at other ranks on
        the changed plate, they are recognised on this plate too, by the same function."""
        observations = tuple(self.request.observations)
        if [o.surrogate_rank for o in end.observations] != [o.surrogate_rank for o in observations]:
            observations = self.recognised(plate)
        return self.case(plate, observations)

    def recognised(self, plate: rre.Plate) -> tuple:
        """The observations with the ranks that the fixed reference modes have on another plate. Refused when one of
        them is not recognised there."""
        from services import standalone_plate_estimation as spe  # it imports this module

        if self._reference is None:
            top = max(o.surrogate_rank for o in self.request.observations if o.role in (rft.FIT, rft.HOLDOUT))
            self._reference = rre._solve(rre.plate_inputs(self.plate), self.request.degree,
                                         rre._window(top, self.request.degree), self.plate.reference)
        carried, _note = spe.carried_request(self._reference, self.plate, plate, self.request)
        return tuple(carried.observations)

    def refuse_moved_reference(self, plate: rre.Plate) -> None:
        """The registered tracked route refits a changed plate with the ranks of the nominal one. When a FIT mode has
        another rank there, that refit compares the record with a different mode: its minimum is no continuation."""
        moved = [f"{old.record} (rank {old.surrogate_rank} -> {new.surrogate_rank})"
                 for old, new in zip(self.request.observations, self.recognised(plate))
                 if old.role == rft.FIT and old.surrogate_rank != new.surrogate_rank]
        if moved:
            raise _Lost("REFERENCE MODE, not the minimum: on the changed plate the fixed reference mode of record(s) "
                        + ", ".join(moved) + " has another rank, and the refit compared the record with a different mode")

    @staticmethod
    def local(case: _Case, x: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> Optional[np.ndarray]:
        found = least_squares(case.problem.residual, np.clip(x, lower + 1e-9, upper - 1e-9), jac=case.problem.jacobian,
                              bounds=(lower, upper), method="trf", x_scale=1.0, ftol=1e-14, xtol=1e-12, gtol=1e-12,
                              max_nfev=200)
        return found.x if found.success else None

    def step(self, start: _Case, x: np.ndarray, end: _Case, bounds: tuple) -> Optional[np.ndarray]:
        there = self.local(end, x, *bounds)
        back = None if there is None else self.local(start, there, *bounds)
        return there if back is not None and rft._same_point(back, x) else None

    def turned_at(self, x: np.ndarray) -> bool:
        """Whether nu12 along x differs from the stated one at a point of the followed minimum."""
        nu = self.nominal.problem
        return nu.rotated and abs(math.expm1(float(x[self.names.index("E1")] - x[self.names.index("E2")]))) * abs(
            nu.inputs.nu12) > 1.0e-9 * max(1.0, abs(nu.inputs.nu12))

    def path(self, at: Callable, x: np.ndarray, low: float, high: float, bounds: tuple) -> np.ndarray:
        middle = 0.5 * (low + high)
        direct = self.step(at(low), x, at(high), bounds)
        if direct is not None:
            half = self.step(at(low), x, at(middle), bounds)
            other = None if half is None else self.step(at(middle), half, at(high), bounds)
            if other is not None and rft._same_point(direct, other):
                return direct
        if high - low <= rre.SMALLEST_PATH_STEP:
            raise _Lost("the nominal minimum could not be followed to the changed input: it is lost or ambiguous at "
                        f"{high:.0%} of the change")
        return self.path(at, self.path(at, x, low, middle, bounds), middle, high, bounds)

    def branches(self, case: _Case, x: np.ndarray) -> Optional[dict]:
        """What became of the fixed Ritz modal branches at a point: a diagnostic, not the identity of the minimum."""
        if case.tracker is None:
            return None
        moduli = rft._moduli(self.names, np.exp(x), None)
        report, _solution, _compared = rre.branch_report(case.tracker, (moduli["E1"], moduli["E2"], moduli["G12"]),
                                                         case.observations, case.problem.nu12(x))
        return {"verdict": report["verdict"], "failed_fit_records": [row["record"] for row in report["rows"] if
                                                                     row["role"] == rft.FIT and row["status"] != rre.TRACKED]}

    def refuse_lost_branches(self, branches: Optional[Mapping], where: str) -> None:
        """The standalone tracked route assesses no fit whose FIT branches were not followed; a minimum that is not the
        lowest one of its refit is held to that rule too. The registered route only records it."""
        if self.gate and branches and branches["verdict"] != rre.BRANCHES_TRACKED:
            raise _Lost(f"MODAL BRANCH, not the minimum: {where} the FIT branch of record(s) "
                        + ", ".join(map(str, branches["failed_fit_records"])) + " was not followed")

    def start(self, x: np.ndarray) -> None:
        """The nominal point must be a minimum of the nominal objective that a local fit returns to."""
        key = tuple(x)
        if key not in self._checked:
            found = self.local(self.nominal, x, self.lower, self.upper)
            reason = ("" if found is not None and rft._same_point(found, x) else
                      "the nominal minimum is not reproduced by a local fit from its own values")
            self._checked[key] = (reason or _limits(self.nominal, x, self.names, self.lower, self.upper),
                                  self.branches(self.nominal, x))
        reason, branches = self._checked[key]
        if reason:
            raise _Lost(reason)
        self.refuse_lost_branches(branches, "at the nominal values")

    def follow(self, values: Mapping[str, float], attribute: str, changed: rre.Plate, result, note: dict) -> dict:
        """The fitted values {name: value} of the minimum ``values`` on the ``changed`` plate, whose complete refit is
        ``result``. ``note`` receives what was found, also when the minimum is lost."""
        x = np.log([values[name] for name in self.names])
        self.start(x)
        if self.tracked and not self.gate:
            self.refuse_moved_reference(changed)
        lower, upper = _bounds(result, self.names)
        wide = np.minimum(lower, self.lower), np.maximum(upper, self.upper)
        end = self.case(changed, tuple(rft.Observation(**o) for o in result.request["observations"]))
        first, last = getattr(self.plate, attribute), getattr(changed, attribute)
        cases = {0.0: self.nominal, 1.0: end}

        def at(place: float) -> _Case:
            if place not in cases:
                cases[place] = self.between(replace(self.plate, **{attribute: first + place * (last - first)}), end)
            return cases[place]

        found = self.path(at, x, 0.0, 1.0, wide)
        listed = [k for k, m in enumerate(result.minima)
                  if rft._same_point(found, np.log([m["values"][name] for name in self.names]))
                  and rft.is_turned(m, changed.nu12) == self.turned_at(found)]
        if len(listed) > 1:
            raise _Lost("the followed minimum is not told apart from another minimum of the refit")
        reason = _limits(end, found, self.names, lower, upper)
        if listed:  # the value of the complete search, as it was reported before
            found = np.log([result.minima[listed[0]]["values"][name] for name in self.names])
        branches = self.branches(end, found)
        residual = end.problem.residual(found)
        note.update(place_in_refit=listed[0] + 1 if listed else None, cost=0.5 * float(residual @ residual),
                    modal_branches=branches)
        if reason:
            raise _Lost(reason)
        self.refuse_lost_branches(branches, "at the followed minimum")
        return dict(zip(self.names, np.exp(found).tolist()))


def range_problems(plate: rre.Plate, ranges: Mapping[str, Sequence[float]]) -> list:
    """Why the stated ranges cannot be used. A range is (low, high) in the input's own unit and must hold its nominal
    value; the dimensions, thickness and mass stay positive and nu12 stays admissible with the reference constants."""
    problems = []
    known = {name: (attribute, unit) for name, attribute, unit in INPUTS}
    for name, pair in ranges.items():
        if name not in known:
            problems.append(f"There is no input '{name}'.")
            continue
        attribute, unit = known[name]
        nominal = getattr(plate, attribute)
        try:
            low, high = (float(v) for v in pair)
        except (TypeError, ValueError):
            problems.append(f"The range of the {name} needs two numbers.")
            continue
        text = f"The range of the {name} ({low:g} to {high:g}{' ' + unit if unit else ''})"
        if not (math.isfinite(low) and math.isfinite(high)):
            problems.append(f"{text} is not finite.")
        elif not low < high:
            problems.append(f"{text} must run from a lower to a higher value.")
        elif not low <= nominal <= high:
            problems.append(f"{text} does not hold the entered value {nominal:g}.")
        elif name != "nu12" and low <= 0.0:
            problems.append(f"{text} must be positive.")
        elif name == "nu12" and len(plate.reference) == 3 and any(
                not 1.0 - value ** 2 * plate.reference[1] / plate.reference[0] > 0.0 for value in (low, high)):
            problems.append(f"{text} is not admissible: 1 - nu12^2 E2 / E1 must stay positive.")
    return problems


def quantities(result: rft.TuningResult, plate: rre.Plate) -> dict:
    """D11, D22, D66 (N m) and the moduli along the fit frame's x and y and G12 (MPa) of a result."""
    return _quantities(result.fitted, plate)


def _quantities(fitted: Mapping[str, float], plate: rre.Plate) -> dict:
    d = rft.bending_stiffness(fitted["E1"], fitted["E2"], rft.minimum_nu(fitted, plate.nu12), fitted["G12"], plate.thickness_mm)
    return {"D11": d.D11, "D22": d.D22, "D66": d.D66, "E_x": fitted["E1"], "E_y": fitted["E2"], "G12": fitted["G12"]}


def _refit(rset, plate: rre.Plate, request: rft.TuningRequest, reviewed: bool, cancel, progress, estimate=None) -> dict:
    """The same fit with the changed plate, or the reason there is none. It may list several minima: which of them
    continues a nominal one is decided by ``_Follower``, so further minima do not refuse it."""
    if cancel is not None and cancel.is_set():
        raise _Cancelled()
    try:
        if estimate is not None:  # PLATE-DIRECT-ESTIMATION-01: another route's own fit of the changed plate
            result, block = estimate(plate, request, cancel, progress)
        else:
            review = rre.shape_review(rset, plate, request.degree) if reviewed else None
            result, block = rre.run_estimation(rset, plate, request, review, cancel, progress)
    except rft.TuningRefused as refusal:
        return {"done": False, "reason": str(refusal)}
    if result.status == rft.CANCELLED or block is None:
        raise _Cancelled()
    verdict = block["presentation"]["verdict"]
    if result.status not in (rft.SUPPORTED, rft.MIRROR, rft.STARTS_DISAGREE):
        return {"done": False, "reason": f"the refit gives no estimate (optimizer status {result.status})"}
    return {"done": True, "result": result, "plate": plate, "presentation": verdict,
            "tracked": reviewed or (block.get("correspondence") or {}).get("kind") == rre.SHAPE_REVIEWED}


def _changes(values: Mapping[str, float], nominal: Mapping[str, float]) -> dict:
    return {name: values[name] / nominal[name] - 1.0 for name in QUANTITIES}


def _scaled(nominal: Mapping[str, float], stiffness: float, moduli: float) -> dict:
    return {name: nominal[name] * (stiffness if name.startswith("D") else moduli) for name in QUANTITIES}


def exact_rows(nominal: Mapping[str, float]) -> list:
    """The exact exponents of the homogeneous plate at fixed measured frequencies, plan and nu12."""
    def row(name, assumption, stiffness, moduli):
        return {"input": name, "assumption": assumption, "method": EXACT, "status": ASSESSED, "measure": LOGARITHMIC,
                "exponents": {q: (stiffness if q.startswith("D") else moduli) for q in QUANTITIES}, "reason": ""}

    return [row("mass", "the plan dimensions and the thickness are held", 1.0, 1.0),
            row("thickness", MASS_HELD, 0.0, -3.0),
            row("thickness", DENSITY_HELD, 1.0, -2.0)]


def input_effect(name: str, nominal: float, changed: float) -> dict:
    """GUI-PREVIEW-R2: {"moduli": factor, "stiffness": factor} of ONE solution when the mass or the thickness (mass held) is
    ``changed`` instead of ``nominal``: the exact exponents of ``exact_rows``, for any of the competing solutions, since they
    hold for every homogeneous plate with these frequencies. A change of one input, not a statistical interval."""
    row = next(r for r in exact_rows({}) if r["input"] == name and r["assumption"] != DENSITY_HELD)
    ratio = float(changed) / float(nominal)
    if not (math.isfinite(ratio) and ratio > 0.0):
        raise rre.EstimationRefused(rre.INVALID_INPUT, f"The {name} must be a positive number.")
    return {"moduli": ratio ** row["exponents"]["E_x"], "stiffness": ratio ** row["exponents"]["D11"]}


def nu12_step(nu12: float, *moduli) -> float:
    """The absolute step for nu12: NU12_STEP, or half the distance to the nearest end of the admissible range
    |nu12| < sqrt(E1 / E2) of every given (E1, E2) when that is less. Zero or negative: there is no room."""
    return min(NU12_STEP, *(0.5 * (math.sqrt(E1 / E2) - abs(nu12)) for E1, E2 in moduli))


def _difference(low: Mapping, high: Mapping, span: float) -> tuple:
    """({quantity: (ln q_high - ln q_low) / span}, "") of two refits, or ({}, why there is none)."""
    failed = next((item for item in (low, high) if not item["done"]), None)
    if failed is not None:
        return {}, failed["reason"]
    if any(not (math.isfinite(item["values"][q]) and item["values"][q] > 0.0) for item in (low, high) for q in QUANTITIES):
        return {}, "a refit gives a value that is not a positive number"
    return {q: math.log(high["values"][q] / low["values"][q]) / span for q in QUANTITIES}, ""


def envelope_scope(name: str) -> str:
    """What the aggregate of the two ends of a range of this input says: the mass and the thickness are always scaled
    exactly by a power (``exact_rows``), every other input is refitted at the two ends."""
    return MONOTONIC_SCALING if name in ("mass", "thickness") else ENDPOINTS_ONLY


def both_ends(rows: Sequence[Mapping]) -> bool:
    """Whether the rows of one range (one input, one assumption, one hypothesis) are its low and its high end, both
    assessed with a finite value of every quantity. Without that there is no aggregate of the two."""
    return sorted(r["bound"] for r in rows) == ["high", "low"] and all(
        r["status"] == ASSESSED and r["values"] and r["change"]
        and all(math.isfinite(part[q]) for part in (r["values"], r["change"]) for q in QUANTITIES) for r in rows)


def _envelope(rows: Sequence[Mapping]) -> list:
    """The lowest and the highest of the values at the two ends of each stated range, and the largest change from the
    nominal estimate there; only when both ends are assessed. ``scope`` says whether these are the extrema over the
    whole range (exact monotonic scaling) or of the two evaluated ends only."""
    envelope = []
    for name, _attribute, _unit in INPUTS:
        for assumption in sorted({r["assumption"] for r in rows if r["input"] == name}):
            found = [r for r in rows if r["input"] == name and r["assumption"] == assumption]
            if both_ends(found):
                scope = envelope_scope(name)
                envelope.append({"input": name, "assumption": assumption, "scope": scope, "basis": SCOPES[scope],
                                 "low": {q: min(r["values"][q] for r in found) for q in QUANTITIES},
                                 "high": {q: max(r["values"][q] for r in found) for q in QUANTITIES},
                                 "largest_change": max(abs(v) for r in found for v in r["change"].values())})
    return envelope


def run_uncertainty(rset: rre.RegisteredSet, plate: rre.Plate, request: rft.TuningRequest, review: Optional[Mapping],
                    result: rft.TuningResult, ranges: Mapping[str, Sequence[float]], cancel=None, progress=None,
                    estimate=None) -> dict:
    """The sensitivities and the stated ranges of ``result``, which ``run_estimation(rset, plate, request, review)``
    returned. ``ranges``: {input: (low, high)} for the inputs whose range the user stated; the others are
    NOT_ASSESSED. Returns None when it is cancelled. Refused when the result holds no estimate or a range is invalid.

    ``estimate`` (PLATE-DIRECT-ESTIMATION-01), optional: ``(plate, request, cancel, progress) -> (result, block)``, the
    fit of the route that made ``result`` when it is not the registered one (a standalone plate; ``rset`` then only
    names the modal set). Every refit goes through it; nothing else changes. Without a ``request`` it is a plain function
    of the plate, not a search, and there are no minima to follow."""
    if result.status not in (rft.SUPPORTED, rft.MIRROR):
        raise rre.EstimationRefused(rre.INVALID_INPUT, f"There is no estimate to assess: the optimizer status is "
                                                       f"{result.status}.")
    problems = range_problems(plate, ranges)
    if problems:
        raise rre.EstimationRefused(rre.INVALID_INPUT, " ".join(problems))
    reviewed = review is not None
    names = rft.PARAMETERIZATIONS[request.parameterization] if request is not None else ()
    fitted = {"A": result.fitted}  # {hypothesis: E1, E2, G12}: A is the reported estimate, B the exchanged minimum
    if result.status == rft.MIRROR:
        fitted["B"] = {**rft._moduli(names, [result.minima[1]["values"][n] for n in names], None),
                       "nu12": rft.minimum_nu(result.minima[1], plate.nu12)}
    turned = {label: rft.is_turned(values, plate.nu12) for label, values in fitted.items()}
    nominals = {label: _quantities(values, plate) for label, values in fitted.items()}
    categories = dict(zip(rre.INPUT_NAMES, plate.categories))
    refits, continuations, followers = {}, [], {}

    def at(label: str, name: str, value: float) -> dict:
        """The minimum ``label`` of the nominal fit at a changed input: its quantities, or why there are none. The
        complete fit of a changed plate is made once and serves every hypothesis."""
        attribute = next(a for n, a, _u in INPUTS if n == name)
        if (name, value) not in refits:
            refits[name, value] = _refit(rset, replace(plate, **{attribute: value}), request, reviewed, cancel, progress,
                                         estimate)
        refit = refits[name, value]
        note = {"hypothesis": label, "input": name, "value": value, "status": NOT_ASSESSED, "reason": "",
                "refit_status": None, "refit_minima": None, "place_in_refit": None, "cost": None, "modal_branches": None}
        continuations.append(note)
        if not refit["done"]:
            note["reason"] = refit["reason"]
            return refit
        found = refit["result"]
        note.update(refit_status=found.status, refit_minima=len(found.minima))
        try:
            if request is None:
                values, note["reason"] = found.fitted, NO_SEARCH
            else:
                if turned[label] not in followers:
                    followers[turned[label]] = _Follower(plate, request, result, refit["tracked"],
                                                         refit["tracked"] and estimate is not None, cancel, turned[label])
                values = rft._moduli(names, [fitted[label]["E1" if n == "E" else n] for n in names], None)
                values = followers[turned[label]].follow({n: values["E1" if n == "E" else n] for n in names}, attribute,
                                             refit["plate"], found, note)
                values = rft._moduli(names, [values[n] for n in names], None)
                if turned[label]:
                    values["nu12"] = refit["plate"].nu12 * values["E1"] / values["E2"]
            note["status"] = ASSESSED
            return {"done": True, "values": _quantities(values, refit["plate"]), "presentation": refit["presentation"]}
        except rft._Cancelled:
            raise _Cancelled() from None
        except (_Lost, rft.TuningRefused, rre.PlateForwardRefusal, np.linalg.LinAlgError) as lost:
            note["reason"] = str(lost)
            return {"done": False, "reason": str(lost)}

    def assess(label: str) -> dict:
        """The sensitivities, ranges and envelope of one hypothesis, from its own minimum only."""
        nominal = nominals[label]
        sensitivity = exact_rows(nominal)
        for name, attribute, _unit in INPUTS:
            if name in ("mass", "thickness"):
                continue
            value = getattr(plate, attribute)
            row = {"input": name, "assumption": "every other input is held", "status": NOT_ASSESSED, "exponents": {},
                   "reason": ""}
            sensitivity.append(row)
            if name == "nu12":  # "derivatives", never "exponents": the two are different quantities
                step = nu12_step(value, plate.reference[:2], *((v["E1"], v["E2"]) for v in fitted.values()))
                row.update(measure=ABSOLUTE, method=REFIT, derivatives={}, low=None, high=None)
                if not step >= NU12_SMALLEST_STEP:
                    row["reason"] = "nu12 is too close to the end of its admissible range for a difference on both sides"
                    continue
                low, high = value - step, value + step
                row.update(method=REFIT + f" by -/+ {step:.3g} (absolute)", low=low, high=high)
                row["derivatives"], row["reason"] = _difference(at(label, name, low), at(label, name, high), high - low)
                row["status"] = ASSESSED if row["derivatives"] else NOT_ASSESSED
                continue
            row.update(measure=LOGARITHMIC, method=REFIT + f" by -/+ {STEP:.0%}")
            row["exponents"], row["reason"] = _difference(at(label, name, value * (1.0 - STEP)),
                                                          at(label, name, value * (1.0 + STEP)),
                                                          math.log((1.0 + STEP) / (1.0 - STEP)))
            row["status"] = ASSESSED if row["exponents"] else NOT_ASSESSED
        rows = []
        for name, attribute, unit in INPUTS:
            value = getattr(plate, attribute)
            if name not in ranges:
                continue
            for bound, end in zip(("low", "high"), (float(v) for v in ranges[name])):
                factor = end / value if name in ("mass", "thickness") else None  # nu12 may be zero
                def exact(stiffness: float, moduli: float) -> dict:
                    return {"done": True, "values": _scaled(nominal, stiffness, moduli)}

                if name == "mass":
                    cases = [(EXACT, "the plan dimensions and the thickness are held", exact(factor, factor))]
                elif name == "thickness":
                    cases = [(EXACT, MASS_HELD, exact(1.0, factor ** -3)), (EXACT, DENSITY_HELD, exact(factor, factor ** -2))]
                else:
                    cases = [(REFIT, "every other input is held",
                              at(label, name, end) if end != value else {"done": True, "values": dict(nominal)})]
                for method, assumption, outcome in cases:
                    values = outcome["values"] if outcome["done"] else None
                    row = {"input": name, "bound": bound, "value": end, "unit": unit, "method": method,
                           "assumption": assumption, "status": ASSESSED if values else NOT_ASSESSED,
                           "values": values, "change": _changes(values, nominal) if values else None,
                           "reason": "" if values else outcome.get("reason", ""),
                           "presentation": outcome.get("presentation")}
                    rows.append(row)
        return {"nominal": nominal, "sensitivity": sensitivity, "ranges": rows, "envelope": _envelope(rows)}

    try:
        assessed = {label: assess(label) for label in fitted}
    except _Cancelled:
        return None
    inputs = [{"input": name, "nominal": getattr(plate, attribute), "unit": unit, "category": categories[name],
               "low": float(ranges[name][0]) if name in ranges else None,
               "high": float(ranges[name][1]) if name in ranges else None,
               "status": ASSESSED if name in ranges else NOT_ASSESSED} for name, attribute, unit in INPUTS]
    main = assessed["A"]
    minima = [{"hypothesis": label, "values": dict(values), "cost": float(m["cost"])}
              for (label, values), m in zip(fitted.items(), result.minima)]
    return rre._plain({
        "schema": SCHEMA, "set_identity": rset.identity, "plate_identity": plate.identity(),
        "nominal": main["nominal"], "frame": dict(zip(("x", "y"), plate.direction_names())), "status": result.status,
        "inputs": inputs, "sensitivity": main["sensitivity"], "ranges": main["ranges"], "envelope": main["envelope"],
        # PMI-01C1: the parts above are those of the hypothesis A; the other hypothesis has its own, never merged with them
        "alternatives": [{"hypothesis": label, **part} for label, part in assessed.items() if label != "A"],
        "minimum_tracking": {"statement": TRACKING_STATEMENT, "hypotheses": minima, "continuations": continuations},
        "refits": len(refits),
        "step": STEP, "not_quantified": list(NOT_QUANTIFIED), "statement": STATEMENT,
        "axis_note": (rre.exchanged_minima_note(result.minima, len(request.fit_rows()), "the in-plane moduli")
                      + " The main tables belong to A, the lowest-cost minimum of the nominal fit; B has its own tables. They are "
                        "never combined, and neither is chosen."
                      if result.status == rft.MIRROR else ""),
    })


def check(uncertainty) -> Optional[dict]:
    """A saved uncertainty part, or None when there is none. Refused when it is of another version or incomplete."""
    if uncertainty is None:
        return None
    if not isinstance(uncertainty, dict) or uncertainty.get("schema") not in (SCHEMA, EARLIER_SCHEMA):
        raise rft.TuningRefused("The export holds an uncertainty part of another version; it is not opened.")
    missing = [key for key in ("nominal", "inputs", "sensitivity", "ranges", "envelope", "not_quantified", "statement")
               if key not in uncertainty]
    if missing:
        raise rft.TuningRefused(f"The uncertainty part is incomplete: {', '.join(missing)} missing.")
    try:
        for part in (uncertainty, *(uncertainty.get("alternatives") or ())):
            for item in part["envelope"]:  # "scope" is absent in a part saved before PMI-01C3
                if item.get("scope", envelope_scope(item["input"])) != envelope_scope(item["input"]):
                    raise rft.TuningRefused(f"The uncertainty part contradicts itself: the {item['input']} aggregate is not "
                                            "of the kind it names.")
    except (KeyError, TypeError, AttributeError) as error:
        raise rft.TuningRefused(f"The uncertainty part is incomplete ({type(error).__name__}: {error}).") from None
    if "minimum_tracking" in uncertainty:  # absent in a part saved before PMI-01C1
        try:
            for part in uncertainty["alternatives"]:
                part["hypothesis"], part["nominal"], part["sensitivity"], part["ranges"], part["envelope"]
            uncertainty["minimum_tracking"]["statement"], uncertainty["minimum_tracking"]["hypotheses"]
            for note in uncertainty["minimum_tracking"]["continuations"]:
                note["hypothesis"], note["input"], note["value"], note["status"], note["reason"]
        except (KeyError, TypeError) as error:
            raise rft.TuningRefused(f"The uncertainty part is incomplete ({type(error).__name__}: {error}).") from None
    return uncertainty


__all__ = ["ABSOLUTE", "ASSESSED", "DENSITY_HELD", "EARLIER_SCHEMA", "ENDPOINTS_ONLY", "EXACT", "HYPOTHESES", "INPUTS",
           "LOGARITHMIC", "MASS_HELD", "MONOTONIC_SCALING", "SCOPES", "both_ends", "envelope_scope",
           "NOT_ASSESSED", "NOT_QUANTIFIED", "NU12_STEP", "QUANTITIES", "REFIT", "SCHEMA", "STATEMENT", "STEP", "TRACKING_STATEMENT", "check",
           "exact_rows", "nu12_step", "quantities", "range_problems", "run_uncertainty"]
