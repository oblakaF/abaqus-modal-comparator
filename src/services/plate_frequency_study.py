"""PLATE-FREQUENCY-01: the frequency-first research study of ONE rectangular plate (no Qt, no Abaqus; RESEARCH_ONLY).

    plate (length, width, thickness, mass or density, boundary conditions, material model)
      + measured natural frequencies (curve-fitted records of a UNV / UFF file, by the existing importer)
      + the user's declaration: which reference mode each record is, and FIT or HOLDOUT
      → reference frequencies, sensitivities, rank and identifiability → a bounded estimate of the elastic constants

The reference model is ANALYTICAL: a thin (Kirchhoff) rectangular plate of constant thickness by the Rayleigh–Ritz
method (Legendre polynomials times the edge factors of the declared boundary conditions: F free, S simply supported,
C clamped, one letter per edge x = 0, x = L, y = 0, y = W). Its stiffness is exactly affine in the bending
stiffnesses,

    K = D11 (Kxx + Kyy) + D12 Kxy + D66 Kss,      M = (mass per area) · M0,

so it is given to the existing Stage-A services as a ``StageAAffineBasis`` and nothing is solved twice:

- the eigenproblem: ``matrix_model_service.solve_generalized_eigenproblem``;
- the sensitivities ∂ ln f / ∂ ln p: ``sensitivity_service.compute_stage_a_sensitivity`` (analytic, with its own
  central-difference check);
- rank, condition, sd and projections: ``practical_identifiability`` (rcond 1e-3, rank deficiency is a hard block);
- the estimate: ``identification_step.run_bounded_lm`` (no second optimiser), with every evaluation a solve of the
  reference model and the declared modes followed by their shape (model-to-model MAC ≥ 0.90, else a refusal).

Material models (the Poisson ratio and the density are FIXED inputs, never fitted):

- ISOTROPIC: one parameter E;            D11 = E h³ / 12 (1 − ν²), D12 = ν D11, D66 = E h³ / 24 (1 + ν);
- BALANCED_ORTHOTROPIC: E1 = E2 = E_in_plane and G12;  D11 = E h³ / 12 (1 − ν12²), D12 = ν12 D11, D66 = G12 h³ / 12.

What is never done here: a mode is never identified from a frequency (the nearest reference frequency is shown as
FREQUENCY_PROXIMITY_ONLY and is not a pair); no record is excluded by the program (EXP1 included); an FRF peak is not
a fitted mode; a boundary condition without a compatible reference (an elastic suspension, point supports) is
refused; a rank-deficient or ambiguous declaration gives no estimate.

A PHYSICAL estimate stays BLOCKED exactly as the offline fit of the single-plate workbench
(``generic_plate_workbench.PHYSICAL_DECISION_NOT_VERIFIABLE``): measured records are imported and diagnosed
(frequencies, sensitivities, rank), the estimate runs on SYNTHETIC observations only. Every result is a
NUMERICAL_RESEARCH_CANDIDATE / NOT_A_RELEASE_VALUE / NOT_A_MATERIAL_PROPERTY; ``release_material_values`` always
refuses (M8 GATE NOT_MET, D-077 NO_GLOBAL_PARAMETER_VALUE, production Auto-ID BLOCKED).
"""

from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from datetime import datetime
import hashlib
import io
import json
import math
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import numpy as np
from numpy.polynomial import Polynomial, legendre
from scipy import linalg as dense_linalg
from scipy import sparse

from . import generic_plate_offline_study as off
from . import generic_plate_workbench as wb
from . import practical_identifiability as pi
from .branch_tracker import BranchTrackingRefusal, RefusalKind
from .identification_clusters import BRANCH_MINIMUM_MAC, TriggerRow, cluster_triggers
from .identification_step import LMSettings, StepError, parameter_bounds, run_bounded_lm
from .matrix_model_service import (AbaqusDof, MatrixModelError, StageAAffineBasis, StageAMatrixParameters,
                                   solve_generalized_eigenproblem)
from .sensitivity_service import (ScalarModeSensitivityRefusal, StageASensitivityCoordinate,
                                  compute_stage_a_sensitivity)

SCHEMA = "amc/plate-frequency-study/v1"
ISOTROPIC, ORTHOTROPIC = "ISOTROPIC", "BALANCED_ORTHOTROPIC"
MODELS = (ISOTROPIC, ORTHOTROPIC)
PARAMETERS = {ISOTROPIC: ("E",), ORTHOTROPIC: ("E_in_plane", "G12")}
MODEL_TEXT = {ISOTROPIC: "isotropic: E fitted; Poisson ratio and density fixed",
              ORTHOTROPIC: "balanced orthotropic: E1 = E2 = E_in_plane and G12 fitted; ν12 and density fixed"}
EDGES = {"F": 0, "S": 1, "C": 2}  # the power of the edge factor: free, simply supported, clamped
EDGE_TEXT = {"F": "free", "S": "simply supported", "C": "clamped"}
EDGE_NAMES = ("x = 0", "x = L", "y = 0", "y = W")
FIT, HOLDOUT, UNASSIGNED = "FIT", "HOLDOUT", "UNASSIGNED"
ROLES = (FIT, HOLDOUT, UNASSIGNED)
PHYSICAL, SYNTHETIC_DEMO = wb.PHYSICAL, wb.SYNTHETIC_DEMO
RESULT_LABELS = ("NUMERICAL_RESEARCH_CANDIDATE", "NOT_A_RELEASE_VALUE", "NOT_A_MATERIAL_PROPERTY", "RESEARCH_ONLY",
                 "FREQUENCY_ONLY — no mode shape is compared")
PROXIMITY_ONLY = wb.PROXIMITY_ONLY
DEGREE, MIN_DEGREE, MAX_DEGREE = 12, 8, 14  # Ritz functions per axis
REDUCED = 64  # coordinates given to the existing eigen-solver (its exact dense path)
STOP_FRACTION = 1.0e-3  # the step at which the bounded LM stops, in local sd (explicit; the reference is cheap)
MAX_ROUNDS = 6  # rebuilds of the reduced basis at the new point of the estimate
HEADROOM = 4  # reference modes solved above the highest declared one (the sensitivity service's guard included)
THIN_LIMIT = 0.05  # thickness / shorter side: the usual limit of the thin-plate theory; beyond it the study is refused
SIGMA_DEFAULT = 0.003  # ln f; Σ_setup 0.3 % PROVISIONAL (the project's value until a repeat protocol)
SIGMA_PROVENANCE = "Σ_setup 0.3 % PROVISIONAL (no repeat protocol); Σ_meas NOT_AVAILABLE"
INCONSISTENT_SIGMA = 3.0  # a residual beyond 3 σ is reported as inconsistent with the declared σ (a diagnostic)
PHYSICAL_FIT_BLOCKED = ("PHYSICAL_FREQUENCY_FIT_BLOCKED: the records are measured ones. " +
                        wb.PHYSICAL_DECISION_NOT_VERIFIABLE)
PHYSICAL_REQUIREMENTS = (
    "An owner decision that opens a physical frequency fit (it is blocked now, as the physical offline fit).",
    "The identity of every measured mode by its shape: an accepted registration of the scan on this plate and "
    "admissible pairs from the verified comparator (a frequency alone never names a mode).",
    "Boundary conditions that the reference represents: a free plate on soft suspension needs the evidence that the "
    "suspension does not move the fitted frequencies; any other support needs its own verified model.",
    "Measured geometry and mass with their uncertainties: thickness from 9+ points (SPEC v1.1 §5); the estimate "
    "scales as E ∝ m L⁴ / h³ at a fixed aspect ratio, so 1 % in h is 3 % in E and cannot be seen in the residuals.",
    "An independent Poisson ratio (it is fixed, not fitted) and, for a laminate, traceable material axes; "
    "E1 ≠ E2 is outside this study.",
    "Measured frequency uncertainties (Σ_meas) and a repeat protocol for Σ_setup instead of the provisional 0.3 %.",
    "A check of the thin homogeneous plate model for this specimen (thickness ratio, transverse shear, lay-up "
    "through the thickness): bending constants of a laminate are effective values, not ply properties.",
    "HOLDOUT records declared before the fit, and an FE cross-check of the reference for the final geometry.",
)


class StudyRefused(ValueError):
    """The study cannot be computed; ``reasons`` lists every reason."""

    def __init__(self, reasons) -> None:
        self.reasons = tuple([reasons] if isinstance(reasons, str) else reasons)
        super().__init__("; ".join(self.reasons))


# ----------------------------------------------------------------------------- the plate

@dataclass(frozen=True)
class Plate:
    """One rectangular plate of constant thickness. ``boundary`` has one letter (F, S or C) per edge x = 0, x = L,
    y = 0, y = W. The mass per area is density · thickness when a density is given, else mass / (length · width)."""

    length_mm: Optional[float] = None
    width_mm: Optional[float] = None
    thickness_mm: Optional[float] = None
    mass_g: Optional[float] = None
    density_kg_m3: Optional[float] = None
    boundary: str = "FFFF"
    model: str = ISOTROPIC
    poisson: Optional[float] = None

    @property
    def parameters(self) -> tuple:
        return PARAMETERS.get(self.model, ())

    def areal_mass(self) -> float:
        """kg/m²."""
        if self.density_kg_m3 is not None:
            return float(self.density_kg_m3) * float(self.thickness_mm) / 1000.0
        return float(self.mass_g) / 1000.0 / (float(self.length_mm) * float(self.width_mm) / 1.0e6)

    def density(self) -> float:
        """kg/m³: the given one, else mass / (L · W · h) (DERIVED)."""
        return self.areal_mass() / (float(self.thickness_mm) / 1000.0)

    def density_source(self) -> str:
        return "FIXED input" if self.density_kg_m3 is not None else "DERIVED: mass / (length · width · thickness)"


def _number(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)


def plate_problems(plate: Plate) -> list:
    """Every reason the plate cannot be a reference model (empty: it can)."""
    out = []
    for name, value in (("length", plate.length_mm), ("width", plate.width_mm), ("thickness", plate.thickness_mm)):
        if value is None:
            out.append(f"PLATE_INPUT: the {name} is missing")
        elif not _number(value) or value <= 0:
            out.append(f"PLATE_INPUT: the {name} {value!r} is not a positive number")
    for name, value in (("mass", plate.mass_g), ("density", plate.density_kg_m3)):
        if value is not None and (not _number(value) or value <= 0):
            out.append(f"PLATE_INPUT: the {name} {value!r} is not a positive number")
    if plate.mass_g is None and plate.density_kg_m3 is None:
        out.append("PLATE_INPUT: neither a mass nor a density is given (nothing is assumed)")
    if plate.model not in MODELS:
        out.append(f"PLATE_INPUT: the material model {plate.model!r} is not one of {MODELS}")
    if plate.poisson is None:
        out.append("PLATE_INPUT: the Poisson ratio is missing (it is a fixed input, never fitted or assumed)")
    elif not _number(plate.poisson) or not 0.0 <= plate.poisson < 0.5:
        out.append(f"PLATE_INPUT: the Poisson ratio {plate.poisson!r} is outside [0, 0.5)")
    boundary = str(plate.boundary or "")
    if len(boundary) != 4 or any(letter not in EDGES for letter in boundary):
        out.append(f"BOUNDARY_NOT_SUPPORTED: {boundary!r} is not four letters of F (free), S (simply supported), "
                   "C (clamped) for the edges x = 0, x = L, y = 0, y = W; another support (an elastic suspension, "
                   "point supports) has no compatible analytical reference here")
    if not out and plate.thickness_mm / min(plate.length_mm, plate.width_mm) > THIN_LIMIT:
        out.append(f"THICK_PLATE: thickness / shorter side = {plate.thickness_mm / min(plate.length_mm, plate.width_mm):.3f}"
                   f" > {THIN_LIMIT}: the thin-plate reference does not apply")
    return out


def plate_notes(plate: Plate) -> list:
    """Statements about the inputs that are not refusals."""
    out = [f"density {plate.density():.6g} kg/m³ ({plate.density_source()})"]
    if plate.mass_g is not None and plate.density_kg_m3 is not None:
        from_mass = plate.mass_g / 1000.0 / (plate.length_mm * plate.width_mm * plate.thickness_mm / 1.0e9)
        out.append(f"the mass gives {from_mass:.6g} kg/m³, {100.0 * (from_mass / plate.density_kg_m3 - 1.0):+.2f} % "
                   "from the fixed density (the fixed density is used; the difference is not resolved here)")
    out.append("boundary: " + ", ".join(f"{name} {EDGE_TEXT[letter]}" for name, letter in
                                        zip(EDGE_NAMES, plate.boundary)))
    return out


def rigid_body_modes(boundary: str) -> int:
    """How many of the motions 1, x, y the edges leave free (3 for a free plate)."""
    if "C" in boundary:
        return 0
    supported = [index for index, letter in enumerate(boundary) if letter == "S"]
    return 3 if not supported else (1 if len(supported) == 1 else 0)


# ----------------------------------------------------------------------------- the analytical reference

def _axis(count: int, left: str, right: str) -> dict:
    """Orthonormal Ritz functions of one axis on ξ ∈ [0, 1] and their integrals."""
    factor = Polynomial([0.0, 1.0]) ** EDGES[left] * Polynomial([1.0, -1.0]) ** EDGES[right]
    inner = Polynomial([-1.0, 2.0])
    raw = [factor * Polynomial(legendre.leg2poly([0.0] * i + [1.0]))(inner) for i in range(count)]
    nodes, weights = legendre.leggauss(count + 8)
    xi, w = 0.5 * (nodes + 1.0), 0.5 * weights
    values = [np.column_stack([p.deriv(order)(xi) if order else p(xi) for p in raw]) for order in range(3)]
    gram = values[0].T @ (w[:, None] * values[0])
    transform = np.linalg.inv(np.linalg.cholesky(gram)).T  # raw · transform is orthonormal
    f0, f1, f2 = (v @ transform for v in values)
    return {"raw": raw, "transform": transform, "i11": f1.T @ (w[:, None] * f1), "i22": f2.T @ (w[:, None] * f2),
            "i20": f2.T @ (w[:, None] * f0)}


def _sym(matrix: np.ndarray) -> sparse.csr_matrix:
    return sparse.csr_matrix(0.5 * (matrix + matrix.T))


class Reference:
    """The Ritz model of one plate (SI units: N·m, kg, m). The elastic constants enter only through the point.

    The existing eigen-solver is exact (dense) up to ``REDUCED`` coordinates, so the Ritz model (degree² functions)
    is given to the Stage-A services in the coordinates of its own lowest ``REDUCED`` modes at one point of the
    constants (``rebase``). At that point the reduced model IS the Ritz model for those modes; away from it it is a
    reduced-order model, so every reported frequency, sensitivity and rank is computed at the point of its basis
    (the estimate rebuilds the basis at each new point until the point no longer moves)."""

    def __init__(self, plate: Plate, degree: int = DEGREE) -> None:
        problems = plate_problems(plate)
        if problems:
            raise StudyRefused(problems)
        if isinstance(degree, bool) or not isinstance(degree, int) or not MIN_DEGREE <= degree <= MAX_DEGREE:
            raise StudyRefused(f"the Ritz degree {degree!r} is not an integer from {MIN_DEGREE} to {MAX_DEGREE}")
        self.plate, self.degree = plate, degree
        a, b = plate.length_mm / 1000.0, plate.width_mm / 1000.0
        self.h = plate.thickness_mm / 1000.0
        self.x, self.y = _axis(degree, plate.boundary[0], plate.boundary[1]), _axis(degree, plate.boundary[2],
                                                                                    plate.boundary[3])
        eye = np.eye(degree)
        area = a * b
        self.k11 = area * (np.kron(self.x["i22"], eye) / a ** 4 + np.kron(eye, self.y["i22"]) / b ** 4)
        cross = np.kron(self.x["i20"], self.y["i20"].T)
        self.k12 = area / (a * a * b * b) * (cross + cross.T)
        self.k66 = 4.0 * area / (a * a * b * b) * np.kron(self.x["i11"], self.y["i11"])
        self.mass_scale = plate.areal_mass() * area  # the Ritz mass matrix is mass_scale · I (orthonormal functions)
        self.rigid = rigid_body_modes(plate.boundary)
        self.size = min(REDUCED, degree * degree)
        self.dofs = tuple(AbaqusDof(index + 1, 3) for index in range(self.size))
        self.vectors: Optional[np.ndarray] = None  # Ritz coordinates of the reduced coordinates
        self._basis: Optional[StageAAffineBasis] = None

    def point(self, values: Mapping[str, float]) -> StageAMatrixParameters:
        """The bending stiffnesses (N·m) of the elastic constants (MPa) of the plate's material model."""
        names = self.plate.parameters
        if set(values) != set(names):
            raise StudyRefused(f"the model {self.plate.model} has the parameters {names}, not {sorted(values)}")
        for name in names:
            if not _number(values[name]) or values[name] <= 0:
                raise StudyRefused(f"{name}: {values[name]!r} is not a positive number (MPa)")
        nu = float(self.plate.poisson)
        e = float(values[names[0]]) * 1.0e6
        d = e * self.h ** 3 / (12.0 * (1.0 - nu * nu))
        g = e / (2.0 * (1.0 + nu)) if self.plate.model == ISOTROPIC else float(values["G12"]) * 1.0e6
        try:
            return StageAMatrixParameters(d, nu * d, g * self.h ** 3 / 12.0)
        except ValueError as error:
            raise StudyRefused(f"the constants are not admissible: {error}") from error

    def rebase(self, values: Mapping[str, float]) -> StageAAffineBasis:
        """The Stage-A affine basis in the lowest modes of the Ritz model at ``values`` (exact there)."""
        point = self.point(values)
        if self.size == self.degree * self.degree:
            vectors = np.eye(self.size)
        else:
            stiffness = point.D11 * self.k11 + point.D12 * self.k12 + point.D66 * self.k66
            vectors = dense_linalg.eigh(0.5 * (stiffness + stiffness.T))[1][:, :self.size]
        reduced = [_sym(vectors.T @ k @ vectors) for k in (self.k11, self.k12, self.k66)]
        stiffness = point.D11 * reduced[0] + point.D12 * reduced[1] + point.D66 * reduced[2]
        self.vectors = vectors
        self._basis = StageAAffineBasis(point, _sym(stiffness.toarray()), tuple(reduced),
                                        sparse.csr_matrix(self.mass_scale * np.eye(self.size)), self.dofs)
        return self._basis

    def basis(self, values: Mapping[str, float]) -> StageAAffineBasis:
        return self._basis if self._basis is not None else self.rebase(values)

    def solve(self, values: Mapping[str, float], count: int):
        """The first ``count`` elastic modes at the constants ``values`` (the existing generalized eigen-solver)."""
        if count + self.rigid + 1 > self.size:
            raise StudyRefused(f"{count} reference modes are more than this reference resolves "
                               f"({self.size - self.rigid - 1})")
        point = self.point(values)
        basis = self.basis(values)
        try:
            return solve_generalized_eigenproblem(basis.reconstruct_stiffness(point), basis.reconstruct_mass(point),
                                                  count, expected_rigid_body_modes=self.rigid, dofs=self.dofs)
        except MatrixModelError as error:
            raise StudyRefused(f"the reference model cannot be solved: {error}") from error

    def ritz(self, eigenvectors) -> np.ndarray:
        """Eigenvectors (columns) in the Ritz coordinates, where the mass matrix is a multiple of the identity."""
        return self.vectors @ np.asarray(eigenvectors, dtype=float)

    def shape(self, eigenvector, points: int = 25) -> np.ndarray:
        """The deflection of one eigenvector on a points × points grid (rows along y), scaled to max |w| = 1."""
        xi = np.linspace(0.0, 1.0, points)
        fx = np.column_stack([p(xi) for p in self.x["raw"]]) @ self.x["transform"]
        fy = np.column_stack([p(xi) for p in self.y["raw"]]) @ self.y["transform"]
        w = (fx @ self.ritz(eigenvector).reshape(self.degree, self.degree) @ fy.T).T
        peak = float(np.max(np.abs(w)))
        return w / peak if peak > 0 else w


def reference_frequencies(plate: Plate, values: Mapping[str, float], count: int, degree: int = DEGREE) -> list:
    return [float(f) for f in Reference(plate, degree).solve(values, count).frequencies_hz]


def reference_shapes(plate: Plate, values: Mapping[str, float], count: int, degree: int = DEGREE,
                     points: int = 25) -> list:
    """(frequency in Hz, deflection grid) of the first ``count`` elastic reference modes: what the user looks at to
    declare which reference mode a measured record is."""
    reference = Reference(plate, degree)
    solved = reference.solve(values, count + 1)
    return [(float(solved.frequencies_hz[i]), reference.shape(solved.eigenvectors[:, i], points))
            for i in range(count)]


def shape_rgb(grid) -> tuple:
    """(bytes, width, height) of one mode shape as an RGB picture, y upwards: red and blue are the two signs,
    white the nodal lines."""
    w = np.clip(np.asarray(grid, dtype=float), -1.0, 1.0)[::-1]
    fade = (255.0 * (1.0 - np.abs(w))).astype(np.uint8)
    rgb = np.empty(w.shape + (3,), dtype=np.uint8)
    rgb[..., 0] = np.where(w > 0, 255, fade)
    rgb[..., 1] = fade
    rgb[..., 2] = np.where(w < 0, 255, fade)
    return rgb.tobytes(), int(w.shape[1]), int(w.shape[0])


# ----------------------------------------------------------------------------- records and the declaration

@dataclass(frozen=True)
class Record:
    """One experimental record. ``fitted`` False: an FRF peak or an ambiguous record, never an admissible mode."""

    number: int
    hz: float
    fitted: bool = True
    label: str = ""
    synthetic: bool = False


@dataclass(frozen=True)
class Assignment:
    """The user's declaration for one record: the reference mode it is (1 = the first elastic mode) and its role."""

    record: int
    mode: Optional[int] = None
    role: str = UNASSIGNED
    basis: str = ""


def records_from_preview(experimental_preview, set_index) -> list:
    """Every record of the chosen modal set of a file read by the existing importer (none is left out)."""
    sets = experimental_preview.sets if experimental_preview is not None else ()
    if set_index is None or not 0 <= set_index < len(sets):
        raise StudyRefused("no experimental modal set is chosen")
    return [Record(int(r.number), float(r.frequency_hz), not r.provisional and not r.ambiguous, r.label)
            for r in sets[set_index].records]


def read_modal_file(path) -> dict:
    """A read-only import of a UNV / UFF file with the existing importer: its kind, sets and records."""
    from . import local_experimental_preview as lep

    try:
        preview = lep.preview_experimental_file(path)
    except lep.ExperimentalPreviewError as error:
        raise StudyRefused(f"the file cannot be read: {error}") from error
    return {"path": str(preview.source_path), "sha256": wb.file_sha256(preview.source_path), "kind": preview.kind,
            "kind_text": lep.KIND_TEXT.get(preview.kind, preview.kind),
            "dataset_types": [int(t) for t in preview.dataset_types],
            "sets": [{"title": s.title, "records": records_from_preview(preview, index)}
                     for index, s in enumerate(preview.sets)]}


def synthetic_records(plate: Plate, truth: Mapping[str, float], count: int, missing: Sequence[int] = (),
                      noise_sd: float = 0.0, seed: int = 0, degree: int = DEGREE) -> tuple:
    """SYNTHETIC observations of the reference at the declared constants ``truth`` (never a physical experiment):
    the first ``count`` elastic modes without the ``missing`` ones, with an optional relative noise. Returns the
    records (numbered 1… in frequency order, as a measured file would be) and the description of how they were made."""
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise StudyRefused("the number of synthetic modes is not a positive integer")
    if not _number(noise_sd) or noise_sd < 0:
        raise StudyRefused("the synthetic noise is not a non-negative number")
    frequencies = reference_frequencies(plate, truth, count + HEADROOM, degree)[:count]
    rng = np.random.default_rng(seed)
    kept = [(mode, hz * math.exp(noise_sd * float(rng.standard_normal())))
            for mode, hz in enumerate(frequencies, start=1) if mode not in set(missing)]
    kept.sort(key=lambda item: item[1])
    records = [Record(number, hz, True, "SYNTHETIC curve-fitted record", True)
               for number, (_mode, hz) in enumerate(kept, start=1)]
    made = {"kind": "SYNTHETIC", "label": wb.SYNTHETIC_LABEL, "truth_mpa": dict(truth), "modes": count,
            "missing_reference_modes": sorted(set(missing)), "noise_sd_ln": float(noise_sd), "seed": seed,
            "reference_mode_of_record": {str(r.number): mode for r, (mode, _hz) in zip(records, kept)}}
    made["sha256"] = hashlib.sha256(json.dumps([asdict(plate), made], sort_keys=True).encode("utf-8")).hexdigest()
    return records, made


def study_kind(records: Sequence[Record]) -> str:
    return SYNTHETIC_DEMO if records and all(r.synthetic for r in records) else PHYSICAL


def _close_groups(rows: Sequence[tuple]) -> list:
    """Groups within the 3 % trigger of SPEC §12.4 (a trigger of an ambiguity, never a pair)."""
    if len(rows) < 2:
        return []
    return [list(t.row_ids) for t in cluster_triggers([TriggerRow(name, hz, hz) for name, hz in rows])]


def declaration_problems(plate: Plate, records: Sequence[Record], assignments: Sequence[Assignment]) -> list:
    """What is wrong in the declaration itself, before anything is computed."""
    out = []
    by_number = {r.number: r for r in records}
    if len(by_number) != len(records):
        out.append("the experimental records do not have unique numbers")
    seen, modes = set(), {}
    for a in assignments:
        if a.record not in by_number:
            out.append(f"EXP{a.record} is not a record of the experimental set")
            continue
        if a.record in seen:
            out.append(f"EXP{a.record} is declared twice")
        seen.add(a.record)
        if a.role not in ROLES:
            out.append(f"EXP{a.record}: the role {a.role!r} is not one of {ROLES}")
        if a.role == UNASSIGNED:
            continue
        if isinstance(a.mode, bool) or not isinstance(a.mode, int) or a.mode < 1:
            out.append(f"EXP{a.record}: the reference mode {a.mode!r} is not a positive integer (1 = the first "
                       "elastic mode); it is declared by the user, never taken from a frequency")
            continue
        if a.mode in modes:
            out.append(f"DUPLICATE_MODE: reference mode {a.mode} is declared for EXP{modes[a.mode]} and EXP{a.record}")
        modes[a.mode] = a.record
        if not by_number[a.record].fitted:
            label = by_number[a.record].label or "an FRF peak or an ambiguous record"
            out.append(f"FRF_PEAK_NOT_A_MODE: EXP{a.record} is not a curve-fitted mode ({label}); it cannot be FIT "
                       "or HOLDOUT")
    fit = [a for a in assignments if a.role == FIT]
    if len(fit) < len(plate.parameters):
        out.append(f"INSUFFICIENT_OBSERVATIONS: {len(fit)} FIT record(s) for {len(plate.parameters)} parameter(s) "
                   f"({', '.join(plate.parameters)})")
    return out


def _declared(assignments: Sequence[Assignment]) -> list:
    return sorted((a for a in assignments if a.role in (FIT, HOLDOUT) and isinstance(a.mode, int)
                   and not isinstance(a.mode, bool) and a.mode >= 1), key=lambda a: a.mode)


def _sigma(sigma) -> float:
    if not _number(sigma) or sigma <= 0:
        raise StudyRefused(f"σ (ln f) {sigma!r} is not a positive number")
    return float(sigma)


# ----------------------------------------------------------------------------- sensitivities and identifiability

def sensitivities(reference: Reference, values: Mapping[str, float], modes: Sequence[int]) -> dict:
    """∂ ln f / ∂ ln p of the declared reference modes by the existing Stage-A sensitivity service (analytic
    eigenvalue derivatives, checked by its central differences). A numerically degenerate mode is refused there."""
    modes = [int(m) for m in modes]
    point = reference.point(values)
    if max(modes) + HEADROOM + reference.rigid + 1 > reference.size:
        raise StudyRefused(f"reference mode {max(modes)} is above the modes this reference resolves")
    try:
        result = compute_stage_a_sensitivity(reference.rebase(values), point, max(modes) + HEADROOM,
                                             coordinate_system=StageASensitivityCoordinate.BALANCED,
                                             expected_rigid_body_modes=reference.rigid, observed_mode_ids=modes)
    except ScalarModeSensitivityRefusal as error:
        raise StudyRefused(f"SENSITIVITY_REFUSED: {error}") from error
    except MatrixModelError as error:
        raise StudyRefused(f"the reference model cannot be solved: {error}") from error
    column = {name: index for index, name in enumerate(result.parameter_ids)}  # D, D66, r
    rows = {}
    for row, mode in zip(result.scaled_sensitivity, modes):
        s_d, s_66 = float(row[column["D"]]), float(row[column["D66"]])
        rows[mode] = {"E": s_d + s_66} if reference.plate.model == ISOTROPIC else {"E_in_plane": s_d, "G12": s_66}
    validation = result.derivative_validation
    return {"rows": rows, "frequencies_hz": {m: float(f) for m, f in zip(modes, result.frequencies_hz)},
            "stiffness_rows": {m: {"D": float(r[column["D"]]), "D66": float(r[column["D66"]]),
                                   "r = D12 / D": float(r[column["r"]])} for r, m in zip(result.scaled_sensitivity, modes)},
            "check": None if validation is None else {"method": validation.method,
                                                      "worst_relative_error": float(validation.worst_relative_error),
                                                      "consistent": bool(validation.consistent)}}


def identifiability(plate: Plate, rows: Mapping[int, Mapping[str, float]], fit_modes: Sequence[int], sigma: float) -> dict:
    """Rank, condition, sd (ln p) and projections of the FIT terms by ``practical_identifiability`` (rcond 1e-3)."""
    names = plate.parameters
    terms = [f"FE{m}" for m in fit_modes]
    try:
        matrix = pi.build_sensitivity_matrix({f"FE{m}": rows[m] for m in fit_modes}, terms, (),
                                             [pi.ParameterDefinition(n, pi.ParameterRole.GLOBAL) for n in names],
                                             {n: "analytic eigenvalue derivative of the Ritz reference" for n in names})
        covariance = pi.ObservationCovariance(tuple(terms), (pi.diagonal_component(
            "Σ_declared", terms, {t: sigma for t in terms}, True, SIGMA_PROVENANCE),))
        result = pi.analyse_practical_identifiability(pi.assemble_system(matrix, covariance, ()))
    except pi.PracticalIdentifiabilityInputError as error:
        raise StudyRefused(f"the identifiability cannot be computed: {error}") from error
    return {"status": result.status.value, "full_rank": result.full_rank, "rank": result.rank,
            "parameters": list(names), "terms": terms, "rcond": result.rcond,
            "singular_values": list(result.singular_values),
            "condition_number": None if math.isinf(result.condition_number) else result.condition_number,
            "sd_ln": dict(result.sd_ln) if result.sd_ln else None,
            "exceeds_sd_fit_limit": dict(result.exceeds_sd_fit_limit) if result.exceeds_sd_fit_limit else None,
            "sd_fit_limit_ln": pi.SD_FIT_LIMIT_LN, "pairwise_cosines": dict(result.pairwise_cosines),
            "projections_q": {k: v.q for k, v in result.projections.items()},
            "reasons": list(result.refusal_reasons),
            "note": "conditional on the declared σ and on the reference model; not the accuracy of a material value"}


# ----------------------------------------------------------------------------- diagnostics (no estimate)

def diagnose(plate: Plate, records: Sequence[Record], start: Mapping[str, float],
             assignments: Sequence[Assignment] = (), sigma: float = SIGMA_DEFAULT, degree: int = DEGREE) -> dict:
    """Everything that can be said before an estimate: the reference frequencies at the initial constants, the
    frequency proximity (never pairs), the declared terms, their sensitivities, the rank, and every reason why the
    estimate cannot start (``gate``). Raises StudyRefused only when the reference itself cannot be built."""
    sigma = _sigma(sigma)
    reference = Reference(plate, degree)
    records = list(records)
    declared = _declared(assignments)
    count = max([len(records)] + [a.mode for a in declared]) + HEADROOM
    solved = reference.solve(start, count)
    frequencies = [float(f) for f in solved.frequencies_hz]
    coarse = Reference(plate, degree - 2).solve(start, count).frequencies_hz if degree - 2 >= MIN_DEGREE else None
    fe = [{"number": i, "hz": hz} for i, hz in enumerate(frequencies[:count - HEADROOM + 1], start=1)]
    proximity = wb.modal_diagnostics([{"number": r.number, "hz": r.hz, "label": r.label, "admissible": r.fitted}
                                      for r in records], fe, (), "frequency-first study")
    gate = declaration_problems(plate, records, assignments)
    kind = study_kind(records)
    if not records:
        gate.append("no experimental record")
    if kind == PHYSICAL and records:
        gate.append(PHYSICAL_FIT_BLOCKED)
    by_number = {r.number: r for r in records}
    close_fe = {name: group for group in _close_groups([(f"FE{m['number']}", m["hz"]) for m in fe]) for name in group}
    close_exp = {name: group for group in _close_groups([(f"EXP{r.number}", r.hz) for r in records]) for name in group}
    terms, ambiguous = [], []
    for a in declared:
        record = by_number.get(a.record)
        if record is None:
            continue
        f0 = frequencies[a.mode - 1]
        reasons = []
        if f"FE{a.mode}" in close_fe:
            reasons.append("reference modes " + " / ".join(close_fe[f"FE{a.mode}"]) + " are within 3 %")
        if f"EXP{a.record}" in close_exp:
            reasons.append("records " + " / ".join(close_exp[f"EXP{a.record}"]) + " are within 3 %")
        if reasons:
            ambiguous.append((a, reasons))
        terms.append({"term": f"EXP{a.record} ↔ FE{a.mode}", "record": a.record, "mode": a.mode, "role": a.role,
                      "basis": a.basis or "declared by the user", "f_exp_hz": record.hz, "f_initial_hz": f0,
                      "initial_difference_percent": 100.0 * (f0 / record.hz - 1.0),
                      "ambiguous": "; ".join(reasons)})
    for a, reasons in ambiguous:  # FIT or HOLDOUT: neither can be named by a frequency
        gate.append(f"AMBIGUOUS_ASSIGNMENT: EXP{a.record} ↔ FE{a.mode}: {'; '.join(reasons)} — a frequency cannot "
                    "tell them apart; such a record is not used without its shape (leave it unassigned)")
    sens = ident = None
    usable = [t for t in terms if not t["ambiguous"]]  # an ambiguous term is refused above, once
    if usable and len({t["mode"] for t in usable}) == len(usable):
        try:
            sens = sensitivities(reference, start, [t["mode"] for t in usable])
        except StudyRefused as error:
            gate.extend(error.reasons)
    fit_modes = [t["mode"] for t in usable if t["role"] == FIT]
    if sens is not None and len(fit_modes) >= 1 and len(set(fit_modes)) == len(fit_modes):
        ident = identifiability(plate, sens["rows"], fit_modes, sigma)
        if not ident["full_rank"]:
            gate.append(f"RANK_DEFICIENT: rank {ident['rank']} < {len(plate.parameters)} parameters over "
                        f"{len(fit_modes)} FIT term(s) (rcond {ident['rcond']:g}): no estimate before identifiability")
    used_modes = {t["mode"] for t in terms}
    used_records = {a.record for a in declared}
    highest = max(used_modes) if used_modes else 0
    return {"schema": SCHEMA, "kind": kind, "labels": [wb.SYNTHETIC_LABEL] if kind == SYNTHETIC_DEMO else [],
            "plate": asdict(plate), "plate_notes": plate_notes(plate), "model": MODEL_TEXT[plate.model],
            "parameters": list(plate.parameters), "start_mpa": {k: float(v) for k, v in start.items()},
            "sigma_ln": {"value": sigma, "provenance": SIGMA_PROVENANCE},
            "reference": {"method": "Kirchhoff plate, Rayleigh–Ritz, Legendre × edge factors", "degree": degree,
                          "rigid_body_modes": reference.rigid, "frequencies_hz": frequencies[:len(fe)],
                          "difference_to_degree_minus_2_percent":
                              None if coarse is None else [100.0 * (float(c) / f - 1.0)
                                                           for c, f in zip(coarse, frequencies)][:len(fe)]},
            "records": [asdict(r) for r in records], "proximity": proximity["proximity"],
            "experimental_close_groups": proximity["experimental_close_groups"],
            "reference_close_groups": proximity["fe_close_groups"],
            "terms": terms, "sensitivity": sens, "identifiability": ident,
            "missing_reference_modes": [m for m in range(1, highest + 1) if m not in used_modes],
            "unassigned_records": [r.number for r in records if r.number not in used_records],
            "gate": gate, "ready": not gate,
            "note": "The nearest reference frequency is FREQUENCY_PROXIMITY_ONLY, never a pair. Every record is "
                    "kept (EXP1 included); an unassigned record is the user's own choice."}


# ----------------------------------------------------------------------------- the estimate

def _track(reference_vectors: np.ndarray, modes: Sequence[int], vectors: np.ndarray) -> list:
    """The index (0-based) of every declared reference mode among ``vectors``, by its shape (model-to-model MAC).
    Both are in the Ritz coordinates, where the mass matrix is a multiple of the identity: the MAC is the plain one."""
    cross = reference_vectors.T @ vectors
    mac = cross ** 2 / np.outer(np.einsum("ij,ij->j", reference_vectors, reference_vectors),
                                np.einsum("ij,ij->j", vectors, vectors))
    found = []
    for row, mode in zip(mac, modes):
        best = int(np.argmax(row))
        if row[best] < BRANCH_MINIMUM_MAC:
            raise BranchTrackingRefusal(RefusalKind.BRANCH_LOSS, (f"reference mode {mode}: best model-to-model MAC "
                                                                  f"{row[best]:.3f} < {BRANCH_MINIMUM_MAC}",))
        found.append(best)
    if len(set(found)) != len(found):
        raise BranchTrackingRefusal(RefusalKind.BRANCH_EXCHANGE, ("two declared modes follow one model mode",))
    return found


def estimate(plate: Plate, records: Sequence[Record], start: Mapping[str, float],
             bounds: Mapping[str, Sequence[float]], assignments: Sequence[Assignment],
             sigma: float = SIGMA_DEFAULT, degree: int = DEGREE, made: Optional[Mapping[str, Any]] = None) -> dict:
    """The bounded estimate of the plate's elastic constants from the declared FIT frequencies. Refused
    (StudyRefused, every reason) unless ``diagnose`` leaves no gate reason; a physical record set is always refused."""
    diagnostics = diagnose(plate, records, start, assignments, sigma, degree)
    names = list(plate.parameters)
    reasons = list(diagnostics["gate"])
    limits = {}
    for name in names:
        pair = (bounds or {}).get(name)
        if pair is None or len(pair) != 2 or not all(_number(v) and v > 0 for v in pair) \
                or not pair[0] < start[name] < pair[1]:
            reasons.append(f"BOUNDS: the bounds of {name} are not [lower, upper] around its initial value (MPa)")
        else:
            limits[name] = (float(pair[0]), float(pair[1]))
    if reasons:
        raise StudyRefused(reasons)
    sigma = _sigma(sigma)
    reference = Reference(plate, degree)
    terms = diagnostics["terms"]
    modes = [t["mode"] for t in terms]
    count = max(modes) + HEADROOM
    f_exp = np.array([t["f_exp_hz"] for t in terms])
    fit = np.array([t["role"] == FIT for t in terms])
    reference.rebase(start)
    tracked = [reference.ritz(reference.solve(start, count).eigenvectors)[:, [m - 1 for m in modes]]]

    def predict(values) -> tuple:
        solved = reference.solve(values, count)
        index = _track(tracked[0], modes, reference.ritz(solved.eigenvectors))
        return np.asarray(solved.frequencies_hz, dtype=float)[index], index, solved

    def residuals(values) -> np.ndarray:
        return (np.log(predict(values)[0][fit]) - np.log(f_exp[fit])) / sigma

    settings = LMSettings(mu_initial=1e-3, mu_decrease=10.0, max_step_attempts=8, solve_budget=400, max_iterations=50,
                          stop_fraction=STOP_FRACTION)
    limits_lm = parameter_bounds([(n, *limits[n]) for n in names])
    p = {n: float(start[n]) for n in names}
    evaluations, iterations, rounds, notes = 0, 0, [], []
    try:
        for _round in range(MAX_ROUNDS):  # the reduced basis is rebuilt at each new point until the point stays
            lm = run_bounded_lm(residuals, p, limits_lm, settings)
            evaluations, iterations = evaluations + lm.solves, iterations + lm.iterations
            moved = max(abs(math.log(lm.parameters[n] / p[n])) for n in names)
            p = {n: float(lm.parameters[n]) for n in names}
            rounds.append({"status": lm.status.value, "moved_ln": moved, "objective": lm.objective})
            if lm.status.value == "REFUSED":
                break
            reference.rebase(p)
            _model, index, solved = predict(p)
            tracked[0] = reference.ritz(solved.eigenvectors)[:, index]  # followed from point to point
            if moved < 1.0e-9 or lm.status.value != "CONVERGED":
                break
        model, index, _solved = predict(p)
    except StepError as error:
        raise StudyRefused(f"the step is not defined: {error}") from error
    except BranchTrackingRefusal as error:
        raise StudyRefused(f"the declared modes cannot be followed: {error}") from error
    order = [i + 1 for i in index]
    if order != modes:
        notes.append("the frequency order of the reference modes at the estimate is not the one at the initial "
                     "constants: " + ", ".join(f"FE{m} → position {o}" for m, o in zip(modes, order) if m != o)
                     + " (followed by shape)")
    try:
        sens = sensitivities(reference, p, order)
        rows = {m: sens["rows"][o] for m, o in zip(modes, order)}
        ident = identifiability(plate, rows, [m for m, f in zip(modes, fit) if f], sigma)
    except StudyRefused as error:
        sens, rows, ident = None, {}, None
        notes.append(f"sensitivities at the estimate: {error}")
    reference.rebase(p)
    close = {name for group in _close_groups([(f"FE{i}", float(f)) for i, f in
                                              enumerate(reference.solve(p, count).frequencies_hz, start=1)])
             for name in group}
    out_terms = []
    for t, f_model, position in zip(terms, model, order):
        r = (math.log(f_model) - math.log(t["f_exp_hz"])) / sigma
        out_terms.append({**t, "f_model_hz": float(f_model), "position_at_estimate": position,
                          "difference_percent": 100.0 * (float(f_model) / t["f_exp_hz"] - 1.0), "residual_sigma": r,
                          "sensitivity": rows.get(t["mode"]),
                          "close_at_estimate": f"FE{position}" in close})
    fit_r = np.array([t["residual_sigma"] for t in out_terms if t["role"] == FIT])
    dof = int(fit_r.size) - len(names)
    worst = float(np.max(np.abs([t["residual_sigma"] for t in out_terms])))
    consistency = {"fit_terms": int(fit_r.size), "degrees_of_freedom": dof,
                   "rms_fit_percent": float(100.0 * sigma * math.sqrt(float(np.mean(fit_r ** 2)))),
                   "reduced_chi_square": float(np.sum(fit_r ** 2) / dof) if dof > 0 else None,
                   "largest_residual_sigma": worst,
                   "state": ("NOT_AVAILABLE: as many FIT terms as parameters and no HOLDOUT — the residuals cannot "
                             "show an error" if dof <= 0 and len(out_terms) == fit_r.size else
                             ("INCONSISTENT_WITH_DECLARED_SIGMA" if worst > INCONSISTENT_SIGMA else
                              "WITHIN_DECLARED_SIGMA"))}
    if consistency["state"] == "INCONSISTENT_WITH_DECLARED_SIGMA":
        notes.append(f"a residual of {worst:.1f} σ: the declaration, the geometry, the boundary conditions or the "
                     "model do not describe these frequencies within the declared σ; the candidate is not supported")
    if any(t["close_at_estimate"] and t["role"] == FIT for t in out_terms):
        notes.append("a fitted reference mode is within 3 % of another at the estimate (AMBIGUOUS at the estimate)")
    nu, h = float(plate.poisson), reference.h
    point = reference.point(p)
    candidate = {n: {"value_mpa": p[n], "ratio_to_initial": p[n] / float(start[n]),
                     "local_sd_ln": (lm.local_sd[i] if lm.local_sd else None),
                     "sd_ln": (ident["sd_ln"] or {}).get(n) if ident else None,
                     "at_bound": bool(math.isclose(p[n], limits[n][0], rel_tol=1e-9)
                                      or math.isclose(p[n], limits[n][1], rel_tol=1e-9))}
                 for i, n in enumerate(names)}
    for n in names:
        if candidate[n]["at_bound"]:
            notes.append(f"{n} ended on a bound: not an estimate")
    derived = {"D11_Nm": point.D11, "D12_Nm": point.D12, "D66_Nm": point.D66,
               "basis": "homogeneous thin plate; DERIVED from a numerical candidate, never a material property"}
    if plate.model == ISOTROPIC:
        derived["G_mpa"] = p["E"] / (2.0 * (1.0 + nu))
    limits_text = [
        "The reference is an analytical thin-plate model of the declared boundary conditions, not an Abaqus solve.",
        f"σ = {sigma:g} in ln f ({SIGMA_PROVENANCE}).",
        "The modes are the declared ones; no mode shape or MAC of the experiment enters the estimate.",
        f"Fixed, not fitted: Poisson ratio {nu:g}, density {plate.density():.6g} kg/m³ ({plate.density_source()}), "
        f"thickness {plate.thickness_mm:g} mm. An error of a fixed input moves the candidate and is not seen in the "
        "residuals at a fixed aspect ratio (E ∝ m L⁴ / h³).",
    ] + notes
    truth = (made or {}).get("truth_mpa") if diagnostics["kind"] == SYNTHETIC_DEMO else None
    result = {**{k: diagnostics[k] for k in ("schema", "kind", "plate", "plate_notes", "model", "parameters",
                                             "start_mpa", "sigma_ln", "reference", "records", "proximity",
                                             "experimental_close_groups", "reference_close_groups",
                                             "missing_reference_modes", "unassigned_records")},
              "labels": list(RESULT_LABELS) + ([wb.SYNTHETIC_LABEL] if diagnostics["kind"] == SYNTHETIC_DEMO else []),
              "status": lm.status.value, "refusal": lm.refusal, "evaluations": evaluations, "iterations": iterations,
              "rounds": rounds,
              "objective": lm.objective, "bounds_mpa": {n: list(limits[n]) for n in names}, "candidate": candidate,
              "fixed": {"poisson": nu, "density_kg_m3": plate.density(), "density_source": plate.density_source(),
                        "areal_mass_kg_m2": plate.areal_mass(), "thickness_mm": plate.thickness_mm},
              "derived": derived, "terms": out_terms, "sensitivity_initial": diagnostics["sensitivity"],
              "identifiability_initial": diagnostics["identifiability"], "sensitivity": sens,
              "identifiability": ident, "consistency": consistency, "limits": limits_text,
              "synthetic": dict(made) if made and truth else None,
              "recovery": ({n: {"truth_mpa": float(truth[n]), "error_percent": 100.0 * (p[n] / float(truth[n]) - 1.0)}
                            for n in names} if truth else None),
              "physical_requirements": list(PHYSICAL_REQUIREMENTS),
              "approved_material_values": {"status": wb.NOT_AVAILABLE, "reason": wb.SCIENTIFIC_STATUS}}
    return result


def release_material_values(result: Optional[Mapping[str, Any]]) -> None:
    """Always refused (the workbench's own refusal): no value of this study is a released material property."""
    off.release_material_values(result)


# ----------------------------------------------------------------------------- report

def _csv(rows) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    for row in rows:
        writer.writerow(row)
    return out.getvalue()


def term_rows(data: Mapping[str, Any]) -> list:
    """The frequency table of diagnostics or of a result: measured, initial, predicted, residuals, sensitivities."""
    names = data["parameters"]
    initial = ((data.get("sensitivity_initial") or data.get("sensitivity") or {}).get("rows")) or {}
    rows = [("term", "role", "f measured (Hz)", "f initial (Hz)", "initial Δ (%)", "f predicted (Hz)", "Δ (%)",
             "residual (σ)", *[f"s {n}" for n in names], "note")]
    for t in data["terms"]:
        s = t.get("sensitivity") or initial.get(t["mode"]) or initial.get(str(t["mode"])) or {}
        rows.append((t["term"], t["role"], f"{t['f_exp_hz']:.4f}", f"{t['f_initial_hz']:.4f}",
                     f"{t['initial_difference_percent']:+.3f}",
                     f"{t['f_model_hz']:.4f}" if "f_model_hz" in t else "—",
                     f"{t['difference_percent']:+.4f}" if "difference_percent" in t else "—",
                     f"{t['residual_sigma']:+.3f}" if "residual_sigma" in t else "—",
                     *[f"{s[n]:.4f}" if n in s else "—" for n in names],
                     ("AMBIGUOUS: " + t["ambiguous"]) if t.get("ambiguous") else ""))
    return rows


def markdown_report(data: Mapping[str, Any]) -> str:
    plate = data["plate"]
    lines = ["# Plate frequency-first research study", ""]
    if data["kind"] == SYNTHETIC_DEMO:
        lines += [f"**{wb.SYNTHETIC_LABEL}**", ""]
    lines += [f"Labels: {' / '.join(data.get('labels') or ['RESEARCH_ONLY'])}. {wb.SCIENTIFIC_STATUS}.", "",
              "## Plate", "",
              f"- {plate['length_mm']:g} × {plate['width_mm']:g} × {plate['thickness_mm']:g} mm, boundary "
              f"{plate['boundary']}, {data['model']}"] + [f"- {note}" for note in data["plate_notes"]]
    lines += ["", "## Frequencies", "", "| " + " | ".join(term_rows(data)[0]) + " |",
              "|" + "---|" * len(term_rows(data)[0])] + ["| " + " | ".join(row) + " |" for row in term_rows(data)[1:]]
    lines += ["", f"Reference modes with no record declared: {data['missing_reference_modes'] or 'none'}; records not "
              f"assigned by the user: {data['unassigned_records'] or 'none'}."]
    ident = data.get("identifiability") or data.get("identifiability_initial")
    if ident:
        lines += ["", "## Identifiability", "", f"- {ident['status']}: rank {ident['rank']} of "
                  f"{len(ident['parameters'])}, singular values {', '.join(f'{v:.4g}' for v in ident['singular_values'])}"]
        if ident.get("sd_ln"):
            lines += [f"- conditional sd of ln {k}: {v:.4g}" for k, v in ident["sd_ln"].items()]
    if "candidate" in data:
        lines += ["", f"## Numerical research candidate ({data['status']})", ""]
        lines += [f"- {k}: {v['value_mpa']:.6g} MPa (× {v['ratio_to_initial']:.4f} of the initial value)"
                  for k, v in data["candidate"].items()]
        lines += [f"- consistency: {data['consistency']['state']}"]
        if data.get("recovery"):
            lines += [f"- synthetic truth of {k}: {v['truth_mpa']:.6g} MPa, error {v['error_percent']:+.4f} %"
                      for k, v in data["recovery"].items()]
        lines += ["", "Limits:", ""] + [f"- {x}" for x in data["limits"]]
    else:
        lines += ["", "## Estimate", "", "Not run. Reasons:", ""] + [f"- {x}" for x in data.get("gate", [])]
    lines += ["", "## Required for a physical material identification", ""] + [f"- {x}" for x in PHYSICAL_REQUIREMENTS]
    lines += ["", "## Approved material values", "", f"{wb.NOT_AVAILABLE}: {wb.SCIENTIFIC_STATUS}."]
    return "\n".join(lines) + "\n"


def export_report(data: Mapping[str, Any], folder) -> list:
    """JSON, Markdown and the frequency table (CSV) into ``folder``; returns the files written."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    base = f"plate_frequency_study_{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    written = []
    for suffix, text in ((".json", json.dumps(data, indent=1, ensure_ascii=False, default=str)),
                         (".md", markdown_report(data)), ("_frequencies.csv", _csv(term_rows(data)))):
        path = folder / f"{base}{suffix}"
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


__all__ = ["Assignment", "DEGREE", "FIT", "HOLDOUT", "ISOTROPIC", "MODELS", "ORTHOTROPIC", "PARAMETERS",
           "PHYSICAL_FIT_BLOCKED", "PHYSICAL_REQUIREMENTS", "Plate", "RESULT_LABELS", "Record", "Reference",
           "SIGMA_DEFAULT", "StudyRefused", "UNASSIGNED", "declaration_problems", "diagnose", "estimate",
           "export_report", "identifiability", "markdown_report", "plate_problems", "read_modal_file",
           "records_from_preview", "reference_frequencies", "reference_shapes", "release_material_values", "rigid_body_modes",
           "sensitivities", "shape_rgb", "study_kind", "synthetic_records", "term_rows"]
