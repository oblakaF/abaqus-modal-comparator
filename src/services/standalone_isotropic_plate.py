"""ISOTROPIC-PLATE-ESTIMATION-01: Young's modulus and Poisson ratio of a standalone isotropic rectangular plate (no Qt).

No Abaqus, no FE model and no material property entered beforehand. The forward model is the existing Kirchhoff-Ritz
free plate with the isotropic relations enforced: Ex = Ey = E and G = E / (2 (1 + nu)). There is no new optimizer:

* at a fixed nu every natural frequency goes exactly as sqrt(E), so E follows in closed form from the FIT records: with
  the Ritz frequencies f_n(nu) at a unit modulus, ln(E / unit) = 2 mean(ln(f_measured / f_n(nu)));
* nu is either DECLARED and held, or looked for on a bounded ONE-DIMENSIONAL PROFILE over the whole admissible range
  that the solver handles, with no material-specific prior: for every nu of a grid the closed-form E and the FIT
  residual are computed, and every local minimum of that profile is refined in its own bracket and reported.

Correspondence is explicit, as in the other standalone routes: every record is compared with the Ritz mode that has
its fixed rank AT THE REFERENCE nu, and that mode is followed by Ritz shape (the M-weighted MAC of the Ritz coefficient
vectors, ``registered_ritz_estimation.BranchTracker``) when the order of the modes changes with nu. A MAC is used for
that tracking and, when the measurement points are documented, as a shape diagnostic; it is never part of the fit.

A unique nu is reported only when the measured modes resolve it: the profile must have its lowest minimum inside the
range and in the one region of nu that it supports (PMI-01C2-ISO-F1), the two unknowns must be numerically
distinguishable (the tuning service's own practical-rank rule) and no other minimum may fit within the tuning service's
own diagnostic level. Otherwise the result says NU_NOT_RESOLVED, lists the competing or boundary solutions, and gives E
and the bending stiffness D over the nu that cannot be told apart, by separate region of the sampled profile
(``supported_regions``). D is what a plate's frequencies fix best; E and nu separately rest on how differently the
modes react to nu.

Every result is a conditional research estimate of the ideal model: a thin, flat, homogeneous, isotropic rectangle,
free on all edges. It is not a material property.
"""

from __future__ import annotations

from dataclasses import replace
import math
from typing import Mapping, Optional, Sequence

import numpy as np
from scipy.optimize import minimize_scalar

from services import orthotropic_nu_profile as onp  # its names for what ends a profile region, nothing of its method
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft
from services import standalone_plate_estimation as spe

SCHEMA = "isotropic-plate-estimation/1"
EXPORT_KEY = "isotropic_plate_estimation"
LABEL = ("STANDALONE_ISOTROPIC_PLATE_RESEARCH_ESTIMATE — KIRCHHOFF_RITZ — EX_EQ_EY_AND_G_FROM_E_AND_NU — "
         "CONDITIONAL_ON_THE_ENTERED_PLATE — NO_MATERIAL_PROPERTY_ASSUMED — NOT_A_MATERIAL_PROPERTY — NOT_PRODUCTION_AUTO_ID")
NU_FIXED, NU_ESTIMATED = "NU_DECLARED_AND_HELD", "NU_ESTIMATED_ON_A_PROFILE"
NU_MODES = (NU_FIXED, NU_ESTIMATED)
NU_HELD, NU_RESOLVED, NU_NOT_RESOLVED = "NU_HELD_NOT_IDENTIFIED", "NU_RESOLVED_BY_THE_FIT_RECORDS", "NU_NOT_RESOLVED"
CONDITIONAL_ESTIMATE, DIAGNOSTIC_ONLY = "CONDITIONAL_ISOTROPIC_RESEARCH_ESTIMATE", "DIAGNOSTIC_ONLY"
# The range of nu the profile covers: inside the admissible isotropic interval -1 < nu < 0.5, short of its ends, where
# the plate stiffness D = E h^3 / (12 (1 - nu^2)) and G = E / (2 (1 + nu)) degenerate. A numerical range, not a prior.
NU_LOW, NU_HIGH, NU_STEP = -0.9, 0.49, 0.01
COINCIDENT_NU = 1.0e-7  # the resolution of a refined minimum in nu: samples closer than this are one point
SAMPLING_TEXT = ("Regions of a finite sample: the grid nodes of nu and the refined minima. A region or a gap narrower than the "
                 "grid spacing may be missed. They are not confidence intervals and no proof that nu is identifiable.")
UNIT_MPA = rft.REFERENCE_MPA  # the modulus at which the Ritz spectrum is solved; every frequency scales from it exactly
ASSUMPTIONS = (
    "The plate is a thin, flat, homogeneous rectangle (Kirchhoff): no transverse shear, no rotary inertia, constant "
    "thickness and surface mass.",
    "It is isotropic: Ex = Ey = E and G = E / (2 (1 + nu)). An anisotropic plate fitted this way gives numbers that "
    "belong to no direction of it.",
    "It is free on all edges. Suspension stiffness, added mass and damping are not in the model.",
    "The dimensions, thickness and mass are held at the entered values; none of them is inferred from frequencies.",
    "Each measured record is compared with the Ritz mode that has its fixed rank at the reference nu, followed by Ritz "
    "shape when nu changes the order of the modes. No pairing is made by frequency agreement, by MAC or by the fit.",
)
VALIDITY_TEXT = ("NOT ESTABLISHED. Small frequency residuals and a resolved nu do not make material properties: the "
                 "values are conditional on the entered plate, the fixed correspondence and the isotropic Kirchhoff-Ritz "
                 "model, and they were not checked by any independent test.")


def shear(E: float, nu: float) -> float:
    return E / (2.0 * (1.0 + nu))


def flexural_rigidity(E_mpa: float, nu: float, thickness_mm: float) -> float:
    """D = E h^3 / (12 (1 - nu^2)) in N m (E in MPa, h in mm)."""
    return E_mpa * 1.0e6 * (thickness_mm * 1.0e-3) ** 3 / (12.0 * (1.0 - nu * nu))


def isotropic_plate(plate: rre.Plate, nu: float) -> rre.Plate:
    """The entered plate with nu and the isotropic unit reference: what the Ritz service is given."""
    return replace(plate, nu12=float(nu), reference=(UNIT_MPA, UNIT_MPA, shear(UNIT_MPA, float(nu))), material_axis="",
                   material_axis_evidence="")


def plate_problems(plate: rre.Plate) -> list:
    problems = [text for text in spe.plate_problems(isotropic_plate(plate, 0.0)) if "nu12" not in text]
    return problems


def nu_problems(nu, what: str) -> list:
    if not isinstance(nu, (int, float)) or isinstance(nu, bool) or not math.isfinite(nu):
        return [f"The {what} must be a number."]
    if not NU_LOW <= nu <= NU_HIGH:
        return [f"The {what} {nu:g} is outside the range {NU_LOW:g} to {NU_HIGH:g} that the profile covers (an isotropic "
                "solid admits -1 < nu < 0.5)."]
    return []


class Sweep:
    """The Ritz spectrum of the isotropic plate at a unit modulus as a function of nu, with the fixed branches followed.

    ``at(nu)`` gives the frequency of every fixed branch (place rank - 1 holds the branch that had that rank at the
    reference nu), found by following the modes from the nearest nu already solved in steps of at most ``NU_STEP`` and
    recognising each branch again by Ritz shape. A branch that is not recognised at the Ritz service's own tracking
    level on some step is marked lost from there on; its frequency is still the best one-to-one continuation, but the
    profile says that it was not followed."""

    def __init__(self, plate: rre.Plate, reference_nu: float, top_rank: int, degree: int, fit_ranks: Sequence[int]):
        self.plate, self.degree, self.reference_nu = plate, int(degree), float(reference_nu)
        reference = isotropic_plate(plate, reference_nu)
        self.tracker = rre.BranchTracker(rre.plate_inputs(reference), reference.reference, top_rank, degree, fit_ranks)
        self.top, self.count = self.tracker.top, self.tracker.count
        self.solves = 1
        self._known = {self.reference_nu: (self.tracker.reference, np.arange(self.top), np.ones(self.top))}

    def solve(self, nu: float):
        self.solves += 1
        plate = isotropic_plate(self.plate, nu)
        return rre._solve(rre.plate_inputs(plate), self.degree, self.count, plate.reference)

    def _state(self, nu: float) -> tuple:
        nu = float(nu)
        if nu in self._known:
            return self._known[nu]
        start = min(self._known, key=lambda known: abs(known - nu))
        steps = max(1, int(math.ceil(abs(nu - start) / NU_STEP - 1.0e-9)))
        solution, index, lowest = self._known[start]
        for k in range(1, steps + 1):
            place = nu if k == steps else start + (nu - start) * k / steps
            following = self.solve(place)
            columns, mac = self.tracker.assign(following, solution, index)
            solution, index, lowest = following, columns, np.minimum(lowest, mac)
            self._known[float(place)] = (solution, index, lowest)
        return self._known[nu]

    def at(self, nu: float) -> dict:
        solution, index, lowest = self._state(nu)
        hz = np.asarray(solution.frequencies_hz, dtype=float)
        return {"nu": float(nu), "branch_hz": hz[index], "rank_now": [int(i) + 1 for i in index],
                "lowest_step_mac": [float(v) for v in lowest], "solution": solution,
                "lost": [int(rank) + 1 for rank in np.flatnonzero(lowest < rre.TRACKING_MINIMUM_MAC)]}


def _included(observations: Sequence[rft.Observation]) -> list:
    return [o for o in observations if o.role in (rft.FIT, rft.HOLDOUT)]


def point(sweep: Sweep, observations: Sequence[rft.Observation], nu: float) -> dict:
    """The closed-form E and the residuals at one nu: ln(E / unit) = -2 mean over FIT of ln(f_unit / f_measured)."""
    state = sweep.at(nu)
    fit = [o for o in observations if o.role == rft.FIT]
    holdout = [o for o in observations if o.role == rft.HOLDOUT]
    raw = {o.record: math.log(state["branch_hz"][o.surrogate_rank - 1] / o.hz) for o in _included(observations)}
    shift = float(np.mean([raw[o.record] for o in fit]))
    E = UNIT_MPA * math.exp(-2.0 * shift)
    residual = {record: value - shift for record, value in raw.items()}
    fit_values = [residual[o.record] for o in fit]
    lost_fit = sorted(o.record for o in fit if o.surrogate_rank in state["lost"])
    return {"nu": float(nu), "E": E, "G": shear(E, nu), "D": flexural_rigidity(E, nu, sweep.plate.thickness_mm),
            "cost": float(np.sum(np.square(fit_values))), "fit_rms_ln": float(np.sqrt(np.mean(np.square(fit_values)))),
            "holdout_rms_ln": (float(np.sqrt(np.mean(np.square([residual[o.record] for o in holdout])))) if holdout
                               else None),
            "residual": residual, "rank_now": {o.record: state["rank_now"][o.surrogate_rank - 1]
                                               for o in _included(observations)},
            "lost_branches": state["lost"], "lost_fit_records": lost_fit,
            "lowest_step_mac": {o.record: state["lowest_step_mac"][o.surrogate_rank - 1] for o in _included(observations)}}


def profile(sweep: Sweep, observations: Sequence[rft.Observation], cancel=None, progress=None) -> list:
    """The points of the grid over nu, solved outwards from the reference nu so that every branch is followed in small
    steps. Returns None when cancelled."""
    grid = [round(NU_LOW + k * NU_STEP, 10) for k in range(int(round((NU_HIGH - NU_LOW) / NU_STEP)) + 1)]
    ordered = sorted(grid, key=lambda nu: abs(nu - sweep.reference_nu))
    found = {}
    for nu in ordered:
        if cancel is not None and cancel.is_set():
            return None
        found[nu] = point(sweep, observations, nu)
        if progress is not None:
            progress(sweep.solves)
    return [found[nu] for nu in grid]


def local_minima(sweep: Sweep, observations: Sequence[rft.Observation], points: Sequence[Mapping]) -> list:
    """Every local minimum of the profile: an interior one is refined in the bracket of its two grid neighbours (a
    bounded one-dimensional search); one at an end of the range is a BOUNDARY solution and is left there."""
    cost = [p["cost"] for p in points]
    out = []
    for i, p in enumerate(points):
        left = cost[i - 1] if i > 0 else math.inf
        right = cost[i + 1] if i + 1 < len(points) else math.inf
        if not (cost[i] <= left and cost[i] <= right) or (i > 0 and cost[i] == left):
            continue
        boundary = i in (0, len(points) - 1)
        best = p
        if not boundary:
            found = minimize_scalar(lambda nu: point(sweep, observations, float(nu))["cost"],
                                    bounds=(points[i - 1]["nu"], points[i + 1]["nu"]), method="bounded",
                                    options={"xatol": 1.0e-7})
            refined = point(sweep, observations, float(found.x))
            best = refined if refined["cost"] <= p["cost"] else p
        out.append({**best, "boundary": "LOWER" if i == 0 else "UPPER" if i == len(points) - 1 else None})
    return sorted(out, key=lambda item: item["cost"])


def identifiability(sweep: Sweep, observations: Sequence[rft.Observation], best: Mapping) -> dict:
    """How distinguishable E and nu are for the FIT records at the best nu: the singular values of the residual
    Jacobian with respect to (ln E, nu) and the tuning service's own practical-rank rule. A statement about these
    records under this model."""
    fit = [o for o in observations if o.role == rft.FIT]
    step = min(0.005, best["nu"] - NU_LOW, NU_HIGH - best["nu"])
    if step <= 0.0:  # at a bound: a one-sided difference
        step, low, high = 0.005, max(best["nu"] - 0.005, NU_LOW), min(best["nu"] + 0.005, NU_HIGH)
    else:
        low, high = best["nu"] - step, best["nu"] + step
    a, b = sweep.at(low), sweep.at(high)
    slope = np.array([(math.log(b["branch_hz"][o.surrogate_rank - 1]) - math.log(a["branch_hz"][o.surrogate_rank - 1]))
                      / (high - low) for o in fit])
    jacobian = np.column_stack((np.full(len(fit), 0.5), slope))
    singular = np.linalg.svd(jacobian, compute_uv=False)
    rank = int(np.sum(singular > rft.PRACTICAL_RANK_RATIO * singular[0]))
    dof = len(fit) - 2
    sd = None
    if dof > 0 and rank == 2:
        covariance = best["cost"] / dof * np.linalg.inv(jacobian.T @ jacobian)
        sd = {"ln_E": float(math.sqrt(covariance[0, 0])), "nu": float(math.sqrt(covariance[1, 1]))}
    return {"practical_rank": rank, "of": 2, "singular_values": [float(v) for v in singular],
            "condition_number": float(singular[0] / singular[-1]) if singular[-1] > 0 else math.inf,
            "d_ln_f_d_nu": {o.record: float(v) for o, v in zip(fit, slope)},
            "spread_of_d_ln_f_d_nu": float(np.max(slope) - np.min(slope)), "statistical_sd": sd,
            "note": ("The frequencies of an isotropic plate all go as sqrt(E); nu is seen only through how DIFFERENTLY the "
                     "FIT modes react to it (the spread of d ln f / d nu). The statistical SD is conditional on the model "
                     "and the correspondence and is zero for exact data.")}


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _state(p: Mapping, level: float) -> str:
    """"" for a point that supports its nu at ``level``, otherwise why it does not. A point with a FIT branch that was
    not followed is no evidence, whatever its residual is."""
    if not all(_finite(p.get(key)) for key in ("nu", "E", "D", "fit_rms_ln")):
        return onp.FAILED_POINT
    if p.get("lost_fit_records"):
        return onp.INADMISSIBLE_POINT
    return "" if p["fit_rms_ln"] <= level else onp.ABOVE_LEVEL


def _samples(points: Sequence[Mapping], minima: Sequence[Mapping]) -> list:
    """The computed points in the order of nu: the grid and the refined minima. The profile has ONE value at each nu, so
    every refined minimum is a sample of it, a followed one and a lost one alike. Two samples at one nu
    (``COINCIDENT_NU``) are one: the better followed one. When only one of the two is followed it is kept between two
    marks of the other, so that it joins neither neighbour."""
    seq = [p for p in sorted((p for p in points if _finite(p.get("nu"))), key=lambda p: p["nu"])]
    for m in minima:
        if not _finite(m.get("nu")):
            continue
        k = next((k for k, p in enumerate(seq) if abs(p["nu"] - m["nu"]) <= COINCIDENT_NU), None)
        if k is None:
            seq.insert(sum(p["nu"] < m["nu"] for p in seq), m)
            continue
        good, other = _state(m, math.inf) == "", _state(seq[k], math.inf) == ""
        if good and other:
            seq[k] = m if m["fit_rms_ln"] <= seq[k]["fit_rms_ln"] else seq[k]
        elif good or other:
            kept, mark = (m, seq[k]) if good else (seq[k], m)
            seq[k:k + 1] = [mark, kept, mark]
    return seq


def _runs(samples: Sequence[Mapping], level: float, keep) -> list:
    """Every run of neighbouring samples for which ``keep`` holds: its nu, what lies beyond each end and the extent of E
    and D over the samples of this run only."""
    def beyond(k: int) -> str:
        return (_state(samples[k], level) or "SUPPORTED") if 0 <= k < len(samples) else onp.END_OF_RANGE

    runs, start = [], None
    for k in range(len(samples) + 1):
        if k < len(samples) and keep(samples[k]):
            start = k if start is None else start
        elif start is not None:
            held = samples[start:k]
            runs.append({"nu": [held[0]["nu"], held[-1]["nu"]], "samples": len(held),
                         "ends": {"lower": beyond(start - 1), "upper": beyond(k)},
                         **{key: [min(p[key] for p in held), max(p[key] for p in held)] for key in ("E", "D")}})
            start = None
    return runs


def supported_regions(points: Sequence[Mapping], minima: Sequence[Mapping], level: float) -> dict:
    """What the sampled profile supports at ``level`` (PMI-01C2-ISO). ``regions``: the separate runs of nu whose FIT RMS
    is within the level and whose FIT branches were followed; a point above the level, a failed one or one with a lost FIT
    branch ends a region and is in no range of E or D. ``unsupported``: the runs within the level that rest on a lost FIT
    branch, listed apart. ``nu``, ``E`` and ``D``: the outer extrema over the regions, a supported range only when
    ``extent`` is ONE_REGION; None without a region."""
    samples = _samples(points, minima) if points else []
    regions = _runs(samples, level, lambda p: _state(p, level) == "")
    unsupported = _runs(samples, level, lambda p: _state(p, level) == onp.INADMISSIBLE_POINT and p["fit_rms_ln"] <= level)
    out = {"level_fit_rms_ln": level, "regions": regions, "unsupported": unsupported, "sampling": SAMPLING_TEXT,
           "extent": None if not regions else onp.ONE_REGION if len(regions) == 1 else onp.SEPARATE_REGIONS}
    for key in ("nu", "E", "D"):
        out[key] = [min(r[key][0] for r in regions), max(r[key][1] for r in regions)] if regions else None
    return out


def _regions_text(regions: Sequence[Mapping]) -> str:
    return ", ".join(f"[{r['nu'][0]:.3f}, {r['nu'][1]:.3f}]" for r in regions)


def _supports(points: Sequence[Mapping], regions: Sequence[Mapping], best: Mapping, level: float) -> bool:
    """Whether the profile supports the reported point: it is evidence itself, it lies in a supported region, and no
    failed or lost profile point stands at the same nu (``COINCIDENT_NU``)."""
    return (_state(best, level) == "" and any(r["nu"][0] <= best["nu"] <= r["nu"][1] for r in regions)
            and not any(_state(p, math.inf) for p in points
                        if _finite(p.get("nu")) and abs(p["nu"] - best["nu"]) <= COINCIDENT_NU))


def resolution(mode: str, minima: Sequence[Mapping], points: Sequence[Mapping], rank: Optional[Mapping]) -> dict:
    """Whether a unique nu may be reported, from the profile alone and with existing levels only."""
    if mode == NU_FIXED:
        return {"verdict": NU_HELD, "reasons": ["nu is declared and held; it is not identified by this estimation."],
                "notes": [], "competing": [], "interval": None}
    best = minima[0] if minima else None
    known = best is not None and _finite(best.get("fit_rms_ln"))
    level = max(rft.MISFIT_RMS, best["fit_rms_ln"]) if known else rft.MISFIT_RMS
    span = supported_regions(points, minima, level)
    regions = span["regions"]
    # the ends that the FIT residual alone does not exclude, also where a branch is lost: the refusal rests on them
    within = [p["nu"] for p in list(points) + ([best] if known else []) if _finite(p.get("fit_rms_ln")) and p["fit_rms_ln"] <= level]
    touches = [name for name, bound in (("lower", NU_LOW), ("upper", NU_HIGH)) if any(abs(nu - bound) < 1.0e-9 for nu in within)]
    span.update(touches=touches, meaning=(
        "the sampled nu whose FIT RMS stays within the tuning service's diagnostic level and whose FIT branches were "
        "followed, by separate region: what the FIT frequencies do not tell apart at that level. Not a confidence interval."))
    if not known:
        return {"verdict": NU_NOT_RESOLVED, "reasons": ["The profile holds no minimum with a finite FIT residual: there is "
                                                        "nothing to report."], "notes": [], "competing": [], "interval": span}
    competing = [m for m in minima[1:] if m["fit_rms_ln"] <= level]
    reasons = []
    if best["boundary"]:
        reasons.append(f"The lowest FIT residual is at the {best['boundary'].lower()} end of the range (nu = {best['nu']:g}): "
                       "a boundary solution, not a minimum of the profile.")
    if rank is not None and rank["practical_rank"] < 2:
        reasons.append("E and nu are not numerically distinguishable for the FIT records (practical rank "
                       f"{rank['practical_rank']} of 2): the FIT modes react to nu alike.")
    if competing:
        reasons.append(f"{len(competing)} other minimum/minima of the profile fit within the diagnostic level (nu = "
                       + ", ".join(f"{m['nu']:.3f}" for m in competing) + "): competing hypotheses, none is chosen.")
    if len(touches) == 2:
        whole = len(regions) == 1 and set(regions[0]["ends"].values()) == {onp.END_OF_RANGE}
        reasons.append(f"At the diagnostic level ({level:.1%} FIT RMS) the FIT records fit " + (
            "over the WHOLE range of nu, at every searched point" if whole else
            "at both ends of the range of nu, but the whole range is not supported: "
            + (f"the supported nu form {len(regions)} region(s), {_regions_text(regions)}" if regions else "no nu is supported"))
            + ". They do not tell one nu from another.")
    if best["lost_fit_records"]:
        reasons.append("FIT record(s) " + ", ".join(map(str, best["lost_fit_records"])) + " are compared with a branch that "
                       "was not followed from the reference nu to the estimated nu.")
    if not regions:
        reasons.append("No nu of the sampled profile is supported at the diagnostic level: there is no evidence for a unique nu.")
    elif len(regions) > 1:
        reasons.append(f"The profile supports {len(regions)} separate regions of nu at the diagnostic level: no unique nu, "
                       "however many minima are listed.")
    if regions and not best["lost_fit_records"] and not _supports(points, regions, best, level):
        reasons.append(f"The reported lowest point (nu = {best['nu']:g}) is not supported by the profile: it, or the profile "
                       "at the same nu, has no finite result or a FIT branch that was not followed.")
    notes = []
    if len(touches) == 1 and not best["boundary"]:
        notes.append(f"At the diagnostic level ({level:.1%} FIT RMS) the FIT records do not exclude the {touches[0]} end of "
                     "the range of nu.")
    if len(regions) > 1:
        notes.append(f"The nu within the diagnostic level form {len(regions)} separate regions, not one interval: "
                     f"{_regions_text(regions)}. The gaps between them are not supported.")
    if not regions:
        notes.append("No nu is supported at the diagnostic level: no range of nu, E or D is given.")
    if span["unsupported"]:
        notes.append(f"The nu {_regions_text(span['unsupported'])} fit within the diagnostic level only with a FIT branch that "
                     "was not followed: not evidence, and in no supported range.")
    return {"verdict": NU_NOT_RESOLVED if reasons else NU_RESOLVED, "reasons": reasons, "notes": notes,
            "competing": [{k: m[k] for k in ("nu", "E", "G", "D", "fit_rms_ln", "holdout_rms_ln", "boundary")} for m in competing],
            "interval": span}


def check_request(pset, plate: rre.Plate, observations: Sequence[rft.Observation], mode: str, nu: float, degree: int) -> None:
    problems = plate_problems(plate)
    if mode not in NU_MODES:
        problems.append("State whether nu is declared and held, or estimated.")
    problems += nu_problems(nu, "declared nu" if mode == NU_FIXED else "reference nu")
    if problems:
        raise rre.EstimationRefused(rre.INVALID_INPUT, " ".join(problems))
    if {o.record for o in observations} != {record for record, _hz in pset.records}:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The correspondence does not name exactly the records of the modal set.")
    rft.validate_correspondence(observations)
    fit = [o for o in observations if o.role == rft.FIT]
    needed = 1 if mode == NU_FIXED else 3
    if len(fit) < needed:
        raise rre.EstimationRefused(rre.INVALID_INPUT, (
            f"{len(fit)} FIT record(s): " + ("E needs at least one." if mode == NU_FIXED else
                                              "E and nu together need at least three (two unknowns and one to spare).")))
    if not 4 <= int(degree) <= 24:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The Ritz basis degree must be between 4 and 24.")


def frequency_rows(observations: Sequence[rft.Observation], best: Mapping, reference: Mapping) -> list:
    rows = []
    for o in sorted(observations, key=lambda item: item.record):
        if o.role == rft.EXCLUDED:
            rows.append({"record": o.record, "role": o.role, "rank": None, "rank_now": None, "exp_hz": o.hz,
                         "model_hz": None, "ln_after": None, "relative": None, "lowest_step_mac": None, "branch": None})
            continue
        ln = best["residual"][o.record]
        rows.append({"record": o.record, "role": o.role, "rank": o.surrogate_rank, "rank_now": best["rank_now"][o.record],
                     "exp_hz": o.hz, "model_hz": o.hz * math.exp(ln), "ln_after": ln, "relative": math.exp(ln) - 1.0,
                     "lowest_step_mac": best["lowest_step_mac"][o.record],
                     "branch": rre.LOST if o.surrogate_rank in best["lost_branches"] else rre.TRACKED,
                     "rank_at_reference_nu": reference["rank_now"][o.record]})
    return rows


ASSESSED, NOT_ASSESSED = "ASSESSED", "NOT_ASSESSED"
SENSITIVITY_STEP = 0.01  # the relative change of the length or the width for the numerical exponents


def changed_point(reference, plate: rre.Plate, changed: rre.Plate, observations: Sequence[rft.Observation], nu: float,
                  reference_nu: float, degree: int) -> dict:
    """The closed-form estimate on a plate with another length or width, on the SAME branches as the result
    (ISOTROPIC-PLATE-SENSITIVITY-FIX-01). ``reference``: the Ritz solution of the original plate at the reference nu.

    A changed dimension can change the order of the Ritz modes, so "rank r at the reference" may be another mode on the
    changed plate. The fixed reference branches are therefore recognised again there by Ritz shape, with the standalone
    plate route's own branch carrying (``standalone_plate_estimation.carried_request``: one-to-one, at the Ritz
    service's tracking level), and then followed from the reference nu to ``nu`` as in the estimate. Nothing is read
    by its old rank. Raises ``EstimationRefused`` when a FIT branch is not recognised or not followed. A HOLDOUT
    branch that is not recognised or not followed does not touch E (it takes no part in it): it is reported in
    ``holdout_flags`` and the record is left out of this point."""
    here, there = isotropic_plate(plate, reference_nu), isotropic_plate(changed, reference_nu)
    fit_only = tuple(o if o.role == rft.FIT else replace(o, role=rft.EXCLUDED) for o in observations)
    flags = []
    carried, note = spe.carried_request(reference, here, there, rft.TuningRequest(fit_only, rft.FREE, degree=int(degree)))
    try:  # with the HOLDOUT branches too, when they are recognised as well
        carried, note = spe.carried_request(reference, here, there,
                                            rft.TuningRequest(tuple(observations), rft.FREE, degree=int(degree)))
    except rre.EstimationRefused as refusal:
        flags.append("HOLDOUT branch(es) not recognised on the changed plate; they are left out of this point: " + str(refusal))
    moved = carried.observations
    included = _included(moved)
    sweep = Sweep(changed, reference_nu, max(o.surrogate_rank for o in included), degree,
                  [o.surrogate_rank for o in included if o.role == rft.FIT])
    value = point(sweep, moved, nu)
    if value["lost_fit_records"]:
        raise rre.EstimationRefused(spe.BRANCH_NOT_CARRIED, (
            "On the changed plate the FIT branch of record(s) " + ", ".join(map(str, value["lost_fit_records"]))
            + f" was not followed from the reference nu to nu = {nu:g} (ambiguous or lost)."))
    lost_holdout = sorted(o.record for o in moved if o.role == rft.HOLDOUT and o.surrogate_rank in value["lost_branches"])
    if lost_holdout:
        flags.append("HOLDOUT record(s) " + ", ".join(map(str, lost_holdout)) + f" on the changed plate: branch not followed "
                     f"from the reference nu to nu = {nu:g}.")
    return {"E": value["E"], "reference_ranks_moved": note["reference_ranks_moved"],
            "lowest_reference_mac": note["lowest_reference_mac"], "holdout_flags": flags}


def sensitivity(plate: rre.Plate, observations: Sequence[rft.Observation], best: Mapping, reference_nu: float, degree: int,
                reference=None) -> list:
    """d ln(quantity) / d ln(input) at the estimated (or declared) nu held: thickness and mass exactly (the frequencies
    fix D / surface mass), length and width by the same closed-form estimate with that one input changed by -/+ 1 %,
    on the reference branches of the result recognised again by Ritz shape (``changed_point``). An input for which a
    FIT branch is not recognised or not followed is NOT_ASSESSED with its reason; no number is given in its place.
    ``reference``: the Ritz solution of ``plate`` at the reference nu, when the caller already has it."""
    rows = [{"input": "thickness", "method": "exact", "status": ASSESSED, "E": -3.0, "D": 0.0, "density": -1.0, "reason": "",
             "holdout_flags": [], "reference_ranks_moved": {}},
            {"input": "mass", "method": "exact", "status": ASSESSED, "E": 1.0, "D": 1.0, "density": 1.0, "reason": "",
             "holdout_flags": [], "reference_ranks_moved": {}}]
    included = _included(observations)
    if reference is None:
        reference = Sweep(plate, reference_nu, max(o.surrogate_rank for o in included), degree,
                          [o.surrogate_rank for o in included if o.role == rft.FIT]).tracker.reference
    method = (f"the same estimate with this input changed by -/+ {SENSITIVITY_STEP:.0%}, nu held, on the reference branches "
              "recognised again by Ritz shape")
    for name, attribute in (("length", "length_mm"), ("width", "width_mm")):
        row = {"input": name, "method": method, "status": NOT_ASSESSED, "E": None, "D": None, "density": -1.0, "reason": "",
               "holdout_flags": [], "reference_ranks_moved": {}}
        values = []
        try:
            for factor in (1.0 - SENSITIVITY_STEP, 1.0 + SENSITIVITY_STEP):
                changed = replace(plate, **{attribute: getattr(plate, attribute) * factor})
                found = changed_point(reference, plate, changed, observations, best["nu"], reference_nu, degree)
                values.append(found)
                row["holdout_flags"] += [f"{name} x {factor:g}: {text}" for text in found["holdout_flags"]]
                if found["reference_ranks_moved"]:
                    row["reference_ranks_moved"][f"{factor:g}"] = found["reference_ranks_moved"]
        except rft.TuningRefused as refusal:
            row["reason"] = f"{name} changed by {SENSITIVITY_STEP:.0%}: {refusal}"
        else:
            exponent = math.log(values[1]["E"] / values[0]["E"]) / math.log((1.0 + SENSITIVITY_STEP) / (1.0 - SENSITIVITY_STEP))
            row.update(status=ASSESSED, E=exponent, D=exponent)
        rows.append(row)
    return rows


def shape_diagnostics(pset, mapping, statement, plate: rre.Plate, observations, sweep: Sweep, best: Mapping,
                      reference_nu: float, degree: int) -> dict:
    """The measured shapes against the Ritz shapes at the reference nu and at the estimated nu, at the documented
    points (the standalone plate route's own review and tables). A diagnostic: it took no part in the estimate."""
    reference_plate = isotropic_plate(plate, reference_nu)
    review = spe.shape_review(pset, mapping, statement, reference_plate, degree)
    before = spe.review_correspondence(review, pset, mapping, statement, reference_plate, observations)
    rset, frame, _facts = spe._mapped(pset, mapping, statement, reference_plate)
    solution = sweep.at(best["nu"])["solution"]
    shapes = rre._ritz_shapes(solution, rre.observation_set(rset, frame))
    hz = [float(v) * math.sqrt(best["E"] / UNIT_MPA) for v in solution.frequencies_hz]
    compared = {o.record: best["rank_now"][o.record] for o in _included(observations)}
    after = rre.correspondence_table(rre._mac_table(rset, shapes, sweep.count), hz, rre._close_groups(hz),
                                     [[int(i) + 1 for i in cluster] for cluster in solution.clusters], rset, observations,
                                     compared)
    rre._group_subspaces(after, rset, shapes)
    return {"review": spe.review_document(review), "reference": before, "fitted": after,
            "mac_change": spe.mac_change_rows(before, after, {"rows": [
                {"record": o.record, "status": rre.LOST if o.surrogate_rank in best["lost_branches"] else rre.TRACKED,
                 "note": ""} for o in _included(observations)]}),
            "statement": ("MAC of the measured shapes with the Ritz shapes of the isotropic plate at the documented points, "
                          "at the reference nu and at the estimated nu. A diagnostic of the fixed correspondence: no MAC "
                          "entered the estimate, and a MAC is not a mode identity.")}


def presentation_of(block: Mapping) -> dict:
    quality, resolved, best = block["fit_quality"], block["nu_resolution"], block["best"]
    reasons = []
    if quality.get("verdict") == rft.HIGH_MISFIT:
        reasons.append(f"FIT residual RMS {quality['fit_rms_ln']:.2%} (ln f) is above the diagnostic level: the isotropic "
                       "plate with the fixed correspondence does not reproduce the FIT frequencies.")
    if quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES:
        reasons.append("HOLDOUT record(s) " + ", ".join(map(str, quality.get("holdout_records_off", []))) + " are not "
                       "predicted.")
    if quality.get("holdout_verdict") == rft.NO_HOLDOUT:
        reasons.append("There is no HOLDOUT record: nothing outside the fit was predicted.")
    if resolved["verdict"] == NU_NOT_RESOLVED:
        reasons.append("nu is not resolved by the FIT records: no unique nu, and no unique E, is reported. "
                       + " ".join(resolved["reasons"]))
    if best["lost_fit_records"] and block["nu_mode"] == NU_FIXED:
        reasons.append("FIT record(s) " + ", ".join(map(str, best["lost_fit_records"])) + " are compared with a branch that "
                       "was not followed from the reference nu.")
    shapes = block.get("shapes")
    if shapes is None:
        reasons.append("No shape was compared: the correspondence is an unverified frequency-rank hypothesis at the "
                       "reference nu.")
    else:
        for key, text in (("reference", "at the reference nu"), ("fitted", "at the estimated nu")):
            table = shapes[key]
            if table["contradicting"]:
                reasons.append("FIT record(s) " + ", ".join(map(str, table["contradicting"])) + " do not resemble their "
                               f"fixed Ritz mode most {text}.")
            if table["uncertain"]:
                reasons.append("FIT record(s) " + ", ".join(map(str, table["uncertain"])) + " lie among close Ritz modes "
                               f"{text}, where an individual shape decides nothing.")
    conditions = ["Conditional on the entered plate, the fixed correspondence and the isotropic Kirchhoff-Ritz model."]
    if resolved["verdict"] == NU_HELD:
        conditions.append(f"nu = {best['nu']:g} is declared and held: E is the modulus that goes with that nu, and another "
                          "nu gives another E.")
    conditions += list(resolved.get("notes") or ())
    if shapes is not None:
        mapping = shapes["review"]["mapping"]
        conditions.append(("The point mapping is a CONDITIONAL carryover from another session, not verified. "
                           if mapping["conditional"] else "The point mapping is declared by the user and not verified. ")
                          + spe.NOT_AN_IDENTITY)
    return {"verdict": DIAGNOSTIC_ONLY if reasons else CONDITIONAL_ESTIMATE, "reasons": reasons, "conditions": conditions}


def quantities(block: Mapping) -> list:
    """What is reported, and in which form: single values when nu is held or resolved; otherwise E, G and D as ranges
    over the nu that the FIT records do not tell apart, and no single nu. ``regions`` holds the range of each separate
    region of nu, in one order for every quantity; ``range`` is their outer extrema (``extent`` says which it is) or None;
    ``unsupported`` holds the ranges that rest on a FIT branch that was not followed."""
    best, resolved, plate = block["best"], block["nu_resolution"], block["plate"]
    density = plate["mass_g"] * 1.0e-3 / (plate["length_mm"] * plate["width_mm"] * plate["thickness_mm"] * 1.0e-9)
    rows = []
    if resolved["verdict"] == NU_NOT_RESOLVED:
        span = resolved["interval"]
        count = len(span["regions"])
        over = "that range of nu" if count == 1 else "each separate region of nu, in the same order"

        def ranges(key: str) -> dict:
            return {"value": None, "range": span[key], "extent": span["extent"], "regions": [r[key] for r in span["regions"]],
                    "unsupported": [r[key] for r in span["unsupported"]]}

        none = "no supported range: no sampled nu fits within the diagnostic level with every FIT branch followed"
        rows += [{"quantity": "nu", **ranges("nu"), "status": NU_NOT_RESOLVED,
                  "note": none if not count else "no unique value is reported; " + (
                      "the range is" if count == 1 else f"the {count} separate regions are")
                  + " what the FIT records do not tell apart at the diagnostic level"},
                 {"quantity": "E", "unit": "MPa", **ranges("E"), "status": NU_NOT_RESOLVED,
                  "note": none if not count else "the closed-form E over " + over},
                 {"quantity": "D", "unit": "N m", **ranges("D"),
                  "status": "RESEARCH ESTIMATE (RANGE)" if count else NU_NOT_RESOLVED,
                  "note": none if not count else f"D = E h^3 / (12 (1 - nu^2)) over {over}; the quantity the frequencies fix "
                                                 "best"}]
    else:
        held = resolved["verdict"] == NU_HELD
        rows += [{"quantity": "nu", "value": best["nu"], "range": None,
                  "status": "DECLARED, HELD, NOT IDENTIFIED" if held else rre.ESTIMATE, "note": ""},
                 {"quantity": "E", "unit": "MPa", "value": best["E"], "range": None, "status": rre.ESTIMATE,
                  "note": "conditional on the held nu" if held else ""},
                 {"quantity": "G", "unit": "MPa", "value": best["G"], "range": None, "status": rre.COMPUTED,
                  "note": "G = E / (2 (1 + nu)): the isotropic relation, not a separate estimate"},
                 {"quantity": "D", "unit": "N m", "value": best["D"], "range": None, "status": rre.ESTIMATE,
                  "note": "D = E h^3 / (12 (1 - nu^2))"}]
    rows.append({"quantity": "density", "unit": "kg/m^3", "value": density, "range": None, "status": rre.COMPUTED,
                 "note": "mass / (length x width x thickness); no material value is entered"})
    return rows


def statements(block: Mapping) -> list:
    quality, resolved, rank = block["fit_quality"], block["nu_resolution"], block.get("identifiability")

    def rms(value) -> str:
        return "—" if value is None else f"{value:.2%}"

    return [
        ["1. Method", "CLOSED FORM IN E, BOUNDED PROFILE IN NU" if block["nu_mode"] == NU_ESTIMATED else "CLOSED FORM IN E",
         "At a fixed nu every frequency goes as sqrt(E), so E follows in closed form from the FIT records. "
         + (f"nu was looked for on a profile of {len(block['profile'])} points from {NU_LOW:g} to {NU_HIGH:g}; every local "
            "minimum was refined in its own bracket." if block["nu_mode"] == NU_ESTIMATED else
            "nu was declared and held.")],
        ["2. Identifiability of nu", resolved["verdict"],
         (" ".join(resolved["reasons"]) or "the lowest minimum is inside the range and in the only supported region of nu, E "
                                          "and nu are distinguishable and no other minimum fits within the diagnostic level")
         + ("" if rank is None else f" Practical rank {rank['practical_rank']} of 2, condition number "
                                    f"{rank['condition_number']:.4g}; spread of d ln f / d nu over the FIT records "
                                    f"{rank['spread_of_d_ln_f_d_nu']:.3f}.")],
        ["3. FIT spectral residuals", quality.get("verdict", rft.FIT_NOT_ASSESSED),
         f"RMS {rms(quality.get('fit_rms_ln'))} (ln f) over {quality.get('fit_count', 0)} FIT record(s)"],
        ["4. HOLDOUT predictive residuals", quality.get("holdout_verdict", rft.NO_HOLDOUT),
         f"RMS {rms(quality.get('holdout_rms_ln'))} (ln f) over {quality.get('holdout_count', 0)} HOLDOUT record(s); they "
         "took no part in the estimate"],
        ["5. Modal correspondence and branches", block["correspondence"]["kind"],
         block["correspondence"]["statement"] + (" Lost branch(es): rank(s) " + ", ".join(map(str, block["best"]["lost_branches"]))
                                                 + "." if block["best"]["lost_branches"] else " Every fixed branch was "
                                                 "followed from the reference nu.")],
        ["6. Model assumptions", "DECLARED, NOT VERIFIED", " ".join(ASSUMPTIONS)],
        ["7. Material properties and validity", rft.NOT_ESTABLISHED,
         "No density, modulus, Poisson ratio or material name was taken from a table or a prior. " + VALIDITY_TEXT],
    ]


def complete(block: dict) -> dict:
    """The parts that follow from the saved facts: the resolution of nu, the frequency assessment, the quantities, the
    presentation and the statements. Computed every time, also when a file is opened; never read from a file."""
    block["fit_quality"] = rft.assess_fit_quality(block["rows"])
    block["nu_resolution"] = rre._plain(resolution(block["nu_mode"], block["minima"], block["profile"],
                                                   block.get("identifiability")))
    block["quantities"] = rre._plain(quantities(block))
    block["presentation"] = presentation_of(block)
    block["statements"] = statements(block)
    return block


def run_estimation(pset, plate: rre.Plate, observations: Sequence[rft.Observation], nu_mode: str, nu: float,
                   degree: int = 14, mapping=None, statement=None, cancel=None, progress=None) -> Optional[dict]:
    """The block of one isotropic estimation, or None when cancelled. ``nu``: the declared nu (held), or the reference
    nu at which the fixed ranks name the Ritz modes (estimated). ``mapping`` and ``statement``: the documented
    measurement points of the standalone plate route, for the shape diagnostics (both or neither). Every refusal is
    raised before anything is solved."""
    check_request(pset, plate, observations, nu_mode, nu, degree)
    if (mapping is None) != (statement is None):
        raise rre.EstimationRefused(spe.MAPPING_REQUIRED, "Shape diagnostics need both the point-coordinate document and "
                                                          "the statements about it; give both or neither.")
    if mapping is not None:
        spe.check_review(pset, mapping, statement, isotropic_plate(plate, nu))  # every refusal, before a solve
    included = _included(observations)
    top = max(o.surrogate_rank for o in included)
    sweep = Sweep(plate, nu, top, degree, [o.surrogate_rank for o in included if o.role == rft.FIT])
    reference = point(sweep, observations, nu)
    rank = None
    if nu_mode == NU_FIXED:
        points, minima = [reference], [{**reference, "boundary": None}]
    else:
        points = profile(sweep, observations, cancel, progress)
        if points is None:
            return None
        minima = local_minima(sweep, observations, points)
        rank = identifiability(sweep, observations, minima[0])
    best = minima[0]
    shapes = None
    if mapping is not None:
        shapes = shape_diagnostics(pset, mapping, statement, plate, observations, sweep, best, nu, degree)

    def slim(item: Mapping) -> dict:
        return {key: value for key, value in item.items() if key != "solution"}

    block = {"schema": SCHEMA, "label": LABEL, "source": dict(pset.source), "set_identity": pset.identity,
             "plate": rre.plate_document(isotropic_plate(plate, nu)), "records": [[r, hz] for r, hz in pset.records],
             "assignments": [[o.record, o.role, None if o.role == rft.EXCLUDED else o.surrogate_rank] for o in
                             sorted(observations, key=lambda item: item.record)],
             "nu_mode": nu_mode, "reference_nu": float(nu), "degree": int(degree), "nu_range": [NU_LOW, NU_HIGH, NU_STEP],
             "solves": sweep.solves, "profile": [slim(p) for p in points], "minima": [slim(m) for m in minima],
             "best": slim(best), "identifiability": rank, "rows": frequency_rows(observations, best, reference),
             "sensitivity": sensitivity(plate, observations, best, nu, degree, sweep.tracker.reference),
             "correspondence": {"kind": rre.SHAPE_REVIEWED if shapes is not None else rre.RANK_HYPOTHESIS,
                                "statement": ("Each record is compared with the Ritz mode that has its fixed rank at the "
                                              f"reference nu = {nu:g}, followed by Ritz shape over nu. "
                                              + ("The fixed ranks were compared with the measured shapes at documented "
                                                 "points (a diagnostic, not an identity)." if shapes is not None else
                                                 "UNVERIFIED: the ranks are a frequency-rank hypothesis; no measured shape "
                                                 "was compared."))},
             "shapes": shapes, "assumptions": list(ASSUMPTIONS), "validity": VALIDITY_TEXT}
    return complete(rre._plain(block))


def export_document(block: Mapping) -> dict:
    return {"schema": SCHEMA, "label": LABEL, EXPORT_KEY: dict(block),
            "statement": ("Conditional research estimate of an isotropic Kirchhoff-Ritz plate. No material property was "
                          "entered or assumed. Not a material property, not a production identification. " + LABEL)}


_SAVED_KEYS = ("schema", "label", "source", "plate", "records", "assignments", "nu_mode", "reference_nu", "profile",
               "minima", "best", "rows", "sensitivity", "correspondence")


def block_from_export(document: Mapping) -> dict:
    """The block of an export. The profile, the minima and the residual rows are shown as saved (they are the facts of
    the calculation); the resolution of nu, the reported quantities, the presentation and the statements are computed
    again from them, so a file cannot report a unique nu or a status its own profile does not give."""
    if not isinstance(document, Mapping) or document.get("schema") != SCHEMA:
        raise rft.TuningRefused("The file is not an isotropic plate estimation of this version; it is not opened.")
    saved = document.get(EXPORT_KEY)
    if not isinstance(saved, Mapping) or saved.get("schema") != SCHEMA or saved.get("label") != LABEL:
        raise rft.TuningRefused("The file holds an isotropic plate part of another version; it is not opened.")
    missing = [key for key in _SAVED_KEYS if key not in saved]
    if missing:
        raise rft.TuningRefused(f"The isotropic plate part is incomplete: {', '.join(missing)} missing.")
    block = rft.restore_record_keys(dict(saved))
    try:
        if block["nu_mode"] not in NU_MODES:
            raise ValueError("an unknown way of treating nu")
        plate = rre.plate_from_document(block["plate"])
        if plate_problems(plate):
            raise ValueError("the saved plate is not admissible")
        if block["correspondence"]["kind"] not in (rre.RANK_HYPOTHESIS, rre.SHAPE_REVIEWED):
            raise ValueError("an unknown kind of correspondence")
        if (block["correspondence"]["kind"] == rre.SHAPE_REVIEWED) != (block.get("shapes") is not None):
            raise ValueError("the kind of correspondence contradicts the shape part")
        for item in list(block["profile"]) + list(block["minima"]) + [block["best"]]:
            for key in ("nu", "E", "G", "D", "cost", "fit_rms_ln", "lost_fit_records", "lost_branches"):
                item[key]
            if not (NU_LOW - 1e-9 <= item["nu"] <= NU_HIGH + 1e-9 and item["E"] > 0.0 and item["cost"] >= 0.0):
                raise ValueError("a point of the profile is not admissible")
        lowest = min(block["minima"], key=lambda m: m["cost"])
        if abs(block["best"]["nu"] - lowest["nu"]) > 1.0e-12 or not block["minima"]:
            raise ValueError("the reported best point is not the lowest minimum of the saved profile")
        block["minima"] = sorted(block["minima"], key=lambda m: m["cost"])
        if block["nu_mode"] == NU_ESTIMATED and min(p["cost"] for p in block["profile"]) < lowest["cost"] - 1.0e-15:
            raise ValueError("a point of the saved profile lies below every reported minimum")
        if block.get("shapes") is not None:
            block["shapes"]["review"] = spe.review_from_document(block["shapes"]["review"])
            for key in ("reference", "fitted"):
                table = block["shapes"][key]
                table["rows"], table["contradicting"], table["uncertain"], table["holdout_not_agreeing"]
        for row in block["rows"]:
            row["record"], row["role"], row["ln_after"]
        for row in block["sensitivity"]:  # a saved row without a number is NOT_ASSESSED, whatever the file calls it
            row["input"], row["method"], row["density"]
            assessed = isinstance(row.get("E"), (int, float)) and isinstance(row.get("D"), (int, float))
            row["status"] = ASSESSED if assessed and row.get("status", ASSESSED) == ASSESSED else NOT_ASSESSED
            if row["status"] == NOT_ASSESSED:
                row["E"], row["D"] = None, None
                row["reason"] = str(row.get("reason") or "no value was saved for this input")
            row.setdefault("reason", "")
            row.setdefault("holdout_flags", [])
            row.setdefault("reference_ranks_moved", {})
        block["assumptions"], block["validity"] = list(ASSUMPTIONS), VALIDITY_TEXT
        return complete(block)
    except rft.TuningRefused:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise rft.TuningRefused(f"The isotropic plate part is damaged ({type(error).__name__}: {error}).") from None


__all__ = ["ASSESSED", "ASSUMPTIONS", "NOT_ASSESSED", "changed_point", "sensitivity", "CONDITIONAL_ESTIMATE", "DIAGNOSTIC_ONLY", "EXPORT_KEY", "LABEL", "NU_ESTIMATED", "NU_FIXED",
           "NU_HELD", "NU_HIGH", "NU_LOW", "NU_MODES", "NU_NOT_RESOLVED", "NU_RESOLVED", "NU_STEP", "SCHEMA", "Sweep",
           "block_from_export", "check_request", "complete", "export_document", "flexural_rigidity", "identifiability",
           "isotropic_plate", "local_minima", "plate_problems", "point", "profile", "resolution", "run_estimation",
           "shear", "supported_regions"]
