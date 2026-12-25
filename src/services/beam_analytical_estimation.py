"""CANTILEVER-BEAM-ESTIMATION-01: bending stiffness of a cantilever beam from measured modes, analytically (no Qt).

There is no FE model, no Abaqus and no optimizer here. The model is the Euler-Bernoulli clamped-free beam of uniform
section, whose natural frequencies are

    f_n = (lambda_n^2 / (2 pi L^2)) sqrt(EI / mu),      cos(lambda) cosh(lambda) = -1,

with L the free length and mu the mass per unit length. The measured frequencies of the bending modes that the user
assigns therefore give ONE number, c = EI / mu (m^4 / s^2), in closed form: ln c is the mean of
2 ln(2 pi L^2 f_n / lambda_n^2) over the FIT records. Nothing else is identified from frequencies.

What follows from c needs measured geometry and mass, and is given only when they are entered:

* mu = M / L_total (the total mass over the total length: a uniform beam), then EI = c mu;
* I = b h^3 / 12 (a rectangular section), then E = EI / I;
* the density M / (L_total b h); and E / rho = 12 c / h^2, which needs the thickness alone.

No material property is entered and none is assumed: no density, no modulus, no steel. A value that cannot be computed
from what was entered is reported as NOT_AVAILABLE with what is missing.

Every record is compared with the bending mode the user assigns, with the role the user gives it (FIT, HOLDOUT or
EXCLUDED). Nothing is paired by frequency and no record is excluded by the program.

Mode shapes take no part in the estimate. When the user documents the measurement (where each point lies along the
beam, and for a roving hammer with one fixed response: the excitation direction of every point and the reciprocity
assumption), the measured shapes are compared with the analytical ones by MAC, as a check of the assigned
correspondence. A MAC is a diagnostic and is not an identity.

Every result is a conditional research estimate of the ideal model: an ideal clamp, a uniform beam, no shear, no
rotary inertia, no added mass. It is not a material property.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Mapping, Optional, Sequence

import numpy as np
from scipy.optimize import brentq

from modal_core import modal_assurance_criterion
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft

SCHEMA = "beam-analytical-estimation/1"
EXPORT_KEY = "cantilever_beam_estimation"
LABEL = ("CANTILEVER_BEAM_ANALYTICAL_RESEARCH_ESTIMATE — EULER_BERNOULLI_IDEAL_CLAMP — CONDITIONAL_ON_THE_ENTERED_BEAM — "
         "NO_MATERIAL_PROPERTY_ASSUMED — NOT_A_MATERIAL_PROPERTY — NOT_PRODUCTION_AUTO_ID")
MEASURED, DECLARED, COMPUTED, ESTIMATE = rre.MEASURED, rre.DECLARED, rre.COMPUTED, rre.ESTIMATE
INPUT_CATEGORIES = (MEASURED, DECLARED)
FIT, HOLDOUT, EXCLUDED = rft.FIT, rft.HOLDOUT, rft.EXCLUDED
ROLES = (FIT, HOLDOUT, EXCLUDED)
NOT_AVAILABLE = "NOT_AVAILABLE"
CONDITIONAL_ESTIMATE, DIAGNOSTIC_ONLY, NO_ESTIMATE = ("CONDITIONAL_ANALYTICAL_RESEARCH_ESTIMATE", "DIAGNOSTIC_ONLY",
                                                      "NO_ESTIMATE")
ROVING_EXCITATION, ROVING_RESPONSE = "ROVING_EXCITATION_FIXED_RESPONSE", "ROVING_RESPONSE_FIXED_EXCITATION"
MEASUREMENT_KINDS = (ROVING_EXCITATION, ROVING_RESPONSE)
MAX_MODE = 12  # the highest bending mode that can be assigned; far above what an Euler-Bernoulli beam is used for
INPUTS = (("free_length", "free_length_mm", "mm"), ("clamped_length", "clamped_length_mm", "mm"),
          ("width", "width_mm", "mm"), ("thickness", "thickness_mm", "mm"), ("mass", "mass_g", "g"))
QUANTITIES = ("EI_per_mu", "E_per_rho", "mu", "EI", "E", "density")
ASSUMPTIONS = (
    "Euler-Bernoulli bending of a straight beam of uniform section and uniform mass: no transverse shear and no rotary "
    "inertia (a slender beam and low modes).",
    "An ideal clamp at the stated free length: zero deflection and zero slope there. A real clamp is softer and makes "
    "the frequencies lower, which this model reads as a lower stiffness.",
    "Free at the other end, in vacuum: no added mass of a sensor, of air or of a cable, and no damping.",
    "Bending in one plane, about the weak axis of a rectangular section b x h; torsion and the other bending plane are "
    "not in the model, so a record of such a mode must not be assigned to a bending mode.",
    "The mass per unit length is the total mass over the total length (free and clamped part): the beam is uniform.",
    "Each measured record is the bending mode assigned by the user. No pairing is made by frequency or by shape.",
)
VALIDITY_TEXT = ("NOT ESTABLISHED. Small frequency residuals and a high shape agreement do not make a material property: "
                 "the values are conditional on the entered free length, geometry and mass, on the assigned modes and on "
                 "the ideal clamped-free Euler-Bernoulli model, and they were not checked by any independent test.")
RECIPROCITY_TEXT = ("Reciprocity (Maxwell-Betti) is assumed: the response at the fixed point to an excitation at point i "
                    "equals the response at point i to the same excitation at the fixed point, so the residues over the "
                    "excitation points are the mode shape at those points, scaled by its value at the fixed response "
                    "point. It holds for a linear, time-invariant structure and is not verified here.")


class BeamRefused(rft.TuningRefused):
    """The beam estimation cannot do what was asked; ``code`` names the reason and the message says it in words."""

    def __init__(self, code: str, text: str):
        super().__init__(text)
        self.code = code


INVALID_INPUT, INVALID_CORRESPONDENCE, MEASUREMENT_REQUIRED, UNSUPPORTED_MEASUREMENT = (
    "INVALID_INPUT", "INVALID_CORRESPONDENCE", "MEASUREMENT_DESCRIPTION_REQUIRED", "UNSUPPORTED_MEASUREMENT")


# ---------------------------------------------------------------------------------------------- the analytical beam


def eigenvalues(count: int) -> tuple:
    """The first ``count`` roots lambda_n of cos(lambda) cosh(lambda) = -1 (clamped-free), each bracketed and solved."""
    def g(value: float) -> float:  # cos(x) + 1 / cosh(x): the same roots, without the overflow of cosh
        return math.cos(value) + 1.0 / math.cosh(value)

    roots = []
    for n in range(1, int(count) + 1):
        centre = (n - 0.5) * math.pi
        roots.append(float(brentq(g, centre - 0.5 * math.pi + 1.0e-9, centre + 0.5 * math.pi - 1.0e-9, xtol=1.0e-15,
                                  rtol=1.0e-15)))
    return tuple(roots)


def mode_shape(n: int, xi) -> np.ndarray:
    """The n-th clamped-free bending shape at xi = x / L (0 at the clamp, 1 at the free end), scaled to 1 at the free
    end. Written with decaying exponentials so that high modes do not lose their digits."""
    lam = eigenvalues(n)[-1]
    xi = np.asarray(xi, dtype=float)
    sigma = (math.cosh(lam) + math.cos(lam)) / (math.sinh(lam) + math.sin(lam))
    z = lam * xi
    # cosh z - sigma sinh z = 0.5 (1 - sigma) e^z + 0.5 (1 + sigma) e^-z; (1 - sigma) is tiny for high modes
    values = (0.5 * (1.0 - sigma) * np.exp(z) + 0.5 * (1.0 + sigma) * np.exp(-z) - np.cos(z) + sigma * np.sin(z))
    tip = 0.5 * (1.0 - sigma) * math.exp(lam) + 0.5 * (1.0 + sigma) * math.exp(-lam) - math.cos(lam) + sigma * math.sin(lam)
    return values / tip


def frequency_factor(n: int, free_length_m: float) -> float:
    """lambda_n^2 / (2 pi L^2): f_n = factor x sqrt(EI / mu)."""
    return eigenvalues(n)[-1] ** 2 / (2.0 * math.pi * free_length_m ** 2)


def frequencies(ei_per_mu: float, free_length_m: float, count: int) -> list:
    return [frequency_factor(n, free_length_m) * math.sqrt(ei_per_mu) for n in range(1, int(count) + 1)]


# ---------------------------------------------------------------------------------------------- what the user enters


@dataclass(frozen=True)
class Beam:
    """What the user enters. Only the free length is needed for EI / mu; every other value is optional and unlocks the
    quantities that need it. Nothing has a default that could pass for a statement, and no material value exists."""

    free_length_mm: float
    clamped_length_mm: Optional[float] = None  # the part held in the clamp; total length = free + clamped
    width_mm: Optional[float] = None
    thickness_mm: Optional[float] = None
    mass_g: Optional[float] = None  # the mass of the WHOLE beam (free and clamped part)
    categories: tuple = ()  # (input name, MEASURED or DECLARED) for every value that is entered
    inputs_source: str = ""
    note: str = ""  # optional: clamp, sensor, anything the reader should know; the model stays ideal

    def category(self, name: str) -> str:
        return dict(self.categories).get(name, "")

    @property
    def total_length_mm(self) -> Optional[float]:
        return None if self.clamped_length_mm is None else self.free_length_mm + self.clamped_length_mm

    def identity(self) -> str:
        return rre._digest({key: getattr(self, key) for key in self.__dataclass_fields__})


def beam_problems(beam: Beam) -> list:
    problems = []

    def number(value) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)

    if not number(beam.free_length_mm) or beam.free_length_mm <= 0.0:
        problems.append("The free length must be a positive number (mm).")
    for name, attribute, unit in INPUTS[1:]:
        value = getattr(beam, attribute)
        if value is None:
            continue
        if not number(value) or value < 0.0 or (value == 0.0 and name != "clamped_length"):
            problems.append(f"The {name.replace('_', ' ')} must be a positive number ({unit}) or be left empty.")
    entered = [name for name, attribute, _unit in INPUTS if getattr(beam, attribute) is not None]
    categories = dict(beam.categories)
    missing = [name for name in entered if categories.get(name) not in INPUT_CATEGORIES]
    if missing:
        problems.append("State for " + ", ".join(name.replace("_", " ") for name in missing) + " whether it is measured or "
                        "a declared assumption.")
    if not str(beam.inputs_source).strip():
        problems.append("State where the entered values come from.")
    return problems


def beam_document(beam: Beam) -> dict:
    return {key: ([list(pair) for pair in value] if key == "categories" else value)
            for key, value in ((key, getattr(beam, key)) for key in beam.__dataclass_fields__)}


def beam_from_document(document: Mapping) -> Beam:
    try:
        values = dict(document)
        values["categories"] = tuple((str(name), str(category)) for name, category in values.get("categories", ()))
        return Beam(**values)
    except (TypeError, ValueError) as error:
        raise BeamRefused(INVALID_INPUT, f"The saved beam is damaged ({error}).") from None


@dataclass(frozen=True)
class Assignment:
    """One measured record: the bending mode the user assigns to it and its role."""

    record: int
    hz: float
    role: str
    mode: Optional[int]  # the bending mode number, 1 = the fundamental; None for an EXCLUDED record


def assignments(records: Sequence, declared: Mapping[int, Sequence]) -> tuple:
    """``declared``: {record: (mode, role)} or {record: (None, EXCLUDED)}. Every record of the set must be named: a
    record the user said nothing about is refused, not guessed."""
    known = {int(record): float(hz) for record, hz in records}
    problems = []
    extra = sorted(set(declared) - set(known))
    if extra:
        problems.append("record(s) " + ", ".join(map(str, extra)) + " are not in the modal set")
    unnamed = sorted(set(known) - set(declared))
    if unnamed:
        problems.append("record(s) " + ", ".join(map(str, unnamed)) + " have no assignment: give each a bending mode and a "
                        "role, or mark it EXCLUDED")
    rows = []
    for record in sorted(set(declared) & set(known)):
        try:
            mode, role = declared[record]
        except (TypeError, ValueError):
            problems.append(f"record {record}: the assignment is not (mode, role)")
            continue
        role = str(role).upper()
        if role not in ROLES:
            problems.append(f"record {record}: the role {role!r} is not FIT, HOLDOUT or EXCLUDED")
            continue
        if role == EXCLUDED:
            rows.append(Assignment(record, known[record], role, None))
            continue
        if isinstance(mode, bool) or not isinstance(mode, int):
            problems.append(f"record {record}: the bending mode {mode!r} is not a whole number")
        elif not 1 <= mode <= MAX_MODE:
            problems.append(f"record {record}: the bending mode {mode} is not between 1 and {MAX_MODE}")
        else:
            rows.append(Assignment(record, known[record], role, mode))
    seen = {}
    for row in rows:
        if row.mode is not None:
            seen.setdefault(row.mode, []).append(row.record)
    for mode, found in sorted(seen.items()):
        if len(found) > 1:
            problems.append(f"bending mode {mode} is assigned to records {', '.join(map(str, found))}: a mode may match "
                            "only one record")
    if not problems and not any(row.role == FIT for row in rows):
        problems.append("no record is in the fit: at least one FIT record is needed")
    if problems:
        raise BeamRefused(INVALID_CORRESPONDENCE, "The correspondence is not usable: " + "; ".join(problems) + ".")
    return tuple(rows)


@dataclass(frozen=True)
class Measurement:
    """How the shapes were measured, as the user documents it. Needed only for the shape comparison."""

    kind: str = ""  # ROVING_EXCITATION or ROVING_RESPONSE
    positions_mm: tuple = ()  # ((point id, distance from the clamp along the beam in mm), ...)
    signs: tuple = ()  # ((point id, +1 or -1), ...): the direction of the excitation (or of the sensor) at each point
    signs_applied_in_file: Optional[bool] = None  # whether the file's shape values already carry those directions
    transverse_stated: bool = False  # the measured component is the transverse bending motion
    reciprocity_stated: bool = False  # needed for a roving excitation
    response_position_mm: Optional[float] = None  # the fixed point (response or excitation), when it is known
    evidence: str = ""  # where the positions and directions come from

    def identity(self) -> str:
        return rre._digest({key: getattr(self, key) for key in self.__dataclass_fields__})


def measurement_document(measurement: Measurement) -> dict:
    return {key: ([list(pair) for pair in value] if isinstance(value, tuple) else value)
            for key, value in ((key, getattr(measurement, key)) for key in measurement.__dataclass_fields__)}


def measurement_from_document(document: Mapping) -> Measurement:
    try:
        values = dict(document)
        values["positions_mm"] = tuple((str(point), float(x)) for point, x in values.get("positions_mm", ()))
        values["signs"] = tuple((str(point), int(sign)) for point, sign in values.get("signs", ()))
        return Measurement(**values)
    except (TypeError, ValueError) as error:
        raise BeamRefused(INVALID_INPUT, f"The saved measurement description is damaged ({error}).") from None


# ---------------------------------------------------------------------------------------------- the estimate


def check_request(records: Sequence, beam: Beam, rows: Sequence[Assignment]) -> None:
    problems = beam_problems(beam)
    if problems:
        raise BeamRefused(INVALID_INPUT, " ".join(problems))
    known = {int(record) for record, _hz in records}
    if {row.record for row in rows} != known:
        raise BeamRefused(INVALID_CORRESPONDENCE, "The correspondence does not name exactly the records of the modal set.")
    bad = [record for record, hz in records if not math.isfinite(float(hz)) or float(hz) <= 0.0]
    if bad:
        raise BeamRefused(INVALID_INPUT, "Record(s) " + ", ".join(map(str, bad)) + " have no positive frequency.")
    if not any(row.role == FIT for row in rows):
        raise BeamRefused(INVALID_CORRESPONDENCE, "No record is in the fit: at least one FIT record is needed.")
    for row in rows:
        if row.role != EXCLUDED and (row.mode is None or not 1 <= row.mode <= MAX_MODE):
            raise BeamRefused(INVALID_CORRESPONDENCE, f"Record {row.record} has no bending mode between 1 and {MAX_MODE}.")
    modes = [row.mode for row in rows if row.role != EXCLUDED]
    if len(set(modes)) != len(modes):
        raise BeamRefused(INVALID_CORRESPONDENCE, "A bending mode is assigned to more than one record.")


def estimate_ei_per_mu(beam: Beam, rows: Sequence[Assignment]) -> dict:
    """EI / mu from the FIT records, in closed form, with the per-record values it is the mean of. With two or more
    FIT records the scatter of the per-record values is given too; it is a statement about these records under this
    model, not an uncertainty of a material value."""
    length = beam.free_length_mm * 1.0e-3
    fit = [row for row in rows if row.role == FIT]
    each = {row.record: 2.0 * math.log(row.hz / frequency_factor(row.mode, length)) for row in fit}
    ln_c = float(np.mean(list(each.values())))
    spread = float(np.std(list(each.values()), ddof=1)) if len(each) > 1 else None
    return {"EI_per_mu": math.exp(ln_c), "ln": ln_c, "fit_count": len(fit),
            "per_record": [{"record": record, "EI_per_mu": math.exp(value), "relative_to_estimate": math.exp(value - ln_c) - 1.0}
                           for record, value in sorted(each.items())],
            "ln_sd_of_records": spread,
            "ln_sd_of_mean": None if spread is None else spread / math.sqrt(len(each))}


def frequency_rows(beam: Beam, rows: Sequence[Assignment], ei_per_mu: float) -> list:
    length = beam.free_length_mm * 1.0e-3
    out = []
    for row in sorted(rows, key=lambda item: item.record):
        model = None if row.mode is None else frequency_factor(row.mode, length) * math.sqrt(ei_per_mu)
        out.append({"record": row.record, "role": row.role, "mode": row.mode, "exp_hz": row.hz, "model_hz": model,
                    "ln_after": None if model is None else math.log(model / row.hz),
                    "relative": None if model is None else model / row.hz - 1.0})
    return out


def derived(beam: Beam, ei_per_mu: float) -> dict:
    """Every quantity that follows from EI / mu and what was entered. A quantity whose inputs are not all entered is
    NOT_AVAILABLE with what is missing; nothing is filled in, and no material value is used."""
    def missing(*names) -> list:
        return [name.replace("_", " ") for name in names
                if getattr(beam, next(a for n, a, _u in INPUTS if n == name)) is None]

    def item(value, unit, needs, formula, lacking) -> dict:
        return {"value": None if lacking else value(), "unit": unit, "status": NOT_AVAILABLE if lacking else ESTIMATE,
                "needs": list(needs), "missing": lacking, "formula": formula}

    total = None if beam.total_length_mm is None else beam.total_length_mm * 1.0e-3
    mass = None if beam.mass_g is None else beam.mass_g * 1.0e-3
    b = None if beam.width_mm is None else beam.width_mm * 1.0e-3
    h = None if beam.thickness_mm is None else beam.thickness_mm * 1.0e-3
    out = {"EI_per_mu": {"value": ei_per_mu, "unit": "m^4/s^2", "status": ESTIMATE, "needs": ["free length"], "missing": [],
                         "formula": "from the FIT frequencies: f_n = lambda_n^2 / (2 pi L^2) sqrt(EI / mu)"}}
    out["E_per_rho"] = item(lambda: 12.0 * ei_per_mu / h ** 2, "m^2/s^2", ("thickness",),
                            "E / rho = 12 (EI / mu) / h^2 (rectangular section)", missing("thickness"))
    lacking = missing("mass", "clamped_length")
    out["mu"] = item(lambda: mass / total, "kg/m", ("mass", "clamped length"), "mu = M / L_total (uniform beam)", lacking)
    out["mu"]["status"] = NOT_AVAILABLE if lacking else COMPUTED
    out["EI"] = item(lambda: ei_per_mu * mass / total, "N m^2", ("mass", "clamped length"), "EI = (EI / mu) x mu", lacking)
    lacking = missing("mass", "clamped_length", "width", "thickness")
    out["E"] = item(lambda: ei_per_mu * (mass / total) * 12.0 / (b * h ** 3), "Pa",
                    ("mass", "clamped length", "width", "thickness"), "E = EI / I, I = b h^3 / 12", lacking)
    out["density"] = item(lambda: mass / (total * b * h), "kg/m^3", ("mass", "clamped length", "width", "thickness"),
                          "rho = M / (L_total b h)", lacking)
    out["density"]["status"] = NOT_AVAILABLE if lacking else COMPUTED
    return out


# exponents d ln(quantity) / d ln(input) at fixed measured frequencies; the total length is free + clamped
def sensitivity(beam: Beam) -> list:
    """The exact exponents of every quantity to every entered input, at fixed measured frequencies (closed form; no
    refit is needed). E follows L_free^4 M / (L_total b h^3); the free length enters the total length too."""
    total = beam.total_length_mm
    share_free = None if total is None else beam.free_length_mm / total
    share_clamp = None if total is None or not total else (beam.clamped_length_mm or 0.0) / total
    table = {
        "EI_per_mu": {"free_length": 4.0},
        "E_per_rho": {"free_length": 4.0, "thickness": -2.0},
        "mu": {"mass": 1.0, "free_length": None if share_free is None else -share_free,
               "clamped_length": None if share_clamp is None else -share_clamp},
        "EI": {"mass": 1.0, "free_length": None if share_free is None else 4.0 - share_free,
               "clamped_length": None if share_clamp is None else -share_clamp},
        "E": {"mass": 1.0, "free_length": None if share_free is None else 4.0 - share_free,
              "clamped_length": None if share_clamp is None else -share_clamp, "width": -1.0, "thickness": -3.0},
        "density": {"mass": 1.0, "free_length": None if share_free is None else -share_free,
                    "clamped_length": None if share_clamp is None else -share_clamp, "width": -1.0, "thickness": -1.0},
    }
    rows = []
    for quantity in QUANTITIES:
        for name, attribute, _unit in INPUTS:
            exponent = table[quantity].get(name, 0.0)
            if getattr(beam, attribute) is None or exponent is None:
                continue
            rows.append({"quantity": quantity, "input": name, "exponent": float(exponent),
                         "change_for_plus_1_percent": float(1.01 ** exponent - 1.0)})
    return rows


def range_problems(beam: Beam, ranges: Optional[Mapping[str, Sequence[float]]]) -> list:
    problems = []
    for name, span in (ranges or {}).items():
        attribute = next((a for n, a, _u in INPUTS if n == name), None)
        if attribute is None:
            problems.append(f"'{name}' is not an input of the beam.")
            continue
        value = getattr(beam, attribute)
        try:
            low, high = (float(v) for v in span)
        except (TypeError, ValueError):
            problems.append(f"The range of the {name.replace('_', ' ')} is not two numbers.")
            continue
        if value is None:
            problems.append(f"A range is stated for the {name.replace('_', ' ')}, which is not entered.")
        elif not (math.isfinite(low) and math.isfinite(high)) or not 0.0 < low <= value <= high:
            problems.append(f"The range of the {name.replace('_', ' ')} must be positive and hold the entered value "
                            f"{value:g}.")
    return problems


def range_rows(beam: Beam, rows: Sequence[Assignment], ranges: Optional[Mapping[str, Sequence[float]]]) -> list:
    """The quantities at the two ends of every stated range, one input changed at a time, each recomputed exactly from
    the same frequencies. One input's interval; not a confidence interval and not a combination of inputs."""
    from dataclasses import replace

    nominal = derived(beam, estimate_ei_per_mu(beam, rows)["EI_per_mu"])
    out = []
    for name, span in (ranges or {}).items():
        attribute = next(a for n, a, _u in INPUTS if n == name)
        for bound, end in zip(("low", "high"), (float(v) for v in span)):
            changed = replace(beam, **{attribute: end})
            values = derived(changed, estimate_ei_per_mu(changed, rows)["EI_per_mu"])
            out.append({"input": name, "bound": bound, "value": end,
                        "values": {q: values[q]["value"] for q in QUANTITIES},
                        "change": {q: (None if values[q]["value"] is None or nominal[q]["value"] is None
                                       else values[q]["value"] / nominal[q]["value"] - 1.0) for q in QUANTITIES}})
    return out


# ---------------------------------------------------------------------------------------------- the shape comparison


def measurement_problems(measurement: Measurement, point_ids: Sequence[str], beam: Beam) -> list:
    problems = []
    if measurement.kind not in MEASUREMENT_KINDS:
        problems.append("State how the shapes were measured: a roving excitation with one fixed response, or a roving "
                        "response with one fixed excitation.")
    if not str(measurement.evidence).strip():
        problems.append("State where the point positions and directions come from.")
    if not measurement.transverse_stated:
        problems.append("State that the measured component is the transverse bending motion of the beam.")
    if measurement.kind == ROVING_EXCITATION and not measurement.reciprocity_stated:
        problems.append("A roving excitation gives the shape at the excitation points only by reciprocity: state that it "
                        "is assumed.")
    positions, signs = dict(measurement.positions_mm), dict(measurement.signs)
    if len(positions) != len(measurement.positions_mm) or len(signs) != len(measurement.signs):
        problems.append("A point is given more than once in the positions or in the directions.")
    lacking = [point for point in point_ids if point not in positions]
    if lacking:
        problems.append("No position along the beam is given for point(s) " + ", ".join(lacking) + ": none is guessed "
                        "from the file.")
    lacking = [point for point in point_ids if point not in signs]
    if lacking:
        problems.append("No direction is given for point(s) " + ", ".join(lacking) + " (+ or -): none is assumed.")
    if any(sign not in (1, -1) for sign in signs.values()):
        problems.append("A direction is +1 or -1.")
    if measurement.signs_applied_in_file is None:
        problems.append("State whether the shape values of the file already carry the directions of the points, or still "
                        "have to be given them.")
    if not problems:
        length = beam.free_length_mm
        outside = [point for point in point_ids if not 0.0 <= positions[point] <= length * (1.0 + rre.EDGE_ROUNDING)]
        if outside:
            problems.append("Point(s) " + ", ".join(outside) + f" lie outside the free length 0 to {length:g} mm from the "
                            "clamp: these are not positions on the free part of this beam.")
        used = [round(positions[point], 9) for point in point_ids]
        if len(set(used)) != len(used):
            problems.append("Two measured points have the same position along the beam.")
        if len(set(used)) < 2:
            problems.append("A shape needs at least two measured points.")
    if measurement.response_position_mm is not None and not 0.0 <= measurement.response_position_mm <= beam.free_length_mm:
        problems.append("The fixed point lies outside the free length.")
    return problems


def shape_comparison(point_ids: Sequence[str], values: np.ndarray, records: Sequence, beam: Beam,
                     rows: Sequence[Assignment], measurement: Measurement) -> dict:
    """The MAC of every record against the analytical bending shapes at the documented points, with the directions the
    user documents applied to the measured values. Complex values are compared as read. Nothing is fitted: the shapes
    of the ideal beam depend on the free length only. A diagnostic of the assigned correspondence, not an identity."""
    point_ids = [str(point) for point in point_ids]
    problems = measurement_problems(measurement, point_ids, beam)
    if problems:
        raise BeamRefused(MEASUREMENT_REQUIRED, " ".join(problems))
    positions, signs = dict(measurement.positions_mm), dict(measurement.signs)
    x = np.array([min(positions[point], beam.free_length_mm) for point in point_ids])
    xi = x / beam.free_length_mm
    applied = bool(measurement.signs_applied_in_file)
    factors = np.ones(len(point_ids)) if applied else np.array([float(signs[point]) for point in point_ids])
    measured = np.asarray(values, dtype=complex) * factors[np.newaxis, :]
    assigned = {row.record: row for row in rows}
    top = max([row.mode for row in rows if row.mode is not None] + [1])
    shown = min(MAX_MODE, max(top + 2, len(records) + 2))
    analytical = np.column_stack([mode_shape(n, xi) for n in range(1, shown + 1)])
    mac = [[float(modal_assurance_criterion(measured[row], analytical[:, column]) or 0.0) for column in range(shown)]
           for row in range(len(records))]
    table, weak_response = [], []
    for index, (record, hz) in enumerate(records):
        row = assigned.get(int(record))
        best = int(np.argmax(mac[index])) + 1
        vector = measured[index]
        rotated = vector * np.exp(-0.5j * np.angle(np.sum(vector ** 2)))
        norm = float(np.vdot(vector, vector).real)
        item = {"record": int(record), "hz": float(hz), "role": None if row is None else row.role,
                "mode": None if row is None else row.mode,
                "mac": None if row is None or row.mode is None else mac[index][row.mode - 1],
                "best_mode": best, "best_mac": mac[index][best - 1],
                "real_share": float(np.sum(rotated.real ** 2)) / norm if norm > 0.0 else 0.0,
                "agrees": None if row is None or row.mode is None else bool(best == row.mode)}
        table.append(item)
        if measurement.response_position_mm is not None and row is not None and row.mode is not None:
            at_fixed = float(mode_shape(row.mode, measurement.response_position_mm / beam.free_length_mm))
            item["shape_at_fixed_point"] = at_fixed
            if abs(at_fixed) < 0.05:
                weak_response.append(int(record))
    contradicting = [item["record"] for item in table if item["agrees"] is False and item["role"] == FIT]
    holdout_off = [item["record"] for item in table if item["agrees"] is False and item["role"] == HOLDOUT]
    notes = []
    if measurement.kind == ROVING_EXCITATION:
        notes.append(RECIPROCITY_TEXT)
    notes.append("The directions of the points were " + ("stated to be already in the file's values: nothing was changed."
                                                           if applied else "applied to the file's values, as documented: "
                                                           + ", ".join(f"{point}: {'+' if signs[point] > 0 else '-'}"
                                                                       for point in point_ids) + "."))
    if weak_response:
        notes.append("Record(s) " + ", ".join(map(str, weak_response)) + ": the fixed point lies near a node of the assigned "
                     "mode (the analytical shape there is below 5 % of the tip value), so that mode is weakly observed.")
    if measurement.response_position_mm is None:
        notes.append("The position of the fixed point is not given: whether it lies near a node of a mode cannot be said.")
    return {"kind": measurement.kind, "measurement": measurement_document(measurement), "point_ids": point_ids,
            "positions_mm": [float(v) for v in x], "modes": list(range(1, shown + 1)), "mac": mac, "rows": table,
            "contradicting": contradicting, "holdout_not_agreeing": holdout_off, "notes": notes,
            "measured_real": [[float(v) for v in (vector * np.exp(-0.5j * np.angle(np.sum(vector ** 2)))).real]
                              for vector in measured],
            "analytical": [[float(v) for v in analytical[:, column]] for column in range(shown)],
            "statement": ("MAC of the measured shapes with the analytical clamped-free shapes at the documented points. A "
                          "diagnostic of the assigned correspondence: it pairs nothing, excludes nothing and is not a "
                          "mode identity.")}


# ---------------------------------------------------------------------------------------------- the result


def presentation_of(quality: Mapping, shapes: Optional[Mapping], estimate: Mapping) -> dict:
    """How the estimate may be presented, from the existing diagnostic levels of the tuning service; none is added."""
    reasons = []
    if quality.get("verdict") == rft.HIGH_MISFIT:
        reasons.append(f"FIT residual RMS {quality['fit_rms_ln']:.2%} (ln f) is above the diagnostic level: the ideal beam "
                       "with the assigned modes does not reproduce the FIT frequencies.")
    if estimate["fit_count"] < 2:
        reasons.append("Only one record is in the fit: it is reproduced exactly by construction, and the fit shows nothing "
                       "about the model.")
    if quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES:
        reasons.append("HOLDOUT record(s) " + ", ".join(map(str, quality.get("holdout_records_off", []))) + " are not "
                       "predicted: the model does not predict the frequencies it did not use.")
    if quality.get("holdout_verdict") == rft.NO_HOLDOUT:
        reasons.append("There is no HOLDOUT record: nothing outside the fit was predicted.")
    if shapes is None:
        reasons.append("No shape was compared: the assigned bending modes are not checked by shape.")
    else:
        if shapes["contradicting"]:
            reasons.append("FIT record(s) " + ", ".join(map(str, shapes["contradicting"])) + " resemble another analytical "
                           "bending mode more than the assigned one.")
        if shapes["holdout_not_agreeing"]:
            reasons.append("HOLDOUT record(s) " + ", ".join(map(str, shapes["holdout_not_agreeing"])) + " resemble another "
                           "analytical bending mode more than the assigned one.")
    return {"verdict": DIAGNOSTIC_ONLY if reasons else CONDITIONAL_ESTIMATE, "reasons": reasons}


def statements(block: Mapping) -> list:
    quality, shapes, estimate = block["fit_quality"], block.get("shapes"), block["estimate"]

    def rms(value) -> str:
        return "—" if value is None else f"{value:.2%}"

    return [
        ["1. Method", "CLOSED_FORM", "EI / mu is the closed-form least-squares value of the FIT frequencies of the ideal "
                                     "clamped-free Euler-Bernoulli beam; there is one unknown, no optimizer and no start."],
        ["2. FIT spectral residuals", quality.get("verdict", rft.FIT_NOT_ASSESSED),
         f"RMS {rms(quality.get('fit_rms_ln'))} (ln f) over {quality.get('fit_count', 0)} FIT record(s)"
         + ("" if estimate.get("ln_sd_of_records") is None else
            f"; the per-record values of EI / mu scatter by {estimate['ln_sd_of_records']:.2%} (ln)")],
        ["3. HOLDOUT predictive residuals", quality.get("holdout_verdict", rft.NO_HOLDOUT),
         f"RMS {rms(quality.get('holdout_rms_ln'))} (ln f) over {quality.get('holdout_count', 0)} HOLDOUT record(s); they "
         "took no part in the estimate"],
        ["4. Modal correspondence", "ASSIGNED BY THE USER",
         ("Shapes compared at the documented points: " + (
             "every included record resembles its assigned bending mode most" if not (shapes["contradicting"]
                                                                                    or shapes["holdout_not_agreeing"])
             else "not every included record resembles its assigned mode most") + ". A MAC is not an identity."
          if shapes else "No shape was compared: the correspondence rests on the user's assignment alone.")],
        ["5. Model assumptions", "DECLARED, NOT VERIFIED", " ".join(ASSUMPTIONS)],
        ["6. Material properties", "NONE ENTERED OR ASSUMED",
         "No density, modulus or material name is used. Density, EI and E are computed only from the entered mass and "
         "geometry, and only when those are entered."],
        ["7. Physical validity", rft.NOT_ESTABLISHED, VALIDITY_TEXT],
    ]


def run_estimation(source: Mapping, records: Sequence, beam: Beam, declared: Mapping[int, Sequence],
                   shapes: Optional[tuple] = None, measurement: Optional[Measurement] = None,
                   ranges: Optional[Mapping[str, Sequence[float]]] = None) -> dict:
    """The block of one estimation. ``source``: the identity of the modal file; ``records``: ((record, Hz), ...);
    ``declared``: {record: (bending mode, role)}; ``shapes``: (point ids, complex values (records, points)) of the
    measured shapes and ``measurement``: how they were measured, for the optional shape comparison (both or neither);
    ``ranges``: {input: (low, high)} for the exact one-input ranges. Every refusal is raised before a number is made."""
    records = tuple((int(record), float(hz)) for record, hz in records)
    rows = assignments(records, declared)
    check_request(records, beam, rows)
    problems = range_problems(beam, ranges)
    if problems:
        raise BeamRefused(INVALID_INPUT, " ".join(problems))
    if (shapes is None) != (measurement is None):
        raise BeamRefused(MEASUREMENT_REQUIRED, "A shape comparison needs both the measured shapes and the description of "
                                                "the measurement; give both or neither.")
    comparison = None
    if shapes is not None:
        point_ids, values = shapes
        comparison = shape_comparison(point_ids, values, records, beam, rows, measurement)
    estimate = estimate_ei_per_mu(beam, rows)
    table = frequency_rows(beam, rows, estimate["EI_per_mu"])
    quality = rft.assess_fit_quality(table)
    block = {"schema": SCHEMA, "label": LABEL, "source": dict(source), "beam": beam_document(beam),
             "records": [[record, hz] for record, hz in records],
             "assignments": [[row.record, row.mode, row.role] for row in rows],
             "estimate": estimate, "rows": table, "fit_quality": quality,
             "quantities": derived(beam, estimate["EI_per_mu"]), "sensitivity": sensitivity(beam),
             "ranges": {name: [float(v) for v in span] for name, span in (ranges or {}).items()},
             "range_rows": range_rows(beam, rows, ranges), "shapes": comparison,
             "shape_values": None if shapes is None else {
                 "point_ids": [str(point) for point in shapes[0]],
                 "real": np.asarray(shapes[1], dtype=complex).real.tolist(),
                 "imag": np.asarray(shapes[1], dtype=complex).imag.tolist()},
             "model_frequencies_hz": frequencies(estimate["EI_per_mu"], beam.free_length_mm * 1.0e-3,
                                                 max([row.mode for row in rows if row.mode] + [1]) + 2),
             "assumptions": list(ASSUMPTIONS), "validity": VALIDITY_TEXT}
    block["presentation"] = presentation_of(quality, comparison, estimate)
    block["statements"] = statements(block)
    return rre._plain(block)


def export_document(block: Mapping) -> dict:
    return {"schema": SCHEMA, "label": LABEL, EXPORT_KEY: dict(block),
            "statement": ("Conditional analytical research estimate of an ideal clamped-free Euler-Bernoulli beam. No "
                          "material property was entered or assumed. Not a material property, not a production "
                          "identification. " + LABEL)}


_SAVED_KEYS = ("schema", "label", "source", "beam", "records", "assignments")


def block_from_export(document: Mapping) -> dict:
    """The block of an export, RECOMPUTED from its saved facts (the modal identity, the records, the beam, the
    assignments, the documented measurement and the measured shape values). No number of the file is shown as it was
    saved, so a file cannot raise its own status or carry a value the inputs do not give."""
    if not isinstance(document, Mapping) or document.get("schema") != SCHEMA:
        raise BeamRefused(INVALID_INPUT, "The file is not a cantilever beam estimation of this version; it is not opened.")
    saved = document.get(EXPORT_KEY)
    if not isinstance(saved, Mapping) or saved.get("schema") != SCHEMA or saved.get("label") != LABEL:
        raise BeamRefused(INVALID_INPUT, "The file holds a cantilever beam part of another version; it is not opened.")
    missing = [key for key in _SAVED_KEYS if key not in saved]
    if missing:
        raise BeamRefused(INVALID_INPUT, f"The cantilever beam part is incomplete: {', '.join(missing)} missing.")
    try:
        beam = beam_from_document(saved["beam"])
        declared = {int(record): (None if mode is None else int(mode), str(role))
                    for record, mode, role in saved["assignments"]}
        shapes, measurement = None, None
        if saved.get("shapes") is not None:
            values = saved["shape_values"]
            array = np.asarray(values["real"], dtype=float) + 1j * np.asarray(values["imag"], dtype=float)
            if array.ndim != 2 or array.shape != (len(saved["records"]), len(values["point_ids"])):
                raise ValueError("the measured shapes do not have one row per record and one value per point")
            shapes = ([str(point) for point in values["point_ids"]], array)
            measurement = measurement_from_document(saved["shapes"]["measurement"])
        ranges = {str(name): tuple(float(v) for v in span) for name, span in (saved.get("ranges") or {}).items()}
        return run_estimation(dict(saved["source"]), saved["records"], beam, declared, shapes, measurement, ranges)
    except rft.TuningRefused:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise BeamRefused(INVALID_INPUT, f"The cantilever beam part is damaged ({type(error).__name__}: {error}).") from None


__all__ = ["ASSUMPTIONS", "Assignment", "Beam", "BeamRefused", "CONDITIONAL_ESTIMATE", "DIAGNOSTIC_ONLY", "EXCLUDED",
           "EXPORT_KEY", "FIT", "HOLDOUT", "INPUTS", "INPUT_CATEGORIES", "INVALID_CORRESPONDENCE", "INVALID_INPUT", "LABEL",
           "MAX_MODE", "MEASUREMENT_KINDS", "MEASUREMENT_REQUIRED", "Measurement", "NOT_AVAILABLE", "QUANTITIES",
           "RECIPROCITY_TEXT", "ROVING_EXCITATION", "ROVING_RESPONSE", "SCHEMA", "assignments", "beam_document",
           "beam_from_document", "beam_problems", "block_from_export", "derived", "eigenvalues", "estimate_ei_per_mu",
           "export_document", "frequencies", "frequency_factor", "frequency_rows", "measurement_problems", "mode_shape",
           "range_problems", "range_rows", "run_estimation", "sensitivity", "shape_comparison", "statements"]
