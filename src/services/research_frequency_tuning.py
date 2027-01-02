"""REAL-FIT.R1: research-only frequency tuning of the CFRP input properties of an Abaqus plate model (no Qt, no Abaqus).

The owner asked to refine the ASSUMED orthotropic constants of the M11 plate model (``CFRP_S4R_0875_FreeFree.inp``) against
the measured PolyMAX frequencies. This module is a separate research tool. It does not use, change or bypass the governed
inverse workflow (``plate_material_workflow``), whose refusal of real data stays as it is, and it issues no material
property. Every result carries ``RESULT_LABEL``.

What it does, in order:

1. Reads the model's own inputs from the INP text: the material (``*Elastic, type=ENGINEERING CONSTANTS`` or ``LAMINA``),
   ``*Density``, the ``*Shell Section`` thickness and the plan extents of the part nodes. Nothing is assumed in code.
2. Converts them to homogeneous Kirchhoff bending stiffnesses: one orthotropic layer on the global axes (the INP has no
   ``*Orientation`` and no layup), plane stress, ``Q11 = E1/(1 - nu12 nu21)``, ``Q22 = E2/(1 - nu12 nu21)``,
   ``Q12 = nu12 E2/(1 - nu12 nu21)``, ``Q66 = G12``, ``nu21 = nu12 E2/E1`` and ``Dij = Qij t^3/12``. Transverse shear
   (G13, G23) and E3 are not in this plate theory: they stay as the INP has them.
3. Solves the free plate with the existing Kirchhoff-Ritz forward model (``plate_ritz_forward.solve_ritz``).
4. Compares that surrogate spectrum, by rank, with the elastic FE frequencies, when the caller has them classified
   by shape (the comparator's rigid-body criterion, P-2); without that classification no FE rank comparison is made.
5. Starts from the data alone (REAL-FIT.R1.F1): a common modulus scaled to the measured frequencies and one
   linearized split, with bounds around that start; the INP values are shown for comparison only. Then fits
   the selected experimental frequencies by bounded least squares on signed residuals ln(f_model / f_exp), under ONE
   declared correspondence hypothesis: the k-th fitted experimental frequency against a stated elastic rank of the
   surrogate (by default the same rank). This is a frequency hypothesis, never a mode pair.
6. Keeps HOLDOUT records out of the fit and reports their prediction, and reports the sensitivities d ln f / d ln p, the
   singular values, the condition number, the parameter correlation, active bounds and a check from several starts.

A candidate is issued only when the fit is numerically supported (converged, full practical rank, no active bound, the
starts agree). The candidate values are surrogate (Ritz) results: they are proposals for a new Abaqus solve, not FE results.

ABM-AUD-1 keeps three statements apart, because none of them implies the next:

* the OPTIMIZER status (``status``): converged, at a bound, rank deficient, competing minima, exchanged axes;
* the SPECTRAL FIT QUALITY (``fit_quality``): the FIT residual RMS against the diagnostic ``MISFIT_RMS``, the HOLDOUT
  residuals separately. A converged fit with a large RMS is ``HIGH_MISFIT``: its numbers are kept for diagnosis, and its
  candidate is ``DIAGNOSTIC_ONLY`` (no ready Abaqus block is written for it);
* PHYSICAL VALIDITY (``validity``): never established here. No mode identity, no material property, no Abaqus check.

The default correspondence takes every record's rank from the frequency order of the FULL measured set, so changing a
record to HOLDOUT or EXCLUDED never renumbers another record; only a declared rank moves a record, and only that record.

MAT-5: a request may carry specimen overrides (length, width, thickness, mass), each with its category and its source. The
fit then uses them in place of the INP's values; ``result.inputs`` stays the INP as read, and ``result.specimen`` lists the
INP values, the entered values and the derived values apart. Without an override everything is as before.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, replace
import hashlib
import json
import math
from pathlib import Path
import re
import threading
from typing import Callable, Mapping, Optional, Sequence

import numpy as np
from scipy.optimize import least_squares

from domain.plate_material_problem import PlateBendingParameters, PlateForwardRefusal, PlateGeometry
from domain.plate_thickness import ThicknessShape
from services.plate_ritz_forward import RitzNumericalConfig, solve_ritz
# AUDIT-FIX-01: the safe writing of every research export, offered to the pages beside write_export
from services.research_export_safety import (JSON_SUFFIX, TEXT_SUFFIX, ExportRefused, existing_files, named_sources, pair_of,
                                             restore_non_finite, write_files, write_json, write_pair, write_text)

RESULT_LABEL = "EXPLORATORY_FE_INPUT_CANDIDATE — NOT_A_MATERIAL_PROPERTY — NOT_VALIDATED_IN_ABAQUS"
SCHEMA = "research-frequency-tuning/1"
TIED, FREE = "E1=E2, G12", "E1, E2, G12"
PARAMETERIZATIONS = {TIED: ("E", "G12"), FREE: ("E1", "E2", "G12")}
RANK_ORDER, DECLARED = "RANK_ORDER_SPECTRUM", "DECLARED_CORRESPONDENCE"
SUPPORTED, NOT_IDENTIFIABLE, AT_BOUND, NOT_CONVERGED, STARTS_DISAGREE, CANCELLED = (
    "NUMERICALLY_SUPPORTED", "NOT_IDENTIFIABLE", "PARAMETER_AT_BOUND", "NOT_CONVERGED", "STARTS_DISAGREE", "CANCELLED")
MIRROR = "E1_E2_AXIS_ASSIGNMENT_NOT_IDENTIFIABLE"  # two minima with E1 and E2 exchanged: which plate axis is stiff is open
MIRROR_TOLERANCE = 0.05  # relative difference for "exchanged" (numerical policy): similar PARAMETERS, never an equal fit
MISFIT_RMS = 0.02  # FIT residual RMS (ln f) above which the parameterization does not reproduce the spectrum (diagnostic)
HOLDOUT_WARNING = 0.05  # a HOLDOUT record with |ln(f_model / f_exp)| above this is warned about (diagnostic); not exactly 5 %
FIT, HOLDOUT, EXCLUDED = "FIT", "HOLDOUT", "EXCLUDED"
# ABM-AUD-1: spectral fit quality, a statement separate from the optimizer status (it uses MISFIT_RMS, unchanged)
FIT_WITHIN, HIGH_MISFIT, FIT_NOT_ASSESSED = "FIT_WITHIN_DIAGNOSTIC_THRESHOLD", "HIGH_MISFIT", "FIT_NOT_ASSESSED"
HOLDOUT_WITHIN, HOLDOUT_DISAGREES, NO_HOLDOUT = "HOLDOUT_WITHIN_WARNING_LEVEL", "HOLDOUT_DISAGREES", "NO_HOLDOUT"
# ABM-AUD-1: how a candidate may be presented. A research presentation rule; no governed Auto-ID criterion is involved.
PROPOSAL, DIAGNOSTIC_ONLY, NO_CANDIDATE = "PROPOSAL_FOR_AN_ABAQUS_CHECK", "DIAGNOSTIC_ONLY_HIGH_MISFIT", "NO_CANDIDATE"
NOT_ESTABLISHED = "NOT_ESTABLISHED"
VALIDITY = {
    "physical_validation": NOT_ESTABLISHED,
    "mode_identity": NOT_ESTABLISHED + ": frequencies are matched by a rank hypothesis, no shape is compared",
    "material_property": "NOT_A_MATERIAL_PROPERTY",
    "abaqus": "NOT_VALIDATED_IN_ABAQUS",
    "statement": ("Research only. A converged optimizer and a small frequency residual are not a physical validation: "
                  "they establish no mode identity, no material-property accuracy and no eligibility for production "
                  "identification."),
}
PRACTICAL_RANK_RATIO = 1.0e-3  # a singular value below this share of the largest does not count (numerical policy)
CONDITION_LIMIT = 1.0e3  # above it the parameters are reported as poorly distinguished (numerical policy)
START_AGREEMENT = 1.0e-3  # relative spread of the fitted parameters over the starts (numerical policy)
ASSUMPTIONS = (
    "The Kirchhoff-Ritz plate is a surrogate of the S4R shell model: no transverse shear, no rotary inertia.",
    "One homogeneous orthotropic layer on the global axes, as the INP defines it (no *Orientation, no layup).",
    "Thickness, density and nu12 are held at the INP values; E3, nu13, nu23, G13 and G23 are not part of the fit.",
    "The plate is modelled free-free: no support, suspension, exciter or sensor is in the model. How the tested plate was "
    "held and excited is not known to the program and is not corrected for.",
    "That the tested plate is the specimen described by the INP is an ASSUMPTION; its identity is not verified.",
    "Experimental frequencies are matched to the surrogate by a declared rank hypothesis, not by mode identity.",
)


class TuningRefused(ValueError):
    """The inputs cannot support the requested tuning; the message says why."""


# ---------------------------------------------------------------------------------------------- the model's own inputs


@dataclass(frozen=True)
class AbaqusPlateInputs:
    inp_path: str
    inp_sha256: str
    material: str
    elastic_type: str
    E1: float  # MPa (N/mm^2), as written
    E2: float
    E3: Optional[float]
    nu12: float
    nu13: Optional[float]
    nu23: Optional[float]
    G12: float
    G13: Optional[float]
    G23: Optional[float]
    density_t_mm3: float
    thickness_mm: float
    a_mm: float
    b_mm: float
    has_orientation: bool
    # ABM-PLATE-H-01: None is the uniform plate. Otherwise h(x, y) = thickness_mm * shape, and every solve of these inputs
    # (survey, fit, refits, shapes) reads it from ``geometry``: no caller can lose it on the way.
    thickness_shape: Optional[ThicknessShape] = None

    @property
    def mass_g(self) -> float:
        return self.density_t_mm3 * self.thickness_mm * self.a_mm * self.b_mm * 1.0e6

    def geometry(self) -> PlateGeometry:
        return PlateGeometry.from_units(self.a_mm, self.b_mm, "mm", surface_mass_kg_m2=self.density_t_mm3 * 1.0e12 * self.thickness_mm * 1.0e-3,
                                        thickness=self.thickness_mm, thickness_shape=self.thickness_shape)


# ---------------------------------------------------------------------------------------------- MAT-5: specimen overrides
# Values of the specimen itself, stated by the user in place of the INP's own. Nothing is completed: a quantity without an
# override keeps the INP value and is named so. The two categories are those of the registered and standalone plate routes.

MEASURED, DECLARED_ASSUMPTION = "MEASURED", "DECLARED ASSUMPTION"
SPECIMEN_CATEGORIES = (MEASURED, DECLARED_ASSUMPTION)
SPECIMEN_QUANTITIES = {"length": ("a_mm", "mm", "Length (along FE X)"), "width": ("b_mm", "mm", "Width (along FE Y)"),
                       "thickness": ("thickness_mm", "mm", "Thickness"), "mass": ("mass_g", "g", "Mass")}
FROM_INP, DERIVED_MEASURED, DERIVED_MIXED = ("INP", "DERIVED FROM MEASURED VALUES",
                                             "DERIVED, PARTLY FROM INP OR DECLARED VALUES")


# MAT-6: the nominal estimates never include a stated uncertainty; the wording of MAT-5 is still read from its exports
STATED_NOTE = ("A stated uncertainty is recorded as entered; it is not propagated into the nominal estimates. What it changes, "
               "one input at a time, is listed apart.")
_STATED_NOTE_MAT5 = "A stated uncertainty is recorded as entered; it is not propagated to the estimates."


@dataclass(frozen=True)
class SpecimenOverride:
    quantity: str  # a key of SPECIMEN_QUANTITIES
    value: float  # mm, or g for the mass
    category: str  # MEASURED or DECLARED_ASSUMPTION
    source: str  # where the value comes from, in the user's words
    uncertainty: Optional[float] = None  # as stated by the user, in the unit of the value; never assumed, never propagated


def specimen_problems(overrides: Sequence[SpecimenOverride]) -> list:
    """Why the overrides cannot be used, every reason; empty when they can."""
    def positive(value) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0.0

    problems, seen = [], set()
    for item in overrides:
        if item.quantity not in SPECIMEN_QUANTITIES:
            problems.append(f"Unknown specimen quantity {item.quantity!r}.")
            continue
        _key, unit, caption = SPECIMEN_QUANTITIES[item.quantity]
        if item.quantity in seen:
            problems.append(f"{caption} is given more than once.")
        seen.add(item.quantity)
        if not positive(item.value):
            problems.append(f"{caption} must be a positive number ({unit}).")
        if item.category not in SPECIMEN_CATEGORIES:
            problems.append(f"{caption}: state whether the value is measured or a declared assumption.")
        if not str(item.source or "").strip():
            problems.append(f"{caption}: state where the value comes from.")
        if item.uncertainty is not None and not positive(item.uncertainty):
            problems.append(f"{caption}: the uncertainty must be a positive number ({unit}), or be left empty.")
    return problems


def specimen_inputs(inputs: AbaqusPlateInputs, overrides: Sequence[SpecimenOverride]) -> AbaqusPlateInputs:
    """The inputs of the forward model: the INP's, with the overrides in their place. With a mass the density follows from
    it, rho = m / (a b t), with the dimensions in use; without one the INP density is held."""
    if not overrides:
        return inputs
    problems = specimen_problems(overrides)
    if problems:
        raise TuningRefused("The specimen inputs cannot be used: " + " ".join(problems))
    given = {item.quantity: float(item.value) for item in overrides}
    used = replace(inputs, **{SPECIMEN_QUANTITIES[name][0]: value for name, value in given.items() if name != "mass"})
    if "mass" in given:  # 1 t = 1e6 g
        used = replace(used, density_t_mm3=given["mass"] * 1.0e-6 / (used.a_mm * used.b_mm * used.thickness_mm))
    return used


def _plate_values(inputs: AbaqusPlateInputs) -> dict:
    return {"a_mm": inputs.a_mm, "b_mm": inputs.b_mm, "thickness_mm": inputs.thickness_mm, "mass_g": inputs.mass_g,
            "density_t_mm3": inputs.density_t_mm3,
            "surface_mass_kg_m2": inputs.density_t_mm3 * inputs.thickness_mm * 1.0e9}


def specimen_record(inputs: AbaqusPlateInputs, overrides: Sequence[SpecimenOverride]) -> dict:
    """What a result says about its specimen inputs: the INP values, the entered values with their sources, the values the
    forward model used and where each of them comes from. Empty without an override."""
    if not overrides:
        return {}
    used = specimen_inputs(inputs, overrides)
    given = {item.quantity: item for item in overrides}
    origin = {key: given[name].category if name in given else FROM_INP
              for name, (key, _unit, _caption) in SPECIMEN_QUANTITIES.items()}

    def derived(names) -> str:
        return DERIVED_MEASURED if all(n in given and given[n].category == MEASURED for n in names) else DERIVED_MIXED

    notes = []
    if "mass" in given:
        origin["density_t_mm3"] = derived(("length", "width", "thickness", "mass"))
        origin["surface_mass_kg_m2"] = derived(("length", "width", "mass"))
        rule = "density = mass / (length x width x thickness), with the values in use"
        rest = [SPECIMEN_QUANTITIES[n][2] for n in ("length", "width", "thickness") if n not in given]
        if rest:
            notes.append("Incomplete specimen data: the density is derived from the entered mass and the INP value of "
                         + ", ".join(rest) + ".")
    else:
        origin["density_t_mm3"], origin["surface_mass_kg_m2"], origin["mass_g"] = FROM_INP, DERIVED_MIXED, DERIVED_MIXED
        rule = "density held at the INP value (no mass was entered)"
        notes.append("No mass was entered: the density is the INP assumption, and the mass in use follows from it; it is not "
                     "a measured mass.")
        if "thickness" not in given:
            origin["surface_mass_kg_m2"] = FROM_INP
    if "thickness" not in given:
        notes.append("The thickness is the INP assumption; the moduli depend on it as thickness^-3 with the surface mass held "
                     "and as thickness^-2 with the density held.")
    without = [SPECIMEN_QUANTITIES[n][2] for n in SPECIMEN_QUANTITIES if n in given and given[n].uncertainty is None]
    if without:
        notes.append(f"Measurement uncertainty {NOT_AVAILABLE} for: " + ", ".join(without) + ".")
    if len(without) < len(given):
        notes.append(STATED_NOTE)
    return {
        "overrides": [{"quantity": n, "value": float(given[n].value), "unit": SPECIMEN_QUANTITIES[n][1],
                       "category": given[n].category, "source": str(given[n].source).strip(),
                       "uncertainty": None if given[n].uncertainty is None else float(given[n].uncertainty),
                       "uncertainty_status": NOT_AVAILABLE if given[n].uncertainty is None else "STATED_BY_THE_USER"}
                      for n in SPECIMEN_QUANTITIES if n in given],
        "inp_values": _plate_values(inputs), "used_values": _plate_values(used), "origin": origin, "density_rule": rule,
        "notes": notes}


def _check_saved_specimen(saved: Mapping, inputs: Mapping) -> None:
    """A saved specimen part must follow from its own overrides and the saved INP values; it is not corrected."""
    if not saved:
        return
    overrides = [SpecimenOverride(o["quantity"], o["value"], o["category"], o["source"], o["uncertainty"])
                 for o in saved["overrides"]]
    expected = specimen_record(AbaqusPlateInputs(**inputs), overrides)
    same = bool(expected) and all(saved[key] == expected[key] for key in ("overrides", "origin", "density_rule"))
    same = same and [STATED_NOTE if note == _STATED_NOTE_MAT5 else note for note in saved["notes"]] == expected["notes"]
    for key in ("inp_values", "used_values"):
        same = same and set(saved[key]) == set(expected[key]) and all(
            math.isclose(saved[key][name], value, rel_tol=1.0e-9) for name, value in expected[key].items())
    if not same:
        raise TuningRefused("The export is damaged: its specimen inputs do not follow from its own entries.")


def _numbers(lines: Sequence[str]) -> list:
    out = []
    for line in lines:
        out += [float(item) for item in line.replace(" ", "").split(",") if item.strip()]
    return out


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(8 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


# ---------------------------------------------------------------------------------------------- model compatibility
# ABM-REAL-INPUT-1: what the INP is, read from its text, and whether this tool can use it. Nothing is converted or assumed:
# a solid model is not turned into a shell, no thickness is taken from the mesh, and *Include files are named, never read.

COMPATIBLE, SOLID_MODEL, MIXED_ELEMENTS, NO_SHELL_ELEMENTS, IN_INCLUDE, MISSING_DEFINITION, UNSUPPORTED_MATERIAL, \
    COMPOSITE_LAYUP, MORE_THAN_ONE = ("COMPATIBLE_SHELL_MODEL", "SOLID_MODEL", "MIXED_ELEMENT_FAMILIES", "NO_SHELL_ELEMENTS",
                                      "DEFINITIONS_IN_INCLUDED_FILE", "MISSING_DEFINITION", "UNSUPPORTED_MATERIAL_MODEL",
                                      "COMPOSITE_LAYUP", "MORE_THAN_ONE_DEFINITION")
_MATERIAL_OPTIONS = ("*elastic", "*density", "*damping", "*expansion", "*plastic", "*hyperelastic", "*hyperfoam",
                     "*viscoelastic", "*conductivity", "*specific heat", "*depvar", "*user material", "*user defined field")
_NOT_MODAL = ("*plastic", "*hyperelastic", "*hyperfoam", "*viscoelastic", "*user material")
# RESEARCH-TUNING-NONPLANAR-GUARD-01: the surrogate is one flat plate, so the shell must lie in the global XY plane (any
# constant z). This is a numerical rule, not a flatness tolerance: the z coordinates of all nodes must be equal up to the
# rounding of a written coordinate. An INP holds decimal text of about seven or more significant digits, so two equal
# heights can differ by at most about 1e-7 of the coordinate magnitude after writing and reading; the z spread allowed
# is PLANAR_ROUNDOFF times the largest coordinate magnitude in the node data (0.3 micrometre for a 300 mm plate). A
# deliberately curved, folded, tilted or dented shell is far above that and is refused; nothing is flattened or rotated.
NOT_FLAT = "NOT_A_FLAT_PLATE_IN_XY"
PLANAR_ROUNDOFF = 1.0e-6
SOLID_BACKEND_NOTE = ("Research Tuning of a solid model needs a different forward model, a solid FE solve of every candidate; "
                      "this program has none that runs offline, and an Abaqus solve needs the owner's authorisation.")


@dataclass(frozen=True)
class InpCompatibility:
    inp_path: str
    verdict: str
    reason: str  # one or two sentences, user-readable
    facts: tuple  # (what, as read from the INP)
    includes: tuple  # (file named by *Include, found beside the INP)

    @property
    def supported(self) -> bool:
        return self.verdict == COMPATIBLE


class InpNotSupported(TuningRefused):
    """The INP is not a model this tool reads; ``report`` says what it is and why."""

    def __init__(self, report: InpCompatibility):
        super().__init__(report.reason)
        self.report = report


def element_family(element_type: str) -> str:
    kind = element_type.strip().upper()
    if kind.startswith("SC"):
        return "continuum shell"
    if re.match(r"S\d|STRI", kind):
        return "shell"
    if kind.startswith("C3D"):
        return "solid"
    return "other"


def _option(text: str, name: str) -> str:
    found = re.search(name + r"\s*=\s*(\"[^\"]*\"|[^,]+)", text, re.I)
    return found.group(1).strip().strip('"') if found else ""


def _count(lines: Sequence[str], start: int) -> int:
    count, previous = 0, ""
    for line in lines[start + 1:]:
        if line.startswith("*"):
            break
        if line.strip() and not previous.rstrip().endswith(","):
            count += 1
        previous = line if line.strip() else previous
    return count


def _inspect(path: Path, lines: Sequence[str], keyword: Sequence[tuple], data_after: Callable) -> InpCompatibility:
    def low(k):
        return k.lower()

    elements = {}
    for i, k in keyword:
        if low(k).startswith("*element") and not low(k).startswith("*element output"):
            kind = _option(k, "type").upper() or "?"
            elements[kind] = elements.get(kind, 0) + _count(lines, i)
    families = {element_family(kind) for kind in elements}
    sections = [k for _i, k in keyword if re.match(r"\*\w[\w ]*section\b", low(k)) and "controls" not in low(k)]
    shell_sections = [k for k in sections if low(k).startswith("*shell section")]
    solid_sections = [k for k in sections if low(k).startswith("*solid section")]
    includes = []
    for _i, k in keyword:
        if low(k).startswith("*include"):
            name = _option(k, "input")
            includes.append((name, bool(name) and (path.parent / name).is_file()))
    materials, current = [], None
    for i, k in keyword:
        if low(k).startswith("*material"):
            current = {"name": _option(k, "name"), "options": []}
            materials.append(current)
        elif current is not None and low(k).startswith(_MATERIAL_OPTIONS):
            current["options"].append((k, _numbers(data_after(i))))
        else:
            current = None
    nodes = []
    for i, k in keyword:
        if low(k) == "*node" or low(k).startswith("*node,"):
            for line in data_after(i):
                parts = [p for p in line.split(",") if p.strip()]
                if len(parts) >= 3:
                    nodes.append(tuple(float(p) for p in parts[1:4]) + (0.0,) * (4 - len(parts)))
    facts = [("Elements", "; ".join(f"{kind}: {n} ({element_family(kind)})" for kind, n in elements.items())
              or "no *Element in this file")]
    facts.append(("Sections", "; ".join(
        k.split(",")[0] + "".join(f", {o} {_option(k, o)}" for o in ("material", "orientation") if _option(k, o))
        for k in sections) or "no section in this file"))
    if shell_sections:
        first = _numbers(data_after(next(i for i, k in keyword if k == shell_sections[0]))[:1])
        facts.append(("Shell thickness", f"{first[0]:g}" if first else "not given on the *Shell Section line"))
    for material in materials:
        parts = []
        for option, values in material["options"]:
            head = option.split(",")[0]
            kind = _option(option, "type").upper()
            parts.append(f"{head}{' ' + kind if kind else ''} ({len(values)} values)" if head.lower() != "*density"
                         else f"*Density {values[0]:g}" if values else "*Density (no value)")
        facts.append((f"Material {material['name']}", "; ".join(parts) or "no material data"))
    if not materials:
        facts.append(("Materials", "no *Material in this file"))
    orientations = [_option(k, "name") for _i, k in keyword if low(k).startswith("*orientation")]
    facts.append(("Orientations", ", ".join(orientations) or "none"))
    if nodes:
        extent = [max(n[a] for n in nodes) - min(n[a] for n in nodes) for a in range(3)]
        facts.append(("Node extent x × y × z", " × ".join(f"{e:g}" for e in extent) + f" ({len(nodes)} nodes)"))
    else:
        facts.append(("Nodes", "no *Node data in this file"))
    facts.append(("*Include", "; ".join(f"{n or '(no input= file)'} ({'found' if ok else 'not found'} beside the INP, not read)"
                                         for n, ok in includes) or "none"))

    def report(verdict, reason):
        return InpCompatibility(str(path), verdict, reason, tuple(facts), tuple(includes))

    def missing(what):
        if includes:
            names = ", ".join(f"{n or '(unnamed)'} ({'found' if ok else 'not found'})" for n, ok in includes)
            verb = "are" if " and " in what else "is"
            return report(IN_INCLUDE, f"{what} {verb} not in this file; it may be in the included file(s) {names}. Research "
                                      "Tuning reads one self-contained INP and does not follow *Include.")
        return report(MISSING_DEFINITION, f"The INP has no {what}.")

    kinds = ", ".join(elements)
    if "solid" in families and "shell" not in families or (not elements and solid_sections and not shell_sections):
        return report(SOLID_MODEL, f"Solid model ({kinds or 'no *Element'}, {'*Solid Section' if solid_sections else 'no shell section'}"
                                   "): the Kirchhoff-Ritz surrogate of Research Tuning stands for a shell model and takes its "
                                   "thickness from a *Shell Section. A solid model is not converted to a shell and no thickness "
                                   "is taken from the mesh. " + SOLID_BACKEND_NOTE)
    if "continuum shell" in families and "shell" not in families:
        return report(SOLID_MODEL, f"Continuum-shell model ({kinds}): its thickness comes from the mesh, not from a "
                                   "*Shell Section, and it is not converted here. " + SOLID_BACKEND_NOTE)
    if "shell" in families and families - {"shell"}:
        return report(MIXED_ELEMENTS, f"The INP mixes element families ({kinds}); Research Tuning reads a model of shell "
                                      "elements only.")
    if elements and "shell" not in families:
        return report(NO_SHELL_ELEMENTS, f"The INP has no shell elements ({kinds}); Research Tuning reads a shell model only.")
    if not materials:
        return missing("*Material")
    if len(materials) != 1:
        return report(MORE_THAN_ONE, f"The INP holds {len(materials)} materials; this tool reads exactly one homogeneous "
                                     "material.")
    options = {opt.split(",")[0].strip().lower(): (opt, values) for opt, values in materials[0]["options"]}
    absent = [name for name, key in (("*Elastic", "*elastic"), ("*Density", "*density")) if key not in options]
    if not shell_sections and not sections:
        absent.append("*Shell Section")
    if absent:
        return missing(" and ".join(absent) if len(absent) < 3 else "*Elastic, *Density and *Shell Section")
    if not shell_sections:
        return report(NO_SHELL_ELEMENTS, "The INP has no *Shell Section (" + ", ".join(k.split(",")[0] for k in sections)
                      + "); Research Tuning reads a shell model only.")
    other = [o.split(",")[0] for o, _v in materials[0]["options"] if o.lower().startswith(_NOT_MODAL)]
    if other:
        return report(UNSUPPORTED_MATERIAL, f"The material has {', '.join(other)}; this tool reads a linear elastic "
                                            "orthotropic material only.")
    elastic, values = options["*elastic"]
    kind = (_option(elastic, "type") or "ISOTROPIC").upper()
    wanted = {"ENGINEERING CONSTANTS": 9, "LAMINA": 6}.get(kind)
    if wanted is None or len(values) < wanted:
        return report(UNSUPPORTED_MATERIAL, f"*Elastic type {kind} with {len(values)} values is not an orthotropic "
                                            "definition this tool reads.")
    if len(values) != wanted or _option(elastic, "dependencies"):
        return report(UNSUPPORTED_MATERIAL, f"*Elastic type {kind} holds {len(values)} values; this tool reads one "
                                            f"temperature-independent set of {wanted}.")
    if not options["*density"][1]:
        return missing("*Density value")
    if any("composite" in low(k) for k in shell_sections):
        return report(COMPOSITE_LAYUP, "The shell section is a composite layup; this tool converts one homogeneous layer only.")
    if len(shell_sections) > 1:
        return report(MORE_THAN_ONE, "The INP holds more than one shell section.")
    if not nodes:
        return missing("*Node block")
    low_z, high_z = min(n[2] for n in nodes), max(n[2] for n in nodes)
    allowed = PLANAR_ROUNDOFF * max(abs(c) for n in nodes for c in n)
    if not high_z - low_z <= allowed:
        return report(NOT_FLAT, f"The shell model ({kinds or 'elements not in this file'}) is not a flat plate in the global "
                                f"XY plane: its nodes span z from {low_z:g} to {high_z:g}, more than the rounding of a "
                                f"written coordinate ({allowed:.3g}). The Kirchhoff-Ritz surrogate of Research Tuning stands "
                                "for one flat rectangular plate; a curved, folded or tilted shell is not flattened or "
                                "rotated here.")
    note = " The included file(s) were not read." if includes else ""
    return report(COMPATIBLE, f"Shell model ({kinds or 'elements not in this file'}, one *Shell Section, one orthotropic "
                              f"material): Research Tuning can read it.{note}")


def _keywords(path: Path):
    lines = path.read_text(encoding="latin-1").splitlines()
    keyword = [(i, line.strip()) for i, line in enumerate(lines) if line.startswith("*") and not line.startswith("**")]

    def data_after(index: int) -> list:
        out = []
        for line in lines[index + 1:]:
            if line.startswith("*"):
                break
            out.append(line)
        return out

    return lines, keyword, data_after


def inspect_inp(path) -> InpCompatibility:
    """What the INP holds and whether this tool can read it. Read only; *Include files are named, not opened."""
    path = Path(path)
    lines, keyword, data_after = _keywords(path)
    return _inspect(path, lines, keyword, data_after)


def read_inp(path) -> AbaqusPlateInputs:
    """The material, density, shell thickness and plan of a single-part, single-material shell plate INP. Read only.
    Anything else is refused with ``InpNotSupported``, whose report says what the INP is."""
    path = Path(path)
    lines, keyword, data_after = _keywords(path)
    report = _inspect(path, lines, keyword, data_after)
    if not report.supported:
        raise InpNotSupported(report)

    materials = [(i, k) for i, k in keyword if k.lower().startswith("*material")]
    if len(materials) != 1:
        raise TuningRefused(f"The INP holds {len(materials)} materials; this tool reads exactly one homogeneous material.")
    name = re.search(r"name\s*=\s*([^,]+)", materials[0][1], re.I).group(1).strip()
    elastic = density = section = None
    for i, k in keyword:
        low = k.lower()
        if low.startswith("*elastic") and i > materials[0][0]:
            elastic = (k, _numbers(data_after(i)))
        elif low.startswith("*density") and i > materials[0][0]:
            density = _numbers(data_after(i))
        elif low.startswith("*shell section"):
            if section is not None:
                raise TuningRefused("The INP holds more than one shell section.")
            section = (k, _numbers(data_after(i)[:1]))
    if elastic is None or density is None or section is None:
        raise TuningRefused("The INP has no *Elastic, *Density or *Shell Section to read.")
    kind = (re.search(r"type\s*=\s*([^,]+)", elastic[0], re.I) or [None, "ISOTROPIC"])[1].strip().upper()
    values = elastic[1]
    if kind == "ENGINEERING CONSTANTS" and len(values) >= 9:
        E1, E2, E3, nu12, nu13, nu23, G12, G13, G23 = values[:9]
    elif kind == "LAMINA" and len(values) >= 6:
        (E1, E2, nu12, G12, G13, G23), E3, nu13, nu23 = values[:6], None, None, None
    else:
        raise TuningRefused(f"*Elastic type {kind} with {len(values)} values is not an orthotropic definition this tool reads.")
    if "composite" in section[0].lower():
        raise TuningRefused("The shell section is a composite layup; this tool converts one homogeneous layer only.")
    nodes = []
    for i, k in keyword:
        if k.lower() == "*node":
            for line in data_after(i):
                parts = [p for p in line.split(",") if p.strip()]
                if len(parts) >= 3:
                    nodes.append((float(parts[1]), float(parts[2])))
            break
    if not nodes:
        raise TuningRefused("The INP has no *Node block for the plate plan.")
    xs, ys = [n[0] for n in nodes], [n[1] for n in nodes]
    return AbaqusPlateInputs(str(path), _sha(path), name, kind, E1, E2, E3, nu12, nu13, nu23, G12, G13, G23, density[0],
                             section[1][0], max(xs) - min(xs), max(ys) - min(ys),
                             any(k.lower().startswith("*orientation") for _i, k in keyword))


def read_dat_frequencies(path) -> tuple:
    """(mode, Hz) of the eigenvalue output table of an Abaqus .dat, as written. Read only."""
    rows = []
    text = Path(path).read_text(encoding="latin-1")
    start = text.find("E I G E N V A L U E    O U T P U T")
    if start < 0:
        raise TuningRefused("The .dat holds no eigenvalue output.")
    for line in text[start:].splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 4 and parts[0].isdigit():
            try:
                rows.append((int(parts[0]), float(parts[3])))
            except ValueError:
                continue
        elif rows and ("P A R T I C I P A T I O N" in line or "E F F E C T I V E" in line):
            break
    if not rows:
        raise TuningRefused("No eigenvalue rows were found in the .dat.")
    return tuple(rows)


# ---------------------------------------------------------------------------------------------- constitutive conversion


def bending_stiffness(E1: float, E2: float, nu12: float, G12: float, thickness_mm: float) -> PlateBendingParameters:
    """Homogeneous orthotropic Kirchhoff plate, MPa and mm in, N*m out (1 N*mm = 1e-3 N*m)."""
    nu21 = nu12 * E2 / E1
    factor = 1.0 - nu12 * nu21
    if factor <= 0.0:
        raise TuningRefused("1 - nu12*nu21 must be positive.")
    t3 = thickness_mm ** 3 / 12.0 * 1.0e-3
    return PlateBendingParameters(D11=E1 / factor * t3, D22=E2 / factor * t3, D12=nu12 * E2 / factor * t3, D66=G12 * t3)


def _moduli(names: Sequence[str], values: Sequence[float], base: AbaqusPlateInputs) -> dict:
    found = dict(zip(names, values))
    if "E" in found:
        return {"E1": found["E"], "E2": found["E"], "G12": found["G12"]}
    return {"E1": found["E1"], "E2": found["E2"], "G12": found["G12"]}


def reciprocal_nu(nu12: float, E1: float, E2: float) -> float:
    """nu21 = nu12 E2 / E1: the Poisson ratio of the same material along its other axis."""
    return float(nu12) * float(E2) / float(E1)


def minimum_nu(minimum: Mapping, held: float) -> float:
    """nu12 (along x) that belongs to a listed minimum: its own one where the material axes are turned by 90 degrees, the
    held one otherwise and in a result of before ABM-PLATE-H-01."""
    value = minimum.get("nu12")
    return float(held) if value is None else float(value)


AS_STATED, TURNED = "AS_STATED", "TURNED_90"  # where material direction 1 (the one nu12 is stated for) lies: along x, along y


def is_turned(minimum: Mapping, held: float) -> bool:
    """Whether a listed minimum has the material axes turned by 90 degrees against the statement of nu12. The stored orientation
    says it (ABM-PLATE-H-01-F1); a result of before it is read from its nu12 along x."""
    if minimum.get("orientation") in (AS_STATED, TURNED):
        return minimum["orientation"] == TURNED
    return abs(minimum_nu(minimum, held) - float(held)) > 1.0e-9 * max(1.0, abs(float(held)))


def numerical_alternatives(status: str, minima: Sequence[Mapping]) -> list:
    """Every numerical alternative of a fit with its E1, E2 and G12 along the FE axes, in the fit's own order; none is chosen.
    [] for a status that gives no usable numbers."""
    labels = {SUPPORTED: ["estimate"], MIRROR: ["assignment A", "assignment B"],
              STARTS_DISAGREE: [f"competing minimum {k}" for k in range(1, len(minima) + 1)]}.get(status, [])
    return [{"alternative": label, "E1": m["values"].get("E", m["values"].get("E1")),
             "E2": m["values"].get("E", m["values"].get("E2")), "G12": m["values"]["G12"],
             **{key: m[key] for key in ("nu12", "orientation", "nu12_material") if m.get(key) is not None}}
            for label, m in zip(labels, minima)]


BENDING_BASIS = ("D11 = E1 t^3 / (12 (1 - nu12 nu21)), D22 = E2 t^3 / (12 (1 - nu12 nu21)), D12 = nu12 D22, D66 = G12 t^3 / 12, "
                 "nu21 = nu12 E2 / E1: the conversion the fit itself used, with the thickness and nu12 of that fit.")
BENDING_FRAME = ("Direction 1 is FE X and direction 2 is FE Y of the plate. They are plate directions, not identified fibre or "
                 "material axes.")


def bending_estimates(result: "TuningResult") -> dict:
    """The bending stiffnesses (N m) of every numerical alternative of a finished fit, by ``bending_stiffness`` from the numbers
    of the result and the thickness and nu12 its forward model used. No solve; {} for a cancelled run."""
    if result.status == CANCELLED:
        return {}
    thickness = result.specimen["used_values"]["thickness_mm"] if result.specimen else result.inputs["thickness_mm"]
    nu12 = result.fitted["nu12"]
    found = numerical_alternatives(result.status, result.minima)
    for item in found:
        stiffness = bending_stiffness(item["E1"], item["E2"], minimum_nu(item, nu12), item["G12"], thickness)
        item.update(D11=stiffness.D11, D22=stiffness.D22, D12=stiffness.D12, D66=stiffness.D66)
    return {"basis": BENDING_BASIS, "frame": BENDING_FRAME, "thickness_mm": thickness,
            "thickness_origin": result.specimen["origin"]["thickness_mm"] if result.specimen else FROM_INP, "nu12": nu12,
            "diagnostic_only": result.status == STARTS_DISAGREE or result.fit_quality.get("verdict") != FIT_WITHIN,
            "alternatives": found,
            "reason": "" if found else f"The optimizer status {result.status} gives no estimate, so there is no stiffness to report."}


def _check_saved_bending(result: "TuningResult") -> None:
    """A saved stiffness part must follow from the saved result; it is not corrected. An earlier export has none."""
    saved = result.bending
    if not saved:
        return
    expected = bending_estimates(result)
    same = set(saved) == set(expected) and len(saved["alternatives"]) == len(expected["alternatives"]) and all(
        saved[key] == expected[key] for key in ("basis", "frame", "thickness_origin", "diagnostic_only", "reason"))
    pairs = [(saved, expected, ("thickness_mm", "nu12"))] + [
        (a, b, ("E1", "E2", "G12", "D11", "D22", "D12", "D66")) for a, b in zip(saved["alternatives"], expected["alternatives"])]
    same = same and all(a["alternative"] == b["alternative"] and set(a) == set(b) for a, b, _keys in pairs[1:]) and all(
        math.isclose(a[key], b[key], rel_tol=1.0e-9) for a, b, keys in pairs for key in keys)
    if not same:
        raise TuningRefused("The export is damaged: its bending stiffnesses do not follow from its own result.")


# ---------------------------------------------------------------------------------------------- the surrogate


@dataclass(frozen=True)
class Surrogate:
    inputs: AbaqusPlateInputs
    degree: int = 14
    mode_count: int = 24

    def solution(self, E1: float, E2: float, G12: float):
        """The Ritz solve itself (frequencies and shapes), for a caller that follows branches by shape (ABM-AUD-5)."""
        config = RitzNumericalConfig(self.degree, self.degree, self.mode_count)
        stiffness = bending_stiffness(E1, E2, self.inputs.nu12, G12, self.inputs.thickness_mm)
        return solve_ritz(self.inputs.geometry(), stiffness, config)

    def frequencies(self, E1: float, E2: float, G12: float) -> np.ndarray:
        return np.asarray(self.solution(E1, E2, G12).frequencies_hz, dtype=float)


def surrogate_discrepancy(surrogate: Surrogate, fe_elastic) -> tuple:
    """(rank, FE mode, FE Hz, Ritz Hz, Ritz/FE - 1) at the INP's own constants, by rank of the elastic spectra."""
    base = surrogate.inputs
    ritz = surrogate.frequencies(base.E1, base.E2, base.G12)
    return tuple((rank + 1, mode, hz, float(ritz[rank]), float(ritz[rank] / hz - 1.0))
                 for rank, (mode, hz) in enumerate(fe_elastic) if rank < ritz.size)


# ---------------------------------------------------------------------------------------------- the tuning


@dataclass(frozen=True)
class Observation:
    record: int  # the experimental record number, as read
    hz: float
    role: str  # FIT, HOLDOUT or EXCLUDED
    surrogate_rank: int  # 1-based elastic rank of the surrogate this frequency is compared with (the declared hypothesis)


@dataclass(frozen=True)
class TuningRequest:
    observations: tuple
    parameterization: str = TIED
    correspondence: str = RANK_ORDER
    search_factor: float = 10.0  # bounds: the data-scaled start divided and multiplied by this factor
    degree: int = 14
    # ABM-AUD-5, optional: (surrogate, E1, E2, G12) -> frequencies in which place rank - 1 holds the frequency of the
    # BRANCH that was fixed as that rank (followed by Ritz shape), not of whatever mode has that rank now. Without it
    # the spectrum is the ascending one, as before. It is no part of the request's identity or of its saved form.
    tracked_spectrum: Optional[Callable] = field(default=None, compare=False, repr=False)
    specimen: tuple = ()  # MAT-5: SpecimenOverride items used in place of the INP values; () keeps the INP
    # ORTHOTROPIC-ESTIMATION-R2, optional and stated by the user, in MPa: where the search starts, ((name, value), ...), and
    # the range of a parameter, ((name, low, high), ...). A name left out keeps the start or the range taken from the data.
    initial: tuple = ()
    bounds: tuple = ()

    def fit_rows(self) -> tuple:
        return tuple(o for o in self.observations if o.role == FIT)


# ---------------------------------------------------------------------------------------------- ORTHOTROPIC-ESTIMATION-R2
# Three different things: the START of the search (from the data, or stated), its RANGE (from the data, or stated) and the
# INP / reference constants, which are for comparison only and set neither.

DOMAIN_NOTE = ("E1 and E2 share one range, so the range itself prefers neither plate direction: the lower of their two "
               "data-scaled starts divided by the search factor, to the higher one multiplied by it.")
RECIPROCITY = "E2/E1 (limit 1/nu12² of the fixed nu12)"  # how the admissibility limit is named among the active limits
ADMISSIBLE_MARGIN = 1.0e-6  # 1 - nu12 nu21 of every evaluated point is above it (numerical; the condition itself is > 0)
RECIPROCITY_NEAR = 1.0e-3  # ln distance to the limit within which a minimum is reported as lying on it (numerical)


def ratio_limit(nu12: float) -> float:
    """The largest admissible E2 / E1 at a fixed nu12: 1 - nu12 nu21 > 0 with nu21 = nu12 E2 / E1."""
    return math.inf if nu12 == 0.0 else (1.0 - ADMISSIBLE_MARGIN) / (nu12 * nu12)


def search_problems(request: "TuningRequest", nu12: float) -> list:
    """Why the stated start and ranges cannot be used, every reason; [] when they can (or when none is stated)."""
    names = PARAMETERIZATIONS[request.parameterization]
    problems, limits = [], {}

    def positive(value) -> bool:
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value > 0.0

    for what, items in (("initial value", request.initial), ("search range", request.bounds)):
        given = [item[0] for item in items]
        for name in sorted(set(given)):
            if name not in names:
                problems.append(f"A {what} is stated for {name}, which the form {request.parameterization} does not fit.")
            elif given.count(name) > 1:
                problems.append(f"The {what} of {name} is stated more than once.")
    for name, low, high in request.bounds:
        if not (positive(low) and positive(high)):
            problems.append(f"The search range of {name} needs two positive numbers in MPa.")
        elif not low < high:
            problems.append(f"The search range of {name} must go from a lower to a higher value.")
        else:
            limits[name] = (low, high)
    for name, value in request.initial:
        if not positive(value):
            problems.append(f"The initial value of {name} must be a positive number in MPa.")
        elif name in limits and not limits[name][0] < value < limits[name][1]:
            problems.append(f"The initial value of {name}, {value:g} MPa, is not inside its stated range {limits[name][0]:g} to "
                            f"{limits[name][1]:g} MPa.")
    if "E1" in names and "E1" in limits and "E2" in limits and limits["E2"][0] / limits["E1"][1] >= ratio_limit(nu12):
        problems.append(f"No E1 and E2 of the stated ranges are admissible with nu12 = {nu12:g}: E2 / E1 must stay below "
                        f"1 / nu12² = {ratio_limit(nu12):.4g}.")
    values = dict(request.initial)
    if not problems and "E1" in values and "E2" in values and values["E2"] / values["E1"] >= ratio_limit(nu12):
        problems.append(f"The initial E1 and E2 are not admissible with nu12 = {nu12:g}: E2 / E1 must stay below 1 / nu12² = "
                        f"{ratio_limit(nu12):.4g}.")
    return problems


def _search_domain(names, x0: np.ndarray, request: "TuningRequest") -> tuple:
    """(start, lower, upper) in ln p. ``x0``: the data-scaled start. The default range is ``DOMAIN_NOTE``; a stated start or
    range replaces it for the parameter it names, and no stated value changes the range of another one."""
    low, high = x0 - math.log(request.search_factor), x0 + math.log(request.search_factor)
    if "E1" in names:
        pair = [names.index("E1"), names.index("E2")]
        low[pair], high[pair] = low[pair].min(), high[pair].max()
    for name, lowest, highest in request.bounds:
        low[names.index(name)], high[names.index(name)] = math.log(lowest), math.log(highest)
    start = x0.copy()
    for name, value in request.initial:
        k = names.index(name)
        if not low[k] < math.log(value) < high[k]:
            raise TuningRefused(f"The initial value of {name}, {value:g} MPa, is outside the search range {math.exp(low[k]):.4g} "
                                f"to {math.exp(high[k]):.4g} MPa taken from the data. State a range for {name} as well, or a "
                                "larger search factor.")
        start[k] = math.log(value)
    return start, low, high


def default_ranks(records: Sequence[tuple]) -> dict:
    """{record: rank} of the default hypothesis: the place of every record in the frequency order of the FULL measured set
    (equal frequencies: by record number). It does not depend on any role, so no role change can renumber a record."""
    ordered = sorted(records, key=lambda item: (float(item[1]), item[0]))
    return {record: rank for rank, (record, _hz) in enumerate(ordered, start=1)}


def observations_by_rank(records: Sequence[tuple], holdout: Sequence[int] = (), excluded: Sequence[int] = (),
                         declared: Optional[Mapping[int, int]] = None) -> tuple:
    """Experimental (record, Hz) as observations.

    Default rank hypothesis: the k-th lowest record of the FULL measured set against surrogate rank k (``default_ranks``).
    A HOLDOUT record keeps that rank. An EXCLUDED record has no active rank (0), and its place is NOT taken by another
    record: every remaining record keeps the rank it had (ABM-AUD-1; the ranks used to be renumbered over the kept
    records). A declared mapping {record: rank} replaces the default for the records it names, and only for them.

    Refused: a record number given twice, a role or a declared rank naming a record that is not there, a record that is
    both HOLDOUT and EXCLUDED, a declared rank for an EXCLUDED record. Whether the resulting ranks are valid (whole,
    positive, in range, unique) is checked by ``validate_correspondence``."""
    numbers = [record for record, _hz in records]
    repeated = sorted({record for record in numbers if numbers.count(record) > 1})
    if repeated:
        raise TuningRefused("The experimental set holds record(s) " + ", ".join(map(str, repeated)) + " more than once; "
                            "a record number must be unique.")
    known = set(numbers)
    holdout, excluded = set(holdout), set(excluded)
    for name, chosen in (("HOLDOUT", holdout), ("EXCLUDED", excluded)):
        absent = sorted(chosen - known)
        if absent:
            raise TuningRefused(f"The {name} role names record(s) " + ", ".join(map(str, absent)) + " that the "
                                "experimental set does not hold.")
    both = sorted(holdout & excluded)
    if both:
        raise TuningRefused("Record(s) " + ", ".join(map(str, both)) + " are given as both HOLDOUT and EXCLUDED.")
    unknown = sorted(set(declared or {}) - known)
    if unknown:
        raise TuningRefused("The declared ranks name record(s) " + ", ".join(map(str, unknown)) + " that the experimental "
                            "set does not hold.")
    declared_excluded = sorted(set(declared or {}) & excluded)
    if declared_excluded:
        raise TuningRefused("The declared ranks name EXCLUDED record(s) " + ", ".join(map(str, declared_excluded)) + "; "
                            "an excluded record has no rank.")
    default = default_ranks(records)
    rows = []
    for record, hz in records:
        if record in excluded:
            rows.append(Observation(record, float(hz), EXCLUDED, 0))
            continue
        target = (declared or {}).get(record, default[record])
        if isinstance(target, float) and target.is_integer():
            target = int(target)
        rows.append(Observation(record, float(hz), HOLDOUT if record in holdout else FIT, target))
    return tuple(sorted(rows, key=lambda o: o.record))


def correspondence_summary(observations: Sequence[Observation], method: str = RANK_ORDER, legacy: bool = False) -> dict:
    """What correspondence a set of observations states, in words and in data: the default ranks of the full set, the
    records whose rank was declared otherwise, the EXCLUDED records and the surrogate ranks left without a measured record.
    ``legacy``: observations saved by a version that renumbered the kept records; they are described as saved."""
    default = default_ranks([(o.record, o.hz) for o in observations])
    active = [o for o in observations if o.role in (FIT, HOLDOUT)]
    excluded = sorted(o.record for o in observations if o.role == EXCLUDED)
    declared = {} if legacy else {o.record: o.surrogate_rank for o in active if o.surrogate_rank != default[o.record]}
    ranks = {o.record: o.surrogate_rank for o in active}
    whole = [rank for rank in ranks.values() if isinstance(rank, int) and not isinstance(rank, bool) and rank >= 1]
    used = set(whole)
    unmatched = [rank for rank in range(1, max(whole) + 1) if rank not in used] if whole else []
    lowest = min(observations, key=lambda o: (o.hz, o.record)) if observations else None
    notes, lowest_note = [], ""
    if legacy:
        notes.append("Saved by an earlier program version, shown as saved: that version gave the default ranks to the "
                     "kept records only, so the records above an EXCLUDED one were renumbered. The current version "
                     "keeps every record's rank.")
    else:
        notes.append("Default hypothesis: every record takes its rank in the frequency order of the full measured set "
                     f"({len(observations)} records). A HOLDOUT or EXCLUDED record keeps its place in that order, so no "
                     "role change renumbers another record.")
    if declared:
        notes.append("Declared by the user: " + ", ".join(
            f"record {record} -> rank {rank} (default {default[record]})" for record, rank in sorted(declared.items())) + ".")
    if excluded:
        notes.append("EXCLUDED by the user: record(s) " + ", ".join(map(str, excluded)) + ". They have no active rank and "
                     "no other record takes their place.")
    if lowest is not None and lowest.role == EXCLUDED and not legacy:
        above = sorted(active, key=lambda o: (o.hz, o.record))
        lowest_note = f"The lowest measured record {lowest.record} ({lowest.hz:.4f} Hz) is EXCLUDED by the user."
        if above and above[0].record in declared:
            lowest_note += (f" Record {above[0].record} is compared with surrogate rank {above[0].surrogate_rank} because "
                            f"the user declared it (its default rank is {default[above[0].record]}); that is the user's "
                            "hypothesis, not an established mode identity.")
        elif above:
            lowest_note += (f" Record {above[0].record} stays at surrogate rank {above[0].surrogate_rank}: it is not "
                            "treated as the first mode.")
        notes.append(lowest_note)
    if unmatched:
        notes.append("Surrogate rank(s) " + ", ".join(map(str, unmatched)) + " below the highest used rank have no "
                     "measured record in this fit.")
    return {
        "method": method, "legacy_renumbered_ranks": bool(legacy and excluded),
        "identity": "FREQUENCY_RANK_HYPOTHESIS — NOT_A_MODE_IDENTITY",
        "identity_note": ("Frequencies are matched by rank only. No shape is compared, and the frequencies alone cannot "
                          "show whether a measured mode is missing or extra; a mode identity is not established."),
        "default_ranks": default, "ranks": ranks, "declared": declared, "excluded_records": excluded,
        "holdout_records": sorted(o.record for o in observations if o.role == HOLDOUT),
        "lowest_measured_record": None if lowest is None else lowest.record,
        "lowest_measured_role": None if lowest is None else lowest.role,
        "lowest_excluded_note": lowest_note, "unmatched_ranks": unmatched, "notes": notes,
    }


MAX_SURROGATE_RANK = 60  # the highest elastic rank a correspondence may name (the surrogate solves up to it plus a margin)


def validate_correspondence(observations: Sequence[Observation], max_rank: int = MAX_SURROGATE_RANK) -> None:
    """Every included (FIT or HOLDOUT) observation needs a whole, positive, in-range and unique surrogate rank. Raises
    ``TuningRefused`` with every problem found; nothing is optimized on an invalid correspondence."""
    included = [o for o in observations if o.role in (FIT, HOLDOUT)]
    problems = []
    for o in included:
        if isinstance(o.surrogate_rank, bool) or not isinstance(o.surrogate_rank, int):
            problems.append(f"record {o.record}: the rank {o.surrogate_rank!r} is not a whole number")
        elif o.surrogate_rank < 1:
            problems.append(f"record {o.record}: the rank {o.surrogate_rank} is not positive")
        elif o.surrogate_rank > max_rank:
            problems.append(f"record {o.record}: the rank {o.surrogate_rank} is above the highest allowed rank {max_rank}")
    seen = {}
    for o in included:
        seen.setdefault(o.surrogate_rank, []).append(o.record)
    for rank, records in sorted((k, v) for k, v in seen.items() if len(v) > 1 and isinstance(k, int)):
        problems.append(f"rank {rank} is assigned to records {', '.join(map(str, records))}: each surrogate rank may "
                        "match only one experimental record")
    if problems:
        raise TuningRefused("The frequency correspondence is invalid: " + "; ".join(problems) + ".")


REFERENCE_MPA = 1000.0  # the arbitrary common modulus the data-scaled start begins from; not an INP value


class _Cancelled(Exception):
    pass


class _Problem:
    """One surrogate, one parameterization, one set of FIT rows: the spectrum, the residuals and their Jacobian."""

    def __init__(self, inputs, names, rows, degree, cancel, progress, tracked=None, rotated=False):
        top = max(o.surrogate_rank for o in rows)
        self.surrogate = Surrogate(inputs, degree, max(top + 4, 12))
        self.inputs, self.names, self.rows, self.cancel, self.progress = inputs, names, rows, cancel, progress
        self.degree, self.top = degree, top
        self.tracked = tracked  # ABM-AUD-5: TuningRequest.tracked_spectrum, or None for the ascending spectrum
        # ABM-PLATE-H-01: the stated nu12 belongs to material direction 1. ``rotated``: direction 1 lies along y, so along x
        # the plate has nu12 E1 / E2 (reciprocity), and the same material is turned by 90 degrees, not replaced by another.
        self.rotated = bool(rotated) and "E1" in names and inputs.nu12 != 0.0
        self.count = 0

    def turned(self) -> "_Problem":
        return _Problem(self.inputs, self.names, self.rows, self.degree, self.cancel, self.progress, self.tracked,
                        not self.rotated)

    def nu12(self, x: np.ndarray) -> float:
        """The Poisson ratio along x at the point ``x`` of the search."""
        if not self.rotated:
            return self.inputs.nu12
        return self.inputs.nu12 * math.exp(float(x[self.names.index("E1")] - x[self.names.index("E2")]))

    def step(self) -> None:
        """One solve is about to start: it is counted and told, or the calculation ends here when it was cancelled."""
        if self.cancel is not None and self.cancel.is_set():
            raise _Cancelled()
        self.count += 1
        if self.progress is not None:
            self.progress(self.count)

    def spectrum(self, x: np.ndarray) -> np.ndarray:
        self.step()
        moduli = _moduli(self.names, np.exp(x), self.inputs)
        surrogate = self.surrogate
        if self.rotated:
            surrogate = replace(surrogate, inputs=replace(self.inputs, nu12=self.nu12(x)))
        if self.tracked is not None:
            return np.asarray(self.tracked(surrogate, moduli["E1"], moduli["E2"], moduli["G12"]), dtype=float)
        return surrogate.frequencies(moduli["E1"], moduli["E2"], moduli["G12"])

    def ratio_room(self, x: np.ndarray) -> float:
        """ln distance of E2 / E1 to its admissible limit at the fixed nu12; not positive: the point is inadmissible."""
        if "E1" not in self.names:
            return math.inf if abs(self.inputs.nu12) < 1.0 else -math.inf
        i, j = self._pair()
        return math.log(ratio_limit(self.inputs.nu12)) - float(x[j] - x[i])

    def _pair(self) -> tuple:
        """The places of the moduli along material directions 1 and 2."""
        i, j = self.names.index("E1"), self.names.index("E2")
        return (j, i) if self.rotated else (i, j)

    def admissible_start(self, x: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> np.ndarray:
        """``x`` inside the range and admissible: E1 is raised and E2 lowered alike until E2 / E1 is half the limit, as far
        as the range lets them."""
        x = np.clip(x, lower + 1e-9, upper - 1e-9)
        for _pass in range(2):  # when one of the two meets its end of the range, the other takes the rest
            short = math.log(2.0) - self.ratio_room(x)
            if short <= math.log(2.0):  # already admissible
                break
            i, j = self._pair()
            x[i], x[j] = min(x[i] + short / 2, upper[i] - 1e-9), max(x[j] - short / 2, lower[j] + 1e-9)
        if self.ratio_room(x) <= 0.0:
            i, j = self._pair()
            x[i], x[j] = upper[i] - 1e-9, lower[j] + 1e-9
        if self.ratio_room(x) <= 0.0:
            raise TuningRefused(f"The search range holds no E1 and E2 that are admissible with nu12 = {self.inputs.nu12:g}: E2 / "
                                f"E1 must stay below 1 / nu12² = {ratio_limit(self.inputs.nu12):.4g}.")
        return x

    def residual(self, x, rows=None):
        """The residuals; infinite at an inadmissible point (1 - nu12 nu21 not positive), which is never solved: the
        optimizer refuses such a trial step and shortens it, so no accepted point is inadmissible."""
        if self.ratio_room(x) <= 0.0:
            return np.full(len(rows or self.rows), math.inf)
        return _residuals(self.spectrum(x), rows or self.rows)

    def jacobian(self, x, rows=None, step=1.0e-5):
        columns = []
        for j in range(x.size):
            up, down = x.copy(), x.copy()
            up[j] += step
            down[j] -= step
            if min(self.ratio_room(up), self.ratio_room(down)) <= 0.0:  # beside the limit: the admissible side alone
                inner, sign = (down, 1.0) if self.ratio_room(up) <= 0.0 else (up, -1.0)
                columns.append(sign * (self.residual(x, rows) - self.residual(inner, rows)) / step)
                continue
            columns.append((self.residual(up, rows) - self.residual(down, rows)) / (2 * step))
        return np.column_stack(columns)

    def data_scaled_start(self) -> tuple:
        """A start from the data alone: every modulus at REFERENCE_MPA, then (1) the common factor that the geometric mean
        of the FIT frequencies asks for (f ~ sqrt(modulus) at fixed geometry and surface mass), and (2) one linearized
        least-squares step that splits it between the parameters. Returns (x0, common factor, note)."""
        reference = np.full(len(self.names), math.log(REFERENCE_MPA))
        mismatch = -self.residual(reference)  # ln(f_exp / f_ref)
        common = 2.0 * float(np.mean(mismatch))
        scaled = reference + common
        sensitivity = self.jacobian(scaled)
        step, *_ = np.linalg.lstsq(sensitivity, -self.residual(scaled), rcond=None)
        step = np.clip(step, -math.log(5.0), math.log(5.0))
        return scaled + step, math.exp(common), ("reference modulus 1000 MPa, common factor from the mean log frequency "
                                                 "ratio, one linearized split step")


def _swap(names, x: np.ndarray) -> np.ndarray:
    swapped = x.copy()
    if "E1" in names:
        i, j = names.index("E1"), names.index("E2")
        swapped[i], swapped[j] = x[j], x[i]
    return swapped


def _same_point(a: np.ndarray, b: np.ndarray) -> bool:
    return float(np.max(np.abs(np.exp(a - b) - 1.0))) <= START_AGREEMENT


def _same_minimum(a: Mapping, b: Mapping) -> bool:
    """The same moduli with the same nu12 along x."""
    first, second = a.get("nu12") or 0.0, b.get("nu12") or 0.0
    return _same_point(a["x"], b["x"]) and abs(first - second) <= START_AGREEMENT * max(1.0, abs(second))


def _collect(starts: Sequence[dict], lower: np.ndarray, upper: np.ndarray) -> dict:
    """The one selection rule of every search (PMI-01A): the distinct end points of the CONVERGED starts in ascending cost,
    so the lowest-cost one of a group of equal points represents it, and the first of them is the selected solution. A
    start that did not converge stays in ``starts`` with its message; its end point is no minimum. When no start
    converged there is NO minimum (``minima`` is empty): ``x`` is then the lowest end point, for diagnosis only."""
    minima = []
    for item in sorted((s for s in starts if s["success"]), key=lambda s: s["cost"]):
        if not any(_same_minimum(item, m) for m in minima):
            minima.append(item)
    lead = minima[0] if minima else min(starts, key=lambda s: s["cost"])
    return {"x": lead["x"], "rotated": bool(lead.get("rotated")), "starts": list(starts), "minima": minima, "lower": lower, "upper": upper}


def _at_bound(names, x: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> list:
    return [n for n, v, lo, hi in zip(names, x, lower, upper) if v - lo < 1e-6 or hi - v < 1e-6]


# ORTHOTROPIC-ESTIMATION-R2: the survey before the last starts. The rank order of the plate's modes changes with E2 / E1 and
# G12 / E, so the cost has many local minima, and starts around one point can all end in wrong ones even for exact data. At
# a fixed plan and nu12 every frequency goes exactly as the root of a common factor of E1, E2 and G12: the shape of the
# spectrum depends on the two ratios only, and the best common factor of a point follows without a solve. The spectra over a
# grid of the two ratios are solved once and serve every fit of the same plan, nu12 and basis (the leave-one-out fits too).
SURVEY_RATIO = 40.0  # E2 / E1 from 1/40 to 40, as far as it is admissible and inside the range (numerical)
SURVEY_SHEAR = (0.01, 3.0)  # G12 / sqrt(E1 E2) (numerical)
SURVEY_STEP = 0.25  # the step of both in ln (numerical)
SURVEY_STARTS = 8  # how many of its local minima are refined by the optimizer, lowest cost first (numerical)
SURVEY_BETWEEN = 4  # the spectra are interpolated to this many parts of a step before the minima are read (numerical)
SURVEY_DEGREE = 10  # basis degree of the survey for ranks up to 12; it only places starts, every fit uses the chosen degree
_surveys: dict = {}
_surveys_lock = threading.Lock()


def _survey(problem: "_Problem") -> tuple:
    """(ln E2/E1 values, ln G12/sqrt(E1 E2) values, ln f of [ratio, shear, rank]) at unit thickness, density and modulus scale;
    NaN where the point is inadmissible or refused by the model."""
    inputs = problem.inputs
    degree = min(problem.degree, SURVEY_DEGREE) if problem.top <= 12 else problem.degree
    tied = "E1" not in problem.names  # E1 = E2: the one line of the survey with that ratio
    key = (inputs.a_mm, inputs.b_mm, inputs.nu12, degree, problem.top, tied, inputs.thickness_shape, problem.rotated)
    with _surveys_lock:
        if key in _surveys:  # its solves are counted for every fit that rests on it, so a count does not depend on earlier fits
            *kept, solves = _surveys[key]
            problem.count += solves
            return tuple(kept)
    before = problem.count
    span = math.ceil(math.log(SURVEY_RATIO) / SURVEY_STEP)
    ratios = np.zeros(1) if tied else SURVEY_STEP * np.arange(-span, span + 1)
    low, high = (math.log(v) for v in SURVEY_SHEAR)
    shears = low + SURVEY_STEP * np.arange(math.ceil((high - low) / SURVEY_STEP) + 1)
    unit = replace(inputs, thickness_mm=1.0, density_t_mm3=1.0e-9)
    surrogate = Surrogate(unit, degree, problem.top)
    found = np.full((ratios.size, shears.size, problem.top), np.nan)
    for i, ratio in enumerate(ratios):
        if (-ratio if problem.rotated else ratio) >= math.log(ratio_limit(inputs.nu12)):
            continue
        if problem.rotated:  # the stated nu12 belongs to the direction along y: nu12 E1 / E2 along x
            surrogate = Surrogate(replace(unit, nu12=inputs.nu12 * math.exp(-ratio)), degree, problem.top)
        for j, shear in enumerate(shears):
            problem.step()
            try:
                found[i, j] = np.log(surrogate.frequencies(REFERENCE_MPA * math.exp(-ratio / 2), REFERENCE_MPA * math.exp(ratio / 2),
                                                           REFERENCE_MPA * math.exp(shear))[:problem.top])
            except PlateForwardRefusal:
                continue
    with _surveys_lock:
        while len(_surveys) >= 8:
            _surveys.pop(next(iter(_surveys)))
        _surveys[key] = (ratios, shears, found, problem.count - before)
    return ratios, shears, found


def _survey_cost(problem: "_Problem", lower: np.ndarray, upper: np.ndarray, between: int = 1) -> tuple:
    """(ln E2/E1, ln G12/sqrt(E1 E2), best ln modulus level, cost, whether the best level lies inside the range) over the
    survey, the common factor fitted at every point. ``between``: the spectra interpolated linearly to that many parts
    of a step (the ordered frequencies are continuous, so the narrow valleys between two nodes are seen without a solve)."""
    ratios, shears, spectra = _survey(problem)
    if between > 1:
        def finer(axis, values, at):
            places = np.linspace(0, values.size - 1, (values.size - 1) * between + 1)
            low = np.minimum(places.astype(int), max(values.size - 2, 0))
            part = places - low
            shape = [1] * at.ndim
            shape[axis] = part.size
            upper_part = np.take(at, np.minimum(low + 1, values.size - 1), axis=axis)
            part_shaped = part.reshape(shape)
            lower_part = np.take(at, low, axis=axis)
            mixed = np.where(part_shaped == 0.0, lower_part, np.where(part_shaped == 1.0, upper_part,
                                                                     lower_part * (1 - part_shaped) + upper_part * part_shaped))
            return values[low] + part * (values[np.minimum(low + 1, values.size - 1)] - values[low]), mixed
        ratios, spectra = finer(0, ratios, spectra) if ratios.size > 1 else (ratios, spectra)
        shears, spectra = finer(1, shears, spectra)
    picked = np.array([o.surrogate_rank - 1 for o in problem.rows])
    # ln f of the survey plate to ln f of this one at the same moduli: f ~ sqrt(E t^3 / (rho t)) = t sqrt(E / rho)
    own = math.log(problem.inputs.thickness_mm) - 0.5 * math.log(problem.inputs.density_t_mm3 / 1.0e-9)
    miss = spectra[:, :, picked] + own - np.log([o.hz for o in problem.rows])
    parts = {"E": 0.0 * ratios[:, None], "E1": -ratios[:, None] / 2, "E2": ratios[:, None] / 2, "G12": shears[None, :]}
    offset = np.stack(np.broadcast_arrays(*(parts[name] for name in problem.names), miss[:, :, 0])[:-1], axis=-1)
    least, most = np.max(lower - offset, axis=-1) + 1e-6, np.min(upper - offset, axis=-1) - 1e-6
    free = math.log(REFERENCE_MPA) - 2.0 * np.mean(miss, axis=-1)
    level = np.clip(free, least, np.maximum(least, most))
    cost = 0.5 * np.sum((miss + 0.5 * (level - math.log(REFERENCE_MPA))[..., None]) ** 2, axis=-1)
    cost = np.where(np.isfinite(cost) & (least < most), cost, np.inf)
    return ratios, shears, level[..., None] + offset, cost, np.abs(level - free) < 1e-5


def _survey_starts(problem: "_Problem", lower: np.ndarray, upper: np.ndarray) -> list:
    """The local minima of the survey's cost inside the range, lowest first: starts for the optimizer, never results."""
    _ratios, _shears, points, cost, _inside = _survey_cost(problem, lower, upper, SURVEY_BETWEEN)
    around = np.pad(cost, 1, constant_values=np.inf)
    lowest = np.min([around[1 + i:around.shape[0] - 1 + i, 1 + j:around.shape[1] - 1 + j]
                     for i in (-1, 0, 1) for j in (-1, 0, 1) if (i, j) != (0, 0)], axis=0)
    places = sorted(zip(*np.nonzero(np.isfinite(cost) & (cost <= lowest))), key=lambda at: cost[at])
    return [points[at] for at in places[:SURVEY_STARTS]]


def _reach_of_the_survey(problem: "_Problem", request: "TuningRequest", lower: np.ndarray, upper: np.ndarray) -> tuple:
    """(lower, upper, whether they were widened). The default range is taken from one data-scaled start, which can lie far
    from the values that reproduce the spectrum. When the survey holds a point within MISFIT_RMS outside that range, the
    range is widened to a factor 2 beyond it, for E1 and E2 alike. A range or a narrower search factor stated by the user
    is never changed."""
    if request.bounds or request.search_factor < TuningRequest.search_factor or problem.tracked is not None:
        return lower, upper, False
    wide = np.full(len(problem.names), 50.0)
    low, high = lower.copy(), upper.copy()
    _ratios, _shears, points, cost, _inside = _survey_cost(problem, -wide, wide, SURVEY_BETWEEN)
    for point in points[cost <= _level(len(problem.rows))]:
        low, high = np.minimum(low, point - math.log(2.0)), np.maximum(high, point + math.log(2.0))
    inside = np.all((points > lower) & (points < upper), axis=-1)
    if not np.any((cost <= _level(len(problem.rows))) & ~inside):
        return lower, upper, False
    if "E1" in problem.names:
        pair = [problem.names.index("E1"), problem.names.index("E2")]
        low[pair], high[pair] = low[pair].min(), high[pair].max()
    return low, high, True


def search_range(inputs: AbaqusPlateInputs, request: "TuningRequest", cancel=None) -> Optional[tuple]:
    """((name, low, high) in MPa, ...): the range ``run_tuning`` takes for these inputs, without a fit, so that two models can
    be searched over one common range. The survey it rests on is kept for the fit that follows. None when cancelled."""
    names = PARAMETERIZATIONS[request.parameterization]
    problem = _Problem(inputs, names, request.fit_rows(), request.degree, cancel, None, request.tracked_spectrum)
    try:
        x0, _common, _note = problem.data_scaled_start()
        _x0, lower, upper = _search_domain(names, x0, request)
        lower, upper, _widened = _reach_of_the_survey(problem, request, lower, upper)
    except _Cancelled:
        return None
    return tuple((name, math.exp(lo), math.exp(hi)) for name, lo, hi in zip(names, lower, upper))


def refine_from(inputs: AbaqusPlateInputs, request: "TuningRequest", minimum: Mapping, held_nu: float, ranges: Sequence[tuple],
                cancel=None, stated: Sequence[str] = ()) -> Optional[dict]:
    """One local fit of the same form from the values of ``minimum``: how this solution moves when an input changes. It does
    not search for other solutions. None when cancelled; an unsuccessful attempt keeps its status and its reason.

    ``stated``: the parameters whose range the user stated. Such a range is never widened; one taken from the data gives way to a
    factor 2 around the solution. The result carries the Poisson ratio along x that belongs to ITS moduli, and its orientation."""
    names = PARAMETERIZATIONS[request.parameterization]
    problem = _Problem(inputs, names, request.fit_rows(), request.degree, cancel, None, None)
    if is_turned(minimum, held_nu):
        problem = problem.turned()
    start = np.array([math.log(minimum["values"][name]) for name in names])
    limits = {name: (low, high) for name, low, high in ranges}
    lower, upper = (np.array([math.log(limits[name][k]) for name in names]) for k in (0, 1))
    try:
        free = np.array([name not in stated for name in names])
        lower = np.where(free, np.minimum(lower, start - math.log(2.0)), lower)
        upper = np.where(free, np.maximum(upper, start + math.log(2.0)), upper)
        found = _from_start(problem, start, lower, upper, "the solution of the full data")
        found.update(_orientation(problem), at_bound=_at_bound(names, found["x"], lower, upper))
        if found["success"]:
            singular = np.linalg.svd(problem.jacobian(found["x"]), compute_uv=False)
            found["rank"] = int(np.sum(singular > PRACTICAL_RANK_RATIO * singular[0]))
            found["condition"] = float(singular[0] / singular[-1]) if singular[-1] > 0.0 else None
    except _Cancelled:
        return None
    return {key: value for key, value in found.items() if key != "x"}


SURVEY_NOTE = ("FIT RMS (ln f) over the ratios of the moduli, the common factor of all moduli fitted at every point (a "
               "profile, not a section). It is the survey that places starts, on its own basis degree; it is not a "
               "probability and it excludes nothing between its points.")


def _survey_map(problem: "_Problem", lower: np.ndarray, upper: np.ndarray) -> dict:
    """The survey as it was calculated, for display; None where a point is inadmissible or was not solved."""
    ratios, shears, _points, cost, inside = _survey_cost(problem, lower, upper)
    degree = min(problem.degree, SURVEY_DEGREE) if problem.top <= 12 else problem.degree
    return {"ln_E2_over_E1": [float(v) for v in ratios], "ln_G12_over_sqrt_E1E2": [float(v) for v in shears], "degree": degree,
            "fit_rms_ln": [[round(math.sqrt(2.0 * v / len(problem.rows)), 6) if math.isfinite(v) else None for v in row]
                           for row in cost],
            "level_inside_range": [[bool(v) for v in row] for row in inside], "note": SURVEY_NOTE}


def _orientation(problem: "_Problem") -> dict:
    """The material orientation of a solution of ``problem``, and the nu12 that belongs to material direction 1."""
    return {"orientation": TURNED if problem.rotated else AS_STATED, "nu12_material": float(problem.inputs.nu12)}


def _candidate_facts(problem: "_Problem", every: "_Problem", x: np.ndarray, lower: np.ndarray, upper: np.ndarray) -> dict:
    """What one solution's own Jacobian, residuals and range say about it (ABM-PLATE-H-01-F1). ``every`` holds the FIT and HOLDOUT
    rows of the same orientation. Arrays; ``_candidate_document`` writes them."""
    spectrum, J, names = every.spectrum(x), problem.jacobian(x), problem.names
    singular = np.linalg.svd(J, compute_uv=False)
    rank = int(np.sum(singular > PRACTICAL_RANK_RATIO * singular[0])) if singular.size else 0
    residual = _residuals(spectrum, problem.rows)
    correlation = log_sd = None
    if rank == len(names):
        sd, unscaled = _covariance_parts(J, residual)
        correlation, log_sd = unscaled.round(6).tolist(), dict(zip(names, sd.tolist()))
    return {"J": J, "spectrum": spectrum, "residual": residual, "singular": singular, "rank": rank,
            "condition": float(singular[0] / singular[-1]) if singular.size and singular[-1] > 0 else math.inf,
            "correlation": correlation, "log_sd": log_sd, "active": _at_bound(names, x, lower, upper),
            "at_limit": problem.ratio_room(x) < RECIPROCITY_NEAR}


def _candidate_document(facts: Mapping, every: "_Problem", names) -> dict:
    rows = [{"record": o.record, "role": o.role, "rank": o.surrogate_rank, "exp_hz": o.hz,
             "model_hz": float(facts["spectrum"][o.surrogate_rank - 1]),
             "ln": math.log(float(facts["spectrum"][o.surrogate_rank - 1]) / o.hz)} for o in every.rows]
    return {"practical_rank": facts["rank"], "of": len(names), "singular_values": facts["singular"].tolist(),
            "condition_number": facts["condition"] if math.isfinite(facts["condition"]) else None,
            "correlation": facts["correlation"], "log_sd": facts["log_sd"],
            "active_bounds": facts["active"] + ([RECIPROCITY] if facts["at_limit"] else []),
            "jacobian": [dict(zip(names, row)) | {"record": o.record} for o, row in zip(
                [o for o in every.rows if o.role == FIT], facts["J"].tolist())], "rows": rows}


def _even_starts(problem: "_Problem", seed: np.ndarray) -> list:
    """Two starts with E1 = E2, for a fit that follows branches (its spectrum has no rank crossings and is not surveyed)."""
    first, second = seed.copy(), seed.copy()
    first[:2] = second[:2] = 0.5 * (seed[0] + seed[1])
    second[2] = second[0] - math.log(2.0 * (1.0 + abs(problem.inputs.nu12)))
    return [first, second]


def _level(rows: int) -> float:
    """The cost of a FIT RMS of MISFIT_RMS: the existing diagnostic level, used here only to tell relevant solutions apart."""
    return 0.5 * rows * MISFIT_RMS ** 2


ONE_SEARCH_NOTE = "nu12 = 0: turning the material by 90° changes nothing but the names of the axes, so one search covers both."
COVERED_NOTE = ("The stated and the turned material orientation were searched with the same survey and the same largest number of starts. "
                "Turned end points with the stiff direction of the best solution are listed as attempts, not as solutions.")
NOT_COVERED_NOTE = ("INCOMPLETE ORIENTATION SEARCH: the turned material orientation was searched from a few starts only, the stated one "
                    "more widely. A turned solution that is not listed is not excluded.")


def _with_wide_search(problem: "_Problem", fit: dict, seed: np.ndarray) -> dict:
    """The whole range searched, and not only around the data-scaled start; then the same material turned by 90 degrees.

    ``starts``: every attempt of the search, also the failed ones. ``minima``: the solutions that compete. When the best one
    fits within MISFIT_RMS, a converged end point above that level does not describe the spectrum and is listed apart in
    ``left_out`` with its values; the turned assignment of the best solution always stays listed. When nothing fits within
    the level there is no ground to separate, and only minima worse than every end of the first starts are left out."""
    lower, upper = fit["lower"], fit["upper"]
    surveyed = problem.tracked is None
    starts = ([("survey minimum", x) for x in _survey_starts(problem, lower, upper)] if surveyed else
              [("equal moduli", x) for x in _even_starts(problem, seed)] if "E1" in problem.names else [])
    attempts = list(fit["starts"]) + [_from_start(problem, x, lower, upper, source) for source, x in starts]
    result = _collect(attempts, lower, upper)
    turned, coverage = [], {}
    other = problem
    if "E1" in problem.names:
        other = problem.turned() if problem.inputs.nu12 != 0.0 else problem
        coverage = {"stated": {"starts": len(attempts), "survey": surveyed}, "turned": None}
    if "E1" in problem.names and result["minima"]:
        best = result["minima"][0]
        side = float(best["x"][0] - best["x"][1])

        def attempt_from(source: str, x: np.ndarray) -> dict:
            before = other.count
            attempt = _from_start(other, x, lower, upper, source)
            if other is not problem:
                problem.count += other.count - before
            attempts.append(attempt)
            # an end point with the same stiff direction as the best solution is no turned material: it is the stated assignment
            # with the Poisson ratio of the other one. It stays among the attempts and is no solution of its own
            if other is not problem and attempt["success"] and float(attempt["x"][0] - attempt["x"][1]) * side > 0.0 and (
                    not _exchanged(problem.names, best, attempt)):
                attempt["returned"] = True
                attempt["message"] = f"{attempt['message']} It came back to the stated assignment: not a turned material."
            elif attempt["success"]:
                turned.append(attempt)
            return attempt

        first_turned = len(attempts)
        attempt_from("best solution with the axes turned by 90°", _swap(problem.names, best["x"]))
        placed = []
        if other is not problem and surveyed:  # the same survey and the same number of starts for the turned assignment
            before = other.count
            placed = _survey_starts(other, lower, upper)
            problem.count += other.count - before
            for x in placed:
                if float(x[0] - x[1]) * side <= 0.0:
                    attempt_from("survey minimum with the axes turned by 90°", x)
        if other is not problem:
            same = []  # solutions at the held nu12 that are a turned assignment as soon as nu12 turns with the axes
            for m in result["minima"][1:]:
                if float(m["x"][0] - m["x"][1]) * side < 0.0 and m["cost"] <= max(_level(len(problem.rows)), best["cost"]):
                    again = attempt_from("exchanged solution with nu12 along its own axis", m["x"])
                    if again["success"] and any(_same_minimum(again, t) for t in turned if t is not again):
                        same.append(m)
            tried = attempts[first_turned:]
            coverage["turned"] = {"starts": len(tried), "survey": surveyed, "not_converged": sum(not a["success"] for a in tried),
                                  "came_back": sum(bool(a.get("returned")) for a in tried),
                                  "survey_minima_with_the_stiff_direction_of_the_best": sum(float(x[0] - x[1]) * side > 0.0 for x in placed)}
            result = _collect([a for a in attempts if not a.get("returned") and (
                a["rotated"] or not any(_same_minimum(a, m) for m in same))], lower, upper)
        else:
            result = _collect(attempts, lower, upper)
    if coverage:
        coverage["comparable"] = other is problem or bool(surveyed and coverage["turned"])
        coverage["note"] = (ONE_SEARCH_NOTE if other is problem else COVERED_NOTE if coverage["comparable"] else NOT_COVERED_NOTE)
    minima = result["minima"]
    left = []
    if minima:
        if len(minima) > 1 and minima[0]["rotated"] and not minima[1]["rotated"] and (
                minima[0]["cost"] >= (1.0 - 1e-6) * minima[1]["cost"] - 1e-12):
            # numerically equal costs: the assignment as stated comes first; otherwise the first one is the lowest
            minima[0], minima[1] = minima[1], minima[0]
        level = _level(len(problem.rows))
        first = [s["cost"] for s in fit["starts"] if s["success"]]
        limit = level if minima[0]["cost"] <= level else max(first + [level])
        keep = []
        for m in minima:
            partner = bool(turned) and m is not minima[0] and _exchanged(problem.names, minima[0], m)
            (keep if m is minima[0] or m["cost"] <= limit or partner else left).append(m)
        minima = sorted(keep[1:], key=lambda m: m["cost"])
        minima = [keep[0]] + minima
        result.update(x=minima[0]["x"], rotated=minima[0]["rotated"])
    return {**result, "starts": attempts, "minima": minima, "required": len(fit["starts"]), "orientation_search": coverage,
            "left_out": [{"values": dict(m["values"]), "nu12": m["nu12"], "cost": m["cost"],
                          "fit_rms_ln": math.sqrt(2.0 * m["cost"] / len(problem.rows))} for m in left]}


def _exchanged(names, a: Mapping, b: Mapping) -> bool:
    """E1 and E2 exchanged within MIRROR_TOLERANCE. It compares parameters, not costs."""
    return "E1" in names and all(abs(a["values"][p] / b["values"][q] - 1.0) <= MIRROR_TOLERANCE
                                 for p, q in (("E1", "E2"), ("E2", "E1"), ("G12", "G12")))


def _is_mirror(names, minima: Sequence[Mapping]) -> bool:
    """The two lowest minima have E1 and E2 exchanged within MIRROR_TOLERANCE. It compares parameters, not costs."""
    return len(minima) >= 2 and _exchanged(names, minima[0], minima[1])


def _solve(problem: _Problem, x0: np.ndarray, factor: float, bounds: Optional[tuple] = None) -> dict:
    """``bounds`` (lower, upper) in ln p replaces the range x0 ÷/× factor. Only the first search of a tuning sets its range
    from x0; every later search of it (exchanged axes, a record left out, REAL-FIT.R2) is given that same range."""
    lower, upper = (x0 - math.log(factor), x0 + math.log(factor)) if bounds is None else (np.asarray(bounds[0]),
                                                                                          np.asarray(bounds[1]))
    sources = ["start from the data", "softer, stiffer in shear", "stiffer, softer in shear", "E1 raised", "E2 raised", "exchanged"]
    starts_x = [x0, x0 + np.array([math.log(0.6) if n != "G12" else math.log(1.6) for n in problem.names]),
                x0 + np.array([math.log(1.6) if n != "G12" else math.log(0.6) for n in problem.names])]
    if "E1" in problem.names:  # asymmetric starts and the exchanged start, so that a mirror minimum shows itself
        starts_x += [x0 + np.array([math.log(1.3), math.log(0.77), 0.0]), x0 + np.array([math.log(0.77), math.log(1.3), 0.0]),
                     _swap(problem.names, x0)]
    return _collect([_from_start(problem, start, lower, upper, source) for source, start in zip(sources, starts_x)], lower, upper)


def _from_start(problem: _Problem, start: np.ndarray, lower: np.ndarray, upper: np.ndarray, source: str = "") -> dict:
    """One bounded least-squares run from ``start``, put inside the range and made admissible first. Every attempt is
    recorded; one that the forward model refuses is an unsuccessful attempt with the reason, not the end of the search."""
    before, refused = problem.count, ""
    try:
        x_start = problem.admissible_start(start, lower, upper)
    except TuningRefused as error:
        x_start, refused = np.clip(start, lower, upper), str(error)
    record = {"source": source, "start": dict(zip(problem.names, np.exp(x_start).tolist())),
              "range": {n: [math.exp(lo), math.exp(hi)] for n, lo, hi in zip(problem.names, lower, upper)}, "rotated": problem.rotated}
    if refused:
        return {**record, "values": dict(record["start"]), "cost": math.inf, "status": -1, "success": False, "x": x_start,
                "message": refused, "nu12": problem.nu12(x_start), "solves": 0}
    try:
        solution = least_squares(problem.residual, x_start, jac=problem.jacobian, bounds=(lower, upper), method="trf",
                                 x_scale=1.0, ftol=1e-14, xtol=1e-12, gtol=1e-12, max_nfev=200)
    except PlateForwardRefusal as refusal:
        return {**record, "values": dict(record["start"]), "cost": math.inf, "status": -1, "success": False, "x": x_start,
                "message": f"The plate model refused a point of this attempt: {refusal.reason}", "nu12": problem.nu12(x_start),
                "solves": problem.count - before}
    return {**record, "values": dict(zip(problem.names, np.exp(solution.x).tolist())), "cost": float(solution.cost),
            "status": int(solution.status), "message": solution.message, "success": bool(solution.success),
            "x": solution.x, "nu12": problem.nu12(solution.x), "solves": problem.count - before}


def _percent(sd_log: float) -> float:
    return math.exp(sd_log) - 1.0


AVAILABLE, NOT_AVAILABLE = "AVAILABLE", "NOT_AVAILABLE"
SD_NOTE = ("The statistical SD is computed from the scatter of the FIT residuals, so it goes to zero for an exact fit; a zero "
           "or very small SD is not a zero physical uncertainty.")


def _covariance_parts(J: np.ndarray, residual: np.ndarray) -> tuple:
    """(SD of ln p, correlation) of a full-rank J = U S V^T, without forming or inverting J^T J (PMI-01B): the unscaled
    covariance is (J^T J)^-1 = W W^T with W = V S^-1. The correlation is that of W W^T, whose rows are never zero: the
    residual variance is a common factor that cancels, so an exact fit (variance 0) leaves the correlation defined.
    Only the SD carries the variance r^T r / (n - p)."""
    _U, s, Vt = np.linalg.svd(J, full_matrices=False)
    W = Vt.T / s
    length = np.linalg.norm(W, axis=1)
    unit = W / length[:, None]
    correlation = np.clip(unit @ unit.T, -1.0, 1.0)
    np.fill_diagonal(correlation, 1.0)
    return length * math.hypot(*residual) / math.sqrt(J.shape[0] - J.shape[1]), correlation


def _statistics_note(rank: int, count: int) -> dict:
    """What the SD and the correlation of a result mean, and why they are absent when they are."""
    full = rank == count
    return {"correlation": AVAILABLE if full else NOT_AVAILABLE,
            "correlation_reason": "" if full else (f"Practical rank {rank} of {count}: the covariance of the parameters is "
                                                   "not defined."),
            "correlation_meaning": ("Correlation of the unscaled inverse information matrix (J^T J)^-1, J = d ln f / d ln p "
                                    "of the FIT records: the local coupling of the parameters for equal, independent errors "
                                    "of ln f. It does not depend on the size of the residuals."),
            "sd_meaning": SD_NOTE}


def _inputs_document(inputs: AbaqusPlateInputs) -> dict:
    """A uniform plate is written as it always was, without a word about a thickness shape."""
    document = asdict(inputs)
    return document if document["thickness_shape"] is not None else {k: v for k, v in document.items() if k != "thickness_shape"}


@dataclass
class TuningResult:
    status: str
    reasons: list
    label: str
    warnings: list
    request: dict
    inputs: dict
    parameter_names: tuple
    baseline: dict  # the INP's values, for comparison only; they set neither the start nor the bounds
    fitted: Optional[dict]  # the best minimum, always reported for diagnosis
    candidate: Optional[dict]  # an oriented candidate: only when numerically supported AND the axes are resolved
    estimates: Optional[dict]  # numerical research estimates; for an unresolved E1/E2 axis: E_stiff, E_soft, G12
    axis_assignments: list  # both assignments when the axis is unresolved; never one chosen
    rows: list
    sensitivity: list
    singular_values: list
    condition_number: Optional[float]
    practical_rank: int
    correlation: Optional[list]
    log_sd: Optional[dict]
    active_bounds: list
    starts: list
    rms_fit_before: float
    rms_fit_after: Optional[float]
    rms_holdout_before: Optional[float]
    rms_holdout_after: Optional[float]
    surrogate: list
    initialization: dict = field(default_factory=dict)
    first_mode_check: dict = field(default_factory=dict)
    assumption_sensitivity: list = field(default_factory=list)
    quantities: list = field(default_factory=list)
    accuracy_statement: str = ""
    fe_classification: str = ""
    minima: list = field(default_factory=list)
    assumptions: tuple = ASSUMPTIONS
    evaluations: int = 0
    # ABM-AUD-1 (added to schema /1; an export without them is completed from its own saved numbers when it is opened)
    fit_quality: dict = field(default_factory=dict)  # spectral fit quality: separate from ``status``
    correspondence: dict = field(default_factory=dict)  # the rank hypothesis that was fitted, in data and in words
    validity: dict = field(default_factory=dict)  # physical validity: never established by this tool
    candidate_presentation: str = NO_CANDIDATE  # PROPOSAL, DIAGNOSTIC_ONLY or NO_CANDIDATE
    statistics: dict = field(default_factory=dict)  # PMI-01B: what ``log_sd`` and ``correlation`` mean, or why there are none
    specimen: dict = field(default_factory=dict)  # MAT-5: ``specimen_record``; {} when the INP values were used
    specimen_uncertainty: dict = field(default_factory=dict)  # MAT-6: ``research_frequency_specimen_uncertainty``; or {}
    bending: dict = field(default_factory=dict)  # MAT-6: ``bending_estimates`` of an INP-route result; or {}

    def to_dict(self) -> dict:
        return {"schema": SCHEMA, **asdict(self)}


def _residuals(frequencies: np.ndarray, rows: Sequence[Observation]) -> np.ndarray:
    return np.array([math.log(frequencies[o.surrogate_rank - 1] / o.hz) for o in rows])


ACCURACY_STATEMENT = ("Frequency errors are not parameter errors. The statistical SD is conditional on the model, the rank "
                      "hypothesis and the fixed inputs; it leaves out the thickness and density assumptions, the support "
                      "stiffness and any missed mode. " + SD_NOTE + " A 10 % engineering accuracy of the parameters is a target, not a "
                      "demonstrated or certified property of these estimates.")


def _estimates(names, values: Mapping[str, float]) -> dict:
    if "E" in names:
        return {"E (E1 = E2)": values["E"], "G12": values["G12"]}
    return {"E_stiff": max(values["E1"], values["E2"]), "E_soft": min(values["E1"], values["E2"]), "G12": values["G12"]}


def _specimen_quantities(specimen: Mapping) -> list:
    """The plate values of a fit with specimen overrides: each value in use with its origin, and the INP value apart."""
    given = {SPECIMEN_QUANTITIES[o["quantity"]][0]: o for o in specimen["overrides"]}
    used, inp, origin = specimen["used_values"], specimen["inp_values"], specimen["origin"]
    rows = []
    for key, unit, caption in (*SPECIMEN_QUANTITIES.values(), ("density_t_mm3", "t/mm³", "Density"),
                               ("surface_mass_kg_m2", "kg/m²", "Surface mass")):
        category = "ASSUMED (INP), FIXED" if origin[key] == FROM_INP else origin[key] + ", FIXED"
        source = (given[key]["source"] if key in given else specimen["density_rule"] if key == "density_t_mm3" else
                  "the INP" if origin[key] == FROM_INP else "from the values in use")
        rows.append({"quantity": f"{caption} {used[key]:.6g} {unit}", "category": category,
                     "source": f"{source} (INP: {inp[key]:.6g} {unit})"})
    return rows


def quantity_table(inputs: AbaqusPlateInputs, names, fe_classification: str, specimen: Optional[Mapping] = None) -> list:
    """``inputs``: the INP as read. ``specimen``: the record of the overrides, when the fit used any."""
    fitted = ", ".join("E1 = E2" if n == "E" else n for n in names)
    if specimen:
        table = quantity_table(inputs, names, fe_classification)
        assumed = [dict(row, category="ASSUMED (INP), " + row["category"]) if row["category"] in (
            "FIXED, NOT IDENTIFIED", "NOT IN THE SURROGATE, KEPT") else row for row in table[6:]]
        return table[:2] + _specimen_quantities(specimen) + assumed
    return [
        {"quantity": "Natural frequencies", "category": "MEASURED", "source": "PolyMAX curve-fitted records (the experimental file)"},
        {"quantity": fitted, "category": "FITTED", "source": "this tuning (Kirchhoff-Ritz surrogate)"},
        {"quantity": f"Thickness {inputs.thickness_mm:g} mm", "category": "ASSUMED (INP), FIXED", "source": "*Shell Section of the INP"},
        {"quantity": f"Density {inputs.density_t_mm3:g} t/mm³", "category": "ASSUMED (INP), FIXED", "source": "*Density of the INP"},
        {"quantity": f"Surface mass {inputs.density_t_mm3 * inputs.thickness_mm * 1e9:.4g} kg/m²", "category": "DERIVED",
         "source": "density × thickness (INP)"},
        {"quantity": f"Plan {inputs.a_mm:g} × {inputs.b_mm:g} mm", "category": "MODEL GEOMETRY (INP)", "source": "*Node extents"},
        {"quantity": f"nu12 = {inputs.nu12:g}", "category": "FIXED, NOT IDENTIFIED", "source": "*Elastic of the INP"},
        {"quantity": "E3, nu13, nu23, G13, G23", "category": "NOT IN THE SURROGATE, KEPT", "source": "*Elastic of the INP"},
        {"quantity": "FE rigid-body / elastic classification", "category": "SHAPE-BASED" if fe_classification.startswith("shape")
         else "UNAVAILABLE", "source": fe_classification},
    ]


def holdout_limit_text() -> str:
    """The HOLDOUT warning level in its own unit, with the conventional relative errors it corresponds to."""
    return (f"|ln(f_model / f_exp)| above {HOLDOUT_WARNING:g}, that is a relative error f_model / f_exp - 1 above "
            f"{math.expm1(HOLDOUT_WARNING):+.2%} or below {math.expm1(-HOLDOUT_WARNING):+.2%}")


def fit_verdict(fit_rms: Optional[float]) -> str:
    if fit_rms is None or not math.isfinite(fit_rms):
        return FIT_NOT_ASSESSED
    return HIGH_MISFIT if fit_rms > MISFIT_RMS else FIT_WITHIN


def assess_fit_quality(rows: Sequence[Mapping], derived_when_opened: bool = False) -> dict:
    """The spectral fit quality of a finished fit, from its signed per-record residuals alone (``rows`` of the result).
    It says how well the surrogate reproduces the measured frequencies under the declared correspondence. It is NOT the
    optimizer status and NOT a parameter accuracy. FIT and HOLDOUT are reported separately; nothing is re-fitted."""
    def part(role):
        found = [(r["record"], r["ln_after"]) for r in rows if r.get("role") == role and r.get("ln_after") is not None]
        if not found:
            return None, 0, None
        rms = float(np.sqrt(np.mean(np.square([value for _record, value in found]))))
        record, value = max(found, key=lambda item: abs(item[1]))
        return rms, len(found), {"record": record, "ln": float(value)}

    fit_rms, fit_count, fit_largest = part(FIT)
    holdout_rms, holdout_count, holdout_largest = part(HOLDOUT)
    verdict = fit_verdict(fit_rms)
    off = sorted(r["record"] for r in rows if r.get("role") == HOLDOUT and r.get("ln_after") is not None
                 and abs(r["ln_after"]) > HOLDOUT_WARNING)
    holdout = NO_HOLDOUT if not holdout_count else (HOLDOUT_DISAGREES if off else HOLDOUT_WITHIN)
    if verdict == HIGH_MISFIT:
        statement = (f"HIGH MISFIT: FIT residual RMS {fit_rms:.2%} (ln f) is above the {MISFIT_RMS:.0%} diagnostic "
                     "threshold. The assumed model and frequency correspondence do not adequately reproduce the measured "
                     "spectrum. The fitted values are kept for diagnosis only; they are not a usable proposal.")
    elif verdict == FIT_WITHIN:
        statement = (f"FIT residual RMS {fit_rms:.2%} (ln f) is within the {MISFIT_RMS:.0%} diagnostic threshold. This "
                     "is agreement of frequencies under the declared correspondence, not a parameter accuracy and not a "
                     "physical validation.")
    else:
        statement = "The spectral fit quality is not assessed: there is no fitted residual."
    if holdout == HOLDOUT_DISAGREES:
        statement += (" HOLDOUT record(s) " + ", ".join(map(str, off)) + f" have {holdout_limit_text()}: the fit does not "
                      "predict the frequencies it did not use.")
    return {"verdict": verdict, "fit_rms_ln": fit_rms, "threshold_ln": MISFIT_RMS, "fit_count": fit_count,
            "largest_fit_residual": fit_largest, "holdout_verdict": holdout, "holdout_rms_ln": holdout_rms,
            "holdout_count": holdout_count, "holdout_warning_ln": HOLDOUT_WARNING, "holdout_records_off": off,
            "largest_holdout_residual": holdout_largest, "statement": statement,
            "derived_when_opened": bool(derived_when_opened)}


def candidate_presentation_of(candidate, quality: Mapping) -> str:
    """How an oriented candidate may be shown (a research presentation rule): a candidate of a fit that is not within the
    diagnostic threshold is DIAGNOSTIC_ONLY. Whether a candidate exists at all is still decided by the optimizer status."""
    if not candidate:
        return NO_CANDIDATE
    return PROPOSAL if quality.get("verdict") == FIT_WITHIN else DIAGNOSTIC_ONLY


def run_tuning(inputs: AbaqusPlateInputs, request: TuningRequest, fe_elastic=(), cancel: Optional[threading.Event] = None,
               progress: Optional[Callable[[int], None]] = None, fe_classification: str = "") -> TuningResult:
    """``fe_elastic``: (mode, Hz) of the elastic FE modes as classified by shape (P-2), or () when no classification exists."""
    names = PARAMETERIZATIONS[request.parameterization]
    validate_correspondence(request.observations)
    fit_rows = request.fit_rows()
    holdout_rows = tuple(o for o in request.observations if o.role == HOLDOUT)
    if len(fit_rows) <= len(names):
        raise TuningRefused(f"{len(fit_rows)} FIT frequencies cannot determine {len(names)} parameters; keep more than "
                            f"{len(names)} in the fit.")
    if request.parameterization == TIED and inputs.E1 != inputs.E2:
        raise TuningRefused("E1 = E2 tying needs equal E1 and E2 in the INP; choose the three-parameter form.")
    if not request.search_factor > 1.0:
        raise TuningRefused("The search range factor must exceed 1.")
    inp, inputs = inputs, specimen_inputs(inputs, request.specimen)  # MAT-5: ``inputs`` is what the forward model uses
    specimen = specimen_record(inp, request.specimen)
    unusable = search_problems(request, inputs.nu12)
    if unusable:
        raise TuningRefused(" ".join(unusable))
    kept = tuple(o for o in request.observations if o.role != EXCLUDED)
    problem = _Problem(inputs, names, fit_rows, request.degree, cancel, progress, request.tracked_spectrum)
    all_rows = _Problem(inputs, names, kept, request.degree, cancel, None, request.tracked_spectrum)
    base_values = {"E": inputs.E1, "E1": inputs.E1, "E2": inputs.E2, "G12": inputs.G12}
    base = np.array([math.log(base_values[n]) for n in names])
    try:
        x0, common, note = problem.data_scaled_start()
        x0, lower, upper = _search_domain(names, x0, request)
        lower, upper, widened = _reach_of_the_survey(problem, request, lower, upper)
        x0 = problem.admissible_start(x0, lower, upper)
        fit = _with_wide_search(problem, _solve(problem, x0, request.search_factor, bounds=(lower, upper)), x0)
        x = fit["x"]  # selected over all searches; everything below is evaluated at this one point
        if not any(math.isfinite(s["cost"]) for s in fit["starts"]):
            raise TuningRefused("The plate model refused every start of the search. " + fit["starts"][0]["message"])
        survey = _survey_map(problem, fit["lower"], fit["upper"]) if request.tracked_spectrum is None else {}
        searched = problem.count
        if fit["rotated"]:
            problem, all_rows = problem.turned(), all_rows.turned()
        baseline_spectrum = all_rows.spectrum(base)
        facts = _candidate_facts(problem, all_rows, x, fit["lower"], fit["upper"])
        J = facts["J"]
        own = []  # every listed solution with its own numbers, never those of the first one
        sides = {problem.rotated: (problem, all_rows)}
        for m in fit["minima"]:
            if bool(m["rotated"]) not in sides:
                sides[bool(m["rotated"])] = (problem.turned(), all_rows.turned())
            one, every = sides[bool(m["rotated"])]
            try:
                found = facts if m is fit["minima"][0] else _candidate_facts(one, every, m["x"], fit["lower"], fit["upper"])
                own.append({**_orientation(one), "diagnostics": _candidate_document(found, every, names)})
            except PlateForwardRefusal as refusal:
                own.append({**_orientation(one), "diagnostics": {"problem": str(refusal.reason)}})
        first_mode = _first_mode_check(inputs, request, names, x, (fit["lower"], fit["upper"]), cancel, fit["rotated"])
    except _Cancelled:
        return _cancelled(inp, request, names)
    singular, rank, condition, r_after = facts["singular"], facts["rank"], facts["condition"], facts["residual"]
    correlation, log_sd, active, at_limit = facts["correlation"], facts["log_sd"], list(facts["active"]), facts["at_limit"]
    minima = fit["minima"]
    mirror = _is_mirror(names, minima)
    # the range cuts the exchanged assignment off: it was not (fully) searched, so its absence is not evidence for an axis
    if "E1" not in names:
        exchange_cut = False
    elif mirror:
        exchange_cut = bool(_at_bound(names, minima[1]["x"], fit["lower"], fit["upper"]))
    else:
        exchanged = _swap(names, x)
        exchange_cut = bool(np.any(exchanged < fit["lower"]) or np.any(exchanged > fit["upper"]))
    nu_found = problem.nu12(x)
    others = [m for m in minima[1:] if not mirror or m is not minima[1]]
    reasons = []
    failed = [s for s in fit["starts"] if not s["success"]]
    required = [s for s in fit["starts"][:fit["required"]] if not s["success"]]
    if required or not minima:
        reasons.append("A start did not converge: " + "; ".join(s["message"] for s in (required or failed)))
    if rank < len(names):
        reasons.append(f"Practical rank {rank} of {len(names)}: the FIT frequencies cannot separate the parameters.")
    if condition > CONDITION_LIMIT:
        reasons.append(f"Condition number {condition:.3g} exceeds {CONDITION_LIMIT:g}: the parameters are poorly distinguished.")
    if active:
        ends = [f"{n} ({'lower' if x[k] - fit['lower'][k] < 1e-6 else 'upper'} bound {math.exp(x[k]):.6g} MPa)"
                for k, n in enumerate(names) if n in active]
        reasons.append("At a bound: " + ", ".join(ends) + ". The minimum lies outside the search range.")
    if at_limit:
        active = active + [RECIPROCITY]
        reasons.append(f"The minimum lies on the admissible limit of the fixed nu12 = {inputs.nu12:g}: E2 / E1 must stay below "
                       f"{ratio_limit(inputs.nu12):.4g}. This nu12 and these frequencies do not go together in this model.")
    if others:
        reasons.append(f"{len(others)} further minimum/minima besides the best: the minimum is not unique within the range.")
    if mirror:
        reasons.append(
            f"Two minima have E1 and E2 exchanged (parameters alike within {MIRROR_TOLERANCE:.0%}). That is a similarity of "
            "the parameters, not of the fit; their costs are " + " and ".join(f"{m['cost']:.6g}" for m in minima[:2])
            + " (FIT RMS " + " and ".join(f"{math.sqrt(2.0 * m['cost'] / len(fit_rows)):.3g}" for m in minima[:2])
            + " in ln f). Which plate axis (FE X or Y) is the stiff one is not established, and a lower cost does not "
              "establish it. That needs the physical orientation of the test plate."
            + ("" if inputs.nu12 == 0.0 else f" The stated nu12 = {inputs.nu12:g} belongs to material direction 1 and turns with "
               "it: " + " and ".join(f"{m['nu12']:.4g}" for m in minima[:2]) + " along x in the two."))
    if exchange_cut:
        reasons.append("The search range cuts off the assignment with E1 and E2 exchanged, so that assignment was not "
                       "fully compared: the axis assignment is unresolved and no candidate is given.")
    if reasons and reasons[0].startswith("A start"):
        status = NOT_CONVERGED
    elif rank < len(names) or condition > CONDITION_LIMIT:
        status = NOT_IDENTIFIABLE
    elif active:
        status = AT_BOUND
    elif others:
        status = STARTS_DISAGREE
    elif exchange_cut:
        status = NOT_IDENTIFIABLE
    else:
        status = MIRROR if mirror else SUPPORTED
    fitted_spectrum = facts["spectrum"]
    fitted = {k: float(v) for k, v in _moduli(names, np.exp(x), inputs).items()}
    values = dict(zip(names, np.exp(x).tolist()))
    estimates = _estimates(names, values) if status in (SUPPORTED, MIRROR) else None
    axes = []
    if mirror:
        for label, m in zip(("assignment A", "assignment B"), minima[:2]):
            axes.append({"assignment": label, "E1 (FE X)": m["values"]["E1"], "E2 (FE Y)": m["values"]["E2"],
                         "G12": m["values"]["G12"], "nu12 (along FE X)": m["nu12"], "cost": m["cost"],
                         "orientation": TURNED if m["rotated"] else AS_STATED})
    rows = []
    for o in request.observations:
        if o.role == EXCLUDED:
            rows.append({"record": o.record, "role": o.role, "rank": None, "exp_hz": o.hz, "ritz_before_hz": None,
                         "ritz_after_hz": None, "ln_before": None, "ln_after": None})
            continue
        before, after = float(baseline_spectrum[o.surrogate_rank - 1]), float(fitted_spectrum[o.surrogate_rank - 1])
        rows.append({"record": o.record, "role": o.role, "rank": o.surrogate_rank, "exp_hz": o.hz, "ritz_before_hz": before,
                     "ritz_after_hz": after, "ln_before": math.log(before / o.hz), "ln_after": math.log(after / o.hz)})

    def rms(role, key):
        found = [r[key] for r in rows if r["role"] == role]
        return float(np.sqrt(np.mean(np.square(found)))) if found else None

    warnings = []
    if failed:
        warnings.append(f"INCOMPLETE SEARCH: {len(failed)} of {len(fit['starts'])} attempts did not converge; a solution they would "
                        "have reached is not listed.")
    if fit["orientation_search"] and not fit["orientation_search"]["comparable"]:
        warnings.append(fit["orientation_search"]["note"])
    quality = assess_fit_quality(rows)
    correspondence = correspondence_summary(request.observations, request.correspondence)
    fit_rms = float(np.sqrt(np.mean(np.square(r_after))))
    if fit_rms > MISFIT_RMS:
        warnings.append(f"HIGH MISFIT: FIT residual RMS {fit_rms:.2%} in ln f exceeds {MISFIT_RMS:.0%}: the assumed model, "
                        "this parameterization and the frequency correspondence do not reproduce the measured spectrum; "
                        "the fitted values absorb model-form or correspondence error and are diagnostic only.")
    if any(abs(r["ln_after"]) > HOLDOUT_WARNING for r in rows if r["role"] == HOLDOUT):
        warnings.append(f"After the fit a HOLDOUT frequency has {holdout_limit_text()}.")
    if correspondence["lowest_excluded_note"]:
        warnings.append(correspondence["lowest_excluded_note"])
    if first_mode.get("largest_change", 0.0) > 0.05:
        warnings.append(f"Leaving out the lowest experimental record changes a parameter by {first_mode['largest_change']:.1%}: "
                        "the estimate depends on that record.")
    if not fe_elastic:
        warnings.append("FE classification unavailable: no extracted FE mode shapes, so the surrogate is not compared with "
                        "the Abaqus spectrum by rank.")
    warnings += specimen.get("notes", [])
    statistical = {n: _percent(v) for n, v in (log_sd or {}).items()}
    candidate = {**fitted, "nu12": nu_found} if status == SUPPORTED else None
    return TuningResult(
        status=status, reasons=reasons, label=RESULT_LABEL, warnings=warnings,
        request={"parameterization": request.parameterization, "correspondence": request.correspondence,
                 "search_factor": request.search_factor, "ritz_degree": request.degree,
                 "initial": {name: float(value) for name, value in request.initial},
                 "bounds": {name: [float(low), float(high)] for name, low, high in request.bounds},
                 "observations": [asdict(o) for o in request.observations]},
        inputs=_inputs_document(inp), specimen=specimen, assumptions=_assumptions(specimen), parameter_names=names,
        baseline={"E1": inputs.E1, "E2": inputs.E2, "G12": inputs.G12, "nu12": inputs.nu12},
        fitted={**fitted, "nu12": nu_found},
        candidate=candidate, fit_quality=quality, correspondence=correspondence, validity=dict(VALIDITY),
        candidate_presentation=candidate_presentation_of(candidate, quality), statistics=_statistics_note(rank, len(names)),
        estimates=estimates, axis_assignments=axes,
        rows=rows, sensitivity=[dict(zip(names, row)) | {"record": o.record} for o, row in zip(fit_rows, J.tolist())],
        singular_values=singular.tolist(), condition_number=condition, practical_rank=rank, correlation=correlation,
        log_sd=log_sd, active_bounds=active,
        starts=[{k: v for k, v in s.items() if k != "x"} for s in fit["starts"]],
        rms_fit_before=rms(FIT, "ln_before"), rms_fit_after=rms(FIT, "ln_after"),
        rms_holdout_before=rms(HOLDOUT, "ln_before"), rms_holdout_after=rms(HOLDOUT, "ln_after"),
        surrogate=[{"rank": r[0], "fe_mode": r[1], "fe_hz": r[2], "ritz_hz": r[3], "ritz_over_fe_minus_1": r[4]}
                   for r in surrogate_discrepancy(Surrogate(inp, request.degree, max(len(fe_elastic) + 2, 12)),
                                                  fe_elastic)] if fe_elastic else [],
        initialization={"method": note, "reference_mpa": REFERENCE_MPA, "common_factor": common,
                        "start": dict(zip(names, np.exp(x0).tolist())),
                        "bounds": {n: [float(np.exp(lo)), float(np.exp(hi))] for n, lo, hi in zip(names, fit["lower"], fit["upper"])},
                        "inp_values_used": "no (shown for comparison only)",
                        "domain": {"rule": DOMAIN_NOTE if "E1" in names else "", "stated": sorted(n for n, _l, _h in request.bounds),
                                   "worse_minima_not_listed": fit["left_out"],
                                   "widened_by_the_survey": widened,
                                   "attempts": len(fit["starts"]), "attempts_failed": len(failed),
                                   "stated_start": sorted(n for n, _v in request.initial),
                                   "largest_E2_over_E1": None if inputs.nu12 == 0.0 else ratio_limit(inputs.nu12)},
                        "orientation_search": fit["orientation_search"], "survey": survey},
        first_mode_check=first_mode,
        assumption_sensitivity=assumption_sensitivity(),
        quantities=quantity_table(inp, names, fe_classification or "unavailable", specimen),
        accuracy_statement=ACCURACY_STATEMENT + (" Statistical SD: " + ", ".join(f"{n} ±{v:.1%}" for n, v in statistical.items())
                                                 if statistical else ""),
        fe_classification=fe_classification or "unavailable",
        minima=[{"values": dict(m["values"]), "cost": m["cost"], "nu12": m["nu12"], **more} for m, more in zip(minima, own)],
        evaluations=searched + (problem.count if fit["rotated"] else problem.count - searched) + all_rows.count)


def _assumptions(specimen: Mapping) -> tuple:
    if not specimen:
        return ASSUMPTIONS
    held = ("The plan, thickness and density are held at the values of the specimen part of this result (measured, declared, "
            "derived or INP, as listed there); nu12 is held at the INP value. E3, nu13, nu23, G13 and G23 are not part of "
            "the fit.")
    return ASSUMPTIONS[:2] + (held,) + ASSUMPTIONS[3:] + (
        "That the entered specimen values and the measured frequencies belong to the same plate, with its length along FE X, "
        "is the user's statement; it is not verified.",)


def historical_statements(result: TuningResult) -> tuple:
    """APP-RELEASE-FINAL: ``(historical, current)``. ``historical``: the saved assumption statements the program does not
    write for such a result today, as they stand in the file (an earlier version wrote fixed sentences about one particular
    test into every result). ``current``: today's statements the file does not hold. Both are empty for a new result."""
    today = _assumptions(result.specimen)
    return (tuple(text for text in result.assumptions if text not in today),
            tuple(text for text in today if text not in result.assumptions))


def _first_mode_check(inputs, request, names, x, bounds, cancel, rotated=False) -> dict:
    """The same fit with the lowest kept experimental record left out (not removed from the result): how much the estimates
    lean on it. Only that record leaves: every other observation keeps its declared surrogate rank and its role, so the
    correspondence is neither renumbered nor rematched (REAL-FIT.R1.F2). ``bounds``: the baseline fit's own range
    (lower, upper) in ln p, which the refit keeps (PMI-01A), as every REAL-FIT.R2 refit does."""
    kept = sorted((o for o in request.observations if o.role != EXCLUDED), key=lambda o: (o.hz, o.record))
    measured = min(request.observations, key=lambda o: (o.hz, o.record))
    origin = {"lowest_measured_record": measured.record, "lowest_measured_role": measured.role}
    if not kept or kept[0].role != FIT:
        return {"done": False, "reason": "the lowest kept record is not a FIT record", **origin}
    lowest = kept[0]
    observations = tuple(o if o.record != lowest.record else Observation(o.record, o.hz, EXCLUDED, 0)
                         for o in request.observations)
    fit_rows = tuple(o for o in observations if o.role == FIT)
    if len(fit_rows) <= len(names):
        return {"done": False, "reason": "too few FIT records without it", **origin}
    problem = _Problem(inputs, names, fit_rows, request.degree, cancel, None, request.tracked_spectrum, rotated)
    fit = _solve(problem, x, request.search_factor, bounds=bounds)
    if not fit["minima"]:
        return {"done": False, "reason": "no start of the fit without it converged", **origin}
    nearest = min(fit["minima"], key=lambda m: float(np.max(np.abs(m["x"] - x))))
    singular = np.linalg.svd(problem.jacobian(nearest["x"]), compute_uv=False)
    changes = {n: float(math.exp(a - b) - 1.0) for n, a, b in zip(names, nearest["x"], x)}
    return {"done": True, **origin,
            "left_out_record": lowest.record, "left_out_hz": lowest.hz, "left_out_rank": lowest.surrogate_rank,
            "ranks_kept": {o.record: o.surrogate_rank for o in fit_rows},
            "values": dict(zip(names, np.exp(nearest["x"]).tolist())), "change": changes,
            "nu12": problem.nu12(nearest["x"]), **_orientation(problem),
            "attempts": [{k: v for k, v in s.items() if k != "x"} for s in fit["starts"]],
            "largest_change": max(abs(v) for v in changes.values()),
            "converged": all(s["success"] for s in fit["starts"]),
            "active_bounds": _at_bound(names, nearest["x"], *bounds),
            "condition_number": float(singular[0] / singular[-1]) if singular[-1] > 0 else math.inf}


def assumption_sensitivity() -> list:
    """How the estimates move with the fixed inputs, from the plate scaling f ~ sqrt(D / (rho h)), D ~ E t^3 (exact for the
    surrogate). Not a fit; a statement of what the fixed inputs carry."""
    rows = []
    for change in (-0.05, 0.05):
        rows.append({"assumption": f"thickness {change:+.0%}, surface mass held (measured mass)",
                     "moduli_factor": (1.0 + change) ** -3})
        rows.append({"assumption": f"thickness {change:+.0%}, density held (surface mass changes)",
                     "moduli_factor": (1.0 + change) ** -2})
        rows.append({"assumption": f"density {change:+.0%}", "moduli_factor": 1.0 + change})
    return rows


def _cancelled(inputs, request, names) -> TuningResult:
    return TuningResult(CANCELLED, ["Cancelled before the fit finished."], RESULT_LABEL, [], {}, _inputs_document(inputs), names,
                        {"E1": inputs.E1, "E2": inputs.E2, "G12": inputs.G12, "nu12": inputs.nu12}, None, None, None, [], [],
                        [], [], None, 0, None, None, [], [], 0.0, None, None, None, [],
                        fit_quality=assess_fit_quality(()), validity=dict(VALIDITY))


def candidate_constants(inputs: AbaqusPlateInputs, candidate: Mapping) -> dict:
    """The nine constants of a candidate along FE X and FE Y. In a candidate with the material turned by 90 degrees direction 1 lies
    along Y: nu12 is its reciprocal value along X (ABM-PLATE-H-01), and the transverse constants the INP gives for directions 1 and
    2 change places with the directions. They take no part in the Ritz model."""
    turned = is_turned({"nu12": candidate.get("nu12"), "orientation": candidate.get("orientation")}, inputs.nu12)
    along = {"nu12": minimum_nu(candidate, inputs.nu12), "nu13": inputs.nu13, "nu23": inputs.nu23, "G13": inputs.G13, "G23": inputs.G23}
    if turned:
        along.update(nu13=inputs.nu23, nu23=inputs.nu13, G13=inputs.G23, G23=inputs.G13)
    return {"E1": candidate["E1"], "E2": candidate["E2"], "E3": inputs.E3, "G12": candidate["G12"], **along, "turned": turned}


def abaqus_elastic_line(inputs: AbaqusPlateInputs, candidate: Mapping[str, float]) -> str:
    """The *Elastic data a new Abaqus solve would use: the candidate E1, E2, G12 and nu12; every other constant as in the INP."""
    c = candidate_constants(inputs, candidate)
    if inputs.elastic_type == "ENGINEERING CONSTANTS":
        return (f"*Elastic, type=ENGINEERING CONSTANTS\n{c['E1']:.6g}, {c['E2']:.6g}, {c['E3']:.6g}, "
                f"{c['nu12']:.6g}, {c['nu13']:.6g}, {c['nu23']:.6g}, {c['G12']:.6g}, {c['G13']:.6g}\n"
                f"{c['G23']:.6g},")
    return (f"*Elastic, type=LAMINA\n{c['E1']:.6g}, {c['E2']:.6g}, {c['nu12']:.6g}, {c['G12']:.6g}, "
            f"{c['G13']:.6g}, {c['G23']:.6g}")


SPECIMEN_BLOCK_WITHHELD = ("Withheld: the moduli were estimated with the specimen values, and the INP holds its own thickness, "
                           "density and plan. An *Elastic block alone would combine the two.")


def export_document(result: TuningResult, inputs: AbaqusPlateInputs, sources: Mapping[str, str],
                    stability: Optional[Mapping] = None) -> dict:
    """Everything needed to reproduce and review the result. A ready Abaqus *Elastic block is written only for an oriented
    candidate that may be presented as a proposal: never when the E1/E2 axis is unresolved, and never for a HIGH_MISFIT
    fit, whose candidate numbers stay in the document as DIAGNOSTIC_ONLY (``candidate``, ``fitted``) with the reason the
    block is withheld. ``stability``: the REAL-FIT.R2 check of this same result, when it was run."""
    document = result.to_dict()
    quality = result.fit_quality or assess_fit_quality(result.rows)
    presentation = candidate_presentation_of(result.candidate, quality)
    document["fit_quality"], document["candidate_presentation"] = dict(quality), presentation
    document["validity"] = dict(result.validity or VALIDITY)
    document["sources"] = dict(sources)
    document["stability"] = dict(stability) if stability else None
    specimen = bool(result.specimen)  # MAT-5: the moduli belong to the specimen values, not to the INP's section and density
    declared = not inputs.inp_path  # ABM-AUD-5: a plate declared by the user has no INP whose *Elastic could be rewritten
    document["abaqus_elastic_candidate"] = (abaqus_elastic_line(inputs, result.candidate)
                                            if presentation == PROPOSAL and not declared and not specimen else None)
    document["abaqus_elastic_candidate_withheld"] = (
        "No INP: the model inputs were declared by the user, so there is no *Elastic block to rewrite." if declared else
        SPECIMEN_BLOCK_WITHHELD if specimen and presentation == PROPOSAL else
        None if presentation == PROPOSAL else
        f"No oriented candidate: the optimizer status is {result.status}." if presentation == NO_CANDIDATE else
        "Withheld: " + quality["statement"] + " The numbers under 'candidate' are DIAGNOSTIC_ONLY.")
    document["statement"] = ("Surrogate (Kirchhoff-Ritz) research estimates. Not an FE result, not a material property and "
                             "not a calibration; an oriented Abaqus block is given only when the axes are resolved and "
                             f"the fit is not a HIGH_MISFIT. Optimizer status: {result.status}. Spectral fit quality: "
                             f"{quality['verdict']}. Physical validity: {NOT_ESTABLISHED}. " + RESULT_LABEL)
    return document


def write_export(document: dict, path, protected=(), overwrite=()) -> Path:
    """AUDIT-FIX-01: all or nothing; an existing file is replaced only when it is named in ``overwrite``."""
    return write_json(document, path, protected, overwrite)


EXPORT_MAX_BYTES = 20 * 2 ** 20  # an export is a few hundred kB; anything far larger is not one


def read_export(path, max_bytes: int = EXPORT_MAX_BYTES) -> dict:
    """An exported proposal as JSON, size-limited. Only this file is read: no path named in it is looked at. Undefined
    numbers that the export lists (``non_finite_values``) get their value back; the bare NaN and Infinity of an export of
    before PMI-01B are still read."""
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError as error:
        raise TuningRefused(f"The file cannot be read ({error}).") from None
    if size > max_bytes:
        raise TuningRefused(f"The file is {size / 2 ** 20:.1f} MB; a Research Tuning export is at most "
                            f"{max_bytes / 2 ** 20:.0f} MB.")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise TuningRefused(f"Not a Research Tuning export: the file is not valid JSON ({type(error).__name__}).") from None
    if not isinstance(document, dict):
        raise TuningRefused("Not a Research Tuning export: the file holds no JSON object.")
    try:
        return restore_non_finite(document)
    except ValueError as error:
        raise TuningRefused(f"The export is damaged: {error}") from None


def restore_record_keys(value):
    """JSON writes integer dictionary keys (record numbers) as text; give them back as integers, recursively."""
    if isinstance(value, dict):
        return {(int(k) if isinstance(k, str) and k.isdigit() else k): restore_record_keys(v) for k, v in value.items()}
    if isinstance(value, list):
        return [restore_record_keys(v) for v in value]
    return value


def _check_saved_minima(values: Mapping) -> None:
    """The solutions of a saved result are finite, and what each says about itself follows from its own numbers."""
    names = values["parameter_names"]
    for m in values["minima"]:
        numbers = [float(m["values"][n]) for n in names]
        if not all(math.isfinite(v) and v > 0.0 for v in numbers) or not (math.isfinite(float(m["cost"])) and float(m["cost"]) >= 0.0):
            raise TuningRefused("The export is damaged: a solution has a constant or a cost that is not a finite number.")
        if m.get("orientation") not in (None, AS_STATED, TURNED):
            raise TuningRefused("The export is damaged: a solution names an unknown material orientation.")
        if m.get("orientation") is not None and m.get("nu12") is not None and "E1" in names:
            own = float(m["nu12_material"]) * (float(m["values"]["E1"]) / float(m["values"]["E2"]) if m["orientation"] == TURNED else 1.0)
            if abs(own - float(m["nu12"])) > 1.0e-6 * max(1.0, abs(own)):
                raise TuningRefused("The export is damaged: the nu12 of a solution does not follow from its orientation.")
        rows = (m.get("diagnostics") or {}).get("rows")
        if rows:
            squares = 0.5 * sum(math.log(float(r["model_hz"]) / float(r["exp_hz"])) ** 2 for r in rows if r["role"] == FIT)
            if abs(squares - float(m["cost"])) > 1.0e-6 * max(squares, float(m["cost"])) + 1.0e-12:
                raise TuningRefused("The export is damaged: the cost of a solution does not follow from its own residuals.")


ADDED_FIELDS = {"fit_quality": dict, "correspondence": dict, "validity": dict, "candidate_presentation": str,  # ABM-AUD-1
                "statistics": dict,  # PMI-01B; absent in an earlier export, and then empty
                "specimen": dict,  # MAT-5; absent in an earlier export, which used the INP values
                "specimen_uncertainty": dict,  # MAT-6; absent in an earlier export, and then not calculated
                "bending": dict}  # MAT-6; absent in an earlier export and in those of the plate routes, which have their own


def result_from_export(document: Mapping) -> TuningResult:
    """The saved result of an export, exactly as it was written; nothing is recomputed. Refused unless it is this schema,
    carries the research label, holds every result field with the expected kind and is not a cancelled run."""
    if document.get("schema") != SCHEMA:
        raise TuningRefused(f"Not a Research Tuning export: schema {document.get('schema')!r}, expected {SCHEMA!r}.")
    if document.get("label") != RESULT_LABEL:
        raise TuningRefused("The file does not carry the Research Tuning label; it is not opened.")
    names = [item.name for item in fields(TuningResult)]
    missing = [name for name in names if name not in document and name not in ADDED_FIELDS]
    if missing:
        raise TuningRefused(f"The export is incomplete: {', '.join(missing)} missing.")
    values = {name: restore_record_keys(document[name]) for name in names if name in document}
    wrong = [name for name, kind in ADDED_FIELDS.items() if name in values and not isinstance(values[name], kind)]
    if wrong:
        raise TuningRefused(f"The export is damaged: unexpected content in {', '.join(wrong)}.")
    kinds = {"status": str, "label": str, "reasons": list, "warnings": list, "request": dict, "inputs": dict,
             "parameter_names": list, "baseline": dict, "axis_assignments": list, "rows": list, "sensitivity": list,
             "singular_values": list, "practical_rank": int, "active_bounds": list, "starts": list, "surrogate": list,
             "minima": list, "assumptions": list, "evaluations": int}
    wrong = [name for name, kind in kinds.items() if not isinstance(values[name], kind)]
    if wrong:
        raise TuningRefused(f"The export is damaged: unexpected content in {', '.join(wrong)}.")
    if tuple(values["parameter_names"]) not in PARAMETERIZATIONS.values():
        raise TuningRefused("The export names unknown fitted inputs.")
    if values["status"] == CANCELLED:
        raise TuningRefused("The export holds a cancelled run; there is no result to show.")
    values["parameter_names"] = tuple(values["parameter_names"])
    values["assumptions"] = tuple(values["assumptions"])
    try:  # the fit quality always follows the saved residuals; an export of before ABM-AUD-1 is completed from them
        recomputed = assess_fit_quality(values["rows"], derived_when_opened="fit_quality" not in values)
        if "fit_quality" not in values:
            values["fit_quality"] = recomputed
        elif values["fit_quality"].get("verdict") != recomputed["verdict"]:
            raise TuningRefused("The export is damaged: its fit quality does not follow from its own residuals.")
        if "correspondence" not in values:
            saved = [Observation(o["record"], o["hz"], o["role"], o["surrogate_rank"])
                     for o in values["request"].get("observations", [])]
            values["correspondence"] = correspondence_summary(saved, values["request"].get("correspondence", RANK_ORDER),
                                                              legacy=True)
        values.setdefault("validity", dict(VALIDITY))
        _check_saved_specimen(values.get("specimen", {}), values["inputs"])
        _check_saved_minima(values)
        # never read from the file: a file cannot present the candidate of a HIGH_MISFIT fit as a proposal
        values["candidate_presentation"] = candidate_presentation_of(values.get("candidate"), recomputed)
        _check_saved_bending(TuningResult(**values))
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        if isinstance(error, TuningRefused):
            raise
        raise TuningRefused(f"The export is damaged and cannot be shown ({type(error).__name__}: {error}).") from None
    return TuningResult(**values)


__all__ = ["FIT_WITHIN", "HIGH_MISFIT", "FIT_NOT_ASSESSED", "HOLDOUT_WITHIN", "HOLDOUT_DISAGREES", "NO_HOLDOUT", "PROPOSAL",
           "DIAGNOSTIC_ONLY", "NO_CANDIDATE", "NOT_ESTABLISHED", "VALIDITY", "MISFIT_RMS", "HOLDOUT_WARNING",
           "DOMAIN_NOTE", "RECIPROCITY", "AS_STATED", "TURNED", "ratio_limit", "search_problems", "assess_fit_quality", "candidate_presentation_of", "historical_statements", "correspondence_summary", "default_ranks", "fit_verdict",
           "MAX_SURROGATE_RANK", "validate_correspondence", "ACCURACY_STATEMENT", "ASSUMPTIONS", "AbaqusPlateInputs", "DECLARED", "FIT", "FREE", "HOLDOUT", "EXCLUDED",
           "MIRROR", "Observation", "PARAMETERIZATIONS", "RANK_ORDER", "RESULT_LABEL", "SUPPORTED", "Surrogate", "TIED",
           "TuningRefused", "TuningRequest", "TuningResult", "abaqus_elastic_line", "candidate_constants", "assumption_sensitivity",
           "bending_estimates", "bending_stiffness", "numerical_alternatives", "export_document", "observations_by_rank", "quantity_table", "read_dat_frequencies",
           "read_export", "read_inp", "restore_record_keys", "result_from_export", "run_tuning", "surrogate_discrepancy", "write_export",
           "COMPATIBLE", "SOLID_MODEL", "MIXED_ELEMENTS", "NO_SHELL_ELEMENTS", "IN_INCLUDE", "MISSING_DEFINITION",
           "UNSUPPORTED_MATERIAL", "COMPOSITE_LAYUP", "MORE_THAN_ONE", "SOLID_BACKEND_NOTE", "InpCompatibility",
           "InpNotSupported", "element_family", "inspect_inp", "ExportRefused", "JSON_SUFFIX", "TEXT_SUFFIX",
           "existing_files", "named_sources", "pair_of", "write_files", "write_pair", "write_text", "holdout_limit_text", "SD_NOTE",
           "AVAILABLE", "NOT_AVAILABLE", "MEASURED", "DECLARED_ASSUMPTION", "SPECIMEN_CATEGORIES", "SPECIMEN_QUANTITIES",
           "FROM_INP", "DERIVED_MEASURED", "DERIVED_MIXED", "SPECIMEN_BLOCK_WITHHELD", "SpecimenOverride", "specimen_inputs",
           "specimen_problems", "specimen_record"]
