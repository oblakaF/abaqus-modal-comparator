"""ORTHOTROPIC-NU-01: E1 = E2, G12 and an unknown nu12 of a thin free rectangular orthotropic plate from frequencies.

No Qt, no Abaqus, no real data. A research service: it says what the FIT frequencies of a declared plate determine about
(E, G12, nu12) under the Kirchhoff-Ritz model, and when they do not determine nu12 it says so and why.

Model. A thin, flat, homogeneous plate, free on all edges, with its orthotropy axes along the plate edges (no D16, D26)
and E1 = E2 = E. Its bending stiffnesses are

    D11 = D22 = E h^3 / (12 (1 - nu^2)),   D12 = nu D11,   D66 = G h^3 / 12.

Nothing new is solved or optimized:
* the forward model is ``plate_ritz_forward`` through the orthotropic tuning surrogate (``research_frequency_tuning``);
* the fixed branches are recognised by Ritz shape with ``registered_ritz_estimation.BranchTracker.assign`` at the Ritz
  service's own tracking level, step by step, as in the isotropic route (``standalone_isotropic_plate``);
* the frequency sensitivities are the analytic ones of ``plate_ritz_forward.ritz_sensitivities``;
* the levels are the tuning service's own: ``MISFIT_RMS`` (diagnostic level), ``PRACTICAL_RANK_RATIO`` and
  ``CONDITION_LIMIT`` (numerical identifiability);
* the inner refit at the best nu is cross-checked with the existing orthotropic estimation, ``run_tuning`` with E1 = E2.

Method (the isotropic profile approach, with one more unknown). At a fixed nu and a fixed ratio r = G12 / E every
frequency goes exactly as sqrt(E), so E follows in closed form from the FIT records. The FIT residual is therefore a
function of (nu, ln r) only. It is computed on a grid over the WHOLE numerical range of both (both ends of each range
are grid nodes), every local minimum of the grid is kept and refined in its own bracket (nested bounded one-dimensional
searches), and the profile over nu is the refit of E and G12 at every nu of the grid. HOLDOUT records are evaluated at
every point and take no part in any choice.

Branches (ORTHOTROPIC-NU-01-F1). A grid node where a FIT branch was not recognised on the way from the reference point,
or where a second tracking path (the other axis first) follows a FIT branch to another Ritz mode, is INADMISSIBLE: its
residual is computed and shown, but it is not evidence. Minima there are listed apart, a minimum at the edge of such a
region is not a resolved minimum, and no interval or range crosses one.

Regions (PMI-01C2). The nu12 that fit within a level need not form one interval. ``profile_regions`` lists every run of
neighbouring evidence points (the admissible points of the profile and the refined admissible minima between them) apart;
a point above the level, an inadmissible point or a failed one ends a region. The lowest and highest nu12 of several
regions are outer extrema, not a supported interval. The profile is sampled at a finite grid: a region or a gap narrower
than its spacing may be missed, so the regions are no proof that nu12 is identifiable over the whole range.

Bounds. The constitutive (mathematical) bounds of this material class are E > 0, G12 > 0 and -1 < nu12 < 1 (the in-plane
compliance is positive definite: 1 - nu12 nu21 = 1 - nu12^2 > 0 for E1 = E2; unlike the isotropic solid there is no
upper bound 0.5, because G12 is independent). The grid covers a numerical range inside them. A material-specific prior
(for example the range a woven fabric is known to have) is a different thing: it may be declared, it is compared with
the result, and it never changes the profile, the minima or the verdict.

Saved results. ``export_document`` writes strict JSON (no NaN or infinity). ``block_from_export`` checks every saved fact
against the schema and against the others (residuals, costs, stiffnesses, grid, limits), refuses a file that does not
agree, and computes every verdict again from the saved facts: a file cannot carry a verdict its own evidence does not
give.

Every result is conditional on the declared plate, the fixed correspondence and the model. It is not a material
property, not a validated estimate and not a production identification.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import json
import math
from typing import Mapping, Optional, Sequence

import numpy as np
from scipy.optimize import brentq, minimize_scalar
from scipy.stats import chi2, f as f_distribution

from domain.plate_thickness import shape_from_document
from services import plate_ritz_forward as prf
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft

SCHEMA = "orthotropic-nu-profile/2"
EXPORT_KEY = "orthotropic_nu_profile"
LABEL = ("ORTHOTROPIC_PLATE_NU12_PROFILE_RESEARCH_RESULT — KIRCHHOFF_RITZ — E1_EQ_E2 — AXES_ALONG_THE_EDGES_DECLARED — "
         "CONDITIONAL_ON_THE_ENTERED_PLATE — NOT_A_MATERIAL_PROPERTY — NOT_PRODUCTION_AUTO_ID")
NU_RESOLVED, NU_NOT_RESOLVED = "NU12_RESOLVED_CONDITIONAL", "NU12_NOT_RESOLVED"
UNIT_MPA = rft.REFERENCE_MPA  # the modulus at which the spectrum is solved; every frequency scales from it exactly

# The constitutive bounds (open intervals): what any admissible plate of this class satisfies. Not a prior. None: no
# bound on that side.
MATHEMATICAL_BOUNDS = {"E": (0.0, None), "G12": (0.0, None), "nu12": (-1.0, 1.0)}
# The numerical range of the grid, inside the bounds: short of nu12 = +/-1, where D11 D22 - D12^2 -> 0, and a G12 / E
# range wide enough for any fibre plate and its +/-45 layups. A numerical range, not a prior. Both ends of each range
# are grid nodes for every spacing: the spacing actually used is the largest one not above the requested one that
# divides the range.
NU_LOW, NU_HIGH, NU_STEP = -0.95, 0.95, 0.025
RATIO_LOW, RATIO_HIGH, LN_RATIO_STEP = 1.0e-3, 10.0, 0.1
# Numerical policies of this service. PROVISIONAL research policies, not accepted scientific thresholds.
CONVERGENCE_NU = 5.0e-3  # how far nu12 may move when the Ritz basis is refined by four degrees
CONVERGENCE_LN = 2.0e-3  # how far ln E and ln G12 may move then
CONVERGENCE_DEGREES = 4
DISCRETIZATION_FACTOR = 10.0  # residuals not larger than this multiple of the Ritz change are numerical, not scatter
SENSITIVITY_STEP = 0.01  # the relative change of the length or the width for the numerical sensitivities
REFINEMENT_RECENTRES = 12  # how often the bracket of a refined minimum may be centred on it again
CROSSING_CHECKS = 3  # interior points between the inner profile point and an interval end that must stay inside
CROSSING_XTOL = 1.0e-7  # the resolution of an interval end in nu12; points closer than this are one point
CONFIDENCE = 0.95
MINIMUM_FIT = 4  # three unknowns and one record to spare
PARAMETERS = ("ln_E", "ln_G12", "nu12")
PROVISIONAL = "PROVISIONAL_RESEARCH_POLICY_NOT_AN_ACCEPTED_THRESHOLD"
EXISTING_LEVEL = "EXISTING_LEVEL_OF_research_frequency_tuning"
# why a grid node or a point is not evidence
LOST_BRANCH = "FIT_BRANCH_NOT_FOLLOWED"
PATH_DISAGREES = "TRACKING_PATHS_DISAGREE"
PATHS = ("ratio_first", "nu_first")  # the axis walked first from the reference point
DIAGNOSTIC_KIND = "DIAGNOSTIC_RANGE_NOT_A_CONFIDENCE_INTERVAL"
STATISTICAL_KIND = "CONDITIONAL_STATISTICAL_INTERVAL"
# what lies beyond an end of a profile region
END_OF_RANGE, ABOVE_LEVEL = "END_OF_THE_SEARCHED_RANGE", "ABOVE_THE_LEVEL"
INADMISSIBLE_POINT, FAILED_POINT = "INADMISSIBLE", "FAILED"
REGION_ENDS = (END_OF_RANGE, ABOVE_LEVEL, INADMISSIBLE_POINT, FAILED_POINT)
ONE_REGION, SEPARATE_REGIONS = "ONE_REGION", "OUTER_EXTREMA_OF_SEPARATE_REGIONS"
# whether the refits that verified an interval end were checked for admissibility (absent: saved before PMI-01C2)
ADMISSIBILITY_CHECKED, ADMISSIBILITY_NOT_REPORTED = "CHECKED", "NOT_REPORTED_BY_THE_REFIT"
SAMPLING_TEXT = ("Found from the grid nodes of nu12 and the refined admissible minima. A region or a gap narrower than the "
                 "grid spacing may be missed: this is a finite sample, not a proof of what is identifiable.")

ASSUMPTIONS = (
    "The plate is thin, flat and homogeneous (Kirchhoff): no transverse shear, no rotary inertia, constant thickness and "
    "surface mass.",
    "It is orthotropic with its axes along the plate edges and E1 = E2; D16 = D26 = 0. A plate whose axes are turned "
    "gives D66 and D12 of other directions; nothing here selects or checks the orientation.",
    "It is free on all edges. Suspension stiffness, added mass and damping are not in the model.",
    "The dimensions, thickness and mass are held at the entered values; none of them is inferred from frequencies.",
    "Each record is compared with the Ritz mode that has its fixed rank at the declared reference point, followed by "
    "Ritz shape over (nu12, G12/E). No pairing is made by frequency agreement, by MAC or by the fit.",
)
VALIDITY_TEXT = ("NOT ESTABLISHED. A resolved nu12 and small residuals do not make material properties: the values are "
                 "conditional on the entered plate, the fixed correspondence and the orthotropic Kirchhoff-Ritz model, and "
                 "no independent test has checked them.")
STATISTICS_TEXT = ("A statistical interval assumes that the model and the correspondence are right and that the FIT "
                   "ln-frequency errors are independent, unbiased and of one standard deviation. It does not cover a "
                   "wrong model, a wrong correspondence, a missed mode or an error of the entered dimensions, thickness "
                   "or mass.")


class _Damaged(ValueError):
    pass


# ---------------------------------------------------------------------------------------------- the request


@dataclass(frozen=True)
class ProfileRequest:
    """What the user gives. ``plate``: length, width, thickness and mass with their categories and source (its nu12 and
    reference fields are not read). ``reference_nu`` and ``reference_ratio`` (G12 / E): the numerical reference at
    which the fixed ranks name the Ritz modes; not material values. ``frequency_sd_ln``: an optional declared standard
    uncertainty of every measured ln f (for example 0.002). ``input_sd``: optional relative standard uncertainties of
    "length", "width", "thickness" and "mass". ``nu_prior``: an optional material-specific (low, high, source).
    ``tracking_check``: follow the branches over the grid along a second path too (the other axis first) and treat the
    nodes where the two disagree as inadmissible (about twice the solves)."""

    plate: rre.Plate
    observations: tuple
    reference_nu: float
    reference_ratio: float
    degree: int = 12
    frequency_sd_ln: Optional[float] = None
    input_sd: Mapping = None
    nu_prior: Optional[tuple] = None
    nu_step: float = NU_STEP
    ln_ratio_step: float = LN_RATIO_STEP
    tracking_check: bool = True


def model_plate(plate: rre.Plate, nu: float, ratio: float) -> rre.Plate:
    """The entered plate with the unit reference of the Ritz service at (nu, G12 / E = ratio)."""
    return replace(plate, nu12=float(nu), reference=(UNIT_MPA, UNIT_MPA, UNIT_MPA * float(ratio)), material_axis="",
                   material_axis_evidence="")


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def request_problems(request: ProfileRequest) -> list:
    """Every problem of the request, in words; nothing is solved for a request with a problem."""
    problems = []
    plate = request.plate
    if not isinstance(plate, rre.Plate):
        return ["The plate is missing."]
    if not _number(request.reference_nu) or not NU_LOW <= request.reference_nu <= NU_HIGH:
        problems.append(f"The reference nu12 must be a number from {NU_LOW:g} to {NU_HIGH:g} (the constitutive bounds "
                        "are -1 < nu12 < 1).")
    if not _number(request.reference_ratio) or not RATIO_LOW <= request.reference_ratio <= RATIO_HIGH:
        problems.append(f"The reference G12 / E must be a number from {RATIO_LOW:g} to {RATIO_HIGH:g}.")
    if not problems:
        problems += [text for text in rre.plate_problems(model_plate(plate, request.reference_nu, request.reference_ratio))
                     if "nu12" not in text and "reference constants" not in text]
    if any(category == rre.IMPORTED_FE for category in plate.categories):
        problems.append("There is no FE model in this route: state each value as measured or as a declared assumption.")
    if not isinstance(request.degree, int) or isinstance(request.degree, bool) or not 6 <= request.degree <= 24:
        problems.append("The Ritz basis degree must be a whole number from 6 to 24.")
    if request.frequency_sd_ln is not None and (not _number(request.frequency_sd_ln) or request.frequency_sd_ln <= 0.0):
        problems.append("The declared frequency standard uncertainty must be a positive number (ln f).")
    if request.input_sd is not None and not isinstance(request.input_sd, Mapping):
        problems.append("The input uncertainties must name length, width, thickness or mass.")
    for name, value in (request.input_sd or {}).items() if isinstance(request.input_sd, Mapping) else ():
        if name not in ("length", "width", "thickness", "mass") or not _number(value) or value < 0.0:
            problems.append(f"The input uncertainty {name!r} must name length, width, thickness or mass with a relative "
                            "standard uncertainty of zero or more.")
    if request.nu_prior is not None:
        prior = tuple(request.nu_prior)
        if (len(prior) != 3 or not _number(prior[0]) or not _number(prior[1]) or not -1.0 < prior[0] < prior[1] < 1.0
                or not str(prior[2]).strip()):
            problems.append("A nu12 prior is (low, high, source) with -1 < low < high < 1 and a stated source.")
    for value, name in ((request.nu_step, "nu step"), (request.ln_ratio_step, "ln ratio step")):
        if not _number(value) or not 0.0 < value <= 0.2:
            problems.append(f"The grid {name} must be a number above 0 and at most 0.2.")
    if not isinstance(request.tracking_check, bool):
        problems.append("The tracking check is either on or off.")
    return problems


def check_request(request: ProfileRequest) -> None:
    """Raises ``EstimationRefused`` before anything is solved: the inputs, the correspondence and the FIT count."""
    problems = request_problems(request)
    if problems:
        raise rre.EstimationRefused(rre.INVALID_INPUT, " ".join(problems))
    rft.validate_correspondence(request.observations)
    fit = [o for o in request.observations if o.role == rft.FIT]
    if len(fit) < MINIMUM_FIT:
        raise rre.EstimationRefused(rre.INVALID_INPUT, (
            f"{len(fit)} FIT record(s): E, G12 and nu12 together need at least {MINIMUM_FIT} (three unknowns and one to "
            "spare). With fewer, any three frequencies are met by some (E, G12, nu12) and nothing about nu12 is learned."))


# ---------------------------------------------------------------------------------------------- the grid


def _axis(low: float, high: float, step: float) -> np.ndarray:
    """Nodes from ``low`` to ``high``, both included exactly, at the largest spacing not above ``step``."""
    intervals = max(1, int(math.ceil((high - low) / step - 1.0e-9)))
    nodes = np.linspace(low, high, intervals + 1)
    nodes[0], nodes[-1] = low, high
    return nodes


def grids(request: ProfileRequest) -> tuple:
    return (_axis(NU_LOW, NU_HIGH, request.nu_step),
            _axis(math.log(RATIO_LOW), math.log(RATIO_HIGH), request.ln_ratio_step))


def search_record(request: ProfileRequest) -> dict:
    """The grid actually searched: its ends (always the ends of the numerical range) and its spacing."""
    nu, ln = grids(request)
    return {"nu12": {"searched": [float(nu[0]), float(nu[-1])], "requested_step": float(request.nu_step),
                     "actual_step": float(nu[1] - nu[0]), "nodes": int(nu.size)},
            "ln_G12_over_E": {"searched": [float(ln[0]), float(ln[-1])], "requested_step": float(request.ln_ratio_step),
                              "actual_step": float(ln[1] - ln[0]), "nodes": int(ln.size)},
            "G12_over_E": {"searched": [math.exp(float(ln[0])), math.exp(float(ln[-1]))]},
            "rule": ("both ends of each numerical range are grid nodes; the spacing used is the largest one not above "
                     "the requested one that divides the range")}


# ---------------------------------------------------------------------------------------------- the spectrum


def _inputs(plate: rre.Plate, nu: float, ratio: float) -> rft.AbaqusPlateInputs:
    return rre.plate_inputs(model_plate(plate, nu, ratio))


def _included(observations) -> list:
    return [o for o in observations if o.role in (rft.FIT, rft.HOLDOUT)]


def _assign(tracker: rre.BranchTracker, solution, start, index) -> tuple:
    """``BranchTracker.assign`` with one addition for Ritz clusters (equal frequencies, for example the symmetric pairs
    of a square plate with E1 = E2): inside such a cluster a single mode is not defined, only the subspace is. A branch
    of a start cluster whose own MAC is low counts as followed when the whole cluster subspace is found again inside one
    cluster of the new solution (smallest principal cosine squared at the tracking level), as the Ritz service's
    convergence report treats clusters. A cluster that has split into separate frequencies is not followed this way."""
    columns, mac = tracker.assign(solution, start, index)
    index = np.asarray(index)
    low = set(np.flatnonzero(mac < rre.TRACKING_MINIMUM_MAC).tolist())
    if not low:
        return columns, mac
    mac = mac.copy()
    for cluster in start.clusters:
        cluster = sorted(int(i) for i in cluster)
        members = [b for b in range(index.size) if int(index[b]) in cluster]
        if not low.intersection(members):
            continue
        mapped = {int(columns[b]) for b in members}
        target = next((sorted(int(i) for i in c) for c in solution.clusters if mapped <= set(int(i) for i in c)), None)
        if target is None or len(target) != len(cluster):
            continue
        cross = start.coefficients[:, cluster].T @ start.mass @ solution.coefficients[:, target]
        cosine = float(np.min(np.linalg.svd(cross, compute_uv=False))) ** 2
        if cosine >= rre.TRACKING_MINIMUM_MAC:
            for b in members:
                mac[b] = max(mac[b], cosine)
    return columns, mac


def _into_clusters(start, start_index, solution, columns, mac) -> tuple:
    """(mac, entered): a branch that the one-to-one assignment does not recognise but whose start shape lies inside a
    cluster of equal frequencies of ``solution`` (the sum of its MAC over the cluster at the tracking level) has entered
    that degenerate subspace, for example where two modes of different symmetry cross exactly on a grid node. Inside it
    a single mode is not defined; the branch is followed as the subspace (``entered``). Which mode it continues as
    beyond the degeneracy is recognised from the last ordinary node of the walk (``Field._step``)."""
    low = np.flatnonzero(mac < rre.TRACKING_MINIMUM_MAC)
    if not low.size:
        return mac, False
    clusters = {int(k): [int(i) for i in c] for c in solution.clusters for k in c}
    mac, entered = mac.copy(), False
    for b in low:
        cluster = clusters.get(int(columns[b]))
        if cluster is None:
            continue
        cross = start.coefficients[:, int(np.asarray(start_index)[b])] @ start.mass @ solution.coefficients[:, cluster]
        inside = float(cross @ cross)
        if inside >= rre.TRACKING_MINIMUM_MAC:
            mac[b], entered = max(mac[b], inside), True
    return mac, entered


def _labels(solution, index) -> np.ndarray:
    """The Ritz mode of every branch, a mode of a cluster named by the cluster's first mode (inside a cluster of equal
    frequencies only the subspace is defined)."""
    index = np.asarray(index)
    labels = index.copy()
    for cluster in solution.clusters:
        for k in cluster:
            labels[index == int(k)] = min(int(i) for i in cluster)
    return labels


class Field:
    """The Ritz spectrum at the unit modulus over (nu12, ln r), with the fixed branches followed by Ritz shape.

    Place ``rank - 1`` of a branch vector holds the branch that had that rank at the reference point. The grid is
    reached from the reference in steps of one grid spacing, first along one axis through the reference node and then
    along the other axis from every node of that line (``order``: which axis first). A branch not recognised at the
    Ritz service's tracking level on some step is marked lost from there on. Only the branch frequencies, the mode
    index, the cluster label and the lowest step MAC of every grid node are kept."""

    def __init__(self, plate: rre.Plate, reference_nu: float, reference_ratio: float, top_rank: int, degree: int,
                 fit_ranks: Sequence[int], nu_grid: Sequence[float], ln_ratio_grid: Sequence[float], cancel=None,
                 progress=None, order: str = PATHS[0]):
        self.plate, self.degree, self.order = plate, int(degree), order
        self.reference_point = (float(reference_nu), math.log(float(reference_ratio)))
        inputs = _inputs(plate, reference_nu, reference_ratio)
        self.tracker = rre.BranchTracker(inputs, (UNIT_MPA, UNIT_MPA, UNIT_MPA * reference_ratio), top_rank, degree,
                                         fit_ranks)
        self.top, self.count = self.tracker.top, self.tracker.count
        self.fit_branches = np.array(sorted({int(r) - 1 for r in fit_ranks}), dtype=int)
        self.nu_grid, self.ln_grid = np.asarray(nu_grid, dtype=float), np.asarray(ln_ratio_grid, dtype=float)
        shape = (self.nu_grid.size, self.ln_grid.size, self.top)
        self.hz, self.index, self.lowest = np.full(shape, np.nan), np.zeros(shape, dtype=int), np.ones(shape)
        self.label = np.zeros(shape, dtype=int)
        self.sizes = np.ones(shape, dtype=int)  # the size of the Ritz cluster each branch lies in (1: none)
        self.disagree = np.zeros(shape[:2], dtype=bool)
        self.degenerate = np.zeros(shape[:2], dtype=bool)  # a branch entered a cluster of equal frequencies here
        self.anchor = np.zeros(shape[:2] + (2,), dtype=int)  # the last ordinary node of the walk at every node
        self.solves, self.cancel, self.progress = 1, cancel, progress
        self._cache = {}

    def solve(self, nu: float, ln_ratio: float, plate: Optional[rre.Plate] = None, degree: Optional[int] = None,
              count: Optional[int] = None):
        self.solves += 1
        if self.cancel is not None and self.cancel.is_set():
            raise _Cancelled()
        if self.progress is not None and self.solves % 50 == 0:
            self.progress(self.solves)
        ratio = math.exp(ln_ratio)
        return rre._solve(_inputs(plate or self.plate, nu, ratio), degree or self.degree, count or self.count,
                          (UNIT_MPA, UNIT_MPA, UNIT_MPA * ratio))

    def _store(self, i: int, j: int, solution, index, lowest) -> None:
        self.hz[i, j] = np.asarray(solution.frequencies_hz, dtype=float)[index]
        self.index[i, j], self.lowest[i, j] = index, lowest
        self.label[i, j] = _labels(solution, index)
        sizes = {int(k): len(c) for c in solution.clusters for k in c}
        self.sizes[i, j] = [sizes.get(int(k), 1) for k in index]

    def build(self) -> None:
        nu0, ln0 = self.reference_point
        origin = (int(np.argmin(np.abs(self.nu_grid - nu0))), int(np.argmin(np.abs(self.ln_grid - ln0))))
        solution = self.solve(self.nu_grid[origin[0]], self.ln_grid[origin[1]])
        index, mac = _assign(self.tracker, solution, self.tracker.reference, np.arange(self.top))
        start = (solution, index, np.minimum(np.ones(self.top), mac))
        self._store(*origin, *start)
        size = (self.nu_grid.size, self.ln_grid.size)
        first = 1 if self.order == PATHS[0] else 0

        def walk(begin_at: tuple, axis: int, begin, keep: bool) -> dict:
            found = {}
            for direction in (1, -1):
                solution, index, lowest, anchor = begin
                position = list(begin_at)
                position[axis] += direction
                while 0 <= position[axis] < size[axis]:
                    i, j = position
                    following = self.solve(self.nu_grid[i], self.ln_grid[j])
                    previous = list(position)
                    previous[axis] -= direction
                    columns, mac, _entered = self._step(following, solution, index, anchor, tuple(previous))
                    lowest = np.minimum(lowest, mac)
                    self._store(i, j, following, columns, lowest)
                    if np.any(self.sizes[i, j] != self.sizes[anchor]):  # branches in other clusters than before
                        self.degenerate[i, j] = True
                    else:
                        anchor = (i, j)
                    self.anchor[i, j] = anchor
                    solution, index = following, columns
                    if keep:
                        found[position[axis]] = (solution, index, lowest, anchor)
                    position[axis] += direction
            return found

        start = (*start, origin)
        self.anchor[origin] = origin
        line = {origin[first]: start, **walk(origin, first, start, True)}
        for k, begin in line.items():
            begin_at = list(origin)
            begin_at[first] = k
            walk(tuple(begin_at), 1 - first, begin, False)

    def _step(self, following, solution, index, anchor: tuple, previous: tuple) -> tuple:
        """(columns, mac, entered): the branches of ``following`` recognised from the previous solution. Where that
        loses a branch and the previous node was degenerate (a branch had entered a cluster of equal frequencies there,
        so a single mode of it is not defined), they are recognised again from ``anchor``, the last ordinary node of the
        walk, and that is kept when it follows every branch."""
        columns, mac = _assign(self.tracker, following, solution, index)
        mac, entered = _into_clusters(solution, index, following, columns, mac)
        if np.any(mac < rre.TRACKING_MINIMUM_MAC) and tuple(anchor) != tuple(previous):
            start = self._node_solution(*anchor)
            again, again_mac = _assign(self.tracker, following, start, self.index[tuple(anchor)])
            again_mac, again_entered = _into_clusters(start, self.index[tuple(anchor)], following, again, again_mac)
            if np.all(again_mac >= rre.TRACKING_MINIMUM_MAC):
                return again, again_mac, again_entered
        return columns, mac, entered

    def lost_fit(self) -> np.ndarray:
        """(nu, ratio) nodes where a FIT branch was not followed from the reference point."""
        return np.any(self.lowest[:, :, self.fit_branches] < rre.TRACKING_MINIMUM_MAC, axis=2)

    def admissible(self) -> np.ndarray:
        return ~(self.lost_fit() | self.disagree)

    def compare(self, other: "Field") -> dict:
        """Marks the nodes where the other path follows a FIT branch to another Ritz mode (or cluster), or does not
        follow it at all where this path does: there the correspondence depends on the path and is not established."""
        fit = self.fit_branches
        lost, other_lost = self.lost_fit(), other.lost_fit()
        differ = np.any(self.label[:, :, fit] != other.label[:, :, fit], axis=2)
        unconfirmed = other_lost & ~lost
        self.disagree = (differ | unconfirmed) & ~lost
        within = np.any(self.index[:, :, fit] != other.index[:, :, fit], axis=2) & ~differ
        return {"paths": [self.order, other.order], "disagreeing_nodes": int(np.sum(differ & ~lost)),
                "unconfirmed_nodes": int(np.sum(unconfirmed)), "reordered_inside_a_cluster_nodes": int(np.sum(within)),
                "lost_on_the_second_path_nodes": int(np.sum(other_lost))}

    def summary(self, check: Optional[dict]) -> dict:
        lost = self.lost_fit()
        others = np.setdiff1d(np.arange(self.top), self.fit_branches)
        other_lost = (np.any(self.lowest[:, :, others] < rre.TRACKING_MINIMUM_MAC, axis=2) if others.size
                      else np.zeros(lost.shape, dtype=bool))
        bad = ~self.admissible()
        out = {"paths": [self.order], "nodes": int(lost.size), "fit_branch_lost_nodes": int(np.sum(lost)),
               "other_branch_lost_nodes": int(np.sum(other_lost)), "path_disagreement_nodes": int(np.sum(self.disagree)),
               "degenerate_nodes": int(np.sum(self.degenerate)),
               "inadmissible_nodes": int(np.sum(bad)), "inadmissible_fraction": float(np.mean(bad)),
               "second_path": None,
               "statement": ("A node where a FIT branch was not followed, or where the second tracking path follows a "
                             "FIT branch elsewhere, is inadmissible: its residual is shown but is not evidence.")}
        if check is not None:
            out["paths"] = list(check["paths"])
            out["second_path"] = {k: v for k, v in check.items() if k != "paths"}
        return out

    def _node_solution(self, i: int, j: int):
        key = (i, j)
        if key not in self._cache:
            if len(self._cache) > 16:
                self._cache.clear()
            self._cache[key] = self.solve(self.nu_grid[i], self.ln_grid[j])
        return self._cache[key]

    def at(self, nu: float, ln_ratio: float) -> dict:
        """The branches at any point of the range: from the nearest grid node in one step (at most half a spacing).
        The point inherits the path verdict of that node."""
        i = int(np.argmin(np.abs(self.nu_grid - nu)))
        j = int(np.argmin(np.abs(self.ln_grid - ln_ratio)))
        if abs(self.nu_grid[i] - nu) < 1.0e-12 and abs(self.ln_grid[j] - ln_ratio) < 1.0e-12:
            solution, index, lowest = None, self.index[i, j], self.lowest[i, j]
            hz = self.hz[i, j]
        else:
            solution = self.solve(nu, ln_ratio)
            index, mac, _entered = self._step(solution, self._node_solution(i, j), self.index[i, j],
                                              tuple(self.anchor[i, j]), (i, j))
            lowest = np.minimum(self.lowest[i, j], mac)
            hz = np.asarray(solution.frequencies_hz, dtype=float)[index]
        return {"nu": float(nu), "ln_ratio": float(ln_ratio), "branch_hz": hz, "index": index, "lowest": lowest,
                "solution": solution, "lost": [int(r) + 1 for r in np.flatnonzero(lowest < rre.TRACKING_MINIMUM_MAC)],
                "path_disagrees": bool(self.disagree[i, j])}

    def solution_at(self, state: Mapping):
        return state["solution"] if state["solution"] is not None else self.solve(state["nu"], state["ln_ratio"])


class _Cancelled(Exception):
    pass


# ---------------------------------------------------------------------------------------------- one point


def bending(E: float, G: float, nu: float, thickness_mm: float) -> dict:
    """The effective bending stiffnesses in N m (E and G in MPa, h in mm)."""
    c = (thickness_mm * 1.0e-3) ** 3 / 12.0 * 1.0e6
    D11 = E * c / (1.0 - nu * nu)
    D66 = G * c
    return {"D11": D11, "D22": D11, "D12": nu * D11, "D66": D66, "H": nu * D11 + 2.0 * D66}


def evaluate(state: Mapping, observations, thickness_mm: float) -> dict:
    """The closed-form E and the residuals at one (nu, ln r): ln(E / unit) = 2 mean over FIT of ln(f_measured / f_unit)."""
    fit = [o for o in observations if o.role == rft.FIT]
    holdout = [o for o in observations if o.role == rft.HOLDOUT]
    raw = {o.record: math.log(state["branch_hz"][o.surrogate_rank - 1] / o.hz) for o in _included(observations)}
    shift = float(np.mean([raw[o.record] for o in fit]))
    E = UNIT_MPA * math.exp(-2.0 * shift)
    nu, ratio = state["nu"], math.exp(state["ln_ratio"])
    residual = {record: value - shift for record, value in raw.items()}
    fit_values = np.array([residual[o.record] for o in fit])
    lost_fit = sorted(o.record for o in fit if o.surrogate_rank in state["lost"])
    because = ([LOST_BRANCH] if lost_fit else []) + ([PATH_DISAGREES] if state.get("path_disagrees") else [])
    out = {"nu": nu, "ln_ratio": state["ln_ratio"], "ratio": ratio, "E": E, "G12": E * ratio,
           "cost": float(fit_values @ fit_values), "fit_rms_ln": float(np.sqrt(np.mean(fit_values ** 2))),
           "holdout_rms_ln": (float(np.sqrt(np.mean([residual[o.record] ** 2 for o in holdout]))) if holdout else None),
           "residual": residual,
           "rank_now": {o.record: int(state["index"][o.surrogate_rank - 1]) + 1 for o in _included(observations)},
           "lowest_step_mac": {o.record: float(state["lowest"][o.surrogate_rank - 1]) for o in _included(observations)},
           "lost_branches": list(state["lost"]), "lost_fit_records": lost_fit,
           "admissible": not because, "inadmissible_because": because}
    out.update(bending(E, E * ratio, nu, thickness_mm))
    return out


def _slim(point: Mapping) -> dict:
    return {key: value for key, value in point.items() if key not in ("solution", "state")}


# ---------------------------------------------------------------------------------------------- the profile


def cost_grid(field: Field, observations, thickness_mm: float) -> np.ndarray:
    costs = np.empty(field.hz.shape[:2])
    for i, nu in enumerate(field.nu_grid):
        for j, ln in enumerate(field.ln_grid):
            state = {"nu": nu, "ln_ratio": ln, "branch_hz": field.hz[i, j], "index": field.index[i, j],
                     "lowest": field.lowest[i, j], "lost": []}
            costs[i, j] = evaluate(state, observations, thickness_mm)["cost"]
    return costs


def _node_point(field: Field, observations, thickness_mm: float, i: int, j: int) -> dict:
    state = field.at(float(field.nu_grid[i]), float(field.ln_grid[j]))
    return {**evaluate(state, observations, thickness_mm), "state": state}


def _refine_ratio(field: Field, observations, thickness_mm: float, nu: float, ln_center: float, half: float) -> dict:
    low, high = max(field.ln_grid[0], ln_center - half), min(field.ln_grid[-1], ln_center + half)

    def cost(ln: float) -> float:
        return evaluate(field.at(nu, float(ln)), observations, thickness_mm)["cost"]

    found = minimize_scalar(cost, bounds=(low, high), method="bounded", options={"xatol": 1.0e-6})
    best = float(found.x)
    for edge in (low, high):  # a bounded search never lands on its ends: an end of the range is looked at
        if edge in (field.ln_grid[0], field.ln_grid[-1]) and cost(edge) < cost(best):
            best = float(edge)
    state = field.at(nu, best)
    return {**evaluate(state, observations, thickness_mm), "state": state}


def profile(field: Field, observations, thickness_mm: float, costs: np.ndarray) -> list:
    """The refit of E and G12 at every nu of the grid: the lowest ADMISSIBLE grid ratio of the row, refined between its
    two neighbours at that nu (kept at the node when the refined point is not admissible). A row with no admissible
    node gives its lowest node, marked inadmissible."""
    valid = field.admissible()
    step = float(field.ln_grid[1] - field.ln_grid[0])
    out = []
    for i, nu in enumerate(field.nu_grid):
        finite = np.where(np.isfinite(costs[i]), costs[i], np.inf)
        row = np.where(valid[i], finite, np.inf)
        j = int(np.argmin(row)) if np.isfinite(row).any() else int(np.argmin(finite))
        point = _refine_ratio(field, observations, thickness_mm, float(nu), float(field.ln_grid[j]), step)
        if not point["admissible"] and valid[i, j]:
            point = _node_point(field, observations, thickness_mm, i, j)
        out.append(_slim(point))
    return out


def _grid_minima(costs: np.ndarray) -> list:
    """(i, j) of every local minimum of the grid over its eight neighbours (on a plateau the first node only)."""
    found = []
    n, m = costs.shape
    for i in range(n):
        for j in range(m):
            value = costs[i, j]
            neighbours = [(a, b) for a in (i - 1, i, i + 1) for b in (j - 1, j, j + 1)
                          if (a, b) != (i, j) and 0 <= a < n and 0 <= b < m]
            if all(value <= costs[a, b] for a, b in neighbours) and not any(
                    value == costs[a, b] for a, b in neighbours if (a, b) < (i, j)):
                found.append((i, j))
    return found


def _boundary(field: Field, point: Mapping) -> list:
    flags = []
    if abs(point["nu"] - field.nu_grid[0]) < 1.0e-4:
        flags.append("NU12_LOWER")
    if abs(point["nu"] - field.nu_grid[-1]) < 1.0e-4:
        flags.append("NU12_UPPER")
    if abs(point["ln_ratio"] - field.ln_grid[0]) < 1.0e-4:
        flags.append("RATIO_LOWER")
    if abs(point["ln_ratio"] - field.ln_grid[-1]) < 1.0e-4:
        flags.append("RATIO_UPPER")
    return flags


def local_minima(field: Field, observations, thickness_mm: float, costs: np.ndarray) -> tuple:
    """(admissible minima, inadmissible minima). An admissible minimum is a local minimum of the grid over its
    admissible neighbours, refined in its own bracket of one spacing each way by nested bounded one-dimensional searches
    (the ratio at each nu, then nu), the bracket centred again on a refined point that ends on its edge (at most
    ``REFINEMENT_RECENTRES`` times; ``refinement`` says whether it settled inside); kept at its node when the refined
    point is not admissible. ``boundary``: an end of
    the range; ``next_to_inadmissible``: a neighbour node is inadmissible, so the minimum may lie inside that region.
    An inadmissible minimum is a local minimum of all nodes at an inadmissible node: listed, not refined, not evidence.
    Both sorted by FIT cost; HOLDOUT plays no part."""
    valid = field.admissible()
    n, m = valid.shape
    nu_step = float(field.nu_grid[1] - field.nu_grid[0])
    ln_step = float(field.ln_grid[1] - field.ln_grid[0])
    out = []
    ends = (float(field.nu_grid[0]), float(field.nu_grid[-1]))
    ln_ends = (float(field.ln_grid[0]), float(field.ln_grid[-1]))
    for i, j in _grid_minima(np.where(valid, costs, np.inf)):
        if not valid[i, j]:
            continue
        nu_center, ln_center = float(field.nu_grid[i]), float(field.ln_grid[j])
        recentred, settled = 0, False
        while True:
            nu_low, nu_high = max(ends[0], nu_center - nu_step), min(ends[1], nu_center + nu_step)

            def inner(nu: float, center: float = ln_center) -> dict:
                return _refine_ratio(field, observations, thickness_mm, float(nu), center, ln_step)

            found = minimize_scalar(lambda nu: inner(nu)["cost"], bounds=(nu_low, nu_high), method="bounded",
                                    options={"xatol": 1.0e-6})
            best = inner(float(found.x))
            for edge in (nu_low, nu_high):  # a bounded search never lands on its ends: look at them
                if edge in ends:
                    candidate = inner(float(edge))
                    if candidate["cost"] < best["cost"]:
                        best = candidate
            # a narrow curved valley (one well-determined combination) can lead a refined minimum to the edge of its
            # bracket: the bracket is centred on it again until it settles inside
            on_edge = any(abs(best["nu"] - e) < 1.0e-3 * nu_step for e in (nu_low, nu_high) if e not in ends)
            on_edge |= (abs(best["ln_ratio"] - ln_center) > (1.0 - 1.0e-3) * ln_step
                        and min(abs(best["ln_ratio"] - e) for e in ln_ends) > 1.0e-9)
            if not on_edge:
                settled = True
                break
            if recentred >= REFINEMENT_RECENTRES:
                break
            recentred += 1
            nu_center, ln_center = best["nu"], best["ln_ratio"]
        node = _node_point(field, observations, thickness_mm, i, j)
        if not best["admissible"] or node["cost"] < best["cost"]:
            best, settled = node, True
        best = {**best, "refinement": {"recentred": recentred, "settled": settled}}
        if any(abs(best["nu"] - k["nu"]) < 1.0e-3 and abs(best["ln_ratio"] - k["ln_ratio"]) < 1.0e-3 for k in out):
            continue
        near = [(a, b) for a in (i - 1, i, i + 1) for b in (j - 1, j, j + 1) if 0 <= a < n and 0 <= b < m]
        out.append({**best, "boundary": _boundary(field, best), "grid_node": [int(i), int(j)],
                    "next_to_inadmissible": bool(any(not valid[a, b] for a, b in near))})
    rejected = []
    for i, j in _grid_minima(costs):
        if valid[i, j]:
            continue
        point = _node_point(field, observations, thickness_mm, i, j)
        rejected.append({**point, "boundary": _boundary(field, point), "grid_node": [int(i), int(j)],
                         "next_to_inadmissible": True, "refinement": {"recentred": 0, "settled": False}})
    return sorted(out, key=lambda item: item["cost"]), sorted(rejected, key=lambda item: item["cost"])


# ---------------------------------------------------------------------------------------------- sensitivities


def jacobian(solution, state: Mapping, point: Mapping, observations) -> dict:
    """d ln f / d (ln E, ln G12, nu12) of every FIT record at a point, from the analytic Ritz sensitivities. A branch in
    a cluster of the Ritz service takes the cluster's basis-invariant derivative (it is reported). The saved evidence
    of the identifiability; a missing derivative is None."""
    fit = [o for o in observations if o.role == rft.FIT]
    sens = prf.ritz_sensitivities(solution)
    cluster_rows = {index: row for cluster in sens.clusters for index in cluster.mode_indexes
                    for row in [cluster.d_ln_rms_frequency_d_D]}
    p = solution.parameters
    nu = point["nu"]
    E_c = p.D11 * (1.0 - nu * nu)  # E h^3 / 12 in N m
    d_D11_d_nu = E_c * 2.0 * nu / (1.0 - nu * nu) ** 2
    d_D12_d_nu = E_c * (1.0 + nu * nu) / (1.0 - nu * nu) ** 2
    rows, in_cluster, energy, mixed = [], [], [], []
    for o in fit:
        column = int(state["index"][o.surrogate_rank - 1])
        g = sens.d_ln_f_d_D[column]
        if not np.all(np.isfinite(g)):
            g = cluster_rows.get(column)
            in_cluster.append(o.record)
            if g is None:  # a cluster cut by the window: no derivative exists
                rows.append([None] * 3)
                energy.append([None] * 4)
                mixed.append([None] * 3)
                continue
        g11, g22, g12, g66 = (float(v) for v in g)
        rows.append([p.D11 * g11 + p.D22 * g22 + p.D12 * g12, p.D66 * g66, (g11 + g22) * d_D11_d_nu + g12 * d_D12_d_nu])
        energy.append([2.0 * p.D11 * g11, 2.0 * p.D22 * g22, 2.0 * p.D12 * g12, 2.0 * p.D66 * g66])
        mixed.append([p.D11 * g11 + p.D22 * (g22 + p.u * g12), p.D66 * g66, p.D22 * g12])
    return {"records": [o.record for o in fit], "J": rows, "energy_fractions": energy, "J_bending": mixed,
            "records_in_clusters": in_cluster}


def _array(rows) -> np.ndarray:
    return np.array([[math.nan if v is None else float(v) for v in row] for row in rows], dtype=float).reshape(len(rows), -1)


def identifiability(evidence: Mapping) -> dict:
    """The SVD of the FIT Jacobian in (ln E, ln G12, nu12) and the tuning service's own rank and condition rules,
    computed from the saved Jacobian. The columns are relative for E and G12 and absolute for nu12 (a dimensionless
    number whose admissible range is 2 wide)."""
    J = _array(evidence["J"])
    finite = bool(J.size and np.all(np.isfinite(J)))
    out = {"parameters": list(PARAMETERS), "J": evidence["J"], "records": list(evidence["records"]),
           "energy_fractions": {"names": list(prf.ENERGY_FRACTION_NAMES), "rows": evidence["energy_fractions"]},
           "J_bending": {"names": ["ln D11 (= ln D22, u held)", "ln D66", "u = D12 / D22"], "rows": evidence["J_bending"]},
           "records_in_clusters": list(evidence["records_in_clusters"]), "finite": finite,
           "column_sum_E_G": [float(r[0] + r[1]) for r in J.tolist()] if finite else None,
           "scale_note": ("d ln f / d ln E + d ln f / d ln G12 = 0.5 for every mode: all frequencies go as the square root "
                          "of a common stiffness factor. The frequencies see ln E and ln G12 separately only through how "
                          "differently the modes load D11 and D66, and nu12 only through how they load D12.")}
    if not finite:
        out.update(practical_rank=None, condition_number=None, singular_values=None, correlation=None)
        return out
    U, s, Vt = np.linalg.svd(J, full_matrices=False)
    rank = int(np.sum(s > rft.PRACTICAL_RANK_RATIO * s[0])) if s.size else 0
    condition = float(s[0] / s[-1]) if s.size and s[-1] > 0 else None
    correlation = None
    if rank == 3:
        inverse = np.linalg.inv(J.T @ J)
        sd = np.sqrt(np.diag(inverse))
        correlation = (inverse / np.outer(sd, sd)).tolist()
    out.update(singular_values=s.tolist(), right_singular_vectors=Vt.tolist(), practical_rank=rank, of=3,
               condition_number=condition, correlation=correlation,
               weakest_direction={name: float(v) for name, v in zip(PARAMETERS, Vt[-1])})
    return out


# ---------------------------------------------------------------------------------------------- resolution


def _runs(points: Sequence[Mapping], keep) -> list:
    """[first nu, last nu] of every run of consecutive profile points for which ``keep`` holds."""
    runs, current = [], None
    for p in points:
        if keep(p):
            current = [p["nu"], p["nu"]] if current is None else [current[0], p["nu"]]
        elif current is not None:
            runs.append(current)
            current = None
    if current is not None:
        runs.append(current)
    return runs


def _usable(point: Mapping) -> bool:
    """Evidence: an admissible point with a finite FIT cost."""
    return bool(point["admissible"]) and _finite(point["cost"]) and _finite(point["fit_rms_ln"])


def _finite(value) -> bool:
    return value is not None and math.isfinite(value)


def _evidence(points: Sequence[Mapping], minima: Sequence[Mapping], key: str, level: float) -> list:
    """[(point, numbers of the refined minima it stands for)] in the order of nu12: the profile points and the refined
    admissible minima within the level. The profile is the lowest admissible fit at each nu12, so a minimum within the
    level is evidence for its nu12, while a higher one says nothing against it (the grid point there may fit better) and
    is not inserted. At one nu12 (``CROSSING_XTOL``) the better admissible solution stands; an inadmissible or failed
    grid point there keeps the minimum apart from both neighbours."""
    seq = [(p, ()) for p in sorted(points, key=lambda p: p["nu"])]
    for number, m in enumerate(minima, start=1):
        if not _usable(m) or not m[key] <= level:
            continue
        near = [k for k, (p, _n) in enumerate(seq) if abs(p["nu"] - m["nu"]) <= CROSSING_XTOL]
        k = next((k for k in near if _usable(seq[k][0])), None)
        if k is not None:
            p, numbers = seq[k]
            seq[k] = (m if m["cost"] <= p["cost"] else p, numbers + (number,))
        elif near:
            seq[near[0]:near[-1] + 1] = [seq[near[0]], (m, (number,)), seq[near[-1]]]
        else:
            seq.insert(sum(p["nu"] < m["nu"] for p, _n in seq), (m, (number,)))
    return seq


def profile_regions(points: Sequence[Mapping], minima: Sequence[Mapping], level: float, key: str = "fit_rms_ln") -> list:
    """The separate regions of nu12 whose ``key`` ("fit_rms_ln" or "cost") stays within ``level``: every run of
    neighbouring evidence points, with what lies beyond each end, the refined minima it holds and the extent of the other
    quantities inside it. Regions are never merged. None without a profile."""
    if not points:
        return []
    seq = _evidence(points, minima, key, level)
    inside = [_usable(p) and p[key] <= level for p, _n in seq]

    def beyond(k: int) -> str:
        if not 0 <= k < len(seq):
            return END_OF_RANGE
        point = seq[k][0]
        return INADMISSIBLE_POINT if not point["admissible"] else ABOVE_LEVEL if _usable(point) else FAILED_POINT

    regions, start = [], None
    for k in range(len(seq) + 1):
        if k < len(seq) and inside[k]:
            start = k if start is None else start
        elif start is not None:
            held = [p for p, _n in seq[start:k]]
            region = {"nu12": [held[0]["nu"], held[-1]["nu"]], "ends": {"lower": beyond(start - 1), "upper": beyond(k)},
                      "evidence_points": len(held), "minima": sorted(n for _p, numbers in seq[start:k] for n in numbers)}
            for name in ("E", "G12", "D11", "D12", "D66", "H"):
                region[name] = [min(p[name] for p in held), max(p[name] for p in held)]
            regions.append(region)
            start = None
    return regions


def regions_text(regions: Sequence[Mapping]) -> str:
    words = {END_OF_RANGE: "end of the searched range", ABOVE_LEVEL: "above the level", INADMISSIBLE_POINT: "inadmissible",
             FAILED_POINT: "failed"}
    return "; ".join(f"[{r['nu12'][0]:.3f}, {r['nu12'][1]:.3f}] (below it: {words[r['ends']['lower']]}, above it: "
                     f"{words[r['ends']['upper']]})" for r in regions)


def _supports(points: Sequence[Mapping], regions: Sequence[Mapping], best: Mapping) -> bool:
    """Whether the profile supports the reported point, the first minimum: it stands in a region (so it is admissible,
    finite and within the level) and no inadmissible or failed profile point stands at the same nu12
    (``CROSSING_XTOL``)."""
    return any(1 in r["minima"] for r in regions) and not any(
        abs(p["nu"] - best["nu"]) <= CROSSING_XTOL and not _usable(p) for p in points)


def diagnostic_range(points: Sequence[Mapping], level: float, minima: Sequence[Mapping] = ()) -> dict:
    """The admissible nu12 of the profile (with its refined admissible minima) whose refitted FIT RMS stays within
    ``level``, as separate ``regions``. ``nu12`` and the other quantities at the top are the outer extrema over all
    regions: a supported interval only when ``extent`` is ONE_REGION. Inadmissible points are not evidence either way:
    they are neither inside nor outside, and the regions say where they meet them."""
    regions = profile_regions(points, minima, level)
    out = {"kind": DIAGNOSTIC_KIND, "level_fit_rms_ln": level, "sampling": SAMPLING_TEXT,
           "inadmissible_nu12": _runs(points, lambda p: not p["admissible"]), "regions": regions,
           "meaning": ("the admissible nu12 of the profile whose refitted FIT RMS stays within the tuning service's "
                       "diagnostic level: what the FIT frequencies do not tell apart at that level. A diagnostic range, "
                       "NOT a confidence interval.")}
    if not regions:
        out.update(nu12=None, extent=None, touches=[], meets_inadmissible=False, contiguous=None)
        return out
    out.update(nu12=[regions[0]["nu12"][0], regions[-1]["nu12"][1]],
               extent=ONE_REGION if len(regions) == 1 else SEPARATE_REGIONS,
               touches=[side for side, region in (("lower", regions[0]), ("upper", regions[-1]))
                        if region["ends"][side] == END_OF_RANGE],
               meets_inadmissible=any(INADMISSIBLE_POINT in r["ends"].values() for r in regions),
               contiguous=len(regions) == 1)
    for key in ("E", "G12", "D11", "D12", "D66", "H"):
        out[key] = [min(r[key][0] for r in regions), max(r[key][1] for r in regions)]
    return out


def resolution(minima: Sequence[Mapping], rejected: Sequence[Mapping], points: Sequence[Mapping], ident: Mapping,
               convergence: Mapping) -> dict:
    """Whether a unique nu12 may be reported, from the FIT records alone and with existing levels only."""
    if not minima and not rejected:
        return {"verdict": NU_NOT_RESOLVED, "reasons": ["The profile holds no minimum: there is nothing to report."],
                "notes": [], "competing": [], "inadmissible_within_level": [],
                "diagnostic_range": diagnostic_range(points, rft.MISFIT_RMS)}
    best = minima[0] if minima else rejected[0]
    level = max(rft.MISFIT_RMS, best["fit_rms_ln"])
    competing = [m for m in minima[1:] if m["fit_rms_ln"] <= level]
    hidden = [m for m in rejected if m["fit_rms_ln"] <= level]
    span = diagnostic_range(points, level, minima)
    regions = span["regions"]
    reasons = []
    if not best["admissible"]:
        reasons.append("No admissible minimum: every minimum lies where a FIT branch is not followed or the tracking paths "
                       "disagree, so the correspondence there is not established.")
    if best["fit_rms_ln"] > rft.MISFIT_RMS:
        reasons.append(f"The best FIT residual RMS {best['fit_rms_ln']:.2%} (ln f) is above the diagnostic level "
                       f"{rft.MISFIT_RMS:.0%}: this model and correspondence do not reproduce the FIT frequencies, so no "
                       "nu12 of it means anything.")
    if best["boundary"]:
        reasons.append("The lowest FIT residual lies at an end of the numerical range (" + ", ".join(best["boundary"])
                       + "): a boundary solution, not a minimum.")
    if best["admissible"] and best["next_to_inadmissible"]:
        reasons.append("The lowest admissible FIT residual lies at the edge of an inadmissible region (FIT branch not "
                       "followed or tracking paths disagreeing): the minimum may lie inside it.")
    if best["admissible"] and not best.get("refinement", {}).get("settled", True):
        reasons.append(f"The refinement of the lowest minimum still ends on the edge of its bracket after "
                       f"{REFINEMENT_RECENTRES} re-centred brackets: it has not settled at a minimum.")
    if ident.get("practical_rank") is None:
        reasons.append("A FIT branch has no frequency derivative at the best point (a mode cluster cut by the Ritz window).")
    elif ident["practical_rank"] < 3:
        reasons.append(f"E, G12 and nu12 are not numerically distinguishable for the FIT records (practical rank "
                       f"{ident['practical_rank']} of 3).")
    elif ident["condition_number"] > rft.CONDITION_LIMIT:
        reasons.append(f"The condition number {ident['condition_number']:.3g} of the FIT Jacobian exceeds "
                       f"{rft.CONDITION_LIMIT:g}: the FIT modes react to nu12 almost as a combination of E and G12 does.")
    if competing:
        reasons.append(f"{len(competing)} other minimum/minima fit within the diagnostic level ("
                       + "; ".join(f"nu12 = {m['nu']:.3f}, G12/E = {m['ratio']:.4g}, FIT RMS {m['fit_rms_ln']:.2%}"
                                   for m in competing) + "): competing hypotheses, none is chosen.")
    if hidden and best["admissible"]:
        reasons.append(f"{len(hidden)} minimum/minima within the diagnostic level lie in inadmissible regions ("
                       + "; ".join(f"nu12 = {m['nu']:.3f}, G12/E = {m['ratio']:.4g}" for m in hidden)
                       + "): there the correspondence is not established, so the data neither support nor exclude them.")
    if len(span["touches"]) == 2:
        reasons.append(f"At the diagnostic level ({level:.1%} FIT RMS) the FIT records fit " + (
            "over the WHOLE range of nu12: every searched node lies within it." if len(regions) == 1 else
            f"at both ends of the searched range of nu12, but only in {len(regions)} separate regions, not between them."))
    if not regions:
        reasons.append("No nu12 of the sampled profile is supported at the diagnostic level: there is no evidence for a "
                       "unique nu12.")
    elif len(regions) > 1:
        reasons.append(f"The profile supports {len(regions)} separate regions of nu12 at the diagnostic level: no unique nu12, "
                       "however many minima are listed.")
    if regions and best["admissible"] and not _supports(points, regions, best):
        reasons.append(f"The reported lowest point (nu12 = {best['nu']:g}) is not supported by the profile: it, or the profile "
                       "at the same nu12, is inadmissible or has no finite result.")
    if best["lost_fit_records"]:
        reasons.append("FIT record(s) " + ", ".join(map(str, best["lost_fit_records"])) + " are compared with a branch that "
                       "was not followed from the reference point.")
    if convergence.get("status") == "NOT_CONVERGED":
        reasons.append("The estimate moves when the Ritz basis is refined: " + convergence["reason"])
    notes = []
    if len(span["touches"]) == 1:
        notes.append(f"At the diagnostic level the FIT records do not exclude the {span['touches'][0]} end of the range.")
    if len(regions) > 1:
        notes.append(f"The nu12 within the diagnostic level form {len(regions)} separate regions, not one interval: "
                     + regions_text(regions) + ". The gaps between them are not supported.")
    if span.get("meets_inadmissible"):
        notes.append("The diagnostic range meets an inadmissible region of the profile: there it is bounded by the "
                     "branch tracking, not by the data.")
    if span["inadmissible_nu12"]:
        notes.append("Inadmissible profile nu12: " + ", ".join(f"[{a:.3f}, {b:.3f}]" for a, b in span["inadmissible_nu12"])
                     + ".")
    if rejected and not hidden:
        notes.append(f"{len(rejected)} minimum/minima of inadmissible regions are listed apart; none fits within the "
                     "diagnostic level.")
    if ident.get("records_in_clusters"):
        notes.append("FIT record(s) " + ", ".join(map(str, ident["records_in_clusters"])) + " lie in a Ritz mode cluster; "
                     "their derivative is the cluster's basis-invariant one.")
    return {"verdict": NU_NOT_RESOLVED if reasons else NU_RESOLVED, "reasons": reasons, "notes": notes,
            "competing": [_summary(m) for m in competing], "inadmissible_within_level": [_summary(m) for m in hidden],
            "diagnostic_range": span}


def _summary(point: Mapping) -> dict:
    return {k: point[k] for k in ("nu", "ratio", "E", "G12", "D11", "D12", "D66", "H", "fit_rms_ln", "holdout_rms_ln",
                                  "boundary", "cost", "admissible")}


# ---------------------------------------------------------------------------------------------- statistics


class _NotEvidence(Exception):
    """A refit inside a crossing bracket that is inadmissible or failed."""


def _interval(points: Sequence[Mapping], limit: float, refit=None, best: Optional[Mapping] = None,
              minima: Sequence[Mapping] = ()) -> dict:
    """The nu12 where the refitted profile cost stays at or below ``limit``: the connected set of admissible points
    around the refined best point (added to the grid points with the other refined ``minima``, so an interval narrower than
    the grid spacing around an off-grid minimum is found). Each end is found between the last point inside and the first
    point outside by a root search on the refitted profile and verified: the inner point is inside, the outer point
    outside, and ``CROSSING_CHECKS`` points between the inner point and the end stay inside.

    ``refit(nu, ln_ratio_hint)``: the point with E and G12 refitted at that nu (its cost and whether it is admissible), or
    its cost alone, which is then recorded as admissibility not reported. A refit in the bracket that is inadmissible or
    failed is no evidence: the end stays at the last point inside and is not verified. Without ``refit`` the ends are
    interpolated and not verified. An end at an end of the range is ``open``; an end where an inadmissible point is met is
    ``stopped_at_inadmissible``: neither is a crossing."""
    empty = {"nu12": None, "open": [], "stopped_at_inadmissible": [], "crossings": [], "verified": False,
             "other_regions_within": False, "limit_cost": limit}
    added = [] if best is None else [best]
    added += [m for m in minima if best is None or (m["nu"], m["ln_ratio"]) != (best["nu"], best["ln_ratio"])]
    entries = _evidence(points, added, "cost", limit) if points else []
    seq = [p for p, _numbers in entries]
    nus = [float(p["nu"]) for p in seq]
    cost = [float(p["cost"]) if _finite(p["cost"]) else math.inf for p in seq]
    inside = [_usable(p) and p["cost"] <= limit for p in seq]
    if best is not None:
        k = next((k for k, (_p, numbers) in enumerate(entries) if 1 in numbers), None)
    else:
        k = min((k for k in range(len(seq)) if inside[k]), key=lambda k: cost[k], default=None)
    if k is None:
        return empty
    lo = hi = k
    while lo > 0 and inside[lo - 1]:
        lo -= 1
    while hi < len(nus) - 1 and inside[hi + 1]:
        hi += 1
    reported = []

    def cross(a: int, b: int, side: str) -> tuple:
        na, nb = nus[a], nus[b]
        la, lb = float(seq[a]["ln_ratio"]), float(seq[b]["ln_ratio"])
        record = {"side": side, "bracket": [na, nb]}
        if refit is None:
            end = na if cost[b] == cost[a] else na + (limit - cost[a]) * (nb - na) / (cost[b] - cost[a])
            record.update(method="linear interpolation of the grid profile", verified=False,
                          why="no refit was available")
            return float(end), record, False

        def g(nu: float) -> float:
            try:
                found = refit(float(nu), la + (nu - na) / (nb - na) * (lb - la))
            except (rft.TuningRefused, prf.PlateForwardRefusal, np.linalg.LinAlgError) as error:
                raise _NotEvidence(FAILED_POINT, float(nu), str(error)) from None
            reported.append(isinstance(found, Mapping))
            value = found["cost"] if reported[-1] else found
            if reported[-1] and not found["admissible"]:
                raise _NotEvidence(INADMISSIBLE_POINT, float(nu), ", ".join(found.get("inadmissible_because") or ()))
            if not _finite(value):
                raise _NotEvidence(FAILED_POINT, float(nu), "the refit has no finite cost")
            return float(value) - limit

        record["method"] = "root of the refitted profile"
        try:
            ga, gb = g(na), g(nb)
            record.update(g_inside=ga, g_outside=gb)
            if not (ga <= 0.0 < gb):
                end = na if cost[b] == cost[a] else na + (limit - cost[a]) * (nb - na) / (cost[b] - cost[a])
                record.update(verified=False, why=("the refitted profile does not change sign between the inner and the "
                                                   "outer point; the end is interpolated"))
                return float(end), record, False
            end = float(brentq(g, na, nb, xtol=CROSSING_XTOL))
            checks = [g(na + (end - na) * q / (CROSSING_CHECKS + 1)) for q in range(1, CROSSING_CHECKS + 1)]
            record["g_end"] = g(end)
        except _NotEvidence as problem:
            kind, nu, why = problem.args
            record.update(verified=False, not_evidence={"kind": kind, "nu12": nu}, why=(
                f"the refit at nu12 = {nu:.6f} inside the bracket is {'inadmissible' if kind == INADMISSIBLE_POINT else 'failed'}"
                + (f" ({why})" if why else "") + "; the end stays at the last point inside"))
            return na, record, kind == INADMISSIBLE_POINT
        verified = all(value <= 0.0 for value in checks)
        record.update(interior=checks, verified=verified,
                      why="" if verified else "the refitted profile leaves the interval between the inner point and the end")
        return end, record, False

    crossings, opened, stopped = [], [], []
    ends = []
    for side, edge, outer in (("lower", lo, lo - 1), ("upper", hi, hi + 1)):
        if outer < 0 or outer >= len(nus):
            ends.append(nus[edge])
            opened.append(side)
        elif not _usable(seq[outer]):  # inadmissible or failed: the data do not end the interval here
            ends.append(nus[edge])
            stopped.append(side)
        else:
            end, record, met = cross(edge, outer, side)
            ends.append(end)
            crossings.append(record)
            if met:
                stopped.append(side)
    others = any(inside[:lo]) or any(inside[hi + 1:])
    return {"nu12": ends, "open": opened, "stopped_at_inadmissible": stopped, "crossings": crossings,
            "verified": bool(crossings) and all(c["verified"] for c in crossings) and not opened and not stopped,
            "other_regions_within": others, "limit_cost": limit,
            "crossing_admissibility": (ADMISSIBILITY_CHECKED if reported and all(reported)
                                       else ADMISSIBILITY_NOT_REPORTED),
            "contains_refined_minimum": bool(best is not None and ends[0] <= best["nu"] <= ends[1])}


def _limits(best_cost: float, fit_count: int, sd: Optional[float]) -> dict:
    dof = fit_count - 3
    out = {}
    if sd is not None:
        out["declared_sd"] = best_cost + sd * sd * float(chi2.ppf(CONFIDENCE, 1))
    if dof >= 1 and best_cost > 0.0:
        out["residual_sd"] = best_cost * (1.0 + float(f_distribution.ppf(CONFIDENCE, 1, dof)) / dof)
    return out


def interval_evidence(points: Sequence[Mapping], best: Mapping, fit_count: int, frequency_sd_ln: Optional[float],
                      refit=None, minima: Sequence[Mapping] = ()) -> dict:
    """The profile-likelihood intervals (the solved part of the statistics): with a declared SD, {nu: cost <= cost_min +
    sd^2 chi2_1(95 %)}; from the residual SD, {nu: cost <= cost_min (1 + F(1, dof)(95 %) / dof)}."""
    out = {"declared_sd": None, "residual_sd": None}
    for kind, limit in _limits(best["cost"], fit_count, frequency_sd_ln).items():
        out[kind] = _interval(points, limit, refit, best, minima)
    return out


def crossing_problems(interval: Mapping, best_nu: float) -> list:
    """Why the crossing evidence of an interval with two crossed ends does not justify it (PMI-01C2-F1). A justified end
    is a complete record that agrees with itself: one crossing per side, its bracket around the end with the last point
    inside on the side of the minimum, the refit there within the level and the outer one above it, every interior check
    within the level, no refit that is no evidence, and all these refits checked for admissibility. An interval saved
    without the admissibility record, or made from refits that gave a cost only, does not show the last part."""
    problems = []
    recorded = interval.get("crossing_admissibility")
    if recorded is None:
        problems.append("the admissibility of the refits at the interval ends was not recorded (saved by an earlier version)")
    elif recorded != ADMISSIBILITY_CHECKED:
        problems.append("the refits at the interval ends did not report their admissibility")
    low, high = interval["nu12"]
    crossings = interval["crossings"]
    if (sorted(str(c.get("side")) for c in crossings) != ["lower", "upper"] or interval.get("verified") is not True
            or not low <= best_nu <= high):
        return problems + ["the record of the interval ends is incomplete or contradicts itself"]
    for c in crossings:
        inner, outer = c.get("bracket") or (None, None)
        interior = c.get("interior")
        numbers = [inner, outer, c.get("g_inside"), c.get("g_outside"), c.get("g_end"), *(interior or [None])]
        end = low if c["side"] == "lower" else high
        sound = (all(_number(v) for v in numbers) and len(interior) == CROSSING_CHECKS and "not_evidence" not in c
                 and c["g_inside"] <= 0.0 < c["g_outside"] and all(v <= 0.0 for v in interior)
                 and (outer <= end <= inner <= best_nu if c["side"] == "lower" else best_nu <= inner <= end <= outer))
        if not sound:
            problems.append(f"the record of the {c['side']} interval end is incomplete or contradicts itself")
    return problems


def judge_statistics(evidence: Mapping, best: Mapping, ident: Mapping, verdict: str, fit_count: int,
                     frequency_sd_ln: Optional[float], discretization: Optional[float] = None,
                     points: Sequence[Mapping] = (), minima: Sequence[Mapping] = ()) -> dict:
    """Statistical statements from the saved intervals, kept apart from the diagnostic range. Every interval is marked
    justified only when nu12 is resolved, the minimum is interior, both ends are verified crossings inside the range with
    refits checked for admissibility (``crossing_problems``)
    and inside the admissible region, no other region lies within the level, and (declared SD) the residuals agree
    with the declared SD (``points`` and ``minima``: the other regions are looked for again, with the refined minima, also
    for a saved interval); (residual SD) there are 3 or more degrees of freedom and the residuals are larger than the
    Ritz discretization (numerical policy ``DISCRETIZATION_FACTOR``)."""
    dof = fit_count - 3
    out = {"kind": STATISTICAL_KIND, "confidence": CONFIDENCE, "dof": dof, "statement": STATISTICS_TEXT,
           "declared_sd": None, "residual_sd": None}
    J = _array(ident["J"])
    usable = ident.get("practical_rank") == 3

    def linear(sd: float) -> dict:
        if not usable:
            return {}
        covariance = sd * sd * np.linalg.inv(J.T @ J)
        nu, D11, D12, D66 = best["nu"], best["D11"], best["D12"], best["D66"]
        grads = {"ln_D11": [1.0, 0.0, 2.0 * nu / (1.0 - nu * nu)], "ln_D66": [0.0, 1.0, 0.0],
                 "D12": [D12, 0.0, D11 * (1.0 + nu * nu) / (1.0 - nu * nu)],
                 "H": [D12, 2.0 * D66, D11 * (1.0 + nu * nu) / (1.0 - nu * nu)]}
        sds = {name: float(math.sqrt(covariance[k, k])) for k, name in enumerate(PARAMETERS)}
        for name, g in grads.items():
            g = np.array(g)
            sds[name] = float(math.sqrt(g @ covariance @ g))
        return {"linearized_sd": sds, "covariance": covariance.tolist()}

    def conditions(interval: Mapping) -> list:
        why = []
        if verdict != NU_RESOLVED:
            why.append("nu12 is not resolved")
        if best["boundary"]:
            why.append("the minimum is at an end of the range")
        if interval["nu12"] is None:
            why.append("no admissible profile point lies within the level")
            return why
        if interval["open"]:
            why.append("the interval reaches an end of the numerical range (" + ", ".join(interval["open"]) + ")")
        if interval["stopped_at_inadmissible"]:
            why.append("the interval reaches an inadmissible region or a failed point ("
                       + ", ".join(interval["stopped_at_inadmissible"]) + "): its end there is not set by the data")
        unverified = [c["side"] for c in interval["crossings"] if not c["verified"]]
        if unverified:
            why.append("an interval end is not a verified crossing of the refitted profile (" + ", ".join(unverified) + ")")
        if not (interval["open"] or interval["stopped_at_inadmissible"] or unverified):
            why += crossing_problems(interval, best["nu"])
        regions = profile_regions(points, minima, interval["limit_cost"], "cost")
        if interval.get("other_regions_within") or len(regions) > 1:
            why.append("other regions of nu12 lie within the same level"
                       + (": " + regions_text(regions) if len(regions) > 1 else ""))
        return why

    if frequency_sd_ln is not None and evidence.get("declared_sd") is not None:
        sd = float(frequency_sd_ln)
        scaled = best["cost"] / (sd * sd)
        consistent = dof < 1 or scaled <= float(chi2.ppf(0.99, dof))
        interval = evidence["declared_sd"]
        why = conditions(interval)
        if not consistent:
            why.append(f"the FIT residuals are larger than the declared SD allows (sum of squares / sd^2 = {scaled:.3g} "
                       f"above the 99 % point {float(chi2.ppf(0.99, dof)):.3g} of chi2 with {dof} dof): the model or the "
                       "correspondence does not account for them")
        out["declared_sd"] = {"kind": STATISTICAL_KIND, "sd_ln": sd,
                              "method": "profile likelihood, declared SD, chi2 with 1 dof",
                              "residual_consistency": {"sum_of_squares_over_sd2": scaled, "dof": dof,
                                                       "consistent": consistent},
                              "interval": interval, "justified": not why, "not_justified_because": why, **linear(sd)}
    if evidence.get("residual_sd") is not None:
        s2 = best["cost"] / dof
        interval = evidence["residual_sd"]
        why = conditions(interval)
        if dof < 3:
            why.append(f"only {dof} degree(s) of freedom: the residual SD is itself very uncertain")
        if discretization is not None and best["fit_rms_ln"] <= DISCRETIZATION_FACTOR * discretization:
            why.append(f"the FIT residual RMS {best['fit_rms_ln']:.2e} is not above {DISCRETIZATION_FACTOR:g} x the Ritz "
                       f"discretization change {discretization:.2e}: the residuals are numerical, not measurement scatter")
        out["residual_sd"] = {"kind": STATISTICAL_KIND, "sd_ln": math.sqrt(s2),
                              "method": "profile likelihood, SD from the FIT residuals, F(1, dof)",
                              "interval": interval, "justified": not why, "not_justified_because": why,
                              **linear(math.sqrt(s2))}
    elif dof >= 1:
        out["residual_sd"] = {"kind": STATISTICAL_KIND, "justified": False, "not_justified_because": [
            "the FIT residuals are zero (exact data): a residual-based interval would be a point and says nothing"]}
    return out


def statistics(points: Sequence[Mapping], best: Mapping, ident: Mapping, verdict: str, fit_count: int,
               frequency_sd_ln: Optional[float], refit=None, discretization: Optional[float] = None,
               minima: Sequence[Mapping] = ()) -> dict:
    """``interval_evidence`` and ``judge_statistics`` in one call."""
    evidence = interval_evidence(points, best, fit_count, frequency_sd_ln, refit, minima)
    return judge_statistics(evidence, best, ident, verdict, fit_count, frequency_sd_ln, discretization, points, minima)


# ---------------------------------------------------------------------------------------------- input sensitivity


class _Local:
    """The fixed branches on a changed plate or another Ritz degree, recognised once by Ritz shape against a known
    solution (the same Legendre basis on normalized coordinates) and then evaluated near it."""

    def __init__(self, field: Field, start_solution, start_index, plate: rre.Plate, degree: int, count: int):
        self.field, self.plate, self.degree, self.count = field, plate, int(degree), int(count)
        self.start, self.start_index = start_solution, np.asarray(start_index)

    def at(self, nu: float, ln_ratio: float) -> dict:
        solution = self.field.solve(nu, ln_ratio, self.plate, self.degree, self.count)
        index, mac = _assign(self.field.tracker, solution, self.start, self.start_index)
        hz = np.asarray(solution.frequencies_hz, dtype=float)[index]
        return {"nu": float(nu), "ln_ratio": float(ln_ratio), "branch_hz": hz, "index": index, "lowest": mac,
                "solution": solution, "lost": [int(r) + 1 for r in np.flatnonzero(mac < rre.TRACKING_MINIMUM_MAC)]}


def _local_refit(local: _Local, observations, thickness_mm: float, best: Mapping, nu_half: float, ln_half: float) -> dict:
    nu_low, nu_high = max(NU_LOW, best["nu"] - nu_half), min(NU_HIGH, best["nu"] + nu_half)

    def inner(nu: float) -> dict:
        found = minimize_scalar(lambda ln: evaluate(local.at(float(nu), float(ln)), observations, thickness_mm)["cost"],
                                bounds=(best["ln_ratio"] - ln_half, best["ln_ratio"] + ln_half), method="bounded",
                                options={"xatol": 1.0e-6})
        return evaluate(local.at(float(nu), float(found.x)), observations, thickness_mm)

    found = minimize_scalar(lambda nu: inner(nu)["cost"], bounds=(nu_low, nu_high), method="bounded",
                            options={"xatol": 1.0e-6})
    return inner(float(found.x))


SENSITIVITY_QUANTITIES = ("nu12", "ln_E", "ln_G12", "ln_D11", "ln_D66", "ln_H")
EXACT_ROWS = (
    {"input": "thickness", "method": "exact", "status": "ASSESSED",
     "values": {"nu12": 0.0, "ln_E": -3.0, "ln_G12": -3.0, "ln_D11": 0.0, "ln_D66": 0.0, "ln_H": 0.0}},
    {"input": "mass", "method": "exact", "status": "ASSESSED",
     "values": {"nu12": 0.0, "ln_E": 1.0, "ln_G12": 1.0, "ln_D11": 1.0, "ln_D66": 1.0, "ln_H": 1.0}},
)


def input_sensitivity(field: Field, plate: rre.Plate, observations, best: Mapping, best_state: Mapping,
                      best_solution, request: ProfileRequest) -> list:
    """The rows of d(quantity) / d ln(input) at the best point: thickness and mass exactly (the frequencies fix D /
    surface mass and do not see h or m otherwise), length and width by the same identification near the best point on
    a plate changed by -/+ 1 %, with the branches recognised by Ritz shape. Quantities: nu12 (absolute), ln E, ln G12,
    ln D11, ln D66, ln H (relative)."""
    rows = [dict(row, values=dict(row["values"])) for row in EXACT_ROWS]
    nu_half = 2.0 * request.nu_step
    ln_half = 2.0 * request.ln_ratio_step
    for name, attribute in (("length", "length_mm"), ("width", "width_mm")):
        if best["boundary"] or not best["admissible"]:
            rows.append({"input": name, "method": "numerical", "status": "NOT_ASSESSED", "values": None, "reason": (
                "the best point lies at an end of the range (" + ", ".join(best["boundary"]) + "); an estimate held at "
                "a bound cannot show how an input moves it" if best["boundary"] else
                "the best point is not admissible: its branches are not established")})
            continue
        found, problem = [], ""
        for factor in (1.0 - SENSITIVITY_STEP, 1.0 + SENSITIVITY_STEP):
            changed = replace(plate, **{attribute: getattr(plate, attribute) * factor})
            local = _Local(field, best_solution, best_state["index"], changed, field.degree, field.count)
            refit = _local_refit(local, observations, plate.thickness_mm, best, nu_half, ln_half)
            if refit["lost_fit_records"]:
                problem = (f"{name} x {factor:g}: FIT branch(es) of record(s) "
                           + ", ".join(map(str, refit["lost_fit_records"])) + " not recognised on the changed plate")
                hz = np.asarray(best_solution.frequencies_hz, dtype=float)
                grouped = {int(i) for cluster in best_solution.clusters for i in cluster}
                grouped |= {rank - 1 for group in rre._close_groups(hz) for rank in group}
                if any(int(best_state["index"][o.surrogate_rank - 1]) in grouped for o in observations
                       if o.record in refit["lost_fit_records"]):
                    problem += (" (they lie in a group of close or equal Ritz frequencies, such as the symmetric pairs "
                                "of a square plate with E1 = E2: a changed side can split or exchange them, and which "
                                "record belongs to which mode is then not defined by the fixed ranks)")
                break
            if min(abs(refit["nu"] - (best["nu"] - nu_half)), abs(refit["nu"] - (best["nu"] + nu_half))) < 1.0e-4:
                problem = (f"{name} x {factor:g}: the estimate leaves the local bracket of nu12 +/- {nu_half:g}: nu12 moves "
                           f"by more than {nu_half / SENSITIVITY_STEP:g} per unit ln {name}, or to another basin")
                break
            found.append(refit)
        if problem:
            rows.append({"input": name, "method": "numerical", "status": "NOT_ASSESSED", "reason": problem, "values": None})
            continue
        span = math.log((1.0 + SENSITIVITY_STEP) / (1.0 - SENSITIVITY_STEP))
        lo, hi = found
        rows.append({"input": name, "method": f"numerical, -/+ {SENSITIVITY_STEP:.0%}, branches recognised by Ritz shape",
                     "status": "ASSESSED", "values": {
                         "nu12": (hi["nu"] - lo["nu"]) / span, "ln_E": math.log(hi["E"] / lo["E"]) / span,
                         "ln_G12": math.log(hi["G12"] / lo["G12"]) / span, "ln_D11": math.log(hi["D11"] / lo["D11"]) / span,
                         "ln_D66": math.log(hi["D66"] / lo["D66"]) / span, "ln_H": math.log(hi["H"] / lo["H"]) / span}})
    return rows


def sensitivity_summary(rows: Sequence[Mapping], ident: Mapping, input_sd: Optional[Mapping],
                        frequency_sd_ln: Optional[float]) -> dict:
    """The rows with the frequency influence matrix (d p / d ln f of each FIT record, from the Jacobian) and the linear
    propagation of the declared standard uncertainties."""
    frequency = None
    if ident.get("practical_rank") == 3:
        J = _array(ident["J"])
        influence = np.linalg.solve(J.T @ J, J.T)  # d p / d ln f_measured, p = (ln E, ln G12, nu12)
        frequency = {"records": ident["records"], "parameters": list(PARAMETERS), "d_parameter_d_ln_f": influence.tolist(),
                     "meaning": ("the change of ln E, ln G12 and nu12 for a unit change of ln f of one FIT record, the "
                                 "others held (linearized at the best point)")}
    combined = None
    if input_sd or frequency_sd_ln is not None:
        combined = {}
        for quantity in SENSITIVITY_QUANTITIES:
            variance, parts = 0.0, {}
            for row in rows:
                sd = (input_sd or {}).get(row["input"])
                if sd is None:
                    continue
                if row["values"] is None:
                    parts[row["input"]] = None
                    continue
                part = row["values"][quantity] * float(sd)
                parts[row["input"]] = abs(part)
                variance += part * part
            combined[quantity] = {"parts": parts}
            if not parts or any(value is None for value in parts.values()):
                combined[quantity]["sd_inputs"] = None  # none declared, or an input that could not be assessed
            else:
                combined[quantity]["sd_inputs"] = math.sqrt(variance)
        if frequency_sd_ln is not None and frequency is not None:
            J = _array(ident["J"])
            cov = frequency_sd_ln ** 2 * np.linalg.inv(J.T @ J)
            for k, quantity in enumerate(("ln_E", "ln_G12", "nu12")):
                combined[quantity]["sd_frequencies"] = float(math.sqrt(cov[k, k]))
        combined["meaning"] = ("linear propagation of the declared standard uncertainties, each input on its own; "
                               "conditional on the model and the correspondence")
    return {"rows": [dict(row) for row in rows], "frequency": frequency, "combined": combined,
            "quantities": list(SENSITIVITY_QUANTITIES)}


# ---------------------------------------------------------------------------------------------- numerical checks


def convergence_facts(field: Field, plate: rre.Plate, observations, best: Mapping, best_state: Mapping, best_solution,
                      request: ProfileRequest) -> dict:
    """The best point solved again with the Ritz basis refined by four degrees: the change of the FIT branch
    frequencies (``ritz_order_convergence``) and of the estimate after the same local identification there. Facts only;
    ``convergence_verdict`` applies the numerical policy."""
    degree = field.degree + CONVERGENCE_DEGREES
    fit = [o for o in observations if o.role == rft.FIT]
    columns = [int(best_state["index"][o.surrogate_rank - 1]) for o in fit]
    inputs = _inputs(plate, best["nu"], best["ratio"])
    stiffness = rft.bending_stiffness(UNIT_MPA, UNIT_MPA, best["nu"], UNIT_MPA * best["ratio"], plate.thickness_mm)
    out = {"degrees": [field.degree, degree], "relative_frequency_change": None, "index_permutation": None,
           "fit_branches_reordered": None, "permutation_note": "", "match_problem": "", "estimate_change": None}
    try:
        report = prf.ritz_order_convergence(inputs.geometry(), stiffness, ((field.degree,) * 2, (degree,) * 2),
                                            max(columns) + 1)
    except prf.PlateForwardRefusal as refusal:
        out["match_problem"] = f"the Ritz modes do not match between degrees ({refusal.reason})"
        return out
    step = report.steps[0]
    out["relative_frequency_change"] = {o.record: float(step.relative_frequency_change[c]) for o, c in zip(fit, columns)}
    out["index_permutation"] = bool(step.index_permutation)
    clustered = {int(i) for cluster in best_solution.clusters for i in cluster}
    fine = rre._solve(inputs, degree, field.count, (UNIT_MPA, UNIT_MPA, UNIT_MPA * best["ratio"]))
    # the fixed branches in the refined basis: the coarse vectors embedded in it (the Ritz service's own nested-basis
    # embedding), recognised by the M-weighted MAC as in its convergence report
    embedded = prf._embed(best_solution, fine)
    cross = embedded[:, np.asarray(best_state["index"])].T @ fine.mass @ fine.coefficients
    mac = cross * cross
    fine_index = np.argmax(mac, axis=1)
    unmatched = [o.record for o in fit if mac[o.surrogate_rank - 1, fine_index[o.surrogate_rank - 1]] < rre.TRACKING_MINIMUM_MAC
                 and int(best_state["index"][o.surrogate_rank - 1]) not in clustered]
    moved_fit = [int(best_state["index"][o.surrogate_rank - 1]) for o in fit
                 if fine_index[o.surrogate_rank - 1] != int(best_state["index"][o.surrogate_rank - 1])]
    out["fit_branches_reordered"] = bool(moved_fit)
    out["permutation_note"] = ("" if not moved_fit else "the order of FIT branches changes only inside Ritz clusters of "
                               "equal frequencies, which changes no frequency" if set(moved_fit) <= clustered else
                               "the order of FIT branches changes between the degrees; they are followed by Ritz shape")
    if unmatched or len(set(fine_index[[o.surrogate_rank - 1 for o in fit]])) < len(fit):
        out["match_problem"] = ("FIT branch(es) of record(s) " + ", ".join(map(str, unmatched))
                                + " are not recognised in the refined basis" if unmatched else
                                "two FIT branches meet one mode of the refined basis")
        return out
    local = _Local(field, fine, fine_index, plate, degree, field.count)
    refit = _local_refit(local, observations, plate.thickness_mm, best, 2.0 * request.nu_step, 2.0 * request.ln_ratio_step)
    out["estimate_change"] = {"nu12": refit["nu"] - best["nu"], "ln_E": math.log(refit["E"] / best["E"]),
                              "ln_G12": math.log(refit["G12"] / best["G12"])}
    return out


def convergence_verdict(facts: Mapping) -> dict:
    """The numerical policy (provisional) applied to the convergence facts."""
    if facts["match_problem"]:
        return {"status": "NOT_CONVERGED", "reason": facts["match_problem"]}
    moved = facts["estimate_change"]
    worst = max(abs(moved["ln_E"]), abs(moved["ln_G12"]))
    if abs(moved["nu12"]) > CONVERGENCE_NU or worst > CONVERGENCE_LN:
        return {"status": "NOT_CONVERGED", "reason": (
            f"with degree {facts['degrees'][1]} nu12 moves by {moved['nu12']:+.4f} and ln E / ln G12 by {worst:.4f} "
            f"(numerical policy {CONVERGENCE_NU:g} / {CONVERGENCE_LN:g}); use a larger degree")}
    return {"status": "CONVERGED", "reason": ""}


def mode_checks(field: Field, observations, best: Mapping, best_state: Mapping, best_solution) -> dict:
    """At the best point: close Ritz modes (the comparator's own close-mode rule), Ritz clusters, branches whose rank
    has changed since the reference point (a permutation), and Ritz modes inside the measured band that no record is
    compared with (modes the measured set may have missed)."""
    E = best["E"]
    hz = np.asarray(best_solution.frequencies_hz, dtype=float) * math.sqrt(E / UNIT_MPA)
    close = rre._close_groups(hz)
    included = _included(observations)
    compared = {int(best_state["index"][o.surrogate_rank - 1]): o for o in included}
    groups = []
    for group in close:
        members = [compared[rank - 1].record for rank in group if rank - 1 in compared]
        groups.append({"ritz_ranks": group, "records": members})
    clustered = {int(i) for cluster in best_solution.clusters for i in cluster}
    permuted = [{"record": o.record, "fixed_rank": o.surrogate_rank, "rank_now": best["rank_now"][o.record],
                 "inside_a_cluster": best["rank_now"][o.record] - 1 in clustered}
                for o in included if best["rank_now"][o.record] != o.surrogate_rank]
    top_hz = max(hz[int(best_state["index"][o.surrogate_rank - 1])] for o in included)
    missing = [{"ritz_rank": k + 1, "predicted_hz": float(hz[k])} for k in range(hz.size)
               if hz[k] <= top_hz and k not in compared]
    return {"close_groups": groups, "ritz_clusters": [[int(i) + 1 for i in c] for c in best_solution.clusters],
            "permutations": permuted, "predicted_modes_without_a_record": missing,
            "fit_records_in_close_groups": sorted({r for g in groups for r in g["records"]
                                                   if any(o.record == r and o.role == rft.FIT for o in included)}),
            "statement": ("Close modes, rank changes and Ritz modes without a record are reported at the best point. A "
                          "Ritz mode inside the measured band with no record means either that the test missed it or that "
                          "the fixed correspondence is shifted; nothing here decides which.")}


def tuning_cross_check(plate: rre.Plate, observations, best: Mapping, best_state: Mapping, best_solution,
                       degree: int) -> dict:
    """The existing orthotropic estimation (``run_tuning``, E1 = E2, nu12 held at the best nu12) on the same fixed
    branches, from its own data-scaled start: does it reach the same E and G12? Its status is reported as it is."""
    inputs = _inputs(plate, best["nu"], best["ratio"])
    tracker = rre.BranchTracker(inputs, (UNIT_MPA, UNIT_MPA, UNIT_MPA * best["ratio"]), len(best_state["index"]), degree,
                                [o.surrogate_rank for o in observations if o.role == rft.FIT])
    start, index = best_solution, np.asarray(best_state["index"])

    def tracked(_surrogate, E1, E2, G12):
        solution = tracker.solve((E1, E2, G12))
        columns, _mac = tracker.assign(solution, start, index)
        frequencies = np.array(solution.frequencies_hz, dtype=float)
        frequencies[:columns.size] = np.asarray(solution.frequencies_hz, dtype=float)[columns]
        return frequencies

    try:
        result = rft.run_tuning(inputs, rft.TuningRequest(tuple(observations), rft.TIED, rft.DECLARED, degree=degree,
                                                          tracked_spectrum=tracked))
    except rft.TuningRefused as refusal:
        return {"status": "REFUSED", "reason": str(refusal)}
    E, G = result.fitted["E1"], result.fitted["G12"]
    return {"status": result.status, "nu12_held": best["nu"], "E": E, "G12": G,
            "relative_difference": {"E": E / best["E"] - 1.0, "G12": G / best["G12"] - 1.0},
            "fit_rms_ln": result.rms_fit_after, "practical_rank": result.practical_rank,
            "condition_number": result.condition_number, "reasons": list(result.reasons),
            "statement": ("The existing orthotropic estimation with E1 = E2 and nu12 held, started from its own data, on the "
                          "same fixed branches. Agreement checks the inner refit of the profile; it is not an independent "
                          "validation of the model.")}


# ---------------------------------------------------------------------------------------------- the result


def prior_comparison(prior, minima: Sequence[Mapping], span: Mapping, best: Mapping) -> Optional[dict]:
    """A declared material-specific prior compared with the result. It changed nothing."""
    if prior is None:
        return None
    low, high, source = float(prior[0]), float(prior[1]), str(prior[2])
    regions = span.get("regions") or []
    return {"nu12": [low, high], "source": source, "kind": "MATERIAL_SPECIFIC_PRIOR_NOT_USED_IN_THE_ESTIMATE",
            "best_inside": low <= best["nu"] <= high,
            "minima_inside": [m["nu"] for m in minima if low <= m["nu"] <= high],
            "diagnostic_range_overlaps": (any(r["nu12"][0] <= high and r["nu12"][1] >= low for r in regions)
                                          if regions else None),
            "statement": ("A declared prior is compared with the result only. It did not limit the profile, choose a "
                          "minimum or change the verdict; the mathematical bounds are -1 < nu12 < 1.")}


def frequency_rows(observations, best: Mapping) -> list:
    rows = []
    for o in sorted(observations, key=lambda item: item.record):
        if o.role == rft.EXCLUDED:
            rows.append({"record": o.record, "role": o.role, "rank": None, "exp_hz": o.hz, "model_hz": None,
                         "ln_after": None})
            continue
        ln = best["residual"][o.record]
        rows.append({"record": o.record, "role": o.role, "rank": o.surrogate_rank, "rank_now": best["rank_now"][o.record],
                     "exp_hz": o.hz, "model_hz": o.hz * math.exp(ln), "ln_after": ln,
                     "lowest_step_mac": best["lowest_step_mac"][o.record],
                     "branch": rre.LOST if o.surrogate_rank in best["lost_branches"] else rre.TRACKED})
    return rows


def presentation(block: Mapping) -> dict:
    """How the result may be shown (a research presentation rule; no governed criterion)."""
    quality, verdict = block["fit_quality"], block["nu_resolution"]["verdict"]
    reasons = []
    if quality.get("verdict") == rft.HIGH_MISFIT:
        reasons.append("High FIT misfit.")
    if quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES:
        reasons.append("HOLDOUT record(s) " + ", ".join(map(str, quality["holdout_records_off"])) + " are not predicted.")
    if quality.get("holdout_verdict") == rft.NO_HOLDOUT:
        reasons.append("No HOLDOUT record: nothing outside the fit was predicted.")
    if verdict == NU_NOT_RESOLVED:
        reasons.append("nu12 is not resolved: no unique nu12, E or G12 is reported; the effective bending stiffnesses and "
                       "the diagnostic ranges are.")
    reasons.append("The correspondence is a fixed rank hypothesis at the reference point; no measured shape was compared.")
    kind = "CONDITIONAL_RESEARCH_ESTIMATE" if verdict == NU_RESOLVED and not reasons[:-1] else "DIAGNOSTIC_ONLY"
    return {"kind": kind, "reasons": reasons}


def plate_inputs_document(plate: rre.Plate) -> dict:
    """The entered plate inputs of this route. The nu12 and reference fields of a plate declaration are not inputs
    here (nu12 is estimated, the reference is the numerical reference of the request) and are not saved."""
    found = {"length_mm": plate.length_mm, "width_mm": plate.width_mm, "thickness_mm": plate.thickness_mm,
             "mass_g": plate.mass_g, "categories": list(plate.categories[:4]), "inputs_source": plate.inputs_source}
    return found if plate.thickness_shape is None else {**found, "thickness_shape": plate.thickness_shape.identity()}


def plate_from_inputs(document: Mapping) -> rre.Plate:
    return rre.Plate(document["length_mm"], document["width_mm"], document["thickness_mm"], document["mass_g"], 0.0,
                     categories=tuple(document["categories"]) + (rre.DECLARED,),
                     inputs_source=document["inputs_source"],
                     thickness_shape=shape_from_document(document.get("thickness_shape")))


def request_document(request: ProfileRequest) -> dict:
    return {"reference_nu": request.reference_nu, "reference_ratio": request.reference_ratio, "degree": request.degree,
            "frequency_sd_ln": request.frequency_sd_ln,
            "input_sd": None if request.input_sd is None else dict(request.input_sd),
            "nu_prior": None if request.nu_prior is None else list(request.nu_prior),
            "nu_step": request.nu_step, "ln_ratio_step": request.ln_ratio_step, "tracking_check": request.tracking_check}


def _observations(assignments) -> tuple:
    return tuple(rft.Observation(int(record), float(hz), role, rank) for record, role, rank, hz in assignments)


def numerical_policies(request: Mapping) -> list:
    """Every numerical setting of the result with its status: this service's own (provisional) and the existing levels
    it uses."""
    own = [("nu12 grid range", [NU_LOW, NU_HIGH]), ("G12 / E grid range", [RATIO_LOW, RATIO_HIGH]),
           ("nu12 grid step (requested)", request["nu_step"]), ("ln G12/E grid step (requested)", request["ln_ratio_step"]),
           ("convergence: largest nu12 change", CONVERGENCE_NU), ("convergence: largest ln E, ln G12 change", CONVERGENCE_LN),
           ("convergence: added Ritz degrees", CONVERGENCE_DEGREES),
           ("residual interval: factor over the Ritz discretization", DISCRETIZATION_FACTOR),
           ("length and width sensitivity step", SENSITIVITY_STEP), ("interval end: interior checks", CROSSING_CHECKS),
           ("minimum refinement: largest number of re-centred brackets", REFINEMENT_RECENTRES),
           ("second tracking path", request["tracking_check"]), ("minimum FIT records", MINIMUM_FIT)]
    existing = [("diagnostic level (MISFIT_RMS)", rft.MISFIT_RMS), ("practical rank ratio", rft.PRACTICAL_RANK_RATIO),
                ("condition limit", rft.CONDITION_LIMIT), ("branch tracking MAC", rre.TRACKING_MINIMUM_MAC)]
    return ([{"name": name, "value": value, "status": PROVISIONAL} for name, value in own]
            + [{"name": name, "value": value, "status": EXISTING_LEVEL} for name, value in existing])


def parameter_kinds(block: Mapping, constants: Optional[Mapping]) -> dict:
    """The three kinds of number in the result, kept apart."""
    request, plate = block["request"], block["plate"]
    return {
        "numerical_reference": {
            "kind": "NUMERICAL_REFERENCE_NOT_A_MATERIAL_VALUE", "nu12": request["reference_nu"],
            "G12_over_E": request["reference_ratio"], "ritz_degree": request["degree"],
            "meaning": ("where the fixed ranks name the Ritz modes and the size of the Ritz basis; numerical choices, not "
                        "material values, and not a starting guess of the estimate (the whole range is searched)")},
        "entered_inputs": {"kind": "ENTERED_PLATE_INPUTS", **{k: plate[k] for k in ("length_mm", "width_mm",
                                                                                       "thickness_mm", "mass_g")},
                           "categories": dict(zip(("length", "width", "thickness", "mass"), plate["categories"])),
                           "source": plate["inputs_source"]},
        "model_assumptions": {"kind": "DECLARED_MODEL_ASSUMPTIONS_NOT_VERIFIED", "items": list(ASSUMPTIONS)},
        "material_prior": {"kind": "MATERIAL_SPECIFIC_PRIOR_NOT_USED_IN_THE_ESTIMATE", "declared": request["nu_prior"]},
        "estimated": {"kind": "ESTIMATED_CONDITIONAL" if constants is not None else "NOT_REPORTED",
                      "engineering_constants": constants,
                      "bending_stiffness": {k: block["best"][k] for k in ("D11", "D22", "D12", "D66", "H")},
                      "meaning": ("estimated from the FIT frequencies under the model; conditional on the entered inputs, "
                                  "the fixed correspondence and the assumptions")},
    }


def _strict(value):
    """Non-finite numbers become None: the result is strict JSON."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _strict(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_strict(v) for v in value]
    return value


def _document(value):
    return _strict(rre._plain(value))


# the saved facts of a calculation; everything else is computed from them every time
EVIDENCE_KEYS = ("schema", "label", "plate", "assignments", "request", "search", "tracking", "solves", "profile", "minima",
                 "inadmissible_minima", "best", "jacobian", "convergence_facts", "interval_evidence", "sensitivity_rows",
                 "mode_checks", "tuning_cross_check")
DERIVED_KEYS = ("identifiability", "convergence", "nu_resolution", "statistics", "sensitivity", "rows", "fit_quality",
                "bending_stiffness", "engineering_constants", "bounds", "parameter_kinds", "numerical_policies",
                "presentation", "correspondence", "assumptions", "validity")


def complete(block: Mapping) -> dict:
    """The parts that follow from the saved facts: the identifiability, the convergence status, the resolution of nu12,
    the statistical judgements, the sensitivity summary, the frequency rows and their assessment, the reported
    constants and the presentation. Computed every time, also when a file is opened; never read from a file."""
    out = {key: block[key] for key in EVIDENCE_KEYS}
    request = out["request"]
    observations = _observations(out["assignments"])
    fit_count = sum(o.role == rft.FIT for o in observations)
    best, minima, rejected, points = out["best"], out["minima"], out["inadmissible_minima"], out["profile"]
    ident = identifiability(out["jacobian"])
    converged = {**out["convergence_facts"], **convergence_verdict(out["convergence_facts"])}
    resolved = resolution(minima, rejected, points, ident, converged)
    changes = list((converged.get("relative_frequency_change") or {}).values())
    stats = judge_statistics(out["interval_evidence"], best, ident, resolved["verdict"], fit_count,
                             request["frequency_sd_ln"], max(map(abs, changes)) if changes else None, points, minima)
    rows = frequency_rows(observations, best)
    constants = ({"E1 = E2": best["E"], "G12": best["G12"], "nu12": best["nu"]} if resolved["verdict"] == NU_RESOLVED
                 else None)
    out.update({
        "identifiability": ident,
        "convergence": converged,
        "nu_resolution": resolved,
        "statistics": stats,
        "sensitivity": sensitivity_summary(out["sensitivity_rows"], ident, request["input_sd"], request["frequency_sd_ln"]),
        "rows": rows,
        "fit_quality": rft.assess_fit_quality(rows),
        "bending_stiffness": {"best": {k: best[k] for k in ("D11", "D22", "D12", "D66", "H")}, "unit": "N m",
                              "statement": ("Effective bending stiffnesses: fixed by the frequencies and the surface mass "
                                            "(mass / plan area); they do not depend on the entered thickness. Over the "
                                            "diagnostic range of nu12 they vary as the range shows.")},
        "engineering_constants": {"best": constants, "unit": "MPa",
                                  "statement": ("Conditional engineering constants: D through the entered thickness "
                                                "(E, G12 ~ h^-3 with the mass held) and the homogeneous-plate relations; "
                                                "reported as numbers only when nu12 is resolved.")},
        "bounds": {"mathematical": {k: list(v) for k, v in MATHEMATICAL_BOUNDS.items()},
                   "mathematical_reason": ("positive-definite in-plane compliance of an orthotropic sheet with E1 = E2: "
                                           "E > 0, G12 > 0, 1 - nu12^2 > 0; null: no bound on that side"),
                   "numerical": {"nu12": [*out["search"]["nu12"]["searched"], out["search"]["nu12"]["actual_step"]],
                                 "G12_over_E": list(out["search"]["G12_over_E"]["searched"]),
                                 "ln_ratio_step": out["search"]["ln_G12_over_E"]["actual_step"]},
                   "prior": prior_comparison(request["nu_prior"], minima, resolved["diagnostic_range"], best)},
        "numerical_policies": numerical_policies(request),
        "correspondence": {"kind": rre.RANK_HYPOTHESIS, "statement": (
            "Each record is compared with the Ritz mode that has its fixed rank at the reference point, followed by Ritz "
            "shape over (nu12, G12/E). UNVERIFIED: no measured shape was compared.")},
        "assumptions": list(ASSUMPTIONS), "validity": VALIDITY_TEXT,
    })
    if constants is None:
        out["engineering_constants"]["not_reported_because"] = resolved["reasons"]
    out["parameter_kinds"] = parameter_kinds(out, constants)
    out["presentation"] = presentation(out)
    return _document(out)


def run_profile(request: ProfileRequest, cancel=None, progress=None) -> Optional[dict]:
    """The result block, or None when cancelled. Every refusal is raised before anything is solved."""
    check_request(request)
    observations = tuple(request.observations)
    plate = request.plate
    included = _included(observations)
    top = max(o.surrogate_rank for o in included)
    nu_grid, ln_grid = grids(request)
    fit_ranks = [o.surrogate_rank for o in included if o.role == rft.FIT]

    def field_of(order: str) -> Field:
        return Field(plate, request.reference_nu, request.reference_ratio, top, request.degree, fit_ranks, nu_grid,
                     ln_grid, cancel, progress, order)

    try:
        field = field_of(PATHS[0])
        field.build()
        check = None
        if request.tracking_check:
            other = field_of(PATHS[1])
            other.solves = field.solves
            other.build()
            check = field.compare(other)
            field.solves = other.solves
            del other
        costs = cost_grid(field, observations, plate.thickness_mm)
        if not np.isfinite(costs).any():
            raise rre.EstimationRefused(rre.MODEL_REFUSED, "No grid node has a finite FIT residual: there is no profile.")
        points = profile(field, observations, plate.thickness_mm, costs)
        minima, rejected = local_minima(field, observations, plate.thickness_mm, costs)
        best = (minima or rejected)[0]
        best_state = best["state"]
        best_solution = field.solution_at(best_state)
        evidence = jacobian(best_solution, best_state, best, observations)
        facts = convergence_facts(field, plate, observations, best, best_state, best_solution, request)
        ln_step = float(field.ln_grid[1] - field.ln_grid[0])

        def refit(nu: float, ln_hint: float) -> dict:
            return _refine_ratio(field, observations, plate.thickness_mm, nu, ln_hint, ln_step)

        intervals = interval_evidence(points, _slim(best), len(fit_ranks), request.frequency_sd_ln, refit,
                                      [_slim(m) for m in minima])
        rows = input_sensitivity(field, plate, observations, best, best_state, best_solution, request)
        checks = mode_checks(field, observations, best, best_state, best_solution)
        cross = tuning_cross_check(plate, observations, best, best_state, best_solution, request.degree)
    except _Cancelled:
        return None
    block = {
        "schema": SCHEMA, "label": LABEL, "plate": plate_inputs_document(plate),
        "assignments": [[o.record, o.role, None if o.role == rft.EXCLUDED else o.surrogate_rank, o.hz]
                        for o in sorted(observations, key=lambda item: item.record)],
        "request": request_document(request), "search": search_record(request), "tracking": field.summary(check),
        "solves": field.solves, "profile": points, "minima": [_slim(m) for m in minima],
        "inadmissible_minima": [_slim(m) for m in rejected], "best": _slim(best), "jacobian": evidence,
        "convergence_facts": facts, "interval_evidence": intervals, "sensitivity_rows": rows, "mode_checks": checks,
        "tuning_cross_check": cross,
    }
    return complete(_document(block))


# ---------------------------------------------------------------------------------------------- saved results


def export_document(block: Mapping) -> dict:
    """The document to save: strict JSON (``json.dumps(..., allow_nan=False)`` succeeds)."""
    document = {"schema": SCHEMA, "label": LABEL, EXPORT_KEY: dict(block),
                "statement": ("Conditional research result of an orthotropic Kirchhoff-Ritz plate with E1 = E2 and an "
                              "unknown nu12. Not a material property, not a production identification. " + LABEL)}
    json.dumps(document, allow_nan=False)
    return document


def _need(condition: bool, text: str) -> None:
    if not condition:
        raise _Damaged(text)


def _close(a: float, b: float, relative: float = 1.0e-9, absolute: float = 1.0e-15) -> bool:
    return abs(a - b) <= absolute + relative * max(abs(a), abs(b))


def _finite_everywhere(value, path: str = "") -> None:
    if isinstance(value, bool) or value is None or isinstance(value, (str, int)):
        return
    if isinstance(value, float):
        _need(math.isfinite(value), f"a number that is not finite at {path or 'the top'}")
        return
    if isinstance(value, dict):
        for k, v in value.items():
            _finite_everywhere(v, f"{path}/{k}")
        return
    if isinstance(value, list):
        for k, v in enumerate(value):
            _finite_everywhere(v, f"{path}/{k}")
        return
    raise _Damaged(f"an unexpected kind of value at {path}")


POINT_KEYS = ("nu", "ln_ratio", "ratio", "E", "G12", "cost", "fit_rms_ln", "holdout_rms_ln", "residual", "rank_now",
              "lowest_step_mac", "lost_branches", "lost_fit_records", "admissible", "inadmissible_because", "D11", "D22",
              "D12", "D66", "H")
MINIMUM_KEYS = POINT_KEYS + ("boundary", "grid_node", "next_to_inadmissible", "refinement")


def _check_point(point, keys, observations, thickness: float, search: Mapping, what: str) -> None:
    _need(isinstance(point, dict), f"{what} is not a record")
    _need(set(point) == set(keys), f"{what} does not have the expected fields")
    for key in ("nu", "ln_ratio", "ratio", "E", "G12", "cost", "fit_rms_ln", "D11", "D22", "D12", "D66", "H"):
        _need(_number(point[key]), f"{what}: {key} is not a number")
    fit = [o.record for o in observations if o.role == rft.FIT]
    included = [o.record for o in _included(observations)]
    low, high = search["nu12"]["searched"]
    ln_low, ln_high = search["ln_G12_over_E"]["searched"]
    _need(low - 1.0e-9 <= point["nu"] <= high + 1.0e-9, f"{what}: nu12 outside the searched range")
    _need(ln_low - 1.0e-9 <= point["ln_ratio"] <= ln_high + 1.0e-9, f"{what}: G12 / E outside the searched range")
    _need(point["E"] > 0.0 and point["cost"] >= 0.0, f"{what}: not admissible numbers")
    _need(_close(point["ratio"], math.exp(point["ln_ratio"])) and _close(point["G12"], point["E"] * point["ratio"]),
          f"{what}: G12, E and G12 / E disagree")
    residual = point["residual"]
    _need(isinstance(residual, dict) and sorted(residual) == sorted(included)
          and all(_number(v) for v in residual.values()), f"{what}: the residuals are not one number per record")
    values = [residual[r] for r in fit]
    _need(abs(sum(values)) <= 1.0e-9, f"{what}: the FIT residuals of the closed-form E do not average to zero")
    _need(_close(point["cost"], sum(v * v for v in values), 1.0e-9, 1.0e-18), f"{what}: the cost is not the residuals'")
    _need(_close(point["fit_rms_ln"], math.sqrt(point["cost"] / len(fit)), 1.0e-9, 1.0e-15), f"{what}: the FIT RMS "
          "is not the residuals'")
    holdout = [residual[o.record] for o in observations if o.role == rft.HOLDOUT]
    if holdout:
        _need(_number(point["holdout_rms_ln"]) and _close(point["holdout_rms_ln"],
                                                          math.sqrt(sum(v * v for v in holdout) / len(holdout))),
              f"{what}: the HOLDOUT RMS is not the residuals'")
    else:
        _need(point["holdout_rms_ln"] is None, f"{what}: a HOLDOUT RMS without HOLDOUT records")
    for key, value in bending(point["E"], point["G12"], point["nu"], thickness).items():
        _need(_close(point[key], value), f"{what}: {key} does not follow from E, G12, nu12 and the thickness")
    for key in ("rank_now", "lowest_step_mac"):
        _need(isinstance(point[key], dict) and sorted(point[key]) == sorted(included), f"{what}: {key} is not per record")
    _need(isinstance(point["lost_branches"], list) and all(isinstance(v, int) for v in point["lost_branches"]),
          f"{what}: the lost branches are not ranks")
    ranks = {o.record: o.surrogate_rank for o in _included(observations)}
    _need(point["lost_fit_records"] == sorted(r for r in fit if ranks[r] in point["lost_branches"]),
          f"{what}: the lost FIT records do not follow from the lost branches")
    because = point["inadmissible_because"]
    _need(isinstance(because, list) and set(because) <= {LOST_BRANCH, PATH_DISAGREES}
          and (LOST_BRANCH in because) == bool(point["lost_fit_records"]), f"{what}: the inadmissibility is not explained")
    _need(point["admissible"] is (not because), f"{what}: admissible contradicts its reasons")
    if "boundary" in keys:
        _need(isinstance(point["boundary"], list) and set(point["boundary"]) <= {"NU12_LOWER", "NU12_UPPER",
                                                                                "RATIO_LOWER", "RATIO_UPPER"},
              f"{what}: unknown boundary flags")
        _need(isinstance(point["next_to_inadmissible"], bool), f"{what}: next_to_inadmissible is not a flag")
        refinement = point["refinement"]
        _need(isinstance(refinement, dict) and set(refinement) == {"recentred", "settled"}
              and isinstance(refinement["recentred"], int) and isinstance(refinement["settled"], bool),
              f"{what}: the refinement record is damaged")


def _check_interval(interval, limit: float, best: Mapping, search: Mapping, points: Sequence[Mapping], what: str) -> None:
    _need(isinstance(interval, dict), f"{what} is not a record")
    for key in ("nu12", "open", "stopped_at_inadmissible", "crossings", "verified", "other_regions_within", "limit_cost"):
        _need(key in interval, f"{what}: {key} missing")
    _need(_number(interval["limit_cost"]) and _close(interval["limit_cost"], limit, 1.0e-12, 1.0e-18),
          f"{what}: its level does not follow from the best cost and the SD")
    if interval["nu12"] is None:
        return
    low, high = interval["nu12"]
    _need(_number(low) and _number(high) and low <= best["nu"] + 1.0e-12 and best["nu"] - 1.0e-12 <= high,
          f"{what}: it does not contain the best nu12")
    s_low, s_high = search["nu12"]["searched"]
    _need(s_low - 1.0e-9 <= low and high <= s_high + 1.0e-9, f"{what}: it leaves the searched range")
    for p in points:  # the interval is one region: every profile point between its ends is evidence within the level
        if low + CROSSING_XTOL < p["nu"] < high - CROSSING_XTOL and abs(p["nu"] - best["nu"]) > CROSSING_XTOL:
            _need(p["admissible"] and p["cost"] <= limit, f"{what}: it crosses the profile point at nu12 = {p['nu']:.4f}, "
                  "which is inadmissible or above the level")
    _need(interval.get("crossing_admissibility", ADMISSIBILITY_CHECKED) in (ADMISSIBILITY_CHECKED,
                                                                           ADMISSIBILITY_NOT_REPORTED),
          f"{what}: unknown admissibility record")
    for crossing in interval["crossings"]:
        _need(isinstance(crossing, dict) and crossing.get("side") in ("lower", "upper")
              and isinstance(crossing.get("verified"), bool), f"{what}: a crossing is damaged")
        _need("not_evidence" not in crossing or not crossing["verified"],
              f"{what}: a crossing is verified through a refit that is no evidence")
        a, b = crossing["bracket"]
        end = low if crossing["side"] == "lower" else high
        _need(min(a, b) - 1.0e-12 <= end <= max(a, b) + 1.0e-12, f"{what}: an end lies outside its bracket")
    _need(interval["verified"] is (bool(interval["crossings"]) and all(c["verified"] for c in interval["crossings"])
                                   and not interval["open"] and not interval["stopped_at_inadmissible"]),
          f"{what}: verified contradicts its crossings")


def block_from_export(document: Mapping) -> dict:
    """The block of a saved document. The saved facts (the profile, the minima, the Jacobian, the convergence facts,
    the intervals, the sensitivity rows, the mode checks) are checked against the schema and against each other; the
    verdicts and everything else are computed again from them. A file that fails a check is refused."""
    if not isinstance(document, Mapping) or document.get("schema") != SCHEMA or document.get("label") != LABEL:
        raise rft.TuningRefused("The file is not an orthotropic nu12 profile of this version; it is not opened.")
    _need_keys = {"schema", "label", EXPORT_KEY, "statement"}
    if set(document) != _need_keys:
        raise rft.TuningRefused("The file has unexpected or missing parts; it is not opened.")
    saved = document[EXPORT_KEY]
    if not isinstance(saved, Mapping) or saved.get("schema") != SCHEMA or saved.get("label") != LABEL:
        raise rft.TuningRefused("The file holds an orthotropic nu12 part of another version; it is not opened.")
    missing = [key for key in EVIDENCE_KEYS if key not in saved]
    if missing:
        raise rft.TuningRefused(f"The orthotropic nu12 part is incomplete: {', '.join(missing)} missing.")
    unknown = sorted(set(saved) - set(EVIDENCE_KEYS) - set(DERIVED_KEYS))
    if unknown:
        raise rft.TuningRefused(f"The orthotropic nu12 part has unknown fields: {', '.join(map(str, unknown))}.")
    block = rft.restore_record_keys(json.loads(json.dumps({key: saved[key] for key in EVIDENCE_KEYS})))
    try:
        _finite_everywhere(block)
        plate_doc = block["plate"]
        _need(isinstance(plate_doc, dict) and set(plate_doc) - {"thickness_shape"} == {"length_mm", "width_mm", "thickness_mm", "mass_g",
                                                                 "categories", "inputs_source"},
              "the plate inputs do not have the expected fields")
        plate = plate_from_inputs(plate_doc)
        req = block["request"]
        _need(isinstance(req, dict) and set(req) == {"reference_nu", "reference_ratio", "degree", "frequency_sd_ln",
                                                     "input_sd", "nu_prior", "nu_step", "ln_ratio_step",
                                                     "tracking_check"}, "the request does not have the expected fields")
        for record in block["assignments"]:
            _need(isinstance(record, list) and len(record) == 4 and isinstance(record[0], int)
                  and record[1] in (rft.FIT, rft.HOLDOUT, rft.EXCLUDED) and _number(record[3]) and record[3] > 0.0,
                  "an assignment is damaged")
        observations = _observations(block["assignments"])
        request = ProfileRequest(plate, observations, req["reference_nu"], req["reference_ratio"], req["degree"],
                                 req["frequency_sd_ln"], req["input_sd"],
                                 None if req["nu_prior"] is None else tuple(req["nu_prior"]), req["nu_step"],
                                 req["ln_ratio_step"], req["tracking_check"])
        try:
            check_request(request)
        except rre.EstimationRefused as refusal:
            raise _Damaged(f"the saved request is not admissible ({refusal})") from None
        _need(block["search"] == _document(search_record(request)), "the searched grid does not follow from the request")
        thickness, search = plate.thickness_mm, block["search"]
        nu_grid, _ln = grids(request)
        points = block["profile"]
        _need(isinstance(points, list) and len(points) == nu_grid.size, "the profile does not have one point per nu12")
        for k, (point, nu) in enumerate(zip(points, nu_grid)):
            _check_point(point, POINT_KEYS, observations, thickness, search, f"profile point {k + 1}")
            _need(_close(point["nu"], float(nu), 0.0, 1.0e-12), f"profile point {k + 1} is not at its grid nu12")
        minima, rejected = block["minima"], block["inadmissible_minima"]
        _need(isinstance(minima, list) and isinstance(rejected, list) and (minima or rejected), "no minimum is saved")
        for k, item in enumerate(minima):
            _check_point(item, MINIMUM_KEYS, observations, thickness, search, f"minimum {k + 1}")
            _need(item["admissible"], f"minimum {k + 1} is listed as admissible but is not")
        for k, item in enumerate(rejected):
            _check_point(item, MINIMUM_KEYS, observations, thickness, search, f"inadmissible minimum {k + 1}")
            _need(not item["admissible"], f"inadmissible minimum {k + 1} is admissible")
        for items in (minima, rejected):
            _need([m["cost"] for m in items] == sorted(m["cost"] for m in items), "the minima are not sorted by cost")
        best = block["best"]
        _need(best == (minima or rejected)[0], "the reported best point is not the lowest minimum")
        if best["admissible"]:
            lowest = min((p["cost"] for p in points if p["admissible"]), default=math.inf)
            _need(lowest >= best["cost"] * (1.0 - 1.0e-9) - 1.0e-15,
                  "an admissible point of the saved profile lies below the best minimum")
        jac = block["jacobian"]
        fit = [o.record for o in observations if o.role == rft.FIT]
        _need(isinstance(jac, dict) and set(jac) == {"records", "J", "energy_fractions", "J_bending",
                                                     "records_in_clusters"} and jac["records"] == fit,
              "the Jacobian is not one row per FIT record")
        for key, width in (("J", 3), ("energy_fractions", 4), ("J_bending", 3)):
            _need(isinstance(jac[key], list) and len(jac[key]) == len(fit)
                  and all(isinstance(r, list) and len(r) == width and all(v is None or _number(v) for v in r)
                          for r in jac[key]), f"the {key} rows are damaged")
        facts = block["convergence_facts"]
        _need(isinstance(facts, dict) and set(facts) == {"degrees", "relative_frequency_change", "index_permutation",
                                                         "fit_branches_reordered", "permutation_note", "match_problem",
                                                         "estimate_change"}
              and facts["degrees"] == [request.degree, request.degree + CONVERGENCE_DEGREES]
              and isinstance(facts["match_problem"], str), "the convergence facts are damaged")
        if not facts["match_problem"]:
            moved = facts["estimate_change"]
            _need(isinstance(moved, dict) and set(moved) == {"nu12", "ln_E", "ln_G12"}
                  and all(_number(v) for v in moved.values()), "the convergence estimate change is damaged")
        limits = _limits(best["cost"], len(fit), request.frequency_sd_ln)
        intervals = block["interval_evidence"]
        _need(isinstance(intervals, dict) and set(intervals) == {"declared_sd", "residual_sd"},
              "the interval evidence is damaged")
        for kind in ("declared_sd", "residual_sd"):
            _need((intervals[kind] is None) == (kind not in limits), f"the {kind} interval does not match the request")
            if intervals[kind] is not None:
                _check_interval(intervals[kind], limits[kind], best, search, points, f"the {kind} interval")
        rows = block["sensitivity_rows"]
        _need(isinstance(rows, list) and [r.get("input") for r in rows] == ["thickness", "mass", "length", "width"],
              "the sensitivity rows are damaged")
        for row, exact in zip(rows[:2], EXACT_ROWS):
            _need(row == exact, f"the exact {row['input']} row was changed")
        for row in rows[2:]:
            _need(row.get("status") in ("ASSESSED", "NOT_ASSESSED") and isinstance(row.get("method"), str),
                  f"the {row['input']} row is damaged")
            if row["status"] == "ASSESSED":
                _need(isinstance(row["values"], dict) and set(row["values"]) == set(SENSITIVITY_QUANTITIES)
                      and all(_number(v) for v in row["values"].values()), f"the {row['input']} values are damaged")
            else:
                _need(row["values"] is None and str(row.get("reason") or "").strip(),
                      f"the {row['input']} row is not assessed but gives no reason")
        checks = block["mode_checks"]
        _need(isinstance(checks, dict) and {"close_groups", "ritz_clusters", "permutations",
                                            "predicted_modes_without_a_record"} <= set(checks),
              "the mode checks are damaged")
        _need(isinstance(block["tuning_cross_check"], dict) and "status" in block["tuning_cross_check"],
              "the cross-check is damaged")
        tracking = block["tracking"]
        _need(isinstance(tracking, dict) and isinstance(tracking.get("inadmissible_nodes"), int)
              and (tracking.get("second_path") is not None) == request.tracking_check, "the tracking record is damaged")
        _need(isinstance(block["solves"], int) and block["solves"] > 0, "the solve count is damaged")
        return complete(block)
    except rft.TuningRefused:
        raise
    except (_Damaged, KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise rft.TuningRefused(f"The orthotropic nu12 part is damaged ({type(error).__name__}: {error}).") from None


__all__ = ["ASSUMPTIONS", "DERIVED_KEYS", "DIAGNOSTIC_KIND", "EVIDENCE_KEYS", "EXPORT_KEY", "Field", "LABEL",
           "LOST_BRANCH", "MATHEMATICAL_BOUNDS", "NU_NOT_RESOLVED", "NU_RESOLVED", "PATHS", "PATH_DISAGREES",
           "PROVISIONAL", "ProfileRequest", "SCHEMA", "STATISTICAL_KIND", "bending", "block_from_export", "check_request",
           "complete", "diagnostic_range", "evaluate", "export_document", "grids", "identifiability", "interval_evidence",
           "judge_statistics", "local_minima", "profile", "profile_regions", "regions_text", "request_problems",
           "resolution", "run_profile", "search_record", "statistics"]
