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
function of (nu, ln r) only. It is computed on a grid over the WHOLE numerical range of both, every local minimum of the
grid is kept and refined in its own bracket (nested bounded one-dimensional searches), and the profile over nu is the
refit of E and G12 at every nu of the grid. HOLDOUT records are evaluated at every point and take no part in any choice.

Bounds. The constitutive (mathematical) bounds of this material class are E > 0, G12 > 0 and -1 < nu12 < 1 (the in-plane
compliance is positive definite: 1 - nu12 nu21 = 1 - nu12^2 > 0 for E1 = E2; unlike the isotropic solid there is no
upper bound 0.5, because G12 is independent). The grid covers a numerical range inside them. A material-specific prior
(for example the range a woven fabric is known to have) is a different thing: it may be declared, it is compared with
the result, and it never changes the profile, the minima or the verdict.

Every result is conditional on the declared plate, the fixed correspondence and the model. It is not a material
property, not a validated estimate and not a production identification.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import math
from typing import Mapping, Optional, Sequence

import numpy as np
from scipy.optimize import brentq, minimize_scalar
from scipy.stats import chi2, f as f_distribution

from services import plate_ritz_forward as prf
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft

SCHEMA = "orthotropic-nu-profile/1"
LABEL = ("ORTHOTROPIC_PLATE_NU12_PROFILE_RESEARCH_RESULT — KIRCHHOFF_RITZ — E1_EQ_E2 — AXES_ALONG_THE_EDGES_DECLARED — "
         "CONDITIONAL_ON_THE_ENTERED_PLATE — NOT_A_MATERIAL_PROPERTY — NOT_PRODUCTION_AUTO_ID")
NU_RESOLVED, NU_NOT_RESOLVED = "NU12_RESOLVED_CONDITIONAL", "NU12_NOT_RESOLVED"
UNIT_MPA = rft.REFERENCE_MPA  # the modulus at which the spectrum is solved; every frequency scales from it exactly

# The constitutive bounds (open intervals): what any admissible plate of this class satisfies. Not a prior.
MATHEMATICAL_BOUNDS = {"E": (0.0, math.inf), "G12": (0.0, math.inf), "nu12": (-1.0, 1.0)}
# The numerical range of the grid, inside the bounds: short of nu12 = +/-1, where D11 D22 - D12^2 -> 0, and a G12 / E
# range wide enough for any fibre plate and its +/-45 layups. A numerical range, not a prior.
NU_LOW, NU_HIGH, NU_STEP = -0.95, 0.95, 0.025
RATIO_LOW, RATIO_HIGH, LN_RATIO_STEP = 1.0e-3, 10.0, 0.1
# Numerical policy of this service (not a scientific threshold): how far the estimate may move when the Ritz basis is
# refined by four degrees before the basis is reported as too small for it.
CONVERGENCE_NU = 5.0e-3
CONVERGENCE_LN = 2.0e-3
CONVERGENCE_DEGREES = 4
# Numerical policy: residuals not larger than this multiple of the Ritz discretization change are numerical, not scatter
DISCRETIZATION_FACTOR = 10.0
SENSITIVITY_STEP = 0.01  # the relative change of the length or the width for the numerical sensitivities
CONFIDENCE = 0.95
MINIMUM_FIT = 4  # three unknowns and one record to spare
PARAMETERS = ("ln_E", "ln_G12", "nu12")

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


# ---------------------------------------------------------------------------------------------- the request


@dataclass(frozen=True)
class ProfileRequest:
    """What the user gives. ``plate``: length, width, thickness and mass with their categories and source (its nu12 and
    reference fields are not read). ``reference_nu`` and ``reference_ratio`` (G12 / E): the numerical reference at
    which the fixed ranks name the Ritz modes; not material values. ``frequency_sd_ln``: an optional declared standard
    uncertainty of every measured ln f (for example 0.002). ``input_sd``: optional relative standard uncertainties of
    "length", "width", "thickness" and "mass". ``nu_prior``: an optional material-specific (low, high, source)."""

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
    for name, value in (request.input_sd or {}).items():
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


class Field:
    """The Ritz spectrum at the unit modulus over (nu12, ln r), with the fixed branches followed by Ritz shape.

    Place ``rank - 1`` of a branch vector holds the branch that had that rank at the reference point. The grid is
    reached from the reference in steps of at most one grid spacing (first along ln r at the reference row, then along
    nu12 in every column); a branch not recognised at the Ritz service's tracking level on some step is marked lost
    from there on. Only the branch frequencies, the mode index and the lowest step MAC of every grid node are kept."""

    def __init__(self, plate: rre.Plate, reference_nu: float, reference_ratio: float, top_rank: int, degree: int,
                 fit_ranks: Sequence[int], nu_grid: Sequence[float], ln_ratio_grid: Sequence[float], cancel=None,
                 progress=None):
        self.plate, self.degree = plate, int(degree)
        self.reference_point = (float(reference_nu), math.log(float(reference_ratio)))
        inputs = _inputs(plate, reference_nu, reference_ratio)
        self.tracker = rre.BranchTracker(inputs, (UNIT_MPA, UNIT_MPA, UNIT_MPA * reference_ratio), top_rank, degree,
                                         fit_ranks)
        self.top, self.count = self.tracker.top, self.tracker.count
        self.nu_grid, self.ln_grid = np.asarray(nu_grid, dtype=float), np.asarray(ln_ratio_grid, dtype=float)
        shape = (self.nu_grid.size, self.ln_grid.size, self.top)
        self.hz, self.index, self.lowest = np.full(shape, np.nan), np.zeros(shape, dtype=int), np.ones(shape)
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

    def build(self) -> None:
        reference = self.tracker.reference
        nu0, ln0 = self.reference_point
        i0 = int(np.argmin(np.abs(self.nu_grid - nu0)))
        j0 = int(np.argmin(np.abs(self.ln_grid - ln0)))
        solution = self.solve(self.nu_grid[i0], self.ln_grid[j0])
        index, mac = _assign(self.tracker, solution, reference, np.arange(self.top))
        start = (solution, index, np.minimum(np.ones(self.top), mac))
        self._store(i0, j0, *start)
        row = {j0: start}
        for direction in (1, -1):  # along ln r at the reference row
            solution, index, lowest = start
            j = j0 + direction
            while 0 <= j < self.ln_grid.size:
                following = self.solve(self.nu_grid[i0], self.ln_grid[j])
                index, mac = _assign(self.tracker, following, solution, index)
                solution, lowest = following, np.minimum(lowest, mac)
                row[j] = (solution, index, lowest)
                self._store(i0, j, solution, index, lowest)
                j += direction
        for j, begin in row.items():  # along nu in every column
            for direction in (1, -1):
                solution, index, lowest = begin
                i = i0 + direction
                while 0 <= i < self.nu_grid.size:
                    following = self.solve(self.nu_grid[i], self.ln_grid[j])
                    index, mac = _assign(self.tracker, following, solution, index)
                    solution, lowest = following, np.minimum(lowest, mac)
                    self._store(i, j, solution, index, lowest)
                    i += direction

    def _node_solution(self, i: int, j: int):
        key = (i, j)
        if key not in self._cache:
            if len(self._cache) > 16:
                self._cache.clear()
            self._cache[key] = self.solve(self.nu_grid[i], self.ln_grid[j])
        return self._cache[key]

    def at(self, nu: float, ln_ratio: float) -> dict:
        """The branches at any point of the range: from the nearest grid node in one step (at most half a spacing)."""
        i = int(np.argmin(np.abs(self.nu_grid - nu)))
        j = int(np.argmin(np.abs(self.ln_grid - ln_ratio)))
        if abs(self.nu_grid[i] - nu) < 1.0e-12 and abs(self.ln_grid[j] - ln_ratio) < 1.0e-12:
            solution, index, lowest = None, self.index[i, j], self.lowest[i, j]
            hz = self.hz[i, j]
        else:
            node = self._node_solution(i, j)
            solution = self.solve(nu, ln_ratio)
            index, mac = _assign(self.tracker, solution, node, self.index[i, j])
            lowest = np.minimum(self.lowest[i, j], mac)
            hz = np.asarray(solution.frequencies_hz, dtype=float)[index]
        return {"nu": float(nu), "ln_ratio": float(ln_ratio), "branch_hz": hz, "index": index, "lowest": lowest,
                "solution": solution, "lost": [int(r) + 1 for r in np.flatnonzero(lowest < rre.TRACKING_MINIMUM_MAC)]}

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
    out = {"nu": nu, "ln_ratio": state["ln_ratio"], "ratio": ratio, "E": E, "G12": E * ratio,
           "cost": float(fit_values @ fit_values), "fit_rms_ln": float(np.sqrt(np.mean(fit_values ** 2))),
           "holdout_rms_ln": (float(np.sqrt(np.mean([residual[o.record] ** 2 for o in holdout]))) if holdout else None),
           "residual": residual,
           "rank_now": {o.record: int(state["index"][o.surrogate_rank - 1]) + 1 for o in _included(observations)},
           "lowest_step_mac": {o.record: float(state["lowest"][o.surrogate_rank - 1]) for o in _included(observations)},
           "lost_branches": list(state["lost"]),
           "lost_fit_records": sorted(o.record for o in fit if o.surrogate_rank in state["lost"])}
    out.update(bending(E, E * ratio, nu, thickness_mm))
    return out


def _slim(point: Mapping) -> dict:
    return {key: value for key, value in point.items() if key not in ("solution", "state")}


# ---------------------------------------------------------------------------------------------- the profile


def grids(request: ProfileRequest) -> tuple:
    nu = np.round(np.arange(NU_LOW, NU_HIGH + 0.5 * request.nu_step, request.nu_step), 10)
    nu = nu[nu <= NU_HIGH + 1.0e-12]
    low, high = math.log(RATIO_LOW), math.log(RATIO_HIGH)
    ln = np.arange(low, high + 0.5 * request.ln_ratio_step, request.ln_ratio_step)
    return nu, ln[ln <= high + 1.0e-12]


def cost_grid(field: Field, observations, thickness_mm: float) -> np.ndarray:
    costs = np.empty(field.hz.shape[:2])
    for i, nu in enumerate(field.nu_grid):
        for j, ln in enumerate(field.ln_grid):
            state = {"nu": nu, "ln_ratio": ln, "branch_hz": field.hz[i, j], "index": field.index[i, j],
                     "lowest": field.lowest[i, j], "lost": []}
            costs[i, j] = evaluate(state, observations, thickness_mm)["cost"]
    return costs


def _refine_ratio(field: Field, observations, thickness_mm: float, nu: float, ln_center: float, half: float) -> dict:
    low, high = max(field.ln_grid[0], ln_center - half), min(field.ln_grid[-1], ln_center + half)

    def cost(ln: float) -> float:
        return evaluate(field.at(nu, float(ln)), observations, thickness_mm)["cost"]

    found = minimize_scalar(cost, bounds=(low, high), method="bounded", options={"xatol": 1.0e-6})
    state = field.at(nu, float(found.x))
    return {**evaluate(state, observations, thickness_mm), "state": state}


def profile(field: Field, observations, thickness_mm: float, costs: np.ndarray) -> list:
    """The refit of E and G12 at every nu of the grid: the lowest grid ratio of the row, refined between its two
    neighbours at that nu."""
    out = []
    for i, nu in enumerate(field.nu_grid):
        j = int(np.argmin(costs[i]))
        point = _refine_ratio(field, observations, thickness_mm, float(nu), float(field.ln_grid[j]),
                              float(field.ln_grid[1] - field.ln_grid[0]))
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


def local_minima(field: Field, observations, thickness_mm: float, costs: np.ndarray) -> list:
    """Every local minimum of the (nu, ln r) grid, refined in its own bracket of one spacing each way by nested bounded
    one-dimensional searches (the ratio at each nu, then nu). A minimum that ends at an end of the range is a BOUNDARY
    solution. Sorted by FIT cost; HOLDOUT plays no part."""
    nu_step = float(field.nu_grid[1] - field.nu_grid[0])
    ln_step = float(field.ln_grid[1] - field.ln_grid[0])
    out = []
    for i, j in _grid_minima(costs):
        nu_low = max(field.nu_grid[0], field.nu_grid[i] - nu_step)
        nu_high = min(field.nu_grid[-1], field.nu_grid[i] + nu_step)
        ln_center = float(field.ln_grid[j])

        def inner(nu: float) -> dict:
            return _refine_ratio(field, observations, thickness_mm, float(nu), ln_center, ln_step)

        found = minimize_scalar(lambda nu: inner(nu)["cost"], bounds=(nu_low, nu_high), method="bounded",
                                options={"xatol": 1.0e-6})
        best = inner(float(found.x))
        for edge in (nu_low, nu_high):  # a bounded search never lands on its ends: look at them
            if edge in (field.nu_grid[0], field.nu_grid[-1]):
                candidate = inner(float(edge))
                if candidate["cost"] < best["cost"]:
                    best = candidate
        boundary = []
        if abs(best["nu"] - field.nu_grid[0]) < 1.0e-4:
            boundary.append("NU12_LOWER")
        if abs(best["nu"] - field.nu_grid[-1]) < 1.0e-4:
            boundary.append("NU12_UPPER")
        if abs(best["ln_ratio"] - field.ln_grid[0]) < 1.0e-4:
            boundary.append("RATIO_LOWER")
        if abs(best["ln_ratio"] - field.ln_grid[-1]) < 1.0e-4:
            boundary.append("RATIO_UPPER")
        if any(abs(best["nu"] - m["nu"]) < 1.0e-3 and abs(best["ln_ratio"] - m["ln_ratio"]) < 1.0e-3 for m in out):
            continue
        out.append({**best, "boundary": boundary, "grid_node": [int(i), int(j)]})
    return sorted(out, key=lambda item: item["cost"])


# ---------------------------------------------------------------------------------------------- sensitivities


def jacobian(solution, state: Mapping, point: Mapping, observations) -> dict:
    """d ln f / d (ln E, ln G12, nu12) of every FIT record at a point, from the analytic Ritz sensitivities. A branch in
    a cluster of the Ritz service takes the cluster's basis-invariant derivative (it is reported)."""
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
                rows.append([math.nan] * 3)
                energy.append([math.nan] * 4)
                mixed.append([math.nan] * 3)
                continue
        g11, g22, g12, g66 = (float(v) for v in g)
        rows.append([p.D11 * g11 + p.D22 * g22 + p.D12 * g12, p.D66 * g66, (g11 + g22) * d_D11_d_nu + g12 * d_D12_d_nu])
        energy.append([2.0 * p.D11 * g11, 2.0 * p.D22 * g22, 2.0 * p.D12 * g12, 2.0 * p.D66 * g66])
        mixed.append([p.D11 * g11 + p.D22 * (g22 + p.u * g12), p.D66 * g66, p.D22 * g12])
    return {"records": [o.record for o in fit], "J": np.array(rows), "energy_fractions": np.array(energy),
            "J_bending": np.array(mixed), "records_in_clusters": in_cluster}


def identifiability(jac: Mapping, point: Mapping) -> dict:
    """The SVD of the FIT Jacobian in (ln E, ln G12, nu12) and the tuning service's own rank and condition rules. The
    columns are relative for E and G12 and absolute for nu12 (a dimensionless number whose admissible range is 2 wide)."""
    J = jac["J"]
    finite = bool(np.all(np.isfinite(J)))
    out = {"parameters": list(PARAMETERS), "J": J.tolist(), "records": jac["records"],
           "energy_fractions": {"names": list(prf.ENERGY_FRACTION_NAMES), "rows": jac["energy_fractions"].tolist()},
           "J_bending": {"names": ["ln D11 (= ln D22, u held)", "ln D66", "u = D12 / D22"], "rows": jac["J_bending"].tolist()},
           "records_in_clusters": jac["records_in_clusters"], "finite": finite,
           "column_sum_E_G": [float(r[0] + r[1]) for r in J.tolist()] if finite else None,
           "scale_note": ("d ln f / d ln E + d ln f / d ln G12 = 0.5 for every mode: all frequencies go as the square root "
                          "of a common stiffness factor. The frequencies see ln E and ln G12 separately only through how "
                          "differently the modes load D11 and D66, and nu12 only through how they load D12.")}
    if not finite:
        out.update(practical_rank=None, condition_number=None, singular_values=None, correlation=None)
        return out
    U, s, Vt = np.linalg.svd(J, full_matrices=False)
    rank = int(np.sum(s > rft.PRACTICAL_RANK_RATIO * s[0])) if s.size else 0
    condition = float(s[0] / s[-1]) if s.size and s[-1] > 0 else math.inf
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


def diagnostic_range(points: Sequence[Mapping], level: float) -> dict:
    within = [p for p in points if p["fit_rms_ln"] <= level]
    if not within:
        return {"level_fit_rms_ln": level, "nu12": None, "touches": [], "meaning": "no grid nu fits within the level"}
    nus = [p["nu"] for p in within]
    touches = [name for name, edge, value in (("lower", points[0]["nu"], min(nus)), ("upper", points[-1]["nu"], max(nus)))
               if abs(value - edge) < 1.0e-9]
    out = {"level_fit_rms_ln": level, "nu12": [min(nus), max(nus)], "touches": touches,
           "contiguous": len(within) == round((max(nus) - min(nus)) / (points[1]["nu"] - points[0]["nu"])) + 1,
           "meaning": ("the nu12 of the profile whose refitted FIT RMS stays within the tuning service's diagnostic level: "
                       "what the FIT frequencies do not tell apart at that level. A diagnostic range, NOT a confidence "
                       "interval.")}
    for key in ("E", "G12", "D11", "D12", "D66", "H"):
        out[key] = [min(p[key] for p in within), max(p[key] for p in within)]
    return out


def resolution(minima: Sequence[Mapping], points: Sequence[Mapping], ident: Mapping, convergence: Mapping) -> dict:
    """Whether a unique nu12 may be reported, from the FIT records alone and with existing levels only."""
    best = minima[0]
    level = max(rft.MISFIT_RMS, best["fit_rms_ln"])
    competing = [m for m in minima[1:] if m["fit_rms_ln"] <= level]
    span = diagnostic_range(points, level)
    reasons = []
    if best["fit_rms_ln"] > rft.MISFIT_RMS:
        reasons.append(f"The best FIT residual RMS {best['fit_rms_ln']:.2%} (ln f) is above the diagnostic level "
                       f"{rft.MISFIT_RMS:.0%}: this model and correspondence do not reproduce the FIT frequencies, so no "
                       "nu12 of it means anything.")
    if best["boundary"]:
        reasons.append("The lowest FIT residual lies at an end of the numerical range (" + ", ".join(best["boundary"])
                       + "): a boundary solution, not a minimum.")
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
    if len(span["touches"]) == 2:
        reasons.append(f"At the diagnostic level ({level:.1%} FIT RMS) the FIT records fit over the WHOLE range of nu12.")
    if best["lost_fit_records"]:
        reasons.append("FIT record(s) " + ", ".join(map(str, best["lost_fit_records"])) + " are compared with a branch that "
                       "was not followed from the reference point.")
    if convergence.get("status") == "NOT_CONVERGED":
        reasons.append("The estimate moves when the Ritz basis is refined: " + convergence["reason"])
    notes = []
    if len(span["touches"]) == 1:
        notes.append(f"At the diagnostic level the FIT records do not exclude the {span['touches'][0]} end of the range.")
    if span.get("nu12") is not None and not span.get("contiguous", True):
        notes.append("The nu12 within the diagnostic level do not form one interval: other basins fit nearly as well.")
    if ident.get("records_in_clusters"):
        notes.append("FIT record(s) " + ", ".join(map(str, ident["records_in_clusters"])) + " lie in a Ritz mode cluster; "
                     "their derivative is the cluster's basis-invariant one.")
    return {"verdict": NU_NOT_RESOLVED if reasons else NU_RESOLVED, "reasons": reasons, "notes": notes,
            "competing": [_summary(m) for m in competing], "diagnostic_range": span}


def _summary(point: Mapping) -> dict:
    return {k: point[k] for k in ("nu", "ratio", "E", "G12", "D11", "D12", "D66", "H", "fit_rms_ln", "holdout_rms_ln",
                                  "boundary", "cost")}


# ---------------------------------------------------------------------------------------------- statistics


def _interval(points: Sequence[Mapping], limit: float, refit=None) -> dict:
    """The nu12 where the profile cost stays at or below ``limit``: the connected set around the best grid point, each
    end found between its two grid points by a root search on the refitted profile (``refit(nu, ln_ratio_hint)`` gives
    the cost with E and G12 refitted at that nu), or by linear interpolation without one. ``open`` names an end of the
    range the set reaches."""
    nus = np.array([p["nu"] for p in points])
    cost = np.array([p["cost"] for p in points])
    inside = cost <= limit
    if not inside.any():
        return {"nu12": None, "open": []}
    k = int(np.argmin(cost))
    lo = hi = k
    while lo > 0 and inside[lo - 1]:
        lo -= 1
    while hi < len(nus) - 1 and inside[hi + 1]:
        hi += 1

    def cross(a: int, b: int) -> float:
        if refit is not None:
            hint = points[a]["ln_ratio"]
            try:
                return float(brentq(lambda nu: refit(float(nu), hint) - limit, nus[a], nus[b], xtol=1.0e-7))
            except ValueError:
                pass
        if cost[b] == cost[a]:
            return float(nus[a])
        return float(nus[a] + (limit - cost[a]) * (nus[b] - nus[a]) / (cost[b] - cost[a]))

    low = float(nus[0]) if lo == 0 else cross(lo, lo - 1)
    high = float(nus[-1]) if hi == len(nus) - 1 else cross(hi, hi + 1)
    others = bool(np.any(inside[:lo]) or np.any(inside[hi + 1:]))
    return {"nu12": [low, high], "open": [name for name, flag in (("lower", lo == 0), ("upper", hi == len(nus) - 1)) if flag],
            "other_regions_within": others}


def statistics(points: Sequence[Mapping], best: Mapping, ident: Mapping, verdict: str, fit_count: int,
               frequency_sd_ln: Optional[float], refit=None, discretization: Optional[float] = None) -> dict:
    """Statistical statements, kept apart from the diagnostic range. Two kinds, each with the conditions under which it
    holds: with a DECLARED standard uncertainty of ln f, the profile-likelihood interval {nu: cost - cost_min <=
    sd^2 chi2_1(95 %)} and the linearized SDs; without one, the residual-based form with the F distribution. Every
    interval is marked justified only when nu12 is resolved, the minimum is interior, the interval is closed inside the
    range, and (declared SD) the residuals agree with the declared SD."""
    dof = fit_count - 3
    out = {"confidence": CONFIDENCE, "dof": dof, "statement": STATISTICS_TEXT, "declared_sd": None, "residual_sd": None}
    J = np.asarray(ident.get("J"), dtype=float)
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

    def conditions(interval: dict) -> list:
        why = []
        if verdict != NU_RESOLVED:
            why.append("nu12 is not resolved")
        if best["boundary"]:
            why.append("the minimum is at an end of the range")
        if interval["nu12"] is None or interval["open"]:
            why.append("the interval reaches an end of the numerical range (" + ", ".join(interval.get("open", [])) + ")")
        if interval.get("other_regions_within"):
            why.append("other regions of nu12 lie within the same level")
        return why

    if frequency_sd_ln is not None:
        sd = float(frequency_sd_ln)
        scaled = best["cost"] / (sd * sd)
        consistent = dof < 1 or scaled <= float(chi2.ppf(0.99, dof))
        limit = best["cost"] + sd * sd * float(chi2.ppf(CONFIDENCE, 1))
        interval = _interval(points, limit, refit)
        why = conditions(interval)
        if not consistent:
            why.append(f"the FIT residuals are larger than the declared SD allows (sum of squares / sd^2 = {scaled:.3g} "
                       f"above the 99 % point {float(chi2.ppf(0.99, dof)):.3g} of chi2 with {dof} dof): the model or the "
                       "correspondence does not account for them")
        out["declared_sd"] = {"sd_ln": sd, "method": "profile likelihood, declared SD, chi2 with 1 dof",
                              "residual_consistency": {"sum_of_squares_over_sd2": scaled, "dof": dof,
                                                       "consistent": consistent},
                              "interval": interval, "justified": not why, "not_justified_because": why, **linear(sd)}
    if dof >= 1 and best["cost"] > 0.0:
        s2 = best["cost"] / dof
        limit = best["cost"] * (1.0 + float(f_distribution.ppf(CONFIDENCE, 1, dof)) / dof)
        interval = _interval(points, limit, refit)
        why = conditions(interval)
        if dof < 3:
            why.append(f"only {dof} degree(s) of freedom: the residual SD is itself very uncertain")
        if discretization is not None and best["fit_rms_ln"] <= DISCRETIZATION_FACTOR * discretization:
            why.append(f"the FIT residual RMS {best['fit_rms_ln']:.2e} is not above {DISCRETIZATION_FACTOR:g} x the Ritz "
                       f"discretization change {discretization:.2e}: the residuals are numerical, not measurement scatter")
        out["residual_sd"] = {"sd_ln": math.sqrt(s2), "method": "profile likelihood, SD from the FIT residuals, F(1, dof)",
                              "interval": interval, "justified": not why, "not_justified_because": why,
                              **linear(math.sqrt(s2))}
    elif dof >= 1:
        out["residual_sd"] = {"justified": False, "not_justified_because": [
            "the FIT residuals are zero (exact data): a residual-based interval would be a point and says nothing"]}
    return out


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


def input_sensitivity(field: Field, plate: rre.Plate, observations, best: Mapping, best_state: Mapping,
                      best_solution, ident: Mapping, request: ProfileRequest) -> dict:
    """d(quantity) / d ln(input) at the best point: thickness and mass exactly (the frequencies fix D / surface mass and
    do not see h or m otherwise), length and width by the same identification near the best point on a plate changed by
    -/+ 1 %, with the branches recognised by Ritz shape. Quantities: nu12 (absolute), ln E, ln G12, ln D11, ln D66, H
    (relative). The frequency rows: the change of the estimates for a unit change of ln f of each FIT record."""
    names = ("nu12", "ln_E", "ln_G12", "ln_D11", "ln_D66", "ln_H")
    rows = [{"input": "thickness", "method": "exact", "status": "ASSESSED",
             "values": {"nu12": 0.0, "ln_E": -3.0, "ln_G12": -3.0, "ln_D11": 0.0, "ln_D66": 0.0, "ln_H": 0.0}},
            {"input": "mass", "method": "exact", "status": "ASSESSED",
             "values": {"nu12": 0.0, "ln_E": 1.0, "ln_G12": 1.0, "ln_D11": 1.0, "ln_D66": 1.0, "ln_H": 1.0}}]
    nu_half = 2.0 * request.nu_step
    ln_half = 2.0 * request.ln_ratio_step
    for name, attribute in (("length", "length_mm"), ("width", "width_mm")):
        if best["boundary"]:
            rows.append({"input": name, "method": "numerical", "status": "NOT_ASSESSED", "values": None, "reason": (
                "the best point lies at an end of the range (" + ", ".join(best["boundary"]) + "); an estimate held at "
                "a bound cannot show how an input moves it")})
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
    frequency = None
    if ident.get("practical_rank") == 3:
        J = np.asarray(ident["J"], dtype=float)
        influence = np.linalg.solve(J.T @ J, J.T)  # d p / d ln f_measured, p = (ln E, ln G12, nu12)
        frequency = {"records": ident["records"], "parameters": list(PARAMETERS), "d_parameter_d_ln_f": influence.tolist(),
                     "meaning": ("the change of ln E, ln G12 and nu12 for a unit change of ln f of one FIT record, the "
                                 "others held (linearized at the best point)")}
    combined = None
    if request.input_sd or request.frequency_sd_ln is not None:
        combined = {}
        for quantity in names:
            variance, parts = 0.0, {}
            for row in rows:
                sd = (request.input_sd or {}).get(row["input"])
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
        if request.frequency_sd_ln is not None and frequency is not None:
            cov = request.frequency_sd_ln ** 2 * np.linalg.inv(np.asarray(ident["J"]).T @ np.asarray(ident["J"]))
            for k, quantity in enumerate(("ln_E", "ln_G12", "nu12")):
                combined[quantity]["sd_frequencies"] = float(math.sqrt(cov[k, k]))
        combined["meaning"] = ("linear propagation of the declared standard uncertainties, each input on its own; "
                               "conditional on the model and the correspondence")
    return {"rows": rows, "frequency": frequency, "combined": combined, "quantities": list(names)}


# ---------------------------------------------------------------------------------------------- numerical checks


def convergence(field: Field, plate: rre.Plate, observations, best: Mapping, best_state: Mapping, best_solution,
                request: ProfileRequest) -> dict:
    """The best point solved again with the Ritz basis refined by four degrees: the change of the FIT branch
    frequencies (``ritz_order_convergence``) and of the estimate after the same local identification there."""
    degree = field.degree + CONVERGENCE_DEGREES
    fit = [o for o in observations if o.role == rft.FIT]
    columns = [int(best_state["index"][o.surrogate_rank - 1]) for o in fit]
    inputs = _inputs(plate, best["nu"], best["ratio"])
    stiffness = rft.bending_stiffness(UNIT_MPA, UNIT_MPA, best["nu"], UNIT_MPA * best["ratio"], plate.thickness_mm)
    try:
        report = prf.ritz_order_convergence(inputs.geometry(), stiffness, ((field.degree,) * 2, (degree,) * 2),
                                            max(columns) + 1)
    except prf.PlateForwardRefusal as refusal:
        return {"status": "NOT_CONVERGED", "reason": f"the Ritz modes do not match between degrees ({refusal.reason})",
                "degrees": [field.degree, degree]}
    step = report.steps[0]
    change = {o.record: float(step.relative_frequency_change[c]) for o, c in zip(fit, columns)}
    clustered = {int(i) for cluster in best_solution.clusters for i in cluster}
    out = {"degrees": [field.degree, degree], "relative_frequency_change": change,
           "index_permutation": bool(step.index_permutation)}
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
        out.update(status="NOT_CONVERGED", reason=("FIT branch(es) of record(s) " + ", ".join(map(str, unmatched))
                                                   + " are not recognised in the refined basis" if unmatched else
                                                   "two FIT branches meet one mode of the refined basis"))
        return out
    local = _Local(field, fine, fine_index, plate, degree, field.count)
    refit = _local_refit(local, observations, plate.thickness_mm, best, 2.0 * request.nu_step, 2.0 * request.ln_ratio_step)
    moved = {"nu12": refit["nu"] - best["nu"], "ln_E": math.log(refit["E"] / best["E"]),
             "ln_G12": math.log(refit["G12"] / best["G12"])}
    out["estimate_change"] = moved
    worst = max(abs(moved["ln_E"]), abs(moved["ln_G12"]))
    if abs(moved["nu12"]) > CONVERGENCE_NU or worst > CONVERGENCE_LN:
        out.update(status="NOT_CONVERGED", reason=(
            f"with degree {degree} nu12 moves by {moved['nu12']:+.4f} and ln E / ln G12 by {worst:.4f} (numerical policy "
            f"{CONVERGENCE_NU:g} / {CONVERGENCE_LN:g}); use a larger degree"))
    else:
        out.update(status="CONVERGED", reason="")
    return out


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


def prior_comparison(prior, minima: Sequence[Mapping], span: Mapping) -> Optional[dict]:
    """A declared material-specific prior compared with the result. It changed nothing."""
    if prior is None:
        return None
    low, high, source = float(prior[0]), float(prior[1]), str(prior[2])
    best = minima[0]["nu"]
    rng = span.get("nu12")
    return {"nu12": [low, high], "source": source, "kind": "MATERIAL_SPECIFIC_PRIOR_NOT_USED_IN_THE_ESTIMATE",
            "best_inside": low <= best <= high,
            "minima_inside": [m["nu"] for m in minima if low <= m["nu"] <= high],
            "diagnostic_range_overlaps": None if rng is None else bool(rng[0] <= high and rng[1] >= low),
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


def run_profile(request: ProfileRequest, cancel=None, progress=None) -> Optional[dict]:
    """The result block, or None when cancelled. Every refusal is raised before anything is solved."""
    check_request(request)
    observations = tuple(request.observations)
    plate = request.plate
    included = _included(observations)
    top = max(o.surrogate_rank for o in included)
    nu_grid, ln_grid = grids(request)
    field = Field(plate, request.reference_nu, request.reference_ratio, top, request.degree,
                  [o.surrogate_rank for o in included if o.role == rft.FIT], nu_grid, ln_grid, cancel, progress)
    try:
        field.build()
        costs = cost_grid(field, observations, plate.thickness_mm)
        points = profile(field, observations, plate.thickness_mm, costs)
        minima = local_minima(field, observations, plate.thickness_mm, costs)
        best = minima[0]
        best_state = best["state"]
        best_solution = field.solution_at(best_state)
        ident = identifiability(jacobian(best_solution, best_state, best, observations), best)
        converged = convergence(field, plate, observations, best, best_state, best_solution, request)
        resolved = resolution(minima, points, ident, converged)
        ln_step = float(field.ln_grid[1] - field.ln_grid[0])

        def refit(nu: float, ln_hint: float) -> float:
            return _refine_ratio(field, observations, plate.thickness_mm, nu, ln_hint, ln_step)["cost"]

        changes = list((converged.get("relative_frequency_change") or {}).values())
        stats = statistics(points, best, ident, resolved["verdict"], sum(o.role == rft.FIT for o in observations),
                           request.frequency_sd_ln, refit, max(map(abs, changes)) if changes else None)
        sensitivity = input_sensitivity(field, plate, observations, best, best_state, best_solution, ident, request)
        checks = mode_checks(field, observations, best, best_state, best_solution)
        cross = tuning_cross_check(plate, observations, best, best_state, best_solution, request.degree)
    except _Cancelled:
        return None
    rows = frequency_rows(observations, best)
    block = {
        "schema": SCHEMA, "label": LABEL, "plate": rre.plate_document(plate),
        "assignments": [[o.record, o.role, None if o.role == rft.EXCLUDED else o.surrogate_rank, o.hz]
                        for o in sorted(observations, key=lambda item: item.record)],
        "reference": {"nu12": request.reference_nu, "G12_over_E": request.reference_ratio,
                      "meaning": "where the fixed ranks name the Ritz modes; a numerical reference, not material values"},
        "degree": request.degree,
        "bounds": {"mathematical": {k: list(v) for k, v in MATHEMATICAL_BOUNDS.items()},
                   "mathematical_reason": ("positive-definite in-plane compliance of an orthotropic sheet with E1 = E2: "
                                           "E > 0, G12 > 0, 1 - nu12^2 > 0"),
                   "numerical": {"nu12": [float(nu_grid[0]), float(nu_grid[-1]), request.nu_step],
                                 "G12_over_E": [RATIO_LOW, RATIO_HIGH], "ln_ratio_step": request.ln_ratio_step},
                   "prior": prior_comparison(request.nu_prior, minima, resolved["diagnostic_range"])},
        "solves": field.solves,
        "profile": points,
        "minima": [_slim(m) for m in minima],
        "best": _slim(best),
        "identifiability": ident,
        "nu_resolution": resolved,
        "statistics": stats,
        "sensitivity": sensitivity,
        "convergence": converged,
        "mode_checks": checks,
        "tuning_cross_check": cross,
        "rows": rows,
        "fit_quality": rft.assess_fit_quality(rows),
        "bending_stiffness": {"best": {k: best[k] for k in ("D11", "D22", "D12", "D66", "H")},
                              "unit": "N m",
                              "statement": ("Effective bending stiffnesses: fixed by the frequencies and the surface mass "
                                            "(mass / plan area); they do not depend on the entered thickness. Over the "
                                            "diagnostic range of nu12 they vary as the range shows.")},
        "engineering_constants": {"best": {"E1 = E2": best["E"], "G12": best["G12"], "nu12": best["nu"]}, "unit": "MPa",
                                  "statement": ("Conditional engineering constants: D through the entered thickness "
                                                "(E, G12 ~ h^-3 with the mass held) and the homogeneous-plate relations; "
                                                "reported as numbers only when nu12 is resolved.")},
        "correspondence": {"kind": rre.RANK_HYPOTHESIS, "statement": (
            "Each record is compared with the Ritz mode that has its fixed rank at the reference point, followed by Ritz "
            "shape over (nu12, G12/E). UNVERIFIED: no measured shape was compared.")},
        "assumptions": list(ASSUMPTIONS), "validity": VALIDITY_TEXT,
    }
    block["presentation"] = presentation(block)
    if resolved["verdict"] != NU_RESOLVED:
        block["engineering_constants"]["best"] = None
        block["engineering_constants"]["not_reported_because"] = resolved["reasons"]
    return rre._plain(block)
