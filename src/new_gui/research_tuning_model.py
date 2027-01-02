"""REAL-FIT.R1: what the Research Tuning page reads, computes and draws, with no Qt.

The page tunes the ASSUMED CFRP inputs of an Abaqus plate INP against measured PolyMAX frequencies with the research service
``services.research_frequency_tuning`` (a Kirchhoff-Ritz surrogate; no Abaqus, no FE solve). The experimental file is read by
the program's own importer (``preview_model``); only curve-fitted records are used, never FRF peak records. Nothing here is
a material property: every result carries the service's label.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, replace
import hashlib
import io
import json
import math
from pathlib import Path
import re
import textwrap
import threading
from typing import Optional

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
import numpy as np

from new_gui import analyze_model as am
from new_gui import preview_model as pm
from new_gui.workspace_state import EXPERIMENTAL, FE
from services import beam_analytical_estimation as bae
from services import orthotropic_nu_profile as onp
from services import modal_data_viewer as viewer
from services import registered_ritz_estimation as rre
from services import registered_ritz_uncertainty as rru
from services import research_frequency_specimen_uncertainty as rsu
from services import research_frequency_tuning as rft
from services import sandwich_trial_candidates as stc
from services import standalone_isotropic_plate as sip
from services import standalone_plate_estimation as spe
from services import mode_count_stability as mcs
from services import thickness_distribution as td
from services import thickness_study as ts

LABEL = rft.RESULT_LABEL
SURROGATE_NOTE = ("Ritz values are frequencies of the Kirchhoff plate surrogate, not Abaqus FE results. A candidate is a "
                  "proposal for a new Abaqus solve; only that solve can confirm it.")
# ABM-AUD-1: what the optimizer status says, and only that. The spectral fit quality and the physical validity are separate.
STATUS_TEXT = {
    rft.SUPPORTED: ("Optimizer: converged, full practical rank, no bound, the starts agree. A numerical statement only: it "
                    "does not say that the model reproduces the spectrum (see the spectral fit quality)."),
    rft.MIRROR: ("Optimizer: converged to two minima with E1 and E2 exchanged (similar parameters; their costs are listed "
                 "and may differ). Numerical estimates E_stiff, E_soft, G12; no oriented candidate, because which plate axis "
                 "is stiff is not identifiable, and a lower cost does not establish it."),
    rft.NOT_IDENTIFIABLE: ("Optimizer: no candidate, the selected frequencies cannot separate the parameters, or the search "
                           "range cuts off the exchanged E1 / E2 assignment (see the reasons)."),
    rft.AT_BOUND: "Optimizer: no candidate, a parameter ended at its bound.",
    rft.NOT_CONVERGED: "Optimizer: no candidate, the fit did not converge.",
    rft.STARTS_DISAGREE: "Optimizer: no candidate, different starts end at different minima.",
    rft.CANCELLED: "Cancelled. No result.",
}
OPTIMIZER_SHORT = {
    rft.SUPPORTED: "converged (full rank, no bound, starts agree)", rft.MIRROR: "converged, E1 / E2 axis not identifiable",
    rft.NOT_IDENTIFIABLE: "parameters not separable", rft.AT_BOUND: "parameter at a bound",
    rft.NOT_CONVERGED: "not converged", rft.STARTS_DISAGREE: "competing minima", rft.CANCELLED: "cancelled",
}
CORRESPONDENCE_HINT = ("Surrogate rank: the rank each record is compared with. By default it is the record's place in the "
                       "frequency order of the whole measured set, so HOLDOUT or EXCLUDED never renumbers another record. "
                       "To state a different correspondence, declare it (record:rank); nothing is re-matched automatically.")
STALE_TEXT = "The settings changed: the previous result was cleared. Run the tuning again to see a result for these settings."
EXPORT_FILTER = "Research tuning proposal (*.json)"
DPI = 100


ANALYZE_NOTE = ("Still available: the Analyze page shows the FE and EXP shapes and runs registration and comparison from "
                "this model's ODB and the EXP file; none of that needs this INP.")


class ReadFailed(ValueError):
    def __init__(self, message: str, compatibility: Optional[rft.InpCompatibility] = None):
        super().__init__(message)
        self.compatibility = compatibility


def check_model(inp_path) -> rft.InpCompatibility:
    """ABM-REAL-INPUT-1: what the INP is and whether Research Tuning reads it, from its text alone. A model it does not read
    is a ReadFailed carrying the report; nothing is converted."""
    try:
        report = rft.inspect_inp(inp_path)
    except (OSError, ValueError) as error:
        raise ReadFailed(f"The INP could not be used: {error}") from error
    if not report.supported:
        raise ReadFailed(f"The INP could not be used: {report.reason}", report)
    return report


def compatibility_rows(report: rft.InpCompatibility) -> tuple:
    return tuple((what, value) for what, value in report.facts)


def compatibility_notes(report: rft.InpCompatibility) -> str:
    """What the owner can still do with a model this page does not read. Files beside the INP are only looked up by name;
    an extracted package is used by Analyze only when it matches the ODB."""
    if report.supported:
        return ""
    inp = Path(report.inp_path)
    lines = [ANALYZE_NOTE]
    odb = inp.with_suffix(".odb")
    if odb.is_file():
        folder = am.package_folder(odb)
        lines.append(f"{odb.name} is beside the INP" + (f", with extracted modes in {folder.name}; Analyze uses them "
                                                        "without Abaqus when they match that ODB" if folder.is_dir() else "")
                     + ". This does not enable Research Tuning.")
    return "\n".join(lines)


@dataclass(frozen=True)
class Sources:
    inputs: rft.AbaqusPlateInputs
    dat_path: Optional[str]
    dat_rows: tuple  # (mode, Hz) of the .dat beside the INP, unclassified
    fe_elastic: tuple  # (mode, Hz) of the elastic FE modes classified by shape, or () when no classification exists
    fe_classification: str
    unv_path: str
    unv_sha256: str
    set_title: str
    records: tuple  # (record number, Hz) of the curve-fitted records
    compatibility: Optional[rft.InpCompatibility] = None  # ABM-REAL-INPUT-1: what the INP is


def _classify(odb, cancel) -> tuple:
    """(elastic (mode, Hz), text), by the comparator's shape-based rigid-body criterion on an already extracted package of
    this ODB's content. Abaqus is never started: without such a package the classification is unavailable."""
    if not odb:
        return (), "unavailable: no ODB chosen, so no FE mode shapes"
    try:
        plan = am.make_plan(odb, discover=lambda: ())
        manifest = am.find_package(plan, cancel)
    except (am.StepFailed, am.StepCancelled) as error:
        return (), f"unavailable: {error}"
    if manifest is None:
        return (), "unavailable: no extracted modes of this ODB's content (Abaqus is not started here)"
    outcome = pm.run_read(FE, manifest, 0, cancel)
    if outcome.error or outcome.cancelled:
        return (), f"unavailable: {outcome.error or 'cancelled'}"
    dataset = outcome.preview.dataset
    residuals = viewer.classify_rigid_body_fe_modes(dataset)
    threshold = viewer.rigid_body_threshold()
    modes = [(int(m.number), float(m.frequency_hz)) for m in dataset.sorted_modes()]
    rigid = [n for n, _f in modes if residuals.get(n, 1.0) <= threshold]
    elastic = tuple((n, f) for n, f in modes if residuals.get(n, 1.0) > threshold)
    return elastic, (f"shape-based (rigid-body shape projection residual <= {threshold:g}, the comparator's criterion): "
                     f"rigid {', '.join(map(str, rigid)) or 'none'}; elastic from mode {elastic[0][0] if elastic else '-'}; "
                     f"package {Path(manifest).parent.name}")


def read_sources(inp_path, unv_path, cancel: threading.Event, odb_path=None) -> Sources:
    """The INP (and its .dat, when present beside it), an optional ODB for the shape-based FE classification, and the
    fitted modes of the experimental file. Read only."""
    report = check_model(inp_path)
    try:
        inputs = rft.read_inp(inp_path)
    except rft.InpNotSupported as error:
        raise ReadFailed(f"The INP could not be used: {error}", error.report) from error
    except (OSError, rft.TuningRefused) as error:
        raise ReadFailed(f"The INP could not be used: {error}") from error
    dat = Path(inp_path).with_suffix(".dat")
    rows = ()
    if dat.is_file():
        try:
            rows = rft.read_dat_frequencies(dat)
        except rft.TuningRefused:
            rows = ()
    elastic, classification = _classify(odb_path, cancel)
    title, records, identity, _others, _modes = read_fitted_records(unv_path, cancel)
    return Sources(inputs, str(dat) if rows else None, rows, elastic, classification, str(unv_path),
                   str(identity.get("sha256", "")), title, records, report)


def read_fitted_records(unv_path, cancel: threading.Event) -> tuple:
    """``read_fitted_set`` without the importer's metadata."""
    return read_fitted_set(unv_path, cancel)[:5]


def read_fitted_set(unv_path, cancel: threading.Event, wanted: int = 0) -> tuple:
    """(modal set title, ((record, Hz), ...), file identity, titles of the further fitted sets, the importer's modes of
    that set, the importer's metadata of the file) of the first curve-fitted modal set of an experimental file, by the program's own importer. FRF peak
    records are refused."""
    outcome = pm.run_read(EXPERIMENTAL, unv_path, 0, cancel)
    if outcome.cancelled:
        raise ReadFailed("Cancelled.")
    if outcome.error:
        raise ReadFailed(outcome.error)
    fitted = [item for item in outcome.preview.sets if item.records and not any(r.provisional for r in item.records)]
    if not fitted:
        raise ReadFailed("The experimental file holds no curve-fitted modal set; FRF peak records are never used as modes.")
    if not 0 <= wanted < len(fitted):
        raise ReadFailed("The file no longer holds the chosen modal set; choose the file again.")
    chosen = fitted[wanted]
    records = tuple((int(r.number), float(r.frequency_hz)) for r in chosen.records)
    dataset = getattr(chosen, "dataset", None)
    modes = tuple(getattr(dataset, "modes", ()) or ())
    return (chosen.title, records, outcome.identity or {}, tuple(item.title for k, item in enumerate(fitted) if k != wanted), modes,
            getattr(dataset, "metadata", None) or {})


def default_holdout(records) -> tuple:
    """The two highest records: a prediction check above the fitted range."""
    ordered = sorted(records, key=lambda item: item[1])
    return tuple(record for record, _hz in ordered[-2:]) if len(ordered) > 5 else ()


def parse_declared(text: str) -> dict:
    """"3:4, 4:3" -> {3: 4, 4: 3}: experimental record -> surrogate elastic rank. Raises ValueError."""
    mapping = {}
    for part in (p.strip() for p in str(text).split(",")):
        if not part:
            continue
        pieces = [piece.strip() for piece in part.split(":")]
        if len(pieces) != 2 or not all(piece.lstrip("-").isdigit() for piece in pieces):
            raise ValueError(f"Declared ranks: '{part}' is not record:rank with two whole numbers.")
        record, rank = int(pieces[0]), int(pieces[1])
        if record in mapping:
            raise ValueError(f"Declared ranks: record {record} is given more than once.")
        if rank < 1:
            raise ValueError(f"Declared ranks: record {record} has rank {rank}; a rank starts at 1.")
        mapping[record] = rank
    return mapping


def correspondence_preview(records, roles, declared_text: str) -> tuple:
    """({record: rank text}, problem) of the correspondence the page would fit now, by the service's own rules. ``problem``
    is "" when it is valid, otherwise the service's refusal; with a problem the ranks are the default ones, for reading."""
    roles = dict(roles)
    holdout = [r for r, role in roles.items() if role == rft.HOLDOUT]
    excluded = [r for r, role in roles.items() if role == rft.EXCLUDED]
    problem = ""
    try:
        observations = rft.observations_by_rank(records, holdout=holdout, excluded=excluded,
                                                declared=parse_declared(declared_text))
        try:
            rft.validate_correspondence(observations)
        except rft.TuningRefused as error:
            problem = str(error)
    except (ValueError, KeyError) as error:  # TuningRefused is a ValueError
        problem = str(error)
        try:
            observations = rft.observations_by_rank(records, holdout=holdout, excluded=excluded)
        except rft.TuningRefused:  # the records themselves cannot be ranked, for example a repeated record number
            return {}, problem
    default = rft.default_ranks(records)
    texts = {}
    for o in observations:
        if o.role == rft.EXCLUDED:
            texts[o.record] = "— (excluded; no other record takes rank " + str(default[o.record]) + ")"
        elif o.surrogate_rank != default[o.record]:
            texts[o.record] = f"{o.surrogate_rank} (declared; default {default[o.record]})"
        else:
            texts[o.record] = str(o.surrogate_rank)
    return texts, problem


def quality_of(result: rft.TuningResult) -> dict:
    return result.fit_quality or rft.assess_fit_quality(result.rows)


def _rms(value) -> str:
    return "—" if value is None else f"{value:.2%}"


def headline(result: rft.TuningResult) -> dict:
    """ABM-AUD-1: the three separate statements of a result, short enough to read at once, and the badge states.
    ``state``: "blocked" (the warning colour) unless there is an oriented candidate that may be shown as a proposal."""
    quality = quality_of(result)
    verdict = quality.get("verdict", rft.FIT_NOT_ASSESSED)
    high, off = verdict == rft.HIGH_MISFIT, quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES
    fit = {rft.HIGH_MISFIT: (f"SPECTRAL FIT: HIGH MISFIT — FIT RMS {_rms(quality.get('fit_rms_ln'))} is above the "
                             f"{rft.MISFIT_RMS:.0%} diagnostic threshold. The model and correspondence do not reproduce "
                             "the measured spectrum."),
           rft.FIT_WITHIN: (f"SPECTRAL FIT: FIT RMS {_rms(quality.get('fit_rms_ln'))}, within the {rft.MISFIT_RMS:.0%} "
                            "diagnostic threshold."),
           rft.FIT_NOT_ASSESSED: "SPECTRAL FIT: not assessed."}[verdict]
    if quality.get("holdout_count"):
        fit += (f" HOLDOUT RMS {_rms(quality.get('holdout_rms_ln'))}"
                + (" — HOLDOUT DISAGREES (record " + ", ".join(map(str, quality.get("holdout_records_off", [])))
                   + f": |ln(Ritz / EXP)| above {rft.HOLDOUT_WARNING:g})." if off else "."))
    else:
        fit += " No HOLDOUT record."
    proposal = result.candidate_presentation == rft.PROPOSAL
    return {
        "optimizer": f"OPTIMIZER: {result.status} — {OPTIMIZER_SHORT.get(result.status, result.status)}.",
        "fit": fit, "fit_state": "blocked" if high or off or verdict == rft.FIT_NOT_ASSESSED else "chosen",
        "validity": ("PHYSICAL VALIDITY: NOT ESTABLISHED — research only. No mode identity, no material property, no "
                     "Abaqus check; convergence and a small residual are not a validation."),
        "state": "chosen" if proposal and not off else "blocked",
        "high_misfit": high, "holdout_disagrees": off, "proposal": proposal,
    }


ERROR_TERMS = ("Log residual: ln(Ritz / EXP), signed; it is what the fit minimizes. Relative error: Ritz / EXP − 1. RMS: the root "
               "mean square of the log residuals, given as 100 × ln in per cent (2% is 0.02 in ln f). "
               f"The diagnostic levels are levels of ln: the HOLDOUT level |ln(Ritz / EXP)| = {rft.HOLDOUT_WARNING:g} is a "
               f"relative error of {math.expm1(rft.HOLDOUT_WARNING):+.2%} or {math.expm1(-rft.HOLDOUT_WARNING):+.2%}, not exactly 5 %.")


def fit_quality_rows(result: rft.TuningResult) -> tuple:
    q = quality_of(result)

    def largest(item):
        return "—" if not item else (f"record {item['record']}: ln(Ritz / EXP) {item['ln']:+.4f}, relative error "
                                     f"{_pct(item['ln'])}")

    rows = [("Spectral fit quality", q.get("verdict", rft.FIT_NOT_ASSESSED)),
            ("FIT residual RMS (ln f)", f"{_rms(q.get('fit_rms_ln'))} over {q.get('fit_count', 0)} FIT record(s)"),
            ("Diagnostic threshold (unchanged)", f"{rft.MISFIT_RMS:.0%}"),
            ("Largest FIT residual", largest(q.get("largest_fit_residual"))),
            ("HOLDOUT (not fitted)", q.get("holdout_verdict", rft.NO_HOLDOUT)),
            ("HOLDOUT residual RMS (ln f)", f"{_rms(q.get('holdout_rms_ln'))} over {q.get('holdout_count', 0)} HOLDOUT record(s)"),
            ("Largest HOLDOUT residual", largest(q.get("largest_holdout_residual"))),
            ("Meaning", q.get("statement", "")), ("How the errors are given", ERROR_TERMS)]
    if q.get("derived_when_opened"):
        rows.append(("Origin", "Derived from the saved residuals when the file was opened (saved before this assessment "
                               "existed); nothing was re-fitted."))
    return tuple(rows)


def correspondence_rows(result: rft.TuningResult) -> tuple:
    c = result.correspondence or {}
    if not c:
        return ()
    rows = [("Kind", c.get("identity", "")), ("Method", {rft.RANK_ORDER: "default rank order of the full measured set",
                                                         rft.DECLARED: "default rank order with ranks declared by the user"}
                                              .get(c.get("method"), str(c.get("method")))),
            ("Record -> surrogate rank", ", ".join(f"{record} -> {rank}" for record, rank in sorted(c.get("ranks", {}).items()))
             or "none"),
            ("EXCLUDED records (no rank)", ", ".join(map(str, c.get("excluded_records", []))) or "none"),
            ("Surrogate ranks without a measured record", ", ".join(map(str, c.get("unmatched_ranks", []))) or "none")]
    rows += [("Note", note) for note in c.get("notes", [])]
    rows.append(("Not established", c.get("identity_note", "")))
    return tuple(rows)


def input_rows(sources: Sources) -> tuple:
    i = sources.inputs

    def text(value, unit=""):
        return "not in this definition" if value is None else f"{value:g}{unit}"

    rows = [("Material", i.material), ("Elastic type", i.elastic_type), ("E1", text(i.E1, " MPa")), ("E2", text(i.E2, " MPa")),
            ("E3", text(i.E3, " MPa")), ("nu12", text(i.nu12)), ("nu13", text(i.nu13)), ("nu23", text(i.nu23)),
            ("G12", text(i.G12, " MPa")), ("G13", text(i.G13, " MPa")), ("G23", text(i.G23, " MPa")),
            ("Density", f"{i.density_t_mm3:g} t/mm³"), ("Shell thickness", f"{i.thickness_mm:g} mm"),
            ("Plan (from the nodes)", f"{i.a_mm:g} × {i.b_mm:g} mm"), ("Model mass", f"{i.mass_g:.2f} g"),
            ("Material orientation", "*Orientation present" if i.has_orientation else "none: global axes")]
    rows.append(("Stored FE frequencies (.dat)", f"{len(sources.dat_rows)} modes, unclassified" if sources.dat_rows
                 else "no .dat beside the INP"))
    rows.append(("FE classification", sources.fe_classification))
    if sources.fe_elastic:
        rows.append(("Elastic FE modes (by shape)", f"{len(sources.fe_elastic)}, first mode {sources.fe_elastic[0][0]} at "
                                                     f"{sources.fe_elastic[0][1]:g} Hz"))
    return tuple(rows)


# ---------------------------------------------------------------------------------------------- MAT-5: specimen inputs

SPECIMEN_FOLD = "Specimen inputs (optional): measured length, width, thickness and mass in place of the INP values"
SPECIMEN_NOTE = ("Leave a value empty to keep the INP value. Every value you enter needs its kind and its source. Length runs "
                 "along FE X and width along FE Y. With a mass the density is derived as mass / (length × width × thickness); "
                 "without a mass the INP density is held. The uncertainty (±) is optional and never assumed: the result lists "
                 "what each stated ± alone changes in the moduli. nu12 and the other constants stay at the INP values, as assumptions.")
SPECIMEN_FIELDS = tuple((name, f"{caption}, {unit}") for name, (_key, unit, caption) in rft.SPECIMEN_QUANTITIES.items())
SPECIMEN_KIND_CHOICES = ((rft.MEASURED, "Measured"), (rft.DECLARED_ASSUMPTION, "Declared"))
SPECIMEN_HEADERS = ("Quantity", "INP value", "Entered value", "Value used in the fit", "Origin of the value used",
                    "Source and uncertainty of the entered value")
SPECIMEN_TITLE = "Specimen inputs of this fit: INP, entered and derived values"
SPECIMEN_CLEARED = "The specimen inputs were cleared: they were entered for the files chosen before."
SPECIMEN_INP_NOTE = ("Held fixed at the INP values (assumed, not identified): thickness, density, nu12, E3, nu13, nu23, G13, "
                     "G23. The start comes from the measured frequencies alone.")
SPECIMEN_CANDIDATE_NOTE = (" It was estimated with the specimen inputs, not with the thickness, density and plan of the INP, so "
                           "no *Elastic block is written for that INP.")
SPECIMEN_FREQUENCY_HEADER = "Ritz at INP moduli and specimen inputs (Hz)"


def parse_specimen(texts: dict) -> tuple:
    """The overrides of the form, {quantity: (value, kind, source, uncertainty)} as entered; () when nothing is entered.
    A line that is only partly filled is refused, with every reason: nothing is completed and nothing is dropped."""
    overrides, problems = [], []
    for name, (_key, _unit, caption) in rft.SPECIMEN_QUANTITIES.items():
        value, kind, source, uncertainty = (str(item).strip() for item in texts.get(name, ("", "", "", "")))
        if not any((value, kind, source, uncertainty)):
            continue
        found = []
        number = _number(value, caption, found)
        spread = _number(uncertainty, f"{caption}, uncertainty", found) if uncertainty else None
        problems += found or rft.specimen_problems([rft.SpecimenOverride(name, number, kind, source, spread)])
        overrides.append(rft.SpecimenOverride(name, number, kind, source, spread))
    if problems:
        raise rft.TuningRefused("Specimen inputs: " + " ".join(problems))
    return tuple(overrides)


def specimen_rows(record: dict) -> tuple:
    """INP, entered and derived values of a specimen record, one line for each quantity, never merged."""
    if not record:
        return ()
    given = {rft.SPECIMEN_QUANTITIES[o["quantity"]][0]: o for o in record["overrides"]}
    rows = []
    for key, unit, caption in (*rft.SPECIMEN_QUANTITIES.values(), ("density_t_mm3", "t/mm³", "Density"),
                               ("surface_mass_kg_m2", "kg/m²", "Surface mass")):
        item = given.get(key)
        rows.append((caption, f"{record['inp_values'][key]:.6g} {unit}",
                     "not entered" if item is None else f"{item['value']:.6g} {unit}",
                     f"{record['used_values'][key]:.6g} {unit}", record["origin"][key],
                     "" if item is None else f"{item['source']}; uncertainty " + (
                         rft.NOT_AVAILABLE if item["uncertainty"] is None else f"± {item['uncertainty']:.6g} {unit} (as stated)")))
    return tuple(rows)


def specimen_note(record: dict) -> str:
    """What is held fixed in the fit, for the settings: the INP values, or the specimen inputs in their place."""
    if not record:
        return SPECIMEN_INP_NOTE
    entered = ", ".join(f"{o['quantity']} {o['value']:g} {o['unit']} ({o['category']})" for o in record["overrides"])
    return (f"Specimen inputs in use in place of the INP values: {entered}. Rule: {record['density_rule']}. "
            + " ".join(record["notes"]) + " nu12, E3, nu13, nu23, G13 and G23 stay at the INP values (assumed, not "
            "identified). The start comes from the measured frequencies alone.")


# ---------------------------------------------------------------------------------------- MAT-6: stated uncertainties

SPREAD_TITLE = "What the stated ± of the specimen inputs changes in the moduli (one input at a time)"
SPREAD_BUTTON = "Calculate length and width scenarios"
_MODULI_CHANGED = tuple(f"{name}, MPa (change, MPa; %)" for name in rsu.MODULI)
SPREAD_HEADERS = ("Input changed", "Rule, and what is held", "Alternative (none chosen)", *_MODULI_CHANGED)
SPREAD_END_HEADERS = ("Refit at", "Optimizer status, FIT RMS (ln f)", "Alternative (none chosen)", *_MODULI_CHANGED)
SPREAD_STIFFNESS_HEADERS = ("Input changed", "Rule, and what is held", "Alternative (none chosen)",
                            *(f"{name}, N m (change, N m; %)" for name in rsu.STIFFNESSES))
SPREAD_CAPTIONS = {"spread": "Moduli: exact effect of the stated mass and thickness ±",
                   "spread_ends": "Moduli: refits at the ends of the stated length and width",
                   "spread_stiffness": "Bending stiffnesses: effect of the same changes",
                   "spread_open": "Not included in any number above"}
NO_PERCENT = "% n/a"
NO_PERCENT_NOTE = "% n/a: the nominal value is zero, so only the absolute change is given."
SPECIMEN_KINDS = ("Measured: the PolyMAX frequencies. Fixed: the specimen inputs listed below, and nu12 and the other constants of the "
                  "INP as assumptions. Fitted: the exploratory E and G values, research estimates only.")
SPREAD_OPEN_HEADERS = ("Contribution not calculated", "Status", "Reason")
SPREAD_EARLIER = ("NOT CALCULATED: this result was saved by a program version that did not calculate the effect of the stated ±. "
                  "Nothing is recalculated for a saved result.")
SPREAD_DIAGNOSTIC = ("DIAGNOSTIC ONLY: the nominal fit is a high misfit or has competing minima, so these changes describe its "
                     "numbers and no usable estimate. ")


def complete_result(result: rft.TuningResult) -> rft.TuningResult:
    """An INP-route result with its bending stiffnesses and the exact effect of the stated mass and thickness ±. No solve."""
    return result if result.status == rft.CANCELLED else replace(result, bending=rft.bending_estimates(result),
                                                                specimen_uncertainty=rsu.assess(result))


def run_specimen_ends(inputs, request, result, cancel, progress) -> Optional[rft.TuningResult]:
    """The result with its length and width scenarios as well; None when cancelled."""
    block = rsu.run_dimension_ends(inputs, request, result, cancel, progress)
    return None if block is None else replace(result, specimen_uncertainty=block)


def _plus(value: float, digits: int) -> str:
    return f"{round(value, digits) + 0.0:+.{digits}f}"  # never "-0.00"


def _basis(case: dict) -> str:
    return "" if case["basis"] == rsu.AS_ENTERED else "Not this fit's assumption: "


def _percent(change: dict) -> str:
    return NO_PERCENT if change["change_percent"] is None else f"{_plus(change['change_percent'], 2)} %"


def _spread_cells(change: dict) -> tuple:
    return tuple(f"{change[n]['value_mpa']:.0f} ({_plus(change[n]['change_mpa'], 0)}; {_percent(change[n])})" for n in rsu.MODULI)


def _stiffness_cells(change: dict) -> tuple:
    return tuple(f"{change[n]['value_nm']:.4f} ({_plus(change[n]['change_nm'], 4)}; {_percent(change[n])})"
                 for n in rsu.STIFFNESSES)


def _without_percent(block: dict) -> str:
    """The note on relative changes that do not exist, naming the quantities; "" when every one is given."""
    changes = [c for part in (*block["scaling"], block["dimensions"]) for end in part["ends"] for c in end["changes"]]
    names = [n for n in (*rsu.MODULI, *rsu.STIFFNESSES) if any(c[n]["change_percent"] is None for c in changes)]
    return f"{', '.join(names)}: {NO_PERCENT_NOTE}" if names else ""


def spread_rows(block: dict) -> tuple:
    """The nominal moduli of every alternative, then the exact changes at each end of the stated mass and thickness."""
    if not block:
        return ()
    rows = [("Nominal: as entered", "", n["alternative"]) + tuple(f"{n[name]:.0f}" for name in rsu.MODULI) for n in block["nominal"]]
    for case in block["scaling"]:
        held = _basis(case) + f"moduli × {case['rule']}; {case['held']} held"
        rows += [(f"{case['quantity'].capitalize()} {case['value']:g} → {end['input']:.6g} {case['unit']}", held,
                  change["alternative"]) + _spread_cells(change) for end in case["ends"] for change in end["changes"]]
    return tuple(rows)


def spread_end_rows(block: dict) -> tuple:
    """Every refit at an end of the stated length and width; without a comparison its values are listed with no change."""
    rows = []
    for end in (block or {}).get("dimensions", {}).get("ends", ()):
        rms = "—" if end["fit_rms_ln"] is None else f"{end['fit_rms_ln']:.4f}"
        head = (f"{end['quantity'].capitalize()} {end['input']:.6g} mm", f"{end['status']}; {rms}"
                + (" HIGH MISFIT" if end["fit_quality"] == rft.HIGH_MISFIT else ""))
        if end["comparison"] == rsu.COMPARED:
            rows += [head + (change["alternative"],) + _spread_cells(change) for change in end["changes"]]
        else:
            said = f"{rsu.UNRESOLVED}: {end['reason']}"
            rows += [head + (f"{a['alternative']} of this refit. {said}",) + tuple(f"{a[n]:.0f} (no change given)" for n in rsu.MODULI)
                     for a in end["alternatives"]] or [head + (said, "—", "—", "—")]
    return tuple(rows)


def spread_stiffness_rows(block: dict) -> tuple:
    """The same changes for the bending stiffnesses: the exact ones, then the refits that could be compared."""
    if not block:
        return ()
    rows = [(f"{case['quantity'].capitalize()} {case['value']:g} → {end['input']:.6g} {case['unit']}",
             _basis(case) + f"D × {case['stiffness_rule']}; {case['held']} held",
             change["alternative"]) + _stiffness_cells(change)
            for case in block["scaling"] for end in case["ends"] for change in end["changes"]]
    rows += [(f"{end['quantity'].capitalize()} → {end['input']:.6g} mm", "refit; thickness held", change["alternative"])
             + _stiffness_cells(change) for end in block["dimensions"]["ends"] for change in end["changes"]]
    return tuple(rows)


def spread_open_rows(block: dict) -> tuple:
    if not block:
        return ()
    rows = [(item["contribution"], item["status"], item["reason"]) for item in block["not_assessed"]]
    if block["dimensions"]["status"] == rsu.NOT_CALCULATED:
        rows.insert(0, ("Length and width (stated ±)", rsu.NOT_CALCULATED, "needs refits: press the button below"))
    return tuple(rows)


def spread_note(result: rft.TuningResult) -> str:
    block = result.specimen_uncertainty
    if not block:
        return SPREAD_EARLIER if result.specimen else ""
    text = (SPREAD_DIAGNOSTIC if block["diagnostic_only"] else "") + block["meaning"]
    if block["dimensions"]["ends"]:
        text += " Mode correspondence " + block["dimensions"]["mode_correspondence"]
        if len(block["nominal"]) > 1:
            text += " " + block["dimensions"]["axis_note"]
    return " ".join(filter(None, (text, _without_percent(block))))


def spread_fits(result: Optional[rft.TuningResult]) -> int:
    """How many refits the length and width scenarios of this result need and have not had: 0 to 4."""
    block = {} if result is None else result.specimen_uncertainty
    return len(rsu.planned_ends(result)) if block and block["dimensions"]["status"] == rsu.NOT_CALCULATED else 0


def frequency_headers(result: rft.TuningResult) -> tuple:
    if not result.specimen:
        return FREQUENCY_HEADERS
    return FREQUENCY_HEADERS[:4] + (SPECIMEN_FREQUENCY_HEADER,) + FREQUENCY_HEADERS[5:]


def reference_name(result: rft.TuningResult) -> str:
    """What the errors before the fit belong to, for the drawing."""
    return "Ritz at INP moduli, specimen inputs" if result.specimen else "Ritz at INP values"


def specimen_stability(stability: dict, result: rft.TuningResult) -> dict:
    """The stability check names its thickness and density as INP values. For a fit with specimen inputs they are the values
    used in the fit: the same numbers, under their own names. Nothing is computed here."""
    if not result.specimen or stability.get("status") == rft.CANCELLED:
        return stability
    names = ("thickness_mm", "density_t_mm3")
    fixed = dict(stability["fixed_inputs"])
    fixed["used_values"] = fixed["inp_values"]
    fixed["inp_values"] = {name: result.specimen["inp_values"][name] for name in names}
    fixed["origin"] = {name: result.specimen["origin"][name] for name in names}
    fixed["estimates_at_used_values"] = fixed.pop("estimates_at_inp_values")
    fixed["relation"] = fixed["relation"].replace("rho_INP", "rho_used").replace("t_INP", "t_used")
    accuracy = dict(stability["assessment"]["parameter_accuracy"])
    accuracy["reasons"] = [reason.replace(
        "Thickness and density are fixed at the INP values and not measured here;",
        f"Thickness is held at its value in use (origin: {fixed['origin']['thickness_mm']}) and density at its value in use "
        f"(origin: {fixed['origin']['density_t_mm3']}); their uncertainty is not propagated;") for reason in accuracy["reasons"]]
    return dict(stability, fixed_inputs=fixed, assessment=dict(stability["assessment"], parameter_accuracy=accuracy))


def _pct(value) -> str:
    return "—" if value is None else f"{100.0 * (np.exp(value) - 1.0):+.2f} %"


def frequency_rows(result: rft.TuningResult) -> tuple:
    return tuple((str(r["record"]), r["role"], "—" if r["rank"] is None else str(r["rank"]), f"{r['exp_hz']:.4f}",
                  "—" if r["ritz_before_hz"] is None else f"{r['ritz_before_hz']:.3f}", _pct(r["ln_before"]),
                  "—" if r["ritz_after_hz"] is None else f"{r['ritz_after_hz']:.3f}", _pct(r["ln_after"]))
                 for r in result.rows)


FREQUENCY_HEADERS = ("EXP record", "Role", "Surrogate rank", "EXP (Hz)", "Ritz at INP values (Hz)",
                     "Error before (Ritz / EXP − 1)", "Ritz at fitted values (Hz)", "Error after (Ritz / EXP − 1)")
REGISTERED_FREQUENCY_HEADERS = ("EXP record", "Role", "Fixed Ritz rank (at the reference)", "EXP (Hz)",
                                "Ritz at reference values (Hz)", "Error before (Ritz / EXP − 1)", "Ritz at fitted values (Hz)",
                                "Error after (Ritz / EXP − 1)")


def candidate_rows(result: rft.TuningResult) -> tuple:
    if not result.candidate:
        return ()
    return tuple((name, f"{result.baseline[name]:g}", f"{result.candidate[name]:.0f}",
                  f"{100.0 * (result.candidate[name] / result.baseline[name] - 1.0):+.1f} %") for name in ("E1", "E2", "G12"))


CANDIDATE_HEADERS = ("Input", "INP value (MPa)", "Candidate (MPa)", "Change")
DIAGNOSTIC_CANDIDATE_HEADERS = ("Input", "INP value (MPa)", "DIAGNOSTIC ONLY, HIGH MISFIT (MPa)", "Change")
CANDIDATE_TITLE = "Oriented Abaqus input candidate (only when the axes are resolved)"
DIAGNOSTIC_CANDIDATE_NOTE = ("DIAGNOSTIC ONLY — NOT A PROPOSAL. The optimizer converged, but the spectral fit is a HIGH "
                             "MISFIT, so these numbers absorb model-form or correspondence error. They are shown for "
                             "investigation; no Abaqus *Elastic block is exported for them.")
DIAGNOSTIC_ESTIMATE_NOTE = ("DIAGNOSTIC ONLY: the spectral fit is a HIGH MISFIT. These numbers are the optimizer's raw "
                            "result, kept for investigation; they are not usable estimates.")


def candidate_headers(result: rft.TuningResult) -> tuple:
    return CANDIDATE_HEADERS if result.candidate_presentation != rft.DIAGNOSTIC_ONLY else DIAGNOSTIC_CANDIDATE_HEADERS


def candidate_note(result: rft.TuningResult) -> str:
    """What stands above (or instead of) the candidate table."""
    if result.candidate:
        return DIAGNOSTIC_CANDIDATE_NOTE if result.candidate_presentation == rft.DIAGNOSTIC_ONLY else (
            "A proposal for a new Abaqus solve only; not validated in Abaqus and not a material property."
            + (SPECIMEN_CANDIDATE_NOTE if result.specimen else ""))
    return "None: " + ("the E1 / E2 axis assignment is unresolved, so no oriented *Elastic block is given."
                       if result.status == rft.MIRROR else "the optimizer status gives no candidate.")


def _sd_text(sd_log: float) -> str:
    text = f"±{np.expm1(sd_log):.1%}"
    return text if text != "±0.0%" else text + " (scatter of an almost exact fit; not a zero uncertainty)"


def _condition(value, digits: int = 4) -> str:
    return "—" if value is None else f"{value:.{digits}g}" if math.isfinite(value) else "infinite (a singular value is zero)"


def correlation_text(result: rft.TuningResult) -> str:
    """The parameter correlation, or that it is not available and why. A result of before PMI-01B may hold NaN there: its
    exact fit had a zero residual variance, and 0 / 0 was saved. It is shown as undefined, not recomputed."""
    if not result.correlation:
        return f"{rft.NOT_AVAILABLE}. " + (result.statistics.get("correlation_reason") or "It was not computed for this result.")
    if any(v is None or not math.isfinite(v) for row in result.correlation for v in row):
        return f"{rft.NOT_AVAILABLE}. The saved value is undefined (an exact fit in an earlier program version)."
    return "; ".join(", ".join(f"{v:+.3f}" for v in row) for row in result.correlation)


def accuracy_text(result: rft.TuningResult) -> str:
    """The result's own accuracy statement; with a statistical SD also what a very small one does not mean."""
    said = result.accuracy_statement
    return said if not result.log_sd or rft.SD_NOTE in said else f"{said} {rft.SD_NOTE}".strip()


def estimate_rows(result: rft.TuningResult) -> tuple:
    if not result.estimates:
        return ()
    sd = {}
    if result.log_sd and "E1" in result.parameter_names:  # E_stiff / E_soft take the SD of the axis that carries them
        stiff, soft = ("E1", "E2") if result.fitted["E1"] >= result.fitted["E2"] else ("E2", "E1")
        sd = {"E_stiff": result.log_sd[stiff], "E_soft": result.log_sd[soft], "G12": result.log_sd["G12"]}
    elif result.log_sd:
        sd = {"E (E1 = E2)": result.log_sd["E"], "G12": result.log_sd["G12"]}
    return tuple((name, f"{value:.0f}", "—" if name not in sd else _sd_text(sd[name]))
                 for name, value in result.estimates.items())


ESTIMATE_HEADERS = ("Research estimate", "Value (MPa)", "Statistical SD (model-conditional; not a certified accuracy)")
DIAGNOSTIC_ESTIMATE_HEADERS = ("Optimizer result (diagnostic only)", "Value (MPa), HIGH MISFIT",
                               "Statistical SD (model-conditional; not a certified accuracy)")


def estimate_headers(result: rft.TuningResult) -> tuple:
    return DIAGNOSTIC_ESTIMATE_HEADERS if quality_of(result).get("verdict") == rft.HIGH_MISFIT else ESTIMATE_HEADERS


def axis_rows(result: rft.TuningResult) -> tuple:
    return tuple((a["assignment"], f"{a['E1 (FE X)']:.0f}", f"{a['E2 (FE Y)']:.0f}", f"{a['G12']:.0f}", f"{a['cost']:.6g}")
                 for a in result.axis_assignments)


AXIS_HEADERS = ("Possible axis assignment (none chosen)", "E1 along FE X (MPa)", "E2 along FE Y (MPa)", "G12 (MPa)", "Cost")


def quantity_rows(result: rft.TuningResult) -> tuple:
    return tuple((q["quantity"], q["category"], q["source"]) for q in result.quantities)


QUANTITY_HEADERS = ("Quantity", "Category", "Source")


def first_mode_rows(result: rft.TuningResult) -> tuple:
    check = result.first_mode_check
    origin = ()
    if check and check.get("lowest_measured_role") == rft.EXCLUDED:
        origin = (("Lowest measured record", f"record {check['lowest_measured_record']} is EXCLUDED by the user; this check "
                                             "concerns the lowest record that is kept, at its own unchanged rank"),)
    if not check or not check.get("done"):
        return origin + (("Lowest record left out", (check or {}).get("reason", "not run")),)
    rows = list(origin) + [("Left out for this check only", f"record {check['left_out_record']} at "
                                                            f"{check['left_out_hz']:.4f} Hz (surrogate rank "
                                                            f"{check.get('left_out_rank', '—')}); every other record keeps "
                                                            "its rank")]
    rows += [(f"{('E1 = E2' if name == 'E' else name)} without it", f"{value:.0f} MPa ({check['change'][name]:+.1%})")
             for name, value in check["values"].items()]
    rows.append(("Condition number without it", _condition(check["condition_number"])))
    if check.get("converged") is False:  # absent in an export of before PMI-01A
        rows.append(("Convergence without it", "a start did not converge: the change is diagnostic only"))
    if check.get("active_bounds"):
        rows.append(("At a bound without it", ", ".join(check["active_bounds"]) + ": the search range of the full fit limits "
                                              "the change shown"))
    return tuple(rows)


def assumption_rows(result: rft.TuningResult) -> tuple:
    return tuple((row["assumption"], f"× {row['moduli_factor']:.3f}") for row in result.assumption_sensitivity)


def minima_rows(result: rft.TuningResult) -> tuple:
    return tuple((str(index + 1), ", ".join([f"{k} {v:.0f}" for k, v in m["values"].items()]
                                            + ([] if m.get("nu12") is None else [f"nu12 {m['nu12']:.4g}"])), f"{m['cost']:.6g}")
                 for index, m in enumerate(result.minima))


def diagnostic_rows(result: rft.TuningResult) -> tuple:
    quality = quality_of(result)
    rows = [("Optimizer status", result.status), ("Spectral fit quality", quality.get("verdict", rft.FIT_NOT_ASSESSED)),
            ("Physical validity", rft.NOT_ESTABLISHED), ("Candidate presentation", result.candidate_presentation),
            ("Label", result.label), ("Parameters fitted", ", ".join(result.parameter_names)),
            ("Correspondence", "Rank order of the full measured set (a frequency hypothesis), with any declared ranks; an "
             "EXCLUDED record leaves its rank unmatched. It is not a mode identity: a missing or extra measured mode "
             "cannot be ruled out from the frequencies"
             if not (result.correspondence or {}).get("legacy_renumbered_ranks") else
             "As saved by an earlier version: rank order of the kept frequencies, renumbered after EXCLUDED records"),
            ("Initialization", f"{result.initialization.get('method', '—')}; INP values not used"),
            ("Data-scaled start", ", ".join(f"{k} {v:.0f}" for k, v in result.initialization.get("start", {}).items())),
            ("Search bounds", "; ".join(f"{k} {lo:.0f} to {hi:.0f}" for k, (lo, hi) in result.initialization.get("bounds", {}).items())),
            ("Forward solves", str(result.evaluations)),
            ("Singular values (d ln f / d ln p)", ", ".join(f"{v:.4g}" for v in result.singular_values)),
            ("Practical rank", f"{result.practical_rank} of {len(result.parameter_names)}"),
            ("Condition number", _condition(result.condition_number)),
            ("Active bounds", ", ".join(result.active_bounds) or "none"),
            ("FIT RMS before / after (ln f)", f"{result.rms_fit_before:.4f} / " + ("—" if result.rms_fit_after is None
                                                                               else f"{result.rms_fit_after:.4f}")),
            ("HOLDOUT RMS before / after (ln f)", "—" if result.rms_holdout_before is None else
             f"{result.rms_holdout_before:.4f} / {result.rms_holdout_after:.4f}")]
    if result.log_sd:
        rows.append(("Statistical SD of ln p (conditional on the model)", ", ".join(f"{k} {v:.3g}" for k, v in result.log_sd.items())))
        rows.append(("Meaning of the SD", rft.SD_NOTE))
    rows.append(("Parameter correlation (local coupling, unscaled information matrix)", correlation_text(result)))
    for index, start in enumerate(result.starts):
        rows.append((f"Start {index + 1} from " + ", ".join(f"{k} {v:.0f}" for k, v in start["start"].items()),
                     ", ".join(f"{k} {v:.0f}" for k, v in start["values"].items()) + f"; cost {start['cost']:.6g}"))
    return tuple(rows)


def sensitivity_rows(result: rft.TuningResult) -> tuple:
    return tuple((str(row["record"]),) + tuple(f"{row[name]:+.4f}" for name in result.parameter_names) for row in result.sensitivity)


def surrogate_rows(result: rft.TuningResult) -> tuple:
    return tuple((str(r["rank"]), str(r["fe_mode"]), f"{r['fe_hz']:g}", f"{r['ritz_hz']:.3f}", f"{100 * r['ritz_over_fe_minus_1']:+.2f} %")
                 for r in result.surrogate)


SURROGATE_HEADERS = ("Elastic rank (by shape)", "Abaqus mode", "Abaqus (Hz)", "Ritz at INP values (Hz)", "Ritz / Abaqus − 1")


STABILITY_NOTE = ("Each FIT record is left out once; every other record keeps its role and its declared rank (nothing is "
                  "renumbered or rematched). Estimates are compared without an axis: E (E1 = E2) and G12, or E_stiff, "
                  "E_soft and G12. Research only: stability is not accuracy.")


def _signed(value) -> str:
    return "—" if value is None else f"{value:+.2%}"


def stability_headers(stability: dict) -> tuple:
    names = tuple(stability["baseline"]["estimates"])
    return (("Left out", "Rank", "EXP (Hz)") + tuple(f"{n} change" for n in names)
            + ("FIT RMS (ln f)", "Left-out ln(Ritz / EXP)", "Holdout RMS (ln f)", "Rank / cond.", "Converged", "Bounds", "Minima"))


def stability_rows(stability: dict) -> tuple:
    names = tuple(stability["baseline"]["estimates"])
    rows = []
    for item in stability["leave_one_out"]:
        if not item.get("done"):
            rows.append((str(item["record"]), str(item["rank"]), f"{item['hz']:.4f}") + ("—",) * len(names)
                        + (item.get("reason", "not done"), "—", "—", "—", "—", "—", "—"))
            continue
        notes = []
        if item["mirror"]:
            notes.append("mirror pair" + (", lowest cost exchanged (" + ", ".join(
                f"{n} {item['lowest_cost_change'][n]:+.2%}" for n in names) + ")" if item["lowest_cost_in_other_assignment"] else ""))
        for m in item["competing_minima"]:
            ratio = m["cost_ratio_to_lowest"]  # undefined when the lowest cost is zero
            notes.append(f"further minimum, cost × {ratio:.2f}" if ratio is not None and math.isfinite(ratio) else
                         f"further minimum, cost {m['cost']:.3g} (the lowest is {item['lowest_cost']:.3g})")
        rows.append((str(item["record"]), str(item["rank"]), f"{item['hz']:.4f}")
                    + tuple(_signed(item["change"][n]) for n in names)
                    + (f"{item['fit_rms_ln']:.4f}", f"{item['left_out_residual_ln']:+.4f}",
                       "—" if item["holdout_rms_ln"] is None else f"{item['holdout_rms_ln']:.4f}",
                       f"{item['practical_rank']} / {_condition(item['condition_number'], 3)}", "yes" if item["converged"] else "NO",
                       ", ".join(item["active_bounds"]) or "none", "; ".join(notes) or "one"))
    return tuple(rows)


CONTROL_HEADERS = ("Estimate", "Full-data value (MPa)", "Largest leave-out change", "Record", "Share of squared changes",
                   "Controlled by one record", "Strongest local influence (records)")


def control_rows(stability: dict) -> tuple:
    rows = []
    for item in stability["control"]:
        shares = stability["influence"]["squared_coefficient_shares"][item["parameter"]]
        local = ", ".join(f"{r} ({shares[r]:.0%})" for r in item["local_order"][:3])
        rows.append((item["parameter"], f"{stability['baseline']['estimates'][item['parameter']]:.0f}",
                     _signed(item["largest_change"]), str(item["record"]), f"{item['share_of_squared_changes']:.0%}",
                     "YES" if item["disproportionate"] else "no", local + (" — not determined" if item["locally_undetermined"] else "")))
    return tuple(rows)


def influence_headers(stability: dict) -> tuple:
    return ("EXP record", "Leverage") + tuple(f"d ln {n} / d ln f" for n in stability["baseline"]["estimates"])


def influence_rows(stability: dict) -> tuple:
    names = tuple(stability["baseline"]["estimates"])
    return tuple((str(c["record"]), f"{c['leverage']:.3f}") + tuple(f"{c[n]:+.3f}" for n in names)
                 for c in stability["influence"]["coefficients"])


def fixed_input_rows(stability: dict) -> tuple:
    fixed = stability["fixed_inputs"]
    rows = [("Relation", fixed["relation"])]
    rows += [(key, f"{value:+g}") for key, value in fixed["exponents"].items()]
    rows += [(f"{key}: factor for a 10 % change of the moduli", f"{lo:.4f} to {hi:.4f}")
             for key, (lo, hi) in fixed["input_factor_for_a_10_percent_modulus_change"].items()]
    rows.append(("Meaning of that factor", fixed["factor_note"]))
    rows += [(key, f"{value:.4g} (independent of thickness and density)") for key, value in fixed["ratios"].items()]
    rows += [(f"Surrogate check: {c['case']}", f"moduli × {c['moduli_factor']:.4f}; largest frequency difference "
                                                f"{c['largest_relative_frequency_difference']:.1e}") for c in fixed["verification"]]
    return tuple(rows)


def assessment_rows(stability: dict) -> tuple:
    a = stability["assessment"]
    numerical = a["numerical_stability"]
    rows = [("Numerical stability", numerical["verdict"], numerical["meaning"])]
    rows += [(f"  {p['parameter']}", p["numerical_stability"],
              f"largest change {p['largest_change_including_the_lowest_cost_minimum']:.2%} (target {a['target']:.0%})")
             for p in numerical["parameters"]]
    rows += [("  Caveat", "", c) for c in numerical["caveats"]]
    fit = a["frequency_fit"]
    rows.append(("Frequency fit", "WARNING: misfit" if fit["misfit_warning"] else "reported",
                 f"FIT RMS {fit['fit_rms_ln']:.4f}, HOLDOUT RMS " + ("—" if fit["holdout_rms_ln"] is None else
                                                                     f"{fit['holdout_rms_ln']:.4f}") + f" (ln f). {fit['meaning']}"))
    accuracy = a["parameter_accuracy"]
    rows.append(("Parameter accuracy (10 % target)", accuracy["verdict"], accuracy["reasons"][0]))
    rows += [("", "", reason) for reason in accuracy["reasons"][1:]]
    return tuple(rows)


FIT_LABEL, HOLDOUT_LABEL = "FIT (fitted)", "HOLDOUT (predicted, not fitted)"
REFERENCE_SHOW = "Also show the error at the reference values (before the fit)"


def error_line_text(statements) -> str:
    """MANUAL-USER-UX-01: the FIT and HOLDOUT frequency errors of a plate result in one line, from its own statements 3
    and 4 (their basis as written, their verdict in words). Nothing is computed here."""
    parts = []
    for prefix, name in (("3.", "FIT"), ("4.", "HOLDOUT")):
        row = next((r for r in statements if str(r[0]).startswith(prefix)), None)
        if row is not None:
            parts.append(f"{name} frequency errors: {row[2]} ({str(row[1]).replace('_', ' ').lower()}).")
    return " ".join(parts)


def error_figure(result: rft.TuningResult, width: int = 900, height: int = 420, scale: float = 1.0,
                 before: str = "Ritz at INP values", reference: bool = False) -> Optional[Figure]:
    """MANUAL-USER-UX-01: the signed frequency error of the fitted model against every FIT and HOLDOUT record, FIT and
    HOLDOUT in their own colours and named in the legend. ``reference``: the error at the reference values is drawn
    beside it, named by ``before`` (the legend used to show the residual values in its place). The numbers are the
    result's own ln residuals, as before."""
    rows = [r for r in result.rows if r["role"] != rft.EXCLUDED and r["ln_after"] is not None]
    if not rows:
        return None
    figure = Figure(figsize=(width / DPI, height / DPI), dpi=DPI * scale, layout="constrained", facecolor="#ffffff")
    axis = figure.add_subplot(111)
    places = np.arange(len(rows))
    after = [100 * (np.exp(r["ln_after"]) - 1) for r in rows]
    shown = list(after)
    width_bar, offset = (0.38, 0.2) if reference else (0.56, 0.0)
    if reference:
        errors_before = [100 * (np.exp(r["ln_before"]) - 1) for r in rows]
        shown += errors_before
        axis.bar(places - offset, errors_before, width_bar, color="#cbd2d9", label=f"{before} (before the fit)")
    for role, colour, label in ((rft.FIT, "#2563eb", FIT_LABEL), (rft.HOLDOUT, "#c27803", HOLDOUT_LABEL)):
        chosen = [i for i, r in enumerate(rows) if r["role"] == role]
        if chosen:
            axis.bar([places[i] + offset for i in chosen], [after[i] for i in chosen], width_bar, color=colour,
                     label=label if not reference else f"{label}, after the fit")
    for place, error in zip(places, after):
        axis.annotate(f"{error:+.2f} %", (place + offset, error), xytext=(0, 4 if error >= 0 else -4),
                      textcoords="offset points", ha="center", va="bottom" if error >= 0 else "top", fontsize=8,
                      color="#3e4c59")
    span = max(max(abs(e) for e in shown), 0.5)
    axis.set_ylim(-1.35 * span, 1.35 * span)
    axis.axhline(0.0, color="#3e4c59", linewidth=1.0)
    axis.set_xticks(places, [f"rec {r['record']}" + (f"\n{r['exp_hz']:.1f} Hz" if r.get("exp_hz") else "")
                             + ("\nHOLDOUT" if r["role"] == rft.HOLDOUT else "") for r in rows], fontsize=8)
    axis.set_xlabel("Experimental record", fontsize=10, color="#52606d")
    axis.set_ylabel("Model / EXP − 1, %", fontsize=10, color="#52606d")
    title = ("Frequency error of the fitted Ritz model" + (" and at the reference values" if reference else "")
             + " (surrogate, not Abaqus)")
    axis.set_title(textwrap.fill(title, max(24, int((width - 90) / 8.4))), fontsize=11, loc="left", color="#3e4c59")
    axis.grid(True, axis="y", color="#e4e7eb")
    axis.set_axisbelow(True)
    axis.tick_params(colors="#52606d")
    for side in ("top", "right"):
        axis.spines[side].set_visible(False)
    axis.legend(fontsize=9, frameon=False, loc="upper right", ncols=1 if reference else 2)
    return figure


def error_plot(result: rft.TuningResult, width: int = 900, height: int = 420, scale: float = 1.0,
               before: str = "Ritz at INP values", reference: bool = False) -> Optional[bytes]:
    figure = error_figure(result, width, height, scale, before, reference)
    if figure is None:
        return None
    FigureCanvasAgg(figure)
    out = io.BytesIO()
    figure.savefig(out, format="png", dpi=figure.dpi)
    return out.getvalue()


SAVED_NOTE = ("SAVED RESULT, shown as exported from {name}. Its source files were not re-read or revalidated and nothing was "
              "recalculated. The stability check and export need live inputs: choose the files and run the tuning.")


def _read(source) -> dict:
    """An export as a document: read from its file, or a part of a file that was read already."""
    return source if isinstance(source, dict) else rft.read_export(source)


def _mac(value) -> str:
    """A MAC with three decimals; an undefined one (a shape of zeros) is not a zero."""
    return "—" if value is None else f"{value:.3f}"


def open_saved(path) -> tuple:
    """(result, stability) of an exported proposal, validated and test-rendered; nothing named in the file is opened and
    nothing is recomputed. Any defect is a rft.TuningRefused, so the page keeps what it shows."""
    document = _read(path)
    result = rft.result_from_export(document)
    stability = rft.restore_record_keys(document.get("stability"))
    if stability is not None and not isinstance(stability, dict):
        raise rft.TuningRefused("The export is damaged: unexpected content in stability.")
    try:
        for rows in (estimate_rows, axis_rows, candidate_rows, quantity_rows, first_mode_rows, assumption_rows, frequency_rows,
                     minima_rows, diagnostic_rows, sensitivity_rows, fit_quality_rows, correspondence_rows, headline,
                     candidate_note, candidate_headers, estimate_headers, frequency_headers):
            rows(result)
        specimen_rows(result.specimen)
        rsu.check_saved(result)
        for rows in (spread_rows, spread_end_rows, spread_stiffness_rows, spread_open_rows):
            rows(result.specimen_uncertainty)
        spread_note(result)
        if result.surrogate:
            surrogate_rows(result)
        if stability:
            for rows in (stability_rows, control_rows, influence_rows, fixed_input_rows, assessment_rows):
                rows(stability)
            stability_headers(stability), influence_headers(stability)
            stability["assessment"]["statement"], stability["influence"]["rank_note"], stability["solves"]
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
        if isinstance(error, rft.TuningRefused):
            raise
        raise rft.TuningRefused(f"The export is damaged and cannot be shown ({type(error).__name__}: {error}).") from None
    return result, stability


# ================================================================================================ ABM-AUD-5: registered route

REGISTERED_TITLE = "1b. Registered modal set from Analyze (instead of an INP)"
REGISTERED_INTRO = ("Estimates the bending stiffness of a flat rectangular plate from the modal set that the Analyze page "
                    "compared with a verified or confirmed physical registration. The measured shapes are compared with "
                    "Kirchhoff-Ritz shapes at the registered points; the fit itself uses frequencies only. Research only: "
                    "conditional estimates, not material properties and not a production identification.")
REGISTERED_NONE = ("No registered set. Finish a mode-shape comparison on the Analyze page (with a verified or confirmed "
                   "registration), then take it here.")
PLATE_FIELDS = (("length", "Length a (mm)"), ("width", "Width b (mm)"), ("thickness", "Thickness (mm)"), ("mass", "Mass (g)"),
                ("nu12", "nu12 (held fixed)"))
# MANUAL-USER-UX-01: the plate form of the orthotropic plate, its optional parts and what a refusal says beside a value
SOURCE_CAPTION = "Source details: instrument, date or document (required only when no kind is chosen above)"
SOURCE_PLACEHOLDER = "required unless a kind is chosen above, for example: measurement sheet of 12 Nov, caliper and scale"
# WORKSPACE-UX-02: where the entered values come from, as a choice the user makes, with details in words beside it. The
# statement given to the estimate is made only of what the user chose and typed (compose_source); nothing is chosen for
# the user, and with neither a kind nor details the existing validation refuses as before.
SOURCE_KIND_CAPTION = "Where these values come from (required: choose a kind, or describe it below)"
SOURCE_KINDS = (("specimen", "Measured on this specimen"), ("drawing", "Drawing or specification"),
                ("datasheet", "Supplier datasheet"), ("report", "Earlier test report"))
VALUE_KINDS_TEXT = ("Measured: you measured it on this specimen. Declared: taken from a drawing, a specification or a "
                    "datasheet (an assumption, not a measurement). Fixed: held at the stated value in the fit (nu12). "
                    "Estimated: what the fit gives (Results tab). No value is entered or assumed by the program.")
BEAM_VALUE_KINDS_TEXT = ("Measured: you measured it on this beam. Declared: taken from a drawing, a specification or a "
                         "datasheet (an assumption, not a measurement). Estimated: what the analytical beam gives (Results "
                         "tab). No value is entered or assumed by the program.")


def search_text(request: rft.TuningRequest) -> str:
    """ORTHOTROPIC-ESTIMATION-R2: where the search of this request starts and what range it covers, in one or two sentences."""
    text = ("Search range: the start scaled from the measured frequencies, divided and multiplied by "
            f"{request.search_factor:g}" + ("; E1 and E2 share one range" if request.parameterization == rft.FREE else "") + ".")
    if request.bounds:
        text += " Stated ranges: " + ", ".join(f"{n} {low:g} to {high:g} MPa" for n, low, high in request.bounds) + "."
    if request.initial:
        text += " Stated initial values: " + ", ".join(f"{n} {value:g} MPa" for n, value in request.initial) + "."
    return text


def compose_source(kind: str, details: str) -> str:
    """The source statement from the user's own choice and words only: '' when the user gave neither."""
    label = dict(SOURCE_KINDS).get(kind or "", "")
    details = (details or "").strip()
    if label and details:
        return f"{label}: {details}"
    return label or details


REFERENCE_FOLD = "Reference constants (optional): for the shape review and the comparison column"
MAPPING_FOLD = "Measurement points for a shape check (optional)"
FIX_MARK = "Tick this statement to fix the correspondence shown above."
MARK_ORDER = ("length", "width", "thickness", "mass", "nu12", "source", "E1", "E2", "G12", "reference", "fixed")
_MARK_NAMES = {"length": "Length", "width": "Width", "thickness": "Thickness", "mass": "Mass"}


def plate_marks(problems, texts: dict, categories: dict) -> dict:
    """{key: what to say beside the value} for the problems of ``parse_plate``. It only reads those problems (and
    whether a field is empty, to say "missing" rather than "invalid"); it adds no check of its own."""
    marks = {}
    problems = [str(p) for p in problems]

    def said(*starts) -> bool:
        return any(p.startswith(starts) for p in problems)

    for key, caption in PLATE_FIELDS:
        word = []
        if said(caption):
            word.append("missing: enter a number" if not str(texts.get(key, "")).strip() else "not a number")
        elif key in _MARK_NAMES and said(f"{_MARK_NAMES[key]} must be a positive number"):
            word.append("must be a positive number")
        elif key == "nu12" and said("nu12 must be a number"):
            word.append("must be a number")
        if said("State for each of length") and not categories.get(key):
            word.append("choose Measured or Declared")
        elif said("There is no FE model in the standalone route") and categories.get(key) == rre.IMPORTED_FE:
            word.append("Measured or Declared: there is no FE model here")
        elif key == "mass" and said("The mass cannot be imported"):
            word.append("Measured or Declared: not from the FE results")
        if word:
            text = "; ".join(word)
            marks[key] = text[:1].upper() + text[1:]
    if said("State where the dimensions"):
        marks["source"] = "Required: say where these values come from."
    reference = [key for key in ("E1", "E2", "G12") if said(f"Reference {key}")]
    if reference or said("The reference constants", "These constants are not admissible", "The form E1 = E2"):
        for key in reference or ("E1", "E2", "G12"):
            marks[key] = "invalid"
        marks["reference"] = next((p for p in problems if p.startswith(("Reference ", "The reference constants",
                                                                          "These constants are not admissible",
                                                                          "The form E1 = E2"))), "")
    return marks


def mark_targets(mark: str) -> tuple:
    """(the value is wrong, the category is wrong) for a mark of ``plate_marks``."""
    lower = mark.lower()
    return (any(word in lower for word in ("number", "missing", "required", "invalid")),
            "measured or declared" in lower)


CATEGORY_CHOICES = ((rre.MEASURED, "Measured"), (rre.DECLARED, "Declared"), (rre.IMPORTED_FE, "From FE"))  # short: a narrow window
CATEGORY_NOTE = ("For each value say what it is: Measured (on the plate itself), Declared (an engineering assumption) or "
                 "From FE (taken from the FE model). The category is shown with every result.")
AXIS_CHOICES = tuple((axis, axis) for axis in rre.AXES)
MATERIAL_AXIS_CHOICES = (("", "Not stated"), (rre.AXIS_LENGTH, "Along the length"), (rre.AXIS_WIDTH, "Along the width"))
LINK_CHECK = "The entered plate is the registered FE body"
LINK_TEXT = ("By ticking this you state that the plate entered here is the body of the registered FE model, with its length "
             "and width along the FE axes chosen above and its centre at the centre of the FE model. The program does not "
             "verify it; without it no Ritz shape is compared with a measured shape.")
FIX_CHECK = "I fix this correspondence for the fit"
FIX_TEXT = ("By ticking this you fix the record -> Ritz rank correspondence shown in section 2 for the next fit. It is your "
            "decision: the program pairs nothing by frequency or by fit, and any later change of a role or rank withdraws "
            "the fixing.")
REFERENCE_NOTE = ("Reference constants (MPa): a declared starting picture of the plate for the shape review and for the "
                  "comparison column. They set neither the start nor the bounds of the fit. With a stated material axis 1, "
                  "E1 is along that axis; otherwise E1 is along the length.")
REVIEW_NOTE = ("MAC of every record (row) against every Ritz mode (column) at the reference constants, on the registered "
               "measured DOFs. A diagnostic for review: no pair is made from it. Change the roles or declare ranks in "
               "section 2, then fix the correspondence.")
RANK_ONLY_NOTE = ("No shape review is in force. A fit started now uses frequency ranks only: an UNVERIFIED CORRESPONDENCE "
                  "HYPOTHESIS, shown as diagnostic only.")
PRESENTATION_TEXT = {
    rre.SUPPORTED_ESTIMATE: "NUMERICALLY SUPPORTED RESEARCH ESTIMATE — conditional on the declared inputs; not a material property.",
    rre.DIAGNOSTIC_ONLY: "DIAGNOSTIC ONLY — not a supported estimate.",
    rre.NO_ESTIMATE: "NO ESTIMATE — the optimizer status gives none.",
    spe.FREQUENCY_ONLY: "FREQUENCY-ONLY DIAGNOSTIC HYPOTHESIS — not a verified estimate; no mode identity; not a material property.",
    spe.COMPETING: ("COMPETING FREQUENCY-ONLY HYPOTHESES — several minima fit; every one is listed, none is chosen; not a "
                    "verified estimate."),
    spe.SHAPE_TRACKED: ("SHAPE-TRACKED DIAGNOSTIC HYPOTHESIS — the fit followed the Ritz branches you fixed after the shape "
                        "review; the point mapping is not verified; no mode identity; not a verified estimate; not a "
                        "material property."),
    spe.COMPETING_TRACKED: ("COMPETING SHAPE-TRACKED HYPOTHESES — several minima fit under the same fixed branches; every "
                            "one is listed, none is chosen; no mode identity; not a verified estimate."),
}
REGISTERED_SAVED_NOTE = (" The registration, the comparison and the source files of this saved result were not revalidated: "
                         "nothing of it is carried into a new calculation.")
_SET_KEYS = ("modes", "transform", "fe_low", "fe_high", "source", "registration", "pairs")


def load_registered(source: dict) -> rre.RegisteredSet:
    """The registered set of a comparison (``analyze_model.registered_source``); a refusal says what is missing."""
    return rre.registered_set(**{key: source[key] for key in _SET_KEYS})


def registered_identity_rows(rset: rre.RegisteredSet) -> tuple:
    s, r = rset.source, rset.registration
    pairs = ", ".join(f"record {record} - FE {mode}" + ("" if mac is None else f" (MAC {mac:.3f})")
                      for record, mode, mac in rset.pairs) or "none"
    return (("Experimental file", f"{s.get('experimental_file', '')} ({s.get('experimental_size', 0)} bytes)"),
            ("SHA-256", str(s.get("experimental_sha256", ""))), ("Modal set", str(s.get("modal_set_title", ""))),
            ("Records (as read)", ", ".join(f"{record}: {hz:.4f} Hz" for record, hz in rset.records)),
            ("Measured DOFs", f"{len(rset.labels)} at {rset.point_count} points"),
            ("Registration", f"{r.get('kind', '')}, hash {str(r.get('registration_hash', ''))[:16]}…"
                             + (f"; confirmed by {r['confirmed_by']} on {r.get('confirmed_at', '')}; evidence: "
                                f"{r.get('evidence_location', '')}" if r.get("confirmed_by") else "")),
            ("Units and measured side", f"FE {r.get('fe_unit') or 'not stated'}, experimental "
                                        f"{r.get('experimental_unit') or 'not stated'}, measured side "
                                        f"{r.get('measured_side') or 'not stated'}"),
            ("FE source", f"package {str(s.get('fe_package_sha256', ''))[:16]}…, geometry "
                          f"{str(s.get('fe_geometry_sha256', ''))[:16]}…"),
            ("FE / EXP pairs of the comparison (kept, not used by the fit)", pairs))


def fe_extent_mm(rset: rre.RegisteredSet, axis: str) -> Optional[float]:
    """The FE model's extent along one FE axis in mm, for an explicit import by the user; None when the unit is unknown."""
    unit = {"mm": 1.0, "m": 1000.0}.get(str(rset.registration.get("fe_unit", "")))
    if unit is None or axis not in rre.AXES:
        return None
    index = rre.AXES.index(axis)
    return (rset.fe_high[index] - rset.fe_low[index]) * unit


def _number(text: str, name: str, problems: list) -> float:
    try:
        return float(str(text).strip().replace(",", "."))
    except ValueError:
        problems.append(f"{name}: '{str(text).strip()}' is not a number." if str(text).strip() else f"{name} is not entered.")
        return float("nan")


def parse_plate(texts: dict, categories: dict, choices: dict, standalone: bool = False) -> tuple:
    """(plate or None, problems). ``texts``: the entered fields; ``categories``: the category of each quantity ("" when
    not stated); ``choices``: length_axis, width_axis, linked, material_axis. Nothing is completed or defaulted.

    ``standalone`` (PLATE-DIRECT-ESTIMATION-01): the plate of the standalone route. It has no FE position and names no
    material axis; its three reference constants may all be left empty, and the comparison column then uses the
    neutral reference of the tuning service (1000 MPa each), which is not a statement about the plate."""
    problems = []
    values = {key: _number(texts.get(key, ""), caption, problems) for key, caption in PLATE_FIELDS}
    if standalone and not any(str(texts.get(key, "")).strip() for key in ("E1", "E2", "G12")):
        reference = spe.NEUTRAL_REFERENCE
    else:
        reference = tuple(_number(texts.get(key, ""), f"Reference {key}", problems) for key in ("E1", "E2", "G12"))
    if problems:
        return None, problems
    if standalone:
        plate = rre.Plate(values["length"], values["width"], values["thickness"], values["mass"], values["nu12"],
                          tuple(categories.get(name, "") for name in rre.INPUT_NAMES), str(texts.get("source", "")).strip(),
                          suspension=str(texts.get("suspension", "")).strip(), reference=reference)
        problems = spe.plate_problems(plate)
        return (None if problems else plate), problems
    plate = rre.Plate(values["length"], values["width"], values["thickness"], values["mass"], values["nu12"],
                      tuple(categories.get(name, "") for name in rre.INPUT_NAMES), str(texts.get("source", "")).strip(),
                      choices.get("length_axis", ""), choices.get("width_axis", ""), bool(choices.get("linked")),
                      choices.get("material_axis", ""), str(texts.get("axis_evidence", "")).strip(),
                      str(texts.get("suspension", "")).strip(), reference)
    problems = rre.plate_problems(plate)
    return (None if problems else plate), problems


def review_headers(review: dict) -> tuple:
    return ("EXP record", "EXP (Hz)") + tuple(f"Ritz {rank}\n{hz:.2f} Hz" for rank, hz in zip(review["ranks"], review["ritz_hz"]))


def review_rows(review: dict) -> tuple:
    return tuple((str(record), f"{hz:.4f}") + tuple(_mac(value) for value in row)
                 for (record, hz), row in zip(review["records"], review["mac"]))


CORRESPONDENCE_HEADERS = ("EXP record", "EXP (Hz)", "Role", "Fixed Ritz rank", "Ritz (Hz)", "MAC with it",
                          "Most alike Ritz mode", "Shape verdict", "FE pair of the comparison")
VERDICT_TEXT = {rre.AGREES: "agrees", rre.UNCERTAIN: "UNCERTAIN: close Ritz modes", rre.CONTRADICTS: "CONTRADICTS",
                rre.NOT_COMPARED: "—"}


def correspondence_table_rows(table: dict) -> tuple:
    rows = []
    for r in table["rows"]:
        compared = r.get("compared_rank")
        fixed = "—" if r["rank"] is None else str(r["rank"]) + (
            f" (rank {compared} at these values)" if compared not in (None, r["rank"]) else "")
        pair = "—" if not r.get("fe_pair") else f"FE {r['fe_pair'][0]}" + (
            "" if r["fe_pair"][1] is None else f" (MAC {r['fe_pair'][1]:.3f})")
        rows.append((str(r["record"]), f"{r['hz']:.4f}", r["role"], fixed,
                     "—" if r["ritz_hz"] is None else f"{r['ritz_hz']:.3f}", "—" if r["mac"] is None else f"{r['mac']:.3f}",
                     "—" if r["best_rank"] is None else f"rank {r['best_rank']} (MAC {_mac(r['best_mac'])})",
                     VERDICT_TEXT.get(r["verdict"], r["verdict"]), pair))
    return tuple(rows)


GROUP_HEADERS = ("Close Ritz modes", "Records fixed into the group: individual MAC", "Subspace MAC (group, not an identity)")


def group_rows(table: dict) -> tuple:
    rows = []
    for g in table["groups"]:
        name = ", ".join(f"rank {rank} ({hz:.2f} Hz)" for rank, hz in zip(g["ranks"], g["ritz_hz"]))
        if g.get("exactly_degenerate"):
            name += " — exactly degenerate: the individual shapes are not defined"
        individual = "; ".join(f"record {record} with rank {rank}: {_mac(mac)}" for record, rank, mac in g["individual"]) or "none"
        subspace = (f"{g['subspace_mac']:.3f} — " if g.get("subspace_mac") is not None else "") + g.get("subspace_note", "")
        rows.append((name, individual, subspace))
    return tuple(rows)


def correspondence_summary_text(table: dict) -> str:
    parts = []
    if table["contradicting"]:
        parts.append("FIT record(s) " + ", ".join(map(str, table["contradicting"])) + " CONTRADICT their fixed Ritz mode by "
                     "shape.")
    if table["uncertain"]:
        parts.append("FIT record(s) " + ", ".join(map(str, table["uncertain"])) + " lie among close Ritz modes: their "
                     "individual identity is not established.")
    if table["holdout_not_agreeing"]:
        parts.append("HOLDOUT record(s) " + ", ".join(map(str, table["holdout_not_agreeing"])) + " do not agree by shape "
                     "(they are predicted, not fitted).")
    if not table["contradicting"] and not table["uncertain"]:
        parts.insert(0, "Every FIT record agrees by shape with the Ritz mode it is fixed to.")
    return " ".join(parts)


BRANCH_HEADERS = ("EXP record", "Role", "Ritz rank at the reference", "Rank at the fitted values", "Fitted Ritz (Hz)",
                  "MAC to the reference mode", "Lowest step MAC on the path", "Branch", "Note")


def branch_rows(block: dict) -> tuple:
    return tuple((str(r["record"]), r["role"], str(r["reference_rank"]), str(r["fitted_rank"]), f"{r['fitted_hz']:.3f}",
                  f"{r['mac_to_reference']:.3f}", f"{r['lowest_step_mac']:.3f}", r["status"],
                  r["note"] + (f" Close Ritz modes at the fitted values: ranks {', '.join(map(str, r['close_group']))}."
                               if r.get("close_group") else ""))
                 for r in block["branch"]["rows"])


STIFFNESS_HEADERS = ("Bending stiffness", "Value (N m)", "Category")


def stiffness_rows(block: dict) -> tuple:
    s, verdict = block["stiffness"], block["presentation"]["verdict"]
    if verdict == rre.NO_ESTIMATE:
        return ()
    category = {rre.SUPPORTED_ESTIMATE: rre.ESTIMATE,
                spe.FREQUENCY_ONLY: "PRIMARY RESEARCH ESTIMATE: FREQUENCY-ONLY DIAGNOSTIC HYPOTHESIS",
                spe.COMPETING: "COMPETING FREQUENCY-ONLY HYPOTHESIS, NOT CHOSEN",
                spe.SHAPE_TRACKED: "PRIMARY RESEARCH ESTIMATE: SHAPE-TRACKED DIAGNOSTIC HYPOTHESIS",
                spe.COMPETING_TRACKED: "COMPETING SHAPE-TRACKED HYPOTHESIS, NOT CHOSEN"}.get(verdict, "DIAGNOSTIC ONLY")
    if s["alternatives"]:
        rows = []
        for a in s["alternatives"]:
            rows += [(f"{a['alternative']}: D11 (x = {s['frame']['x']})", f"{a['D11']:.4f}", category + ", ALTERNATIVE"),
                     (f"{a['alternative']}: D22 (y = {s['frame']['y']})", f"{a['D22']:.4f}", category + ", ALTERNATIVE"),
                     (f"{a['alternative']}: D66", f"{a['D66']:.4f}", category + ", ALTERNATIVE")]
        return tuple(rows)
    v = s["values"]
    return ((f"D11 (bending, x = {s['frame']['x']})", f"{v['D11']:.4f}", category),
            (f"D22 (bending, y = {s['frame']['y']})", f"{v['D22']:.4f}", category),
            ("D66 (twisting)", f"{v['D66']:.4f}", category),
            ("D12 (coupling)", f"{v['D12']:.4f}", "FIXED RELATION: " + s["D12_note"]))


CONSTANT_HEADERS = ("Quantity", "Value", "Category")
CONSTANT_KIND_TEXT = {"CONDITIONAL_ENGINEERING_CONSTANTS": "CONDITIONAL RESEARCH ESTIMATE",
                      "AXIS_FREE_VALUES": "RESEARCH ESTIMATE WITHOUT A MATERIAL AXIS", "DIAGNOSTIC_ONLY_VALUES": "DIAGNOSTIC ONLY",
                      spe.PLATE_AXIS_VALUES: "CONDITIONAL ON THE THICKNESS: FREQUENCY-ONLY DIAGNOSTIC HYPOTHESIS"}


def constant_rows(block: dict) -> tuple:
    c = block["constants"]
    category = CONSTANT_KIND_TEXT.get(c["kind"], c["kind"])
    if c["kind"] == spe.PLATE_AXIS_VALUES and spe.is_tracked(block):
        category = "CONDITIONAL ON THE THICKNESS: SHAPE-TRACKED DIAGNOSTIC HYPOTHESIS"
    rows = [(name, f"{value:.0f} MPa ({value / 1000.0:.3f} GPa)" if isinstance(value, (int, float)) else str(value),
             category if isinstance(value, (int, float)) else "NOTE") for name, value in c["rows"]]
    span = c.get("thickness_range_mm")
    for name, low, high in c.get("thickness_rows") or ():  # PLATE-DIRECT-ESTIMATION-01: exact scaling, no refit
        rows.append((f"{name}, over the stated thickness {span[0]:g} to {span[1]:g} mm",
                     f"{low:.0f} to {high:.0f} MPa ({low / 1000.0:.3f} to {high / 1000.0:.3f} GPa)",
                     "THICKNESS-DEPENDENT RANGE (exact scaling, mass held): one input's interval, not a confidence interval"))
    return tuple(rows)


def constants_note(block: dict) -> str:
    c = block["constants"]
    if c["kind"] == spe.PLATE_AXIS_VALUES:
        return (f"Conditional on: {c['conditions']}. " + " ".join(c["reasons"]) + " " + c.get("thickness_note", ""))
    if c["kind"] == "CONDITIONAL_ENGINEERING_CONSTANTS":
        return (f"Conditional on: {c['conditions']}. Material axis 1 as declared (evidence: {c.get('axis_evidence', '')}). "
                "Research estimates of the Ritz model, not verified material constants.")
    lead = {"WITHHELD": "No engineering constant is given.",
            "AXIS_FREE_VALUES": "E1 and E2 are not named.",
            "DIAGNOSTIC_ONLY_VALUES": "DIAGNOSTIC ONLY: these numbers are not usable estimates, and E1 / E2 are not named."}
    return lead.get(c["kind"], "") + " " + " ".join(c["reasons"]) + f" Conditional on: {c['conditions']}."


def statement_rows(block: dict) -> tuple:
    return tuple(tuple(row) for row in block.get("statements", ()))


def presentation_text(block: dict) -> str:
    p = block["presentation"]
    return PRESENTATION_TEXT.get(p["verdict"], p["verdict"]) + ((" Reasons: " + " ".join(p["reasons"])) if p["reasons"] else "")


def frame_rows(block_or_review: dict) -> tuple:
    return tuple(tuple(line) for line in block_or_review.get("frame") or ())


def confirmation_text(rset: rre.RegisteredSet, plate: rre.Plate, request: rft.TuningRequest, reviewed: bool,
                      table: Optional[dict]) -> str:
    """What the user confirms before a fit starts: every input and assumption of this one calculation."""
    categories = dict(zip(rre.INPUT_NAMES, plate.categories))
    lines = ["Run ONE bounded research fit of the Ritz model?", "",
             f"Registered modal set: {rset.source.get('experimental_file', '')}, SHA-256 "
             f"{str(rset.source.get('experimental_sha256', ''))[:16]}…, {rset.source.get('modal_set_title', '')}",
             f"Registration: {rset.registration.get('kind', '')}, hash {str(rset.registration.get('registration_hash', ''))[:16]}…",
             "", "Fixed correspondence (" + ("reviewed by shape" if reviewed else "UNVERIFIED frequency-rank hypothesis") + "):"]
    verdicts = {r["record"]: r["verdict"] for r in (table or {}).get("rows", ())}
    for o in sorted(request.observations, key=lambda item: item.record):
        lines.append(f"  record {o.record} ({o.hz:.4f} Hz): {o.role}"
                     + ("" if o.role == rft.EXCLUDED else f", Ritz rank {o.surrogate_rank}"
                        + (f", shape {VERDICT_TEXT.get(verdicts[o.record], '')}" if o.record in verdicts else "")))
    lines += ["", f"Fixed inputs: length {plate.length_mm:g} mm ({categories['length']}), width {plate.width_mm:g} mm "
                  f"({categories['width']}), thickness {plate.thickness_mm:g} mm ({categories['thickness']}), mass "
                  f"{plate.mass_g:g} g ({categories['mass']}), nu12 {plate.nu12:g} ({categories['nu12']}).",
              f"Source of these values: {plate.inputs_source}",
              "Material axis 1: " + ("not stated (no E1 / E2 will be named)" if not plate.material_axis else
                                     f"along the {'length' if plate.material_axis == rre.AXIS_LENGTH else 'width'}; "
                                     f"evidence: {plate.material_axis_evidence}"),
              f"Fitted: {request.parameterization}. {search_text(request)} Ritz basis degree {request.degree}.",
              "", "Model assumptions:"] + [f"  - {text}" for text in rre.ASSUMPTIONS]
    lines += ["", "Research only: the result is a conditional estimate of this model. It is not a material property, it "
                  "changes no production status, and this confirmation is not a scientific approval of any value."]
    return "\n".join(lines)


def run_registered(source: dict, rset: rre.RegisteredSet, plate: rre.Plate, request: rft.TuningRequest,
                   review: Optional[dict], cancel: threading.Event, progress) -> tuple:
    """(result, block) of ``registered_ritz_estimation.run_estimation``, once both source files are confirmed to be the
    files that were read and compared. A changed file is a refusal: nothing is fitted on other data."""
    try:
        am.confirm_sources(source["inputs"], cancel)
    except am.StepCancelled:
        return rft._cancelled(rre.plate_inputs(plate), request, rft.PARAMETERIZATIONS[request.parameterization]), None
    except am.StepFailed as error:
        raise ReadFailed(f"Not started: a source file changed after the comparison. {error}") from error
    return rre.run_estimation(rset, plate, request, review, cancel, progress)


def sources_unchanged(source: dict) -> str:
    """"" when both source files are still the files that were read, otherwise the reason."""
    try:
        am.confirm_sources(source["inputs"], threading.Event())
    except (am.StepFailed, am.StepCancelled) as error:
        return str(error) or "the source files could not be confirmed"
    return ""


def _saved_sources(document: dict) -> dict:
    """The names and hashes an export of the INP route gives for its sources, as text; no file of them is looked at."""
    saved = document.get("sources") or {}
    if not isinstance(saved, dict):
        raise rft.TuningRefused("The export is damaged: unexpected content in sources.")
    return {key: str(saved.get(key) or "") for key in SOURCE_KEYS}


def open_saved_fe(path) -> tuple:
    """(result, stability, block, sources) of any export this page opens; ``sources`` for the INP route only. A result saved
    before MAT-6 gets its bending stiffnesses by the closed-form conversion of its own saved numbers; nothing is fitted."""
    result, stability, block = open_saved_registered(path)
    if block is not None:
        return result, stability, block, {}
    sources = _saved_sources(_read(path))
    try:
        if not result.bending:
            result = replace(result, bending=dict(rft.bending_estimates(result), derived_when_opened=True))
        bending_rows(result), bending_kind_rows(result), bending_note(result)
        fe_summary_text(result, stability, sources)
    except rft.TuningRefused:
        raise
    except (KeyError, IndexError, TypeError, ValueError, AttributeError, ZeroDivisionError) as error:
        raise rft.TuningRefused(f"The export is damaged and cannot be shown ({type(error).__name__}: {error}).") from None
    return result, stability, None, sources


def open_saved_registered(path) -> tuple:
    """(result, stability, block): ``open_saved`` and, when the export holds one, its registered-estimation part with the
    presentation computed again from the saved facts. ``block`` is None for an export of the INP route."""
    document = _read(path)
    result, stability = open_saved(document)
    block = rre.block_from_export(document, result)
    if block is None:  # PLATE-DIRECT-ESTIMATION-01: or the standalone plate part, checked by its own service
        block = spe.block_from_export(document, result)
    if block is not None:
        try:
            for rows in (stiffness_rows, constant_rows, statement_rows, branch_rows, frame_rows):
                rows(block)
            if is_standalone(block):
                identity_rows(block), competing_rows(block), ambiguity_text(block), mac_change_rows(block)
            constants_note(block), presentation_text(block)
            for key in ("reference", "fitted"):
                table = block["correspondence"].get(key)
                if table:
                    correspondence_table_rows(table), group_rows(table), correspondence_summary_text(table)
            if block.get("review"):
                review_headers(block["review"]), review_rows(block["review"])
            uncertainty = rru.check(block.get("uncertainty"))
            if uncertainty:
                uncertainty_input_rows(uncertainty), uncertainty_sensitivity_rows(uncertainty)
                uncertainty_range_rows(uncertainty)
            summary_text(result, block, stability, uncertainty)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
            raise rft.TuningRefused(f"The export is damaged and cannot be shown ({type(error).__name__}: {error}).") from None
    return result, stability, block


# ================================================================================================ ABM-AUD-6: uncertainty, summary

RANGES_TITLE = "Uncertainty ranges of these inputs (optional)"
RANGES_NOTE = ("State a lowest and a highest value only where you know them (the same units as above). Nothing is assumed "
               "for an input left empty: it is shown as NOT_ASSESSED. A range is one input's interval, not a confidence "
               "interval. For the length, the width and nu12 only its two ends are evaluated.")
UNCERTAINTY_NOTE = ("One input is changed at a time and the same fit is repeated, or the exact scaling of the homogeneous "
                    "plate is used. The ranges are not combined and give no accuracy of the estimate. The mass and the "
                    "thickness scale exactly and monotonically, so their extrema lie at the ends of the range. For the "
                    "length, the width and nu12 only the two ends are evaluated: they are no bound over the range.")
UNCERTAINTY_NONE = ("NOT_ASSESSED: the sensitivity and the stated ranges were not calculated for this result. Press "
                    "\"Assess input sensitivity and ranges\".")
SUMMARY_FILTER = "Research summary (*.txt)"
QUANTITY_CAPTIONS = {"D11": "D11", "D22": "D22", "D66": "D66", "E_x": "E along x", "E_y": "E along y", "G12": "G12"}
INPUT_CAPTIONS = {"length": "Length a", "width": "Width b", "thickness": "Thickness", "mass": "Mass", "nu12": "nu12"}


def parse_ranges(texts: dict, plate: Optional[rre.Plate]) -> tuple:
    """({input: (low, high)}, problems) of the range fields: ``texts`` maps "low_<input>" and "high_<input>" to what
    was typed. An input with both fields empty has no range; one field alone is a problem. Nothing is defaulted."""
    ranges, problems = {}, []
    for name, _attribute, _unit in rru.INPUTS:
        low, high = str(texts.get(f"low_{name}", "")).strip(), str(texts.get(f"high_{name}", "")).strip()
        if not low and not high:
            continue
        if not low or not high:
            problems.append(f"{INPUT_CAPTIONS[name]}: enter both the lowest and the highest value, or neither.")
            continue
        try:
            ranges[name] = (float(low.replace(",", ".")), float(high.replace(",", ".")))
        except ValueError:
            problems.append(f"{INPUT_CAPTIONS[name]}: '{low}' to '{high}' is not a range of two numbers.")
    if plate is not None and not problems:
        problems = rru.range_problems(plate, ranges)
    return ranges, problems


def run_uncertainty(source: dict, rset: rre.RegisteredSet, plate: rre.Plate, request: rft.TuningRequest,
                    review: Optional[dict], result: rft.TuningResult, ranges: dict, cancel: threading.Event, progress):
    """``registered_ritz_uncertainty.run_uncertainty`` once the source files are confirmed unchanged; None when cancelled."""
    try:
        am.confirm_sources(source["inputs"], cancel)
    except am.StepCancelled:
        return None
    except am.StepFailed as error:
        raise ReadFailed(f"Not started: a source file changed after the comparison. {error}") from error
    return rru.run_uncertainty(rset, plate, request, review, result, ranges, cancel, progress)


UNCERTAINTY_INPUT_HEADERS = ("Input", "Entered value", "Category", "Stated range", "Range status")


def uncertainty_input_rows(uncertainty: dict) -> tuple:
    rows = []
    for item in uncertainty["inputs"]:
        unit = f" {item['unit']}" if item["unit"] else ""
        stated = "not stated" if item["low"] is None else f"{item['low']:g} to {item['high']:g}{unit}"
        rows.append((INPUT_CAPTIONS[item["input"]], f"{item['nominal']:g}{unit}", item["category"], stated, item["status"]))
    return tuple(rows)


SENSITIVITY_HEADERS = ("Input", "What is held", "Measure of this row (q: the quantity of the column), how") + tuple(
    f"Sensitivity of {QUANTITY_CAPTIONS[q]}" for q in rru.QUANTITIES)
EARLIER_NU12 = "d ln q / d ln nu12 (relative exponent, as saved by an earlier program version)"


def _hypothesis_items(uncertainty: dict, key: str) -> list:
    """(the words before the input, item) of a table: the rows of the reported minimum, then those of each other
    hypothesis. With several hypotheses every row names its own (PMI-01C1)."""
    others = uncertainty.get("alternatives") or []
    found = [("Minimum A: " if others else "", item) for item in uncertainty[key]]
    return found + [(f"Minimum {part['hypothesis']}: ", item) for part in others for item in part[key]]


def uncertainty_sensitivity_rows(uncertainty: dict) -> tuple:
    rows = []
    for whose, item in _hypothesis_items(uncertainty, "sensitivity"):
        measure = item.get("measure") or (EARLIER_NU12 if item["input"] == "nu12" else rru.LOGARITHMIC)
        values = item["derivatives"] if measure == rru.ABSOLUTE else item["exponents"]
        cells = tuple(f"{values[q]:+.3f}" for q in rru.QUANTITIES) if item["status"] == rru.ASSESSED else (
            (f"NOT_ASSESSED: {item['reason']}",) + ("—",) * (len(rru.QUANTITIES) - 1))
        rows.append((whose + INPUT_CAPTIONS[item["input"]], item["assumption"], f"{measure}: {item['method']}") + cells)
    return tuple(rows)


RANGE_HEADERS = ("Input at", "What is held", "How") + tuple(f"{QUANTITY_CAPTIONS[q]} change" for q in rru.QUANTITIES)


def _range_groups(uncertainty: dict) -> list:
    """(the words before the input, the input, what is held, its rows) of every stated range, in the order of the inputs:
    one group for each hypothesis and each assumption. Nothing is merged across them."""
    groups = {}
    for whose, item in _hypothesis_items(uncertainty, "ranges"):
        groups.setdefault((whose, item["input"], item["assumption"]), []).append(item)
    return [(*key, rows) for key, rows in groups.items()]


def _missing_ends(rows: list) -> str:
    done = {item["bound"] for item in rows if item["status"] == rru.ASSESSED}
    missing = [bound for bound in ("low", "high") if bound not in done]
    return "both ends are" if len(missing) == 2 else f"the {missing[0]} end is" if missing else "an end is"


ENDPOINTS_NOTE = ("Endpoint evaluations: nothing between the ends of these ranges was evaluated. The response may have a larger "
                  "extremum inside a range, so the endpoint changes are no bound over it.")


def uncertainty_range_rows(uncertainty: dict) -> tuple:
    """The estimates at the ends, then one row for each range with the lowest and the highest change there; it is given only
    when both ends are assessed, and says whether it holds for the whole range or for the two ends."""
    rows = []
    for whose, item in _hypothesis_items(uncertainty, "ranges"):
        unit = f" {item['unit']}" if item["unit"] else ""
        head = f"{whose}{INPUT_CAPTIONS[item['input']]} {item['bound']}: {item['value']:g}{unit}"
        if item["status"] != rru.ASSESSED:
            rows.append((head, item["assumption"], item["method"], f"NOT_ASSESSED: {item['reason']}")
                        + ("—",) * (len(rru.QUANTITIES) - 1))
            continue
        note = ("" if item.get("presentation") in (None, rre.SUPPORTED_ESTIMATE, spe.FREQUENCY_ONLY)
                else " (that refit is diagnostic only)")
        rows.append((head, item["assumption"], item["method"] + note)
                    + tuple(f"{item['change'][q]:+.2%}" for q in rru.QUANTITIES))
    for whose, name, assumption, found in _range_groups(uncertainty):
        scope = rru.envelope_scope(name)
        head = f"{whose}{INPUT_CAPTIONS[name]}, " + ("extrema over the stated range" if scope == rru.MONOTONIC_SCALING else
                                                    "endpoint extrema")
        if rru.both_ends(found):
            changes = [[item["change"][q] for item in found] for q in rru.QUANTITIES]
            cells = tuple(f"{min(pair):+.2%} to {max(pair):+.2%}" for pair in changes)
        else:
            cells = (f"NOT_ASSESSED: {_missing_ends(found)} not assessed",) + ("—",) * (len(rru.QUANTITIES) - 1)
        rows.append((head, assumption, rru.SCOPES[scope]) + cells)
    return tuple(rows)


EARLIER_MINIMA = ("Saved by an earlier program version: every refit gave its lowest-cost minimum, and whether that was the same "
                  "minimum as the estimate was not checked. The numbers are shown as saved.")
SEVERAL_MINIMA = f"the refit gives no estimate (optimizer status {rft.STARTS_DISAGREE})"  # the words of the tracked route's log


def minimum_tracking_text(uncertainty: dict) -> str:
    """Which minimum the values belong to and what became of it in the refits; the modal branches in their own sentence."""
    tracking = uncertainty.get("minimum_tracking")
    if tracking is None:
        return EARLIER_MINIMA
    parts = []
    for item in tracking["hypotheses"]:
        label, values = item["hypothesis"], item["values"]
        notes = [note for note in tracking["continuations"] if note["hypothesis"] == label]
        done = [note for note in notes if note["status"] == rru.ASSESSED]
        lost = sorted({f"{INPUT_CAPTIONS[note['input']]} {note['value']:g}: {note['reason']}" for note in notes
                       if note["status"] != rru.ASSESSED})
        passed = sum(1 for note in done if (note.get("place_in_refit") or 1) > 1)
        parts.append(f"Minimum {label} (E along x {values['E1']:.5g}, E along y {values['E2']:.5g}, G12 {values['G12']:.5g} MPa; "
                     f"cost {item['cost']:.3g}): followed to {len(done)} of {len(notes)} changed inputs"
                     + (f", in {passed} of them another minimum had the lower cost" if passed else "")
                     + ("; NOT_ASSESSED at " + " | ".join(lost) if lost else "") + ".")
    if len(tracking["hypotheses"]) > 1:
        parts.append("The minima are separate hypotheses with separate numbers; they are never combined and none is chosen.")
    off = [note for note in tracking["continuations"]
           if (note.get("modal_branches") or {}).get("verdict") == rre.BRANCH_NOT_IDENTIFIABLE]
    if off:
        parts.append("Modal branches (a separate diagnostic, not the identity of a minimum): the fixed Ritz modes of FIT "
                     "records were not followed at " + ", ".join(sorted({
                         f"minimum {note['hypothesis']}, {INPUT_CAPTIONS[note['input']]} {note['value']:g} (record(s) "
                         + ", ".join(map(str, note["modal_branches"]["failed_fit_records"])) + ")" for note in off})) + ".")
    return " ".join(parts)


def uncertainty_text(uncertainty: Optional[dict]) -> str:
    """One paragraph for the summary: what was assessed, the largest one-input change, and what was not assessed. The
    change of an exact monotonic scaling holds over the stated range; that of the refits is the largest one evaluated at
    the two ends (PMI-01C3), also for a part saved by an earlier version."""
    if not uncertainty:
        return UNCERTAINTY_NONE
    stated = [i for i in uncertainty["inputs"] if i["status"] == rru.ASSESSED]
    missing = [INPUT_CAPTIONS[i["input"]] for i in uncertainty["inputs"] if i["status"] != rru.ASSESSED]
    parts = []
    endpoints = False
    for whose, name, assumption, rows in _range_groups(uncertainty):
        head = whose + INPUT_CAPTIONS[name]
        if not rru.both_ends(rows):
            parts.append(f"{head} at the ends of its stated range ({assumption}): no endpoint extrema, {_missing_ends(rows)} "
                         "NOT_ASSESSED")
            continue
        largest = max(abs(item["change"][q]) for item in rows for q in rru.QUANTITIES)
        if rru.envelope_scope(name) == rru.MONOTONIC_SCALING:
            parts.append(f"{head} over its stated range ({assumption}): exact monotonic scaling, estimates move by up to "
                         f"{largest:.2%}")
        else:
            endpoints = True
            parts.append(f"{head} at the two ends of its stated range ({assumption}): largest evaluated endpoint change "
                         f"{largest:.2%}")
    text = ("; ".join(parts) + ". " if parts else "") + (ENDPOINTS_NOTE + " " if endpoints else "")
    text += ("No range stated for: " + ", ".join(missing) + " (NOT_ASSESSED). " if missing else "")
    if not stated:
        text = "No input range was stated: every range is NOT_ASSESSED. Local sensitivities are listed below. "
    exact = "Thickness: E goes as h^-3 with the measured mass held, as h^-2 if the density were held instead; D does not depend on the thickness with the mass held. "
    refits = uncertainty.get("tracked_refits")  # PLATE-DIRECT-TRACKED-REFIT-FIX-01: what the tracked refits did
    tracked = ""
    if refits:
        done = [r for r in refits if r["status"] == rru.ASSESSED
                or ("minimum_tracking" in uncertainty and r["reason"] == SEVERAL_MINIMA)]  # followed: see the minima
        moved = [r for r in done if r.get("reference_ranks_moved")]
        failed = [r for r in refits if r not in done]
        tracked = (f" Tracked refits: {len(done)} of {len(refits)} followed the same reference branches as the result"
                   + (f"; in {len(moved)} the reference order of the Ritz modes changed with the input and the branches "
                      "were recognised by Ritz shape, not by rank" if moved else "")
                   + (f"; {len(failed)} NOT_ASSESSED (no rank-only refit was made in their place): "
                      + " | ".join(sorted({r["reason"] for r in failed})) if failed else "") + ".")
    return text + exact + minimum_tracking_text(uncertainty) + " " + uncertainty["statement"] + tracked


def summary_rows(result: rft.TuningResult, block: dict, stability: Optional[dict] = None,
                 uncertainty: Optional[dict] = None) -> tuple:
    """ABM-AUD-6: the ten points of a registered research result, each in a few lines. Words only: every number is
    taken from the result, its registered part, its stability check and its uncertainty part as they are."""
    s, r, quality = block["source"], block["registration"], quality_of(result)
    correspondence, branch = block["correspondence"], block["branch"]
    reference = correspondence.get("reference") or {}
    fit_rows = [row for row in result.rows if row["role"] == rft.FIT]
    holdout_rows = [row for row in result.rows if row["role"] == rft.HOLDOUT]
    pairs = block.get("fe_pairs") or []
    macs = [pair[2] for pair in pairs if pair[2] is not None]
    plate = block["plate"]
    categories = dict(zip(rre.INPUT_NAMES, plate["categories"]))
    shaped = correspondence["kind"] == rre.SHAPE_REVIEWED
    stiffness, constants = block["stiffness"], block["constants"]
    verdict = block["presentation"]["verdict"]
    if verdict == rre.NO_ESTIMATE:
        d_text = "No estimate: " + " ".join(block["presentation"]["reasons"])
    elif stiffness["alternatives"]:
        d_text = ("Two alternatives, neither chosen: " if verdict not in (spe.COMPETING, spe.COMPETING_TRACKED) else
                  f"{len(stiffness['alternatives'])} competing minima, none chosen: ") + "; ".join(
            f"{a['alternative']}: D11 {a['D11']:.4f}, D22 {a['D22']:.4f}, D66 {a['D66']:.4f} N m" for a in stiffness["alternatives"])
    else:
        v = stiffness["values"]
        d_text = (f"D11 {v['D11']:.4f} (x = {stiffness['frame']['x']}), D22 {v['D22']:.4f} (y = {stiffness['frame']['y']}), "
                  f"D66 {v['D66']:.4f}, D12 {v['D12']:.4f} N m. D12 is the fixed relation nu12 x D22, not an estimate."
                  + ("" if verdict == rre.SUPPORTED_ESTIMATE else " FREQUENCY-ONLY DIAGNOSTIC HYPOTHESIS."
                     if verdict == spe.FREQUENCY_ONLY else " SHAPE-TRACKED DIAGNOSTIC HYPOTHESIS."
                     if verdict == spe.SHAPE_TRACKED else " DIAGNOSTIC ONLY."))
    e_text = "; ".join(f"{name}: {value:.0f} MPa" if isinstance(value, (int, float)) else f"{name}: {value}"
                       for name, value in constants["rows"]) or "none given"
    e_text = f"{CONSTANT_KIND_TEXT.get(constants['kind'], constants['kind'])}. {e_text}. " + " ".join(constants["reasons"])
    if constants.get("thickness_rows"):
        span = constants["thickness_range_mm"]
        e_text += (f" Over the stated thickness {span[0]:g} to {span[1]:g} mm (exact scaling, mass held): " + "; ".join(
            f"{name} {low:.0f} to {high:.0f} MPa" for name, low, high in constants["thickness_rows"]) + ".")
    if stability:
        numerical = stability["assessment"]["numerical_stability"]
        stable = (f"Leave-one-out: {numerical['verdict']} ("
                  + ", ".join(f"{p['parameter']} {p['largest_change_including_the_lowest_cost_minimum']:.2%}"
                              for p in numerical["parameters"]) + ").")
    else:
        stable = "Leave-one-out stability: NOT_ASSESSED (the check was not run for this result)."
    minima = (f"{len(result.minima)} minimum/minima reached"
              + ("; two of them with the in-plane moduli exchanged (axis ambiguity, neither chosen)"
                 if result.status == rft.MIRROR else ""))
    condition = _condition(result.condition_number, 3)
    registration = ("2. Registration", f"{r.get('kind', '')}, hash {r.get('registration_hash', '')}"
                                       + (f"; confirmed by {r['confirmed_by']} on {r.get('confirmed_at', '')}; evidence: "
                                          f"{r.get('evidence_location', '')}" if r.get("confirmed_by") else "")
                                       + ". A confirmation is a person's statement, not an independent proof.")
    modes = ("3. Mode correspondence and MAC", (f"FE / EXP pairs of the comparison: {len(pairs)}"
                                               + (f", MAC {min(macs):.3f} to {max(macs):.3f}" if macs else "") + ". "
                                               + correspondence["statement"] + " "
                                               + (f"By shape at the reference: {len(reference.get('contradicting', []))} FIT "
                                                  f"record(s) contradict, {len(reference.get('uncertain', []))} are uncertain. "
                                                  if shaped else "")
                                               + f"Branches: {branch['verdict']}. A MAC shows that shapes are alike on the "
                                                 "measured DOFs only; it identifies no material."))
    if is_standalone(block):  # PLATE-DIRECT-ESTIMATION-01: no registration, no FE model, no shape comparison
        registration = ("2. Registration", "NONE. Standalone plate: no FE model and no physical point mapping. The plate "
                                           "is the one entered by the user; no measured shape is placed on it.")
        modes = ("3. Mode correspondence and ambiguity", block["identities"]["statement"])
        if block.get("shape_review"):  # PLATE-DIRECT-SHAPE-REVIEW-01: a diagnostic beside the fit, never part of it
            registration = ("2. Registration", "NONE. " + shape_review_status_text(block["shape_review"]) + " The fit "
                                               "used frequencies only.")
            modes = (modes[0], modes[1] + " A shape review at the declared reference constants accompanies this result: "
                               + shape_review_summary(block["shape_review"]))
        if spe.is_tracked(block):  # PLATE-DIRECT-TRACKED-FIT-01
            registration = ("2. Registration", "NONE. " + shape_review_status_text(block["shape_review"]) + " The fit "
                                               "followed the Ritz branches fixed after that review; it minimized frequency "
                                               "residuals only.")
            modes = ("3. Mode correspondence, branches and ambiguity",
                     f"Branches: {branch['verdict']}. {branch.get('statement', '')} " + block["identities"]["statement"])
    return (
        ("1. Experimental source", f"{s.get('experimental_file', '')}, SHA-256 {s.get('experimental_sha256', '')}; modal set "
                                   f"{s.get('modal_set_title', '')}; records " + ", ".join(
                                       f"{record} ({hz:.3f} Hz)" for record, hz in block["records"]) + "."),
        registration,
        modes,
        ("4. FIT / HOLDOUT residuals", f"FIT: {quality.get('verdict')}, RMS {_rms(quality.get('fit_rms_ln'))} (ln f) over "
                                       f"records {', '.join(str(row['record']) for row in fit_rows) or 'none'}. HOLDOUT (not "
                                       f"fitted): {quality.get('holdout_verdict')}, RMS {_rms(quality.get('holdout_rms_ln'))} "
                                       f"over records {', '.join(str(row['record']) for row in holdout_rows) or 'none'}."),
        ("5. Convergence and identifiability", f"Optimizer {result.status}; practical rank {result.practical_rank} of "
                                               f"{len(result.parameter_names)}; condition number {condition}; {minima}. "
                                               + stable),
        ("6. Bending stiffness (conditional)", d_text),
        ("7. Engineering constants (conditional)", e_text),
        ("8. Input uncertainty and sensitivity", "Inputs: " + ", ".join(
            f"{INPUT_CAPTIONS[name]} {plate[key]:g} ({categories[name]})" for name, key, _u in rru.INPUTS) + ". "
            + uncertainty_text(uncertainty)),
        ("9. Assumptions and limitations", " ".join(block["assumptions"]) + " Not quantified: "
                                           + " ".join(rru.NOT_QUANTIFIED)),
        ("10. Scientific status", f"{PRESENTATION_TEXT.get(verdict, verdict)} "
                                  + (" ".join(block["presentation"]["reasons"]) + " " if block["presentation"]["reasons"] else "")
                                  + "Physical validity: NOT ESTABLISHED. Research only: not a material property, not a "
                                    "production identification; no production status is changed by this result."),
    )


def _text_table(headers, rows) -> list:
    rows = [tuple(str(cell).replace("\n", " ") for cell in row) for row in rows]
    widths = [max(len(str(h).replace("\n", " ")), *(len(row[i]) for row in rows)) if rows else len(str(h))
              for i, h in enumerate(headers)]
    line = lambda cells: "  ".join(str(cell).replace("\n", " ").ljust(width) for cell, width in zip(cells, widths)).rstrip()  # noqa: E731
    return [line(headers), line(["-" * width for width in widths])] + [line(row) for row in rows]


def summary_text(result: rft.TuningResult, block: dict, stability: Optional[dict] = None,
                 uncertainty: Optional[dict] = None, saved_from: str = "") -> str:
    """The readable research summary of a registered result, as plain text. It is a rendering of the result and of the
    parts saved with it; nothing is calculated for it."""
    standalone = is_standalone(block)
    lines = ["RESEARCH SUMMARY - " + ("standalone plate: measured frequencies" if standalone else "registered modal data")
             + " against a Kirchhoff-Ritz plate", "=" * 78, block.get("label", rre.LABEL) if standalone else rre.LABEL,
             rft.RESULT_LABEL, ""]
    if saved_from:
        lines += [f"Rendered from the saved result {saved_from}. A saved result is a historical snapshot: its sources and "
                  "registration were not revalidated and nothing was recalculated.", ""]
    for title, text in summary_rows(result, block, stability, uncertainty):
        lines += [title, "    " + text, ""]
    sections = [("Frequencies: FIT and HOLDOUT", REGISTERED_FREQUENCY_HEADERS, frequency_rows(result)),
                ("Bending stiffness", STIFFNESS_HEADERS, stiffness_rows(block)),
                ("Engineering constants", CONSTANT_HEADERS, constant_rows(block)),
                ("Seven separate statements", ("Statement", "Verdict", "Basis"), statement_rows(block)),
                ("Fixed branches", BRANCH_HEADERS, branch_rows(block)),
                ("What is measured, declared, imported, computed and estimated", QUANTITY_HEADERS, quantity_rows(result))]
    if standalone:
        sections[4:5] = [("Minima reached from the starts (competing hypotheses; none is chosen)", COMPETING_HEADERS,
                          competing_rows(block)),
                         ("Mode identities: every one unresolved (frequency rank only)", IDENTITY_HEADERS,
                          identity_rows(block))]
        if spe.is_tracked(block):
            sections[4:6] = [("Minima reached from the starts under the same fixed branches (none is chosen)",
                              competing_headers(block), competing_rows(block)),
                             ("Measured against Ritz shapes before and after the fit (MAC; not an identity)",
                              MAC_CHANGE_HEADERS, mac_change_rows(block)),
                             ("Fixed branches: from the reviewed reference to the fitted values", BRANCH_HEADERS,
                              branch_rows(block)),
                             ("Mode identities: none established", identity_headers(block), identity_rows(block))]
        if block.get("shape_review"):
            sections += shape_review_sections(block["shape_review"])
    table = block["correspondence"].get("reference")
    if table:
        sections.insert(1, ("Fixed correspondence against the reviewed shapes", CORRESPONDENCE_HEADERS,
                            correspondence_table_rows(table)))
    if uncertainty:
        sections += [("Inputs and their stated ranges", UNCERTAINTY_INPUT_HEADERS, uncertainty_input_rows(uncertainty)),
                     ("Local sensitivity of the estimates", SENSITIVITY_HEADERS, uncertainty_sensitivity_rows(uncertainty)),
                     ("Estimates at the ends of the stated ranges (one input at a time)", RANGE_HEADERS,
                      uncertainty_range_rows(uncertainty))]
    if stability:
        sections.append(("Leave one FIT record out", stability_headers(stability), stability_rows(stability)))
    for title, headers, rows in sections:
        lines += [title, "-" * len(title)] + (_text_table(headers, rows) if rows else ["(none)"]) + [""]
    lines += ["Not quantified", "--------------"] + [f"- {text}" for text in rru.NOT_QUANTIFIED]
    lines += ["", "This summary is a research record. It releases no material property and changes no production status."]
    return "\n".join(lines) + "\n"


# ================================================================================================ MAT-6: the FE-backed result

SOURCE_KEYS = ("inp", "inp_sha256", "dat", "unv", "unv_sha256", "modal_set")
BENDING_TITLE = "Effective bending stiffness of the plate (every alternative; none is chosen)"
BENDING_HEADERS = ("Alternative", "D11 (N m), along FE X", "D22 (N m), along FE Y", "D12 (N m), = nu12 × D22", "D66 (N m)",
                   "Category")
BENDING_KIND_HEADERS = ("Quantity", "What it is", "What it rests on")
BENDING_KINDS_TITLE = "What each number is: estimate, assumption or validated property"
OVERVIEW_FOLD = "Result overview (the same facts as the tables)"
REPORT_TITLE = "Scientific report"
REPORT_FOLD = "Full report text, exactly as it is exported"
FE_SAVED_NOTE = " The scientific report can be read and exported from a saved result as well."
# the parts of an INP-route result, in the order of the page: (key, caption of its button, what the button shows)
SECTIONS = (("estimates", "Estimates", "The exploratory E1, E2 and G12 of every alternative"),
            ("bending", "Bending stiffness", "D11, D22, D12 and D66, and what each number is"),
            ("spread", "Measurement ±", "What the stated ± of the specimen inputs changes"),
            ("report", "Scientific report", "The overview, the full text and the exports"),
            ("frequencies", "Frequency errors", "Fitted against measured frequencies, FIT and HOLDOUT"),
            ("diagnostics", "Diagnostics", "Fit details, sensitivity and the stability check, on the Diagnostics tab"))


def bending_rows(result: rft.TuningResult) -> tuple:
    b = result.bending
    if not b:
        return ()
    category = "EFFECTIVE, DIAGNOSTIC ONLY" if b["diagnostic_only"] else "EFFECTIVE, EXPLORATORY"
    return tuple((a["alternative"], *(f"{a[name]:.4f}" for name in rsu.STIFFNESSES),
                  category + ("" if len(b["alternatives"]) == 1 else ", ALTERNATIVE")) for a in b["alternatives"])


def bending_note(result: rft.TuningResult) -> str:
    b = result.bending
    if not b:
        return ""
    if not b["alternatives"]:
        return b["reason"]
    return (("DIAGNOSTIC ONLY: the fit is a high misfit or has competing minima. " if b["diagnostic_only"] else "") + b["frame"]
            + f" Thickness {b['thickness_mm']:g} mm ({b['thickness_origin']}), nu12 {b['nu12']:g} (INP, assumed)."
            + (" Converted from the saved moduli when this earlier export was opened; nothing was fitted."
               if b.get("derived_when_opened") else ""))


def bending_kind_rows(result: rft.TuningResult) -> tuple:
    """What each kind of number of the result is; the four kinds are never mixed."""
    if not result.bending or not result.bending["alternatives"]:
        return ()
    weighed = any(o["quantity"] == "mass" for o in result.specimen.get("overrides", ()))
    tied = "E" in result.parameter_names
    return (
        ("D11, D22, D66", "EFFECTIVE BENDING STIFFNESS", "The measured frequencies under the rank hypothesis, the plan and the "
         "surface mass, for a homogeneous Kirchhoff plate" + ("; with the entered mass they do not depend on the thickness"
                                                              if weighed else "; the surface mass is not a measured one")),
        ("E1, E2, G12", "EXPLORATORY ENGINEERING ESTIMATE", "The stiffnesses divided by thickness^3: equivalent constants of one "
         "homogeneous layer in bending, not ply or laminate in-plane properties"
         + (". E1 = E2 is a constraint of this fit, not a finding" if tied else "")),
        ("D12, nu12", "ASSUMED CONSTANT", "nu12 is the INP value and is not identified; D12 = nu12 × D22 follows from it"
         + ("" if result.bending["nu12"] else ". nu12 is 0 here, so D12 is zero by assumption, not a finding")),
        ("E3, nu13, nu23, G13, G23", "ASSUMED CONSTANT, NOT IN THE MODEL", "INP values; the fit does not see them"),
        ("Physically validated properties", "NONE", "Nothing in this result is a validated material property"))


def _file_name(path) -> str:
    return re.split(r"[\\/]", str(path or ""))[-1]


def _largest_change(changes, names) -> float:
    """The largest relative change; a quantity whose nominal value is zero has none and is named apart."""
    return max((abs(change[name]["change_percent"]) for change in changes for name in names
                if change[name]["change_percent"] is not None), default=0.0)


def _spread_text(result: rft.TuningResult) -> str:
    if not result.specimen:
        return f"{rft.NOT_AVAILABLE}: the fit used the INP values, and no measurement uncertainty was stated."
    block = result.specimen_uncertainty
    if not block:
        return SPREAD_EARLIER
    parts = [f"{case['quantity']} ± {case['uncertainty']:g} {case['unit']} ({case['held']} held): moduli change by up to "
             f"{max(_largest_change(e['changes'], rsu.MODULI) for e in case['ends']):.2f} %, D by up to "
             f"{max(_largest_change(e['changes'], rsu.STIFFNESSES) for e in case['ends']):.2f} %"
             for case in block["scaling"] if case["basis"] == rsu.AS_ENTERED]
    parts += [f"{end['quantity']} {end['input']:.6g} mm (refit): " + (
        f"moduli change by up to {_largest_change(end['changes'], rsu.MODULI):.2f} %" if end["comparison"] == rsu.COMPARED
        else f"{rsu.UNRESOLVED}, {end['reason']}") for end in block["dimensions"]["ends"]]
    if block["dimensions"]["status"] == rsu.NOT_CALCULATED:
        parts.append(f"length and width scenarios: {rsu.NOT_CALCULATED}")
    missing = [f"{item['contribution']} ({item['status']})" for item in block["not_assessed"]]
    return (("; ".join(parts) + ". ") if parts else "No change was calculated. ") + "Without a number: " + ", ".join(missing) + (
        ". " + " ".join(filter(None, (_without_percent(block), block["meaning"]))))


HISTORICAL_NOTE = ("HISTORICAL SAVED STATEMENTS, NOT VERIFIED: fixed text of the earlier program version that wrote this file. It "
                   "was not derived from the loaded files and is no fact about this plate:")


def _assumptions_text(result: rft.TuningResult) -> str:
    """The assumptions of a result; what only an earlier program version stated is quoted apart, never as a fact."""
    historical, current = rft.historical_statements(result)
    if not historical:
        return " ".join(result.assumptions)
    kept = [text for text in result.assumptions if text not in historical]
    return " ".join([*kept, *current, HISTORICAL_NOTE, *(f"\"{text}\"" for text in historical)])


def fe_summary_rows(result: rft.TuningResult, stability: Optional[dict], sources: dict) -> tuple:
    """The overview of an INP-route result in ten points, words only: every number is taken from the result, its stability
    check and the names of its sources. Nothing is calculated for it and no source is opened."""
    quality, b = quality_of(result), result.bending
    records = {role: [str(r["record"]) for r in result.rows if r["role"] == role] for role in (rft.FIT, rft.HOLDOUT, rft.EXCLUDED)}
    found = b.get("alternatives", [])
    only = " DIAGNOSTIC ONLY." if b.get("diagnostic_only") else ""
    if result.specimen:
        plate = "; ".join(f"{row[0]} {row[3]} ({row[4]}" + (f"; {row[5]}" if row[5] else "") + ")"
                          for row in specimen_rows(result.specimen)) + ". Rule: " + result.specimen["density_rule"] + "."
    else:
        i = result.inputs
        plate = (f"INP values, all assumed: plan {i['a_mm']:g} × {i['b_mm']:g} mm, thickness {i['thickness_mm']:g} mm, density "
                 f"{i['density_t_mm3']:g} t/mm³. No specimen measurement was entered.")
    if stability:
        numerical = stability["assessment"]["numerical_stability"]
        stable = f"Leave-one-out: {numerical['verdict']} (" + ", ".join(
            f"{p['parameter']} {p['largest_change_including_the_lowest_cost_minimum']:.2%}" for p in numerical["parameters"]) + ")."
    else:
        stable = f"Leave-one-out stability: {rsu.NOT_ASSESSED} (the check was not run)."
    first = result.first_mode_check or {}
    lowest = (f" Without the lowest kept record the estimates change by up to {first['largest_change']:.1%}."
              if first.get("done") else "")
    if result.status == rft.MIRROR:
        other = ("Two assignments with E1 and E2 exchanged fit the frequencies; which plate direction is the stiff one is not "
                 "established and neither is chosen, whatever their costs.")
    elif len(found) > 1:
        other = f"{len(found)} competing minima; none is chosen."
    elif not found:
        other = f"No estimate: optimizer status {result.status}."
    else:
        other = "One minimum was reached within the search range; that does not identify a material axis."
    named = lambda key, sha: (_file_name(sources.get(key)) or rft.NOT_AVAILABLE) + (  # noqa: E731
        f", SHA-256 {sources[sha]}" if sources.get(sha) else "")
    points = (
        ("1. Sources", f"Model: {named('inp', 'inp_sha256')}. Measured frequencies: {named('unv', 'unv_sha256')}; modal set "
                       f"{sources.get('modal_set') or rft.NOT_AVAILABLE}; FIT records {', '.join(records[rft.FIT]) or 'none'}; "
                       f"HOLDOUT {', '.join(records[rft.HOLDOUT]) or 'none'}; EXCLUDED {', '.join(records[rft.EXCLUDED]) or 'none'}."),
        ("2. Plate inputs of the fit and their origin", plate + f" nu12 {result.fitted['nu12']:g} (INP, assumed)."),
        ("3. Exploratory engineering estimates", ("; ".join(
            f"{a['alternative']}: E1 {a['E1']:.0f}, E2 {a['E2']:.0f}, G12 {a['G12']:.0f} MPa" for a in found) + "." + only
            + " Equivalent constants of one homogeneous layer in bending.") if found else b.get("reason", "")),
        ("4. Effective bending stiffness", ("; ".join(
            f"{a['alternative']}: D11 {a['D11']:.4f}, D22 {a['D22']:.4f}, D12 {a['D12']:.4f}, D66 {a['D66']:.4f} N m"
            for a in found) + "." + only + " " + b["frame"] + " D12 = nu12 × D22 is not an estimate.") if found
         else b.get("reason", "")),
        ("5. Stated measurement ±, one input at a time", _spread_text(result)),
        ("6. Frequency residuals", f"FIT: {quality.get('verdict')}, RMS {_rms(quality.get('fit_rms_ln'))} (ln f). HOLDOUT (not "
                                   f"fitted): {quality.get('holdout_verdict')}, RMS {_rms(quality.get('holdout_rms_ln'))}."),
        ("7. Sensitivity and identifiability", f"Optimizer {result.status}; practical rank {result.practical_rank} of "
                                              f"{len(result.parameter_names)}; condition number "
                                              f"{_condition(result.condition_number, 3)}.{lowest} {stable}"),
        ("8. Unresolved alternatives", other + " Mode identity: " + rft.NOT_ESTABLISHED + ", the correspondence is a rank "
                                       "hypothesis."),
        ("9. Assumptions and limitations", _assumptions_text(result)),
        ("10. Scientific status", "Exploratory. Physical validity: NOT ESTABLISHED. Not a material property, not an Abaqus "
                                  "validation and not a production identification. " + result.label))
    return tuple((title, " ".join(text.split())) for title, text in points)


def fe_summary_text(result: rft.TuningResult, stability: Optional[dict], sources: dict, saved_from: str = "") -> str:
    """The readable research report of an INP-route result, as plain text: a rendering of the result and of what was saved
    with it. It holds no Abaqus input."""
    lines = ["RESEARCH REPORT - plate with an INP model: measured frequencies against a Kirchhoff-Ritz plate", "=" * 78,
             result.label, ""]
    if saved_from:
        lines += [f"Rendered from the saved result {_file_name(saved_from)}. A saved result is a historical snapshot: its sources "
                  "were not re-read and nothing was fitted again.", ""]
    for title, text in fe_summary_rows(result, stability, sources):
        lines += [title, textwrap.fill(text, 110, initial_indent="    ", subsequent_indent="    ", break_long_words=False,
                                       break_on_hyphens=False), ""]
    block, pair = result.specimen_uncertainty, ("Item", "Value")
    sections = [("Plate inputs: INP, entered and used", SPECIMEN_HEADERS, specimen_rows(result.specimen)),
                (BENDING_KINDS_TITLE, BENDING_KIND_HEADERS, bending_kind_rows(result)),
                ("Engineering estimates and their statistical SD", estimate_headers(result), estimate_rows(result)),
                ("Possible axis assignments", AXIS_HEADERS, axis_rows(result)),
                (BENDING_TITLE, BENDING_HEADERS, bending_rows(result)),
                ("Stated ±: moduli, exact scaling", SPREAD_HEADERS, spread_rows(block)),
                ("Stated ±: length and width scenarios", SPREAD_END_HEADERS, spread_end_rows(block)),
                ("Stated ±: bending stiffnesses", SPREAD_STIFFNESS_HEADERS, spread_stiffness_rows(block)),
                ("Contributions without a number", SPREAD_OPEN_HEADERS, spread_open_rows(block)),
                ("Frequencies: FIT and HOLDOUT", frequency_headers(result), frequency_rows(result)),
                ("Spectral fit quality", pair, fit_quality_rows(result)),
                ("Frequency correspondence (a hypothesis, not mode identity)", pair, correspondence_rows(result)),
                ("Convergence, rank and coupling", pair, diagnostic_rows(result)),
                ("Sensitivity d ln f / d ln p", ("EXP record",) + tuple(result.parameter_names), sensitivity_rows(result)),
                ("Dependence on the lowest record", ("Check", "Value"), first_mode_rows(result)),
                ("Minima reached from the starts", ("Minimum", "Fitted values (MPa)", "Cost"), minima_rows(result)),
                ("What is measured, assumed, fitted and fixed", QUANTITY_HEADERS, quantity_rows(result))]
    if stability:
        sections += [("Leave one FIT record out", stability_headers(stability), stability_rows(stability)),
                     ("The 10 % objective", ("Question", "Verdict", "Basis"), assessment_rows(stability))]
    if result.surrogate:
        sections.append(("Surrogate check against the stored Abaqus frequencies", SURROGATE_HEADERS, surrogate_rows(result)))
    for title, headers, rows in sections:
        if rows:
            rows = [tuple(" ".join(str(cell).split()) for cell in row) for row in rows]  # a saved text cannot add a line
            lines += [title, "-" * len(title)] + _text_table(headers, rows) + [""]
    notes = [*result.reasons, *result.warnings]
    if notes:
        lines += ["Notes of the fit", "----------------"] + ["- " + " ".join(str(text).split()) for text in notes] + [""]
    lines += ["This report is a research record. It releases no material property and changes no production status."]
    return "\n".join(lines) + "\n"


# ================================================================================================ PLATE-DIRECT-ESTIMATION-01

# WINDOWS-PREVIEW-03: short card titles; what a type needs and gives is said under the sample-type selector
STANDALONE_TITLE = "1. Orthotropic plate: modal file and plate"
ISO_CARD_TITLE = "1. Isotropic plate: modal file and plate"
STANDALONE_INTRO = ("Estimates the bending stiffnesses D11, D22 and D66 of a flat rectangular plate from a curve-fitted "
                    "modal file and the plate you enter (length, width, thickness, mass, nu12). No Abaqus, INP or ODB is "
                    "needed. Only frequencies are used: without an independently established mapping of the measurement "
                    "points onto the plate no mode shape is compared, so every result is a FREQUENCY-ONLY DIAGNOSTIC "
                    "HYPOTHESIS, not a verified estimate and not a material property.")
STANDALONE_NONE = "No modal file chosen. Choose a .unv / .uff file with curve-fitted modes (FRF peak records are refused)."
STANDALONE_CHOOSE = "Choose modal file (.unv / .uff)..."
STANDALONE_REFERENCE_NOTE = ("Reference Ex, Ey, Gxy (MPa), optional: for the comparison column only (Ex along the length a). "
                             "They set neither the start nor the bounds of the fit. Left empty, the column uses the neutral "
                             "1000 MPa reference, which says nothing about the plate.")
STANDALONE_RANK_NOTE = ("No shape review exists in this route: the record -> Ritz rank correspondence of section 2 is your "
                        "frequency hypothesis. Set the roles and any declared ranks, then fix it. The lowest record is "
                        "never dropped by the program: it stays in the fit unless you exclude it yourself.")
STANDALONE_RANGES_NOTE = ("A stated thickness range is applied to Ex, Ey and Gxy at once (exact scaling, E ~ thickness^-3 "
                          "with the mass held). The other ranges are used by the input assessment, which needs one estimate.")
STANDALONE_CATEGORY_NOTE = ("For each value say what it is: Measured (on the plate itself) or Declared (an engineering "
                            "assumption). The category is shown with every result.")
STANDALONE_SAVED_NOTE = (" The experimental file of this saved result was not re-read: nothing of it is carried into a "
                         "new calculation.")
STANDALONE_UNCERTAINTY_COMPETING = ("NOT_ASSESSED: the input assessment needs ONE estimate, and this result has competing "
                                    "minima. The exact thickness scaling is shown with the constants above; D is "
                                    "proportional to the entered mass.")


def is_standalone(block: Optional[dict]) -> bool:
    return bool(block) and block.get("schema") == spe.SCHEMA


def read_standalone(unv_path, cancel: threading.Event, wanted: int = 0) -> spe.PlateModalSet:
    """The first (or the ``wanted``) curve-fitted modal set of an experimental file as the standalone route's modal set: the record
    numbers and frequencies, and the measured shapes at their measured DOFs when the file gives them (for the shape
    review only; a file without usable shapes stays good for the frequency-only route). FRF peak records, an unreadable
    file and a file that changed while it was read are refused."""
    title, records, identity, others, modes, metadata = read_fitted_set(unv_path, cancel, wanted)
    numbers = {int(record) for record, _hz in records}
    modes = [mode for mode in modes if int(mode.number) in numbers]
    try:
        return spe.modal_set(metadata=metadata, experimental_file=Path(unv_path).name, experimental_path=str(unv_path),
                             experimental_sha256=str(identity.get("sha256", "")),
                             experimental_size=int(identity.get("size", 0) or 0), modal_set_title=title, records=records,
                             other_fitted_sets=others, fitted_sets=(*others[:wanted], title, *others[wanted:]),
                             fitted_set_index=wanted, modes=modes if len(modes) == len(records) else None)
    except rft.TuningRefused as error:
        raise ReadFailed(str(error)) from error


def standalone_identity_rows(pset: spe.PlateModalSet) -> tuple:
    s = pset.source
    rows = [("Experimental file", f"{s.get('experimental_path') or s.get('experimental_file', '')} "
                                  f"({s.get('experimental_size', 0)} bytes)"),
            ("SHA-256", str(s.get("experimental_sha256", ""))), ("Modal set (curve-fitted)", str(s.get("modal_set_title", ""))),
            ("Records (as read)", ", ".join(f"{record}: {hz:.4f} Hz" for record, hz in pset.records)),
            ("Mode shapes", (f"read: {len(pset.shapes.point_ids)} measured DOFs at {pset.shapes.point_count} points, "
                             f"component {', '.join(sorted(set(pset.shapes.components)))}; complex values kept as read. "
                             "They are compared only in the shape review, with a point-coordinate document; the fit never "
                             "uses them" if pset.shapes is not None else
                             "not usable for a shape review: " + (pset.shapes_problem or "the file gave no shapes")
                             + " The frequency-only route is not affected")),
            ("FE model, registration", "none")]
    for record, reason in pset.ambiguous.items():
        rows.append((f"Record {record}, class not certain", f"kept as read, not proposed for the estimate: {reason}"))
    if s.get("other_fitted_sets"):
        rows.insert(3, ("Further fitted sets in the file (not used)", ", ".join(s["other_fitted_sets"])))
    return tuple(rows)


def standalone_sources_changed(pset: spe.PlateModalSet) -> str:
    """"" when the experimental file on disk is still the file that was read, otherwise the reason."""
    path = pset.source.get("experimental_path", "")
    try:
        now = _file_sha256(path)
    except OSError as error:
        return f"the experimental file cannot be read ({error})"
    return "" if now == pset.source.get("experimental_sha256") else "the experimental file changed on disk"


def standalone_confirmation_text(pset: spe.PlateModalSet, plate: rre.Plate, request: rft.TuningRequest,
                                 ranges: Optional[dict] = None, review: Optional[dict] = None, tracked: bool = False,
                                 table: Optional[dict] = None) -> str:
    """What the user confirms before a standalone fit starts: every input, the fixed hypothesis and the assumptions.
    ``tracked``: the fit follows the Ritz branches of ``review``; ``table``: the correspondence against the reviewed
    shapes, as shown on the page."""
    if tracked:
        return _tracked_confirmation_text(pset, plate, request, ranges, review, table)
    categories = dict(zip(rre.INPUT_NAMES, plate.categories))
    neutral = tuple(plate.reference) == spe.NEUTRAL_REFERENCE
    lowest = min(request.observations, key=lambda o: (o.hz, o.record))
    lines = ["Run ONE bounded research fit of the Ritz model on frequencies only?", "",
             f"Modal file: {pset.source.get('experimental_file', '')}, SHA-256 "
             f"{str(pset.source.get('experimental_sha256', ''))[:16]}…, {pset.source.get('modal_set_title', '')}",
             "FE model: none. Registration: none. " + (
                 "The fit compares no mode shape. A shape review is kept beside the result as a diagnostic only: "
                 + shape_review_status_text(review) if review else "No mode shape is compared."), "",
             "Fixed correspondence (UNVERIFIED frequency-rank hypothesis):"]
    for o in sorted(request.observations, key=lambda item: item.record):
        lines.append(f"  record {o.record} ({o.hz:.4f} Hz): {o.role}"
                     + ("" if o.role == rft.EXCLUDED else f", Ritz rank {o.surrogate_rank}"))
    lines.append(f"Lowest measured record {lowest.record}: {lowest.role}"
                 + (" BY YOUR CHOICE (the program does not drop it)." if lowest.role == rft.EXCLUDED else "."))
    thickness = (ranges or {}).get("thickness")
    lines += ["", f"Fixed inputs: length {plate.length_mm:g} mm ({categories['length']}), width {plate.width_mm:g} mm "
                  f"({categories['width']}), thickness {plate.thickness_mm:g} mm ({categories['thickness']}), mass "
                  f"{plate.mass_g:g} g ({categories['mass']}), nu12 {plate.nu12:g} ({categories['nu12']}).",
              f"Source of these values: {plate.inputs_source}",
              "Stated thickness range: " + (f"{thickness[0]:g} to {thickness[1]:g} mm" if thickness else "none"),
              "Comparison reference: " + ("neutral 1000 MPa (not a statement)" if neutral else
                                          ", ".join(f"{n} {v:g}" for n, v in zip(("Ex", "Ey", "Gxy"), plate.reference)) + " MPa"),
              f"Fitted: {request.parameterization} (E1 = Ex along the length, E2 = Ey along the width, G12 = Gxy). "
              f"{search_text(request)} Ritz basis degree {request.degree}.",
              "", "Model assumptions:"] + [f"  - {text}" for text in spe.ASSUMPTIONS]
    lines += ["", "Research only: the result is a frequency-only diagnostic hypothesis. It is not a verified estimate or a "
                  "material property, it changes no production status, and this confirmation is not a scientific approval "
                  "of any value."]
    return "\n".join(lines)


def _tracked_confirmation_text(pset, plate, request, ranges, review, table) -> str:
    categories = dict(zip(rre.INPUT_NAMES, plate.categories))
    mapping = review["mapping"]
    lowest = min(request.observations, key=lambda o: (o.hz, o.record))
    verdicts = {row["record"]: row for row in (table or {}).get("rows", ())}
    lines = ["Run ONE bounded research fit of the Ritz model that follows the Ritz branches you fixed?", "",
             f"Modal file: {pset.source.get('experimental_file', '')}, SHA-256 "
             f"{str(pset.source.get('experimental_sha256', ''))[:16]}…, {pset.source.get('modal_set_title', '')}",
             "FE model: none. Registration: none. " + shape_review_status_text(review),
             "The fit minimizes frequency residuals only. Measured shapes are not fitted; a MAC is not part of the "
             "objective. Each record is compared with the Ritz mode that has its fixed rank AT THE REFERENCE CONSTANTS, "
             "followed by Ritz shape wherever its rank moves. FIT, HOLDOUT and every minimum read the same branches.", "",
             "Correspondence fixed by you after the shape review (not an established identity):"]
    for o in sorted(request.observations, key=lambda item: item.record):
        row = verdicts.get(o.record) or {}
        shape = ("" if o.role == rft.EXCLUDED or row.get("mac") is None else
                 f", MAC {row['mac']:.3f} at the reference, {VERDICT_TEXT.get(row['verdict'], row['verdict'])}")
        lines.append(f"  record {o.record} ({o.hz:.4f} Hz): {o.role}"
                     + ("" if o.role == rft.EXCLUDED else f", Ritz mode {o.surrogate_rank} at the reference{shape}"))
    lines.append(f"Lowest measured record {lowest.record}: {lowest.role}"
                 + (" BY YOUR CHOICE (the program does not drop it)." if lowest.role == rft.EXCLUDED else "."))
    if table:
        lines.append("Against the reviewed shapes: " + correspondence_summary_text(table))
    thickness = (ranges or {}).get("thickness")
    lines += ["", f"Fixed inputs: length {plate.length_mm:g} mm ({categories['length']}), width {plate.width_mm:g} mm "
                  f"({categories['width']}), thickness {plate.thickness_mm:g} mm ({categories['thickness']}), mass "
                  f"{plate.mass_g:g} g ({categories['mass']}), nu12 {plate.nu12:g} ({categories['nu12']}).",
              f"Source of these values: {plate.inputs_source}",
              "Stated thickness range: " + (f"{thickness[0]:g} to {thickness[1]:g} mm" if thickness else "none"),
              "Reference constants of the review (declared): " + ", ".join(
                  f"{n} {v:g}" for n, v in zip(("Ex", "Ey", "Gxy"), plate.reference)) + " MPa. They set neither the start "
              "nor the bounds of the fit.",
              "Point positions: " + ("CONDITIONAL CARRYOVER from another session, NOT VERIFIED; it rests on: "
                                     + str(mapping.get("carryover_basis", "")) if mapping["conditional"] else
                                     "declared by you to be of this session; not verified by the program") + ".",
              f"Fitted: {request.parameterization} (E1 = Ex along the length, E2 = Ey along the width, G12 = Gxy). "
              f"{search_text(request)} Ritz basis degree {request.degree}.",
              "", "Model assumptions:"] + [f"  - {text}" for text in spe.TRACKED_ASSUMPTIONS]
    lines += ["", "Research only: the result is a shape-tracked diagnostic hypothesis. " + spe.NOT_AN_IDENTITY + " It is "
                  "not a verified estimate or a material property, it changes no production status, and this confirmation "
                  "is not a scientific approval of any value."]
    return "\n".join(lines)


def applicability_text(plate: Mapping) -> str:
    """ABM-PLATE-H-01: what the plate model leaves out, with the slenderness of this plate. No limit is judged here."""
    thickness, side = float(plate["thickness_mm"]), min(float(plate["length_mm"]), float(plate["width_mm"]))
    return (f"Thin-plate model (Kirchhoff): no shear deformation, no rotary inertia, no surrounding air and no supports; shorter side / "
            f"thickness = {side / thickness:.0f}. The lower this ratio and the higher the mode, the larger the model error; it is not "
            "estimated here. One homogeneous material with its axes along the edges: the D values hold for the plate as a whole, and "
            "E1, E2, G12 are effective bending constants of a laminate, not ply values. Not for a sandwich plate.")


def _standalone_unchanged(pset: spe.PlateModalSet) -> None:
    changed = standalone_sources_changed(pset)
    if changed:
        raise ReadFailed(f"Not started: {changed} after it was read. Choose the file again.")


def _tracking_unchanged(tracking: Optional[tuple]) -> None:
    changed = mapping_changed(tracking[0]) if tracking else ""
    if changed:
        raise ReadFailed(f"Not started: {changed} after it was read. Choose the document and review the shapes again.")


def run_standalone(pset: spe.PlateModalSet, plate: rre.Plate, request: rft.TuningRequest, ranges: Optional[dict],
                   cancel: threading.Event, progress, review: Optional[dict] = None, tracking: Optional[tuple] = None) -> tuple:
    """(result, block) of ``standalone_plate_estimation.run_estimation``, once the experimental file is confirmed to be
    the file that was read. A changed file is a refusal: nothing is fitted on other data. ``review``: a current shape
    review; without ``tracking`` it is kept beside the result and takes no part in the fit. ``tracking``: (point mapping,
    statement) of a fit that follows the reviewed branches (PLATE-DIRECT-TRACKED-FIT-01); the coordinate document must
    be unchanged too."""
    _standalone_unchanged(pset)
    _tracking_unchanged(tracking)
    return spe.run_estimation(pset, plate, request, cancel, progress, ranges, review, tracking)


def run_standalone_uncertainty(pset: spe.PlateModalSet, plate: rre.Plate, request: rft.TuningRequest,
                               result: rft.TuningResult, ranges: dict, cancel: threading.Event, progress,
                               tracking: Optional[tuple] = None, block: Optional[dict] = None):
    """The uncertainty service on the standalone route's own fit; None when cancelled. ``block``: the result's own
    standalone-plate part, which the service requires as its provenance; ``tracking``: the context of a tracked result.
    The service refuses a missing, stale or inconsistent context (PLATE-DIRECT-TRACKED-REFIT-FIX-01); a tracked result
    is never refitted by frequency rank."""
    _standalone_unchanged(pset)
    _tracking_unchanged(tracking)
    return spe.run_uncertainty(pset, plate, request, result, ranges, cancel, progress, tracking, block)


IDENTITY_HEADERS = ("EXP record", "EXP (Hz)", "Role", "Fixed Ritz rank (hypothesis)", "Ritz at the lowest minimum (Hz)",
                    "Ritz rank nearest in frequency", "Mode identity", "Note")


TRACKED_IDENTITY_HEADERS = ("EXP record", "EXP (Hz)", "Role", "Fixed Ritz mode (rank at the reference)",
                            "Its branch at the lowest minimum (Hz)", "Most alike Ritz mode at the fitted values",
                            "Mode identity", "Note")
TRACK_CHECK = "Follow the reviewed Ritz branches in the fit"
TRACK_TEXT = ("By ticking this you state that the ranks of section 2 name the Ritz modes AT THE REFERENCE CONSTANTS of the "
              "shape review above, and you ask the fit to follow those modes by their Ritz shape when their order changes "
              "(instead of comparing by frequency rank). It needs the current shape review; if the file, the document, a "
              "statement, the plate or the degree changes, the review and this choice are withdrawn and nothing is "
              "fitted by rank instead. The fit still minimizes frequency residuals only. A high or unique MAC does not "
              "establish a mode identity. Then fix the correspondence below.")
TRACK_NEEDS_REVIEW = ("Not started: the fit was asked to follow the reviewed Ritz branches, and there is no current shape "
                      "review (the modal file, the point-coordinate document, a statement, the plate or the basis degree "
                      "changed). Review the shapes and fix the correspondence again. Nothing was fitted by frequency rank "
                      "instead.")
MAC_CHANGE_TITLE = "Measured against Ritz shapes before and after the fit (MAC on the measured DOFs; not an identity)"
MAC_CHANGE_HEADERS = ("EXP record", "EXP (Hz)", "Role", "Ritz mode at the reference", "MAC at the reference",
                      "Shape verdict at the reference", "Rank of that branch at the fitted values", "Ritz (Hz) there",
                      "MAC at the fitted values", "Shape verdict there", "Branch")
TRACKED_COMPETING_HEADERS = ("Minimum", "Ex (MPa)", "Ey (MPa)", "Gxy (MPa)", "FIT RMS (ln f)",
                             "HOLDOUT RMS (ln f), same branches", "Branches there", "Lowest FIT MAC there", "Status")


def identity_headers(block: dict) -> tuple:
    return TRACKED_IDENTITY_HEADERS if spe.is_tracked(block) else IDENTITY_HEADERS


def competing_headers(block: dict) -> tuple:
    return TRACKED_COMPETING_HEADERS if spe.is_tracked(block) else COMPETING_HEADERS


def mac_change_rows(block: dict) -> tuple:
    """PLATE-DIRECT-TRACKED-FIT-01: every record's MAC with its fixed Ritz branch before and after the fit."""
    def number(value, form="{:.3f}"):
        return "—" if value is None else form.format(value)

    return tuple((str(r["record"]), f"{r['hz']:.4f}", r["role"], number(r["reference_rank"], "{}"),
                  number(r["reference_mac"]), VERDICT_TEXT.get(r["reference_verdict"], r["reference_verdict"]),
                  number(r["fitted_rank"], "{}"), number(r["fitted_hz"]), number(r["fitted_mac"]),
                  VERDICT_TEXT.get(r["fitted_verdict"], r["fitted_verdict"]),
                  "—" if not r.get("branch") else r["branch"] + (f": {r['branch_note']}" if r.get("branch_note") else ""))
                 for r in block.get("mac_change") or ())


def identity_rows(block: dict) -> tuple:
    rows = []
    for r in block["identities"]["rows"]:
        nearest = ("—" if r["nearest_rank"] is None else f"rank {r['nearest_rank']}"
                   + ("" if r.get("nearest_hz") is None else f" ({r['nearest_hz']:.3f} Hz)"))
        rows.append((str(r["record"]), f"{r['hz']:.4f}", r["role"], "—" if r["rank"] is None else str(r["rank"]),
                     "—" if r["ritz_hz"] is None else f"{r['ritz_hz']:.3f}", nearest,
                     {spe.UNRESOLVED: "UNRESOLVED (frequency rank only)",
                      spe.BRANCH_FIXED: "NOT ESTABLISHED (branch fixed by the user after the shape review)"}.get(
                          r["status"], r["status"]), r["note"]))
    return tuple(rows)


COMPETING_HEADERS = ("Minimum", "Ex (MPa)", "Ey (MPa)", "Gxy (MPa)", "FIT RMS (ln f)", "HOLDOUT RMS (ln f)", "Status")


def competing_rows(block: dict) -> tuple:
    rows = []
    if spe.is_tracked(block):
        for m in block["minima"]:
            lost = "; ".join(f"record {record} ({role}): {status}" for record, role, status in m.get("not_tracked") or ())
            rows.append((str(m["minimum"]), f"{m['E1']:.0f}", f"{m['E2']:.0f}", f"{m['G12']:.0f}", _rms(m.get("fit_rms_ln")),
                         _rms(m.get("holdout_rms_ln")) if m.get("holdout_rms_ln") is not None else "no HOLDOUT record",
                         str(m.get("branch_verdict")) + (f" — {lost}" if lost else ""),
                         "—" if m.get("lowest_fit_mac") is None else f"{m['lowest_fit_mac']:.3f}",
                         "lowest FIT residual; not chosen" if m["minimum"] == 1 and len(block["minima"]) > 1 else
                         "the only minimum reached" if len(block["minima"]) == 1 else "competing; not chosen"))
        return tuple(rows)
    for m in block["minima"]:
        rows.append((str(m["minimum"]), f"{m['E1']:.0f}", f"{m['E2']:.0f}", f"{m['G12']:.0f}", _rms(m.get("fit_rms_ln")),
                     _rms(m.get("holdout_rms_ln")) if m.get("holdout_rms_ln") is not None else "no HOLDOUT record",
                     "lowest FIT residual; not chosen" if m["minimum"] == 1 and len(block["minima"]) > 1 else
                     "the only minimum reached" if len(block["minima"]) == 1 else "competing; not chosen"))
    return tuple(rows)


def ambiguity_text(block: dict) -> str:
    identities = block["identities"]
    return identities["statement"]


# ================================================================================================ PLATE-DIRECT-SHAPE-REVIEW-01

POINTS_FILTER = "Point coordinates (*.json *.csv *.txt);;All files (*)"
POINTS_MAX_BYTES = 8 * 2 ** 20  # a coordinate list is some kB; anything far larger is not one
SHAPE_REVIEW_FILTER = "Shape review (*.json)"
MAPPING_TITLE = "Measurement points on the plate (optional: needed only to compare mode shapes)"
MAPPING_INTRO = ("To compare the measured shapes with the Ritz shapes the program must know where every measurement point "
                 "lies on the plate. This route has no registration, so choose ONE document that gives each point id its "
                 "x and y in mm in the plate frame (origin at a corner, x along the length a, y along the width b): a "
                 ".json with point_ids and xy_mm, the corrected scan reconstruction of the program, or a .csv with id, x, "
                 "y. Nothing is turned, mirrored, shifted or interpolated, and no position is chosen by MAC. Without a "
                 "document only the frequency-only diagnostic is available.")
MAPPING_NONE = "No point-coordinate document chosen: no mode shape is compared; the frequency-only diagnostic is available."
MAPPING_CHOOSE = "Choose point coordinates (.json / .csv)..."
MAPPING_EVIDENCE = "Where these coordinates come from (the independent record of the positions)"
MAPPING_FRAME_CHECK = "The coordinates are in the plate frame"
MAPPING_FRAME_TEXT = (f"By ticking this you state: {spe.FRAME_TEXT}. The program does not verify it and tries no other "
                      "orientation.")
MAPPING_NORMAL_CHECK = "The measured component is normal to the plate"
MAPPING_SESSION_CHECK = "The coordinates were recorded in the session of this modal file"
MAPPING_SESSION_TEXT = ("Leave this unticked when the positions were recorded in another session and are carried over. The "
                        "review is then shown as a CONDITIONAL CARRYOVER, and you state below on what it rests.")
MAPPING_CARRYOVER = "Carryover from another session rests on (for example the owner's statement that the same points were scanned)"
SHAPE_REVIEW_BUTTON = "Review shapes at the reference constants"
SHAPE_REVIEW_NOTE = ("MAC of every record (row) against every Ritz mode (column) at the DECLARED reference constants, at "
                     "the documented points, on the measured DOFs. A diagnostic: no pair is made from it, no record is "
                     "excluded, nothing is fitted, and the fit of this page stays a frequency-only fit.")
SHAPE_FRAME_TITLE = "How the measurement points are placed on the plate (declared, not verified)"
SHAPE_RECORD_TITLE = "Every record: experimental against Ritz frequency and the Ritz modes it resembles most (no pairing)"
SHAPE_AMBIGUOUS_TITLE = "Ambiguous records"
SHAPE_GROUP_TITLE = "Close Ritz modes at the reference constants: records and subspace values (group values, not identities)"
SHAPE_RECORD_HEADERS = ("EXP record", "EXP (Hz)", "Most alike Ritz mode", "Ritz (Hz)", "Ritz against EXP", "MAC",
                        "Second most alike", "Ritz mode nearest in frequency", "Share inside the shown Ritz modes",
                        "Real share of the measured shape", "Ambiguous")
SHAPE_AMBIGUOUS_HEADERS = ("EXP record", "EXP (Hz)", "Most alike Ritz mode", "Why it is ambiguous")
SHAPE_GROUP_HEADERS = ("Close Ritz modes", "Records that resemble a mode of the group most: MAC, share inside the group",
                       "Subspace MAC of those records (group, not an identity)")


def read_point_coordinates(path) -> spe.PointMapping:
    """The point-coordinate document of a standalone plate, read once with its identity. A .json is a mapping (point_ids
    and xy_mm, or the corrected scan reconstruction); any other file is read as rows of id, x, y separated by comma,
    semicolon or tab, with an optional header line. Only this file is read: no path named in it is looked at."""
    path = Path(path)
    try:
        if path.stat().st_size > POINTS_MAX_BYTES:
            raise ReadFailed(f"{path.name} is larger than a point-coordinate document can be; it was not read.")
        raw = path.read_bytes()
    except OSError as error:
        raise ReadFailed(f"The point-coordinate document could not be read: {error}") from error
    identity = dict(file=path.name, path=str(path), sha256=hashlib.sha256(raw).hexdigest(), size=len(raw))
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ReadFailed(f"{path.name} is not a text file (UTF-8).") from None
    try:
        if path.suffix.lower() == ".json":
            try:
                document = json.loads(text)
            except ValueError as error:
                raise ReadFailed(f"{path.name} is not valid JSON: {error}") from None
            if not isinstance(document, dict):
                raise ReadFailed(f"{path.name} does not hold a JSON object with point ids and coordinates.")
            return spe.point_coordinates(document, **identity)
        lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
        delimiter = next((d for d in (";", "\t", ",") if lines and d in lines[0]), ",")
        rows = [[cell.strip() for cell in row] for row in csv.reader(lines, delimiter=delimiter)]
        if rows and len(rows[0]) >= 3:
            try:
                float(rows[0][1].replace(",", ".")), float(rows[0][2].replace(",", "."))
            except ValueError:
                rows = rows[1:]  # a header line
        if delimiter != ",":
            rows = [[row[0]] + [cell.replace(",", ".") for cell in row[1:]] for row in rows]
        return spe.point_coordinates(rows, **identity)
    except rft.TuningRefused as error:
        raise ReadFailed(str(error)) from error


def mapping_identity_rows(mapping: spe.PointMapping) -> tuple:
    s = mapping.source
    rows = [("Coordinate document", f"{s.get('path') or s.get('file', '')} ({s.get('size', 0)} bytes)"),
            ("SHA-256", str(s.get("sha256", ""))), ("Points", f"{len(mapping.point_ids)} with x, y in mm"),
            ("Plate plan stated by the document", "not stated" if mapping.document_plate_mm is None else
             f"{mapping.document_plate_mm[0]:g} x {mapping.document_plate_mm[1]:g} mm (x by y)"),
            ("The document about itself", s.get("document_status") or "no status written in the document")]
    if s.get("schema"):
        rows.insert(2, ("Schema", s["schema"]))
    if s.get("document_sources"):
        rows.append(("Sources named in the document", s["document_sources"]))
    return tuple(rows)


def mapping_changed(mapping: Optional[spe.PointMapping]) -> str:
    """"" when the coordinate document on disk is still the document that was read, otherwise the reason."""
    if mapping is None:
        return ""
    try:
        now = _file_sha256(mapping.source.get("path", ""))
    except OSError as error:
        return f"the point-coordinate document cannot be read ({error})"
    return "" if now == mapping.source.get("sha256") else "the point-coordinate document changed on disk"


def run_shape_review(pset: spe.PlateModalSet, mapping: Optional[spe.PointMapping], statement: Optional[spe.MappingStatement],
                     plate: rre.Plate, degree: int) -> dict:
    """``standalone_plate_estimation.shape_review`` once both files are confirmed to be the files that were read."""
    _standalone_unchanged(pset)
    changed = mapping_changed(mapping)
    if changed:
        raise ReadFailed(f"Not reviewed: {changed} after it was read. Choose the document again.")
    return spe.shape_review(pset, mapping, statement, plate, degree)


def shape_review_status_text(review: dict) -> str:
    m = review["mapping"]
    if m["conditional"]:
        return ("Shape review with a CONDITIONAL CARRYOVER of point coordinates from another session, NOT VERIFIED (it "
                f"rests on: {m.get('carryover_basis', '')}); document {m['document'].get('file', '')}, SHA-256 "
                f"{str(m['document'].get('sha256', ''))[:16]}…; no physical registration.")
    return ("Shape review with point coordinates DECLARED by the user to be of this session, not verified by the program; "
            f"document {m['document'].get('file', '')}, SHA-256 {str(m['document'].get('sha256', ''))[:16]}…; no physical "
            "registration.")


def shape_review_summary(review: dict) -> str:
    rows = review["records_review"]
    ambiguous = review["ambiguous_records"]
    reference = review["reference"]
    return (f"{len(rows)} records against {len(review['ranks'])} Ritz modes on {review['dof_count']} measured DOFs at Ex "
            f"{reference['E1']:g}, Ey {reference['E2']:g}, Gxy {reference['G12']:g} MPa (declared, not fitted). "
            + ("Ambiguous record(s): " + ", ".join(map(str, ambiguous)) + " (listed separately). " if ambiguous else
               "No record is ambiguous by the two stated rules; that pairs nothing. ")
            + f"{len(review['groups'])} group(s) of close Ritz modes. " + shape_review_status_text(review)
            + " No pair is made, no record is excluded, and no mode identity is established.")


def shape_record_rows(review: dict) -> tuple:
    rows = []
    for r in review["records_review"]:
        second = "—" if r.get("second_rank") is None else f"rank {r['second_rank']} (MAC {_mac(r['second_mac'])})"
        rows.append((str(r["record"]), f"{r['hz']:.4f}", f"rank {r['best_rank']}", f"{r['best_hz']:.3f}",
                     f"{round(r['frequency_difference'], 4) + 0.0:+.1%}", _mac(r["best_mac"]), second,
                     f"rank {r['nearest_rank']} ({r['nearest_hz']:.3f} Hz, MAC {_mac(r['nearest_mac'])})",
                     _mac(r["span_share"]), f"{r['real_share']:.3f}", "AMBIGUOUS" if r["ambiguous"] else "—"))
    return tuple(rows)


def shape_ambiguous_rows(review: dict) -> tuple:
    return tuple((str(r["record"]), f"{r['hz']:.4f}", f"rank {r['best_rank']} (MAC {_mac(r['best_mac'])})",
                  "; ".join(r["reasons"])) for r in review["records_review"] if r["ambiguous"])


def shape_group_rows(review: dict) -> tuple:
    rows = []
    for g in review["groups"]:
        name = ", ".join(f"rank {rank} ({hz:.2f} Hz)" for rank, hz in zip(g["ranks"], g["ritz_hz"]))
        if g.get("exactly_degenerate"):
            name += " — exactly degenerate: the individual shapes are not defined"
        records = "; ".join(f"record {record} with rank {rank}: MAC {mac:.3f}, share inside the group {share:.3f}"
                            for record, rank, mac, share in g["records"]) or "none"
        subspace = (f"{g['subspace_mac']:.3f} — " if g.get("subspace_mac") is not None else "") + g.get("subspace_note", "")
        rows.append((name, records, subspace))
    return tuple(rows)


def shape_limitations_text(review: dict) -> str:
    return review["label"] + "\n" + "\n".join(f"- {text}" for text in review["limitations"])


def shape_review_sections(review: dict) -> list:
    """The review as titled tables, for a text summary."""
    return [("Shape review: how the measurement points are placed on the plate (declared, not verified)", ("Item", "Value"),
             frame_rows(review)),
            ("Shape review: full MAC matrix at the declared reference constants (diagnostic, no pairing)",
             review_headers(review), review_rows(review)),
            (SHAPE_RECORD_TITLE, SHAPE_RECORD_HEADERS, shape_record_rows(review)),
            (SHAPE_AMBIGUOUS_TITLE, SHAPE_AMBIGUOUS_HEADERS, shape_ambiguous_rows(review)),
            (SHAPE_GROUP_TITLE, SHAPE_GROUP_HEADERS, shape_group_rows(review))]


def shape_review_text(review: dict) -> str:
    """The shape review as a readable text record. A rendering: nothing is calculated for it."""
    s, plate = review["source"], review["plate"]
    lines = ["SHAPE REVIEW - standalone plate: measured shapes against Kirchhoff-Ritz shapes", "=" * 78, review["label"], "",
             f"Experimental source: {s.get('experimental_file', '')}, SHA-256 {s.get('experimental_sha256', '')}; modal set "
             f"{s.get('modal_set_title', '')}.",
             f"Entered plate: {plate['length_mm']:g} x {plate['width_mm']:g} x {plate['thickness_mm']:g} mm, mass "
             f"{plate['mass_g']:g} g, nu12 {plate['nu12']:g}; source: {plate.get('inputs_source', '')}.",
             "Summary: " + shape_review_summary(review), ""]
    for title, headers, rows in shape_review_sections(review):
        lines += [title, "-" * len(title)] + (_text_table(headers, rows) if rows else ["(none)"]) + [""]
    lines += ["Limitations", "-----------"] + [f"- {text}" for text in review["limitations"]]
    lines += ["", "This review is a research diagnostic. It pairs nothing, registers nothing, releases no material property "
                  "and changes no production status."]
    return "\n".join(lines) + "\n"


def write_shape_review(review: dict, path, protected=(), overwrite=()) -> tuple:
    """(the JSON file, the text file beside it) of a shape review: the tables and statements, without the drawn shapes."""
    document = {"schema": spe.SHAPE_SCHEMA, "label": spe.SHAPE_LABEL, "shape_review": spe.review_document(review)}
    return rft.write_pair(document, shape_review_text(review), path, protected, overwrite)


def shape_plot(review: dict, record: int, rank: int, width: int = 900, height: int = 400, scale: float = 1.0) -> Optional[bytes]:
    """One measured shape beside one Ritz shape at the documented points (a drawing; the MAC table is the comparison).
    The measured shape is the real part after one phase rotation; both are scaled to their largest value, and the Ritz
    shape is given the sign that agrees with the measured one. Nothing is fitted to draw it."""
    display = review.get("display")
    records = [number for number, _hz in review["records"]]
    if not display or record not in records or rank not in review["ranks"]:
        return None
    row, column = records.index(record), review["ranks"].index(rank)
    x, y = np.asarray(display["x_mm"], dtype=float), np.asarray(display["y_mm"], dtype=float)
    measured = np.asarray(display["measured"], dtype=float)[row]
    ritz = np.asarray(display["ritz"], dtype=float)[column]
    measured = measured / (float(np.max(np.abs(measured))) or 1.0)
    ritz = ritz / (float(np.max(np.abs(ritz))) or 1.0)
    if float(measured @ ritz) < 0.0:
        ritz = -ritz
    plate = review["plate"]
    figure = Figure(figsize=(width / DPI, height / DPI), dpi=DPI * scale, layout="constrained", facecolor="#ffffff")
    axes = figure.subplots(1, 2, sharex=True, sharey=True)
    size = float(np.clip(9000.0 / max(len(x), 1), 6.0, 60.0))
    mac = review["mac"][row][column]
    titles = (f"EXP record {record}, {review['records'][row][1]:.2f} Hz (measured, real part)",
              f"Ritz mode {rank}, {review['ritz_hz'][column]:.2f} Hz (reference constants); MAC {_mac(mac)}")
    mesh = None
    for axis, values, title in zip(axes, (measured, ritz), titles):
        mesh = axis.scatter(x, y, c=values, s=size, cmap="RdBu_r", vmin=-1.0, vmax=1.0, linewidths=0)
        axis.plot([0, plate["length_mm"], plate["length_mm"], 0, 0], [0, 0, plate["width_mm"], plate["width_mm"], 0],
                  color="#3e4c59", linewidth=1.0)
        axis.set_aspect("equal")
        axis.set_title(title, fontsize=10, loc="left", color="#3e4c59")
        axis.set_xlabel("x along the length a, mm", fontsize=9, color="#52606d")
        axis.tick_params(labelsize=8, colors="#52606d")
        for side in ("top", "right"):
            axis.spines[side].set_visible(False)
    axes[0].set_ylabel("y along the width b, mm", fontsize=9, color="#52606d")
    bar = figure.colorbar(mesh, ax=list(axes), shrink=0.85, pad=0.02)
    bar.set_label("normal displacement, scaled to ±1", fontsize=9, color="#52606d")
    bar.ax.tick_params(labelsize=8, colors="#52606d")
    FigureCanvasAgg(figure)
    out = io.BytesIO()
    figure.savefig(out, format="png", dpi=figure.dpi)
    return out.getvalue()


# ================================================================================================ CANTILEVER-BEAM-ESTIMATION-01

BEAM_TITLE = "1. Cantilever beam: modal file and beam"
BEAM_INTRO = ("Estimates the bending stiffness of a clamped-free beam from a curve-fitted modal file with the analytical "
              "Euler-Bernoulli solution. The frequencies of the bending modes you assign give EI per unit mass of length; "
              "density, EI and Young's modulus follow only from the mass and geometry you enter. No material property is "
              "entered or assumed, and no Abaqus, INP or ODB is needed. Research only: a conditional estimate of an ideal "
              "clamped beam, not a material property.")
BEAM_NONE = "No modal file chosen. Choose a .unv / .uff file with curve-fitted modes (FRF records are not modes)."
BEAM_CHOOSE = "Choose beam modal file (.unv / .uff)..."
BEAM_FIELDS = (("free_length", "Free length L (mm)"), ("clamped_length", "Clamped length (mm)"), ("width", "Width b (mm)"),
               ("thickness", "Thickness h (mm)"), ("mass", "Total mass (g)"))
BEAM_CATEGORY_CHOICES = ((bae.MEASURED, "Measured"), (bae.DECLARED, "Declared"))
BEAM_INPUT_NOTE = ("Only the free length is needed for EI / mu. Leave a value empty when it is not known: every quantity "
                   "that needs it is then NOT_AVAILABLE; nothing is filled in. The mass is the mass of the whole beam, "
                   "free and clamped part. For each entered value say whether it is measured or a declared assumption.")
BEAM_ASSIGN_CAPTION = "Assignments, record:bending mode:role (for example 1:1:FIT, 2:2:FIT, 3:3:HOLDOUT, 4:EXCLUDED)"
BEAM_ASSIGN_NOTE = ("Every record of the file must be named. The program assigns nothing: no record is matched to a mode by "
                    "frequency, and none is left out unless you mark it EXCLUDED (for example a torsion mode).")
BEAM_MEASUREMENT_TITLE = "Measurement of the shapes (optional: needed only to compare mode shapes by MAC)"
BEAM_MEASUREMENT_NOTE = ("For a roving hammer with one fixed laser response the shape is known at the hammer points, by "
                         "reciprocity. Give the distance of every point from the clamp along the beam and the direction of "
                         "the hit at every point. Nothing is taken from the file unless you press the button, and no "
                         "direction or position is assumed.")
BEAM_KIND_CHOICES = ((bae.ROVING_EXCITATION, "Roving hammer"), (bae.ROVING_RESPONSE, "Roving response"))  # short: a narrow page
BEAM_POSITIONS_CAPTION = "Positions, point:distance from the clamp in mm (for example 4:185, 5:170)"
BEAM_SIGNS_CAPTION = "Directions, point:+ or point:- (for example 4:+, 5:-)"
BEAM_APPLIED_CHOICES = (("applied", "Already in the file"), ("raw", "Apply to the file"))
BEAM_KIND_NOTE = ("Roving hammer: the excitation moves and one response is fixed (the shape is at the hammer points, by "
                  "reciprocity). Roving response: the response moves and one excitation is fixed.")
BEAM_APPLIED_NOTE = ("Directions and the file's values: 'Already in the file' when the shape values of the file already "
                     "carry the directions of the points; 'Apply to the file' when they still have to be given them.")
BEAM_TRANSVERSE_CHECK = "The measured component is the transverse bending motion"
BEAM_RECIPROCITY_CHECK = "Reciprocity is assumed (roving excitation)"
BEAM_EVIDENCE_CAPTION = "Where the positions and directions come from"
BEAM_FIXED_CAPTION = "Fixed point: distance from the clamp in mm (optional)"
BEAM_TAKE_NOTE = ("Take the positions from the file: distance from the clamp = |file coordinate - clamp coordinate| x "
                  "factor. You state the axis, the file coordinate of the clamp line and the factor to mm; the result is "
                  "written into the positions field for you to check.")
BEAM_RANGES_CAPTION = "Ranges, input:low:high (for example free_length:199:201, thickness:0.74:0.79); optional"
BEAM_QUANTITY_TEXT = {"EI_per_mu": "EI / mu (bending stiffness per unit mass of length)",
                      "E_per_rho": "E / rho (specific modulus)", "mu": "mu (mass per unit length)",
                      "EI": "EI (bending stiffness)", "E": "E (Young's modulus)", "density": "Density"}
BEAM_PRESENTATION_TEXT = {
    bae.CONDITIONAL_ESTIMATE: "CONDITIONAL ANALYTICAL RESEARCH ESTIMATE — of an ideal clamped-free Euler-Bernoulli beam; "
                              "not a material property.",
    bae.DIAGNOSTIC_ONLY: "DIAGNOSTIC ONLY — not a supported estimate.",
}
BEAM_FILTER = "Cantilever beam estimation (*.json)"


@dataclass(frozen=True)
class BeamData:
    """The curve-fitted modal set of a beam file with the file's own point coordinates (not positions along the beam)."""

    pset: object  # spe.PlateModalSet: source, records, shapes (point ids, measured component, complex values)
    coordinates: tuple  # ((point id, (x, y, z) as written in the file), ...) for the measured points


def read_beam(unv_path, cancel: threading.Event) -> BeamData:
    """The first curve-fitted modal set of the file, by the program's own importer (FRF records are refused there),
    with the coordinates the file gives its measured points. A coordinate is not a position along the beam: that is
    for the user to state."""
    title, records, identity, others, modes = read_fitted_records(unv_path, cancel)
    numbers = {int(record) for record, _hz in records}
    modes = [mode for mode in modes if int(mode.number) in numbers]
    try:
        pset = spe.modal_set(experimental_file=Path(unv_path).name, experimental_path=str(unv_path),
                             experimental_sha256=str(identity.get("sha256", "")),
                             experimental_size=int(identity.get("size", 0) or 0), modal_set_title=title, records=records,
                             other_fitted_sets=others, modes=modes if len(modes) == len(records) else None)
    except rft.TuningRefused as error:
        raise ReadFailed(str(error)) from error
    coordinates = ()
    if modes:
        first = modes[0]
        coordinates = tuple((spe._point_key(node), tuple(float(v) for v in row))
                            for node, row in zip(first.node_ids, np.asarray(first.coordinates, dtype=float)))
    return BeamData(pset, coordinates)


def beam_identity_rows(data: BeamData) -> tuple:
    s, shapes = data.pset.source, data.pset.shapes
    rows = [("Modal file", f"{s.get('experimental_path') or s.get('experimental_file', '')} ({s.get('experimental_size', 0)} bytes)"),
            ("SHA-256", str(s.get("experimental_sha256", ""))), ("Modal set (curve-fitted)", str(s.get("modal_set_title", ""))),
            ("Records (as read)", ", ".join(f"{record}: {hz:.4f} Hz" for record, hz in data.pset.records)),
            ("Mode shapes", (f"read at {len(shapes.point_ids)} points ({', '.join(shapes.point_ids)}), component "
                             f"{', '.join(sorted(set(shapes.components)))}; complex values kept as read"
                             if shapes is not None else "not usable: " + (data.pset.shapes_problem or "none in the file"))),
            ("File coordinates of those points (as written, unit not stated here)",
             "; ".join(f"{point}: ({x:g}, {y:g}, {z:g})" for point, (x, y, z) in data.coordinates) or "none"),
            ("FE model, material", "none; no material property is entered or assumed")]
    return tuple(rows)


def parse_beam(texts: dict, categories: dict) -> tuple:
    """(beam or None, problems). An empty field is a value that is not entered; nothing is completed."""
    problems, values, stated = [], {}, []
    for name, caption in BEAM_FIELDS:
        text = str(texts.get(name, "")).strip()
        if not text:
            values[name] = None
            continue
        values[name] = _number(text, caption, problems)
        stated.append((name, categories.get(name, "")))
    if values["free_length"] is None:
        problems.append("Free length L (mm) is not entered.")
    if problems:
        return None, problems
    beam = bae.Beam(values["free_length"], values["clamped_length"], values["width"], values["thickness"], values["mass"],
                    tuple(stated), str(texts.get("source", "")).strip(), str(texts.get("note", "")).strip())
    problems = bae.beam_problems(beam)
    return (None if problems else beam), problems


def _pairs(text: str, what: str) -> list:
    items = []
    for part in (p.strip() for p in str(text).replace(";", ",").split(",")):
        if part:
            pieces = [piece.strip() for piece in part.split(":")]
            if len(pieces) < 2 or not pieces[0]:
                raise ValueError(f"{what}: '{part}' is not written as point:value.")
            items.append(pieces)
    return items


def parse_beam_assignments(text: str) -> dict:
    """"1:1:FIT, 2:2:HOLDOUT, 3:EXCLUDED" -> {1: (1, "FIT"), 2: (2, "HOLDOUT"), 3: (None, "EXCLUDED")}. Raises ValueError."""
    declared = {}
    for pieces in _pairs(text, "Assignments"):
        if not pieces[0].isdigit():
            raise ValueError(f"Assignments: '{pieces[0]}' is not a record number.")
        record = int(pieces[0])
        if record in declared:
            raise ValueError(f"Assignments: record {record} is given more than once.")
        if len(pieces) == 2 and pieces[1].upper() == bae.EXCLUDED:
            declared[record] = (None, bae.EXCLUDED)
        elif len(pieces) == 3 and pieces[1].isdigit() and pieces[2].upper() in (bae.FIT, bae.HOLDOUT):
            declared[record] = (int(pieces[1]), pieces[2].upper())
        else:
            raise ValueError(f"Assignments: '{':'.join(pieces)}' is not record:mode:FIT, record:mode:HOLDOUT or "
                             "record:EXCLUDED.")
    return declared


def parse_beam_positions(text: str) -> tuple:
    out = []
    for pieces in _pairs(text, "Positions"):
        try:
            out.append((spe._point_key(pieces[0]), float(pieces[1].replace(",", "."))))
        except ValueError:
            raise ValueError(f"Positions: '{pieces[1]}' is not a number.") from None
    return tuple(out)


def parse_beam_signs(text: str) -> tuple:
    out = []
    for pieces in _pairs(text, "Directions"):
        if pieces[1] not in ("+", "-", "+1", "-1", "1"):
            raise ValueError(f"Directions: '{pieces[1]}' is not + or -.")
        out.append((spe._point_key(pieces[0]), -1 if pieces[1].startswith("-") else 1))
    return tuple(out)


def parse_beam_ranges(text: str) -> dict:
    out = {}
    for pieces in _pairs(text, "Ranges"):
        if len(pieces) != 3:
            raise ValueError(f"Ranges: '{':'.join(pieces)}' is not input:low:high.")
        try:
            out[pieces[0]] = (float(pieces[1]), float(pieces[2]))
        except ValueError:
            raise ValueError(f"Ranges: '{':'.join(pieces)}' does not hold two numbers.") from None
    return out


def beam_positions_from_file(data: BeamData, axis: str, clamp_coordinate: str, factor_to_mm: str) -> str:
    """The positions text made from the file coordinates along one axis: |coordinate - clamp coordinate| x factor. An
    explicit act of the user, who states the axis, the clamp coordinate and the factor. Raises ValueError."""
    if axis not in ("x", "y", "z"):
        raise ValueError("Choose the file axis that runs along the beam.")
    try:
        clamp, factor = float(str(clamp_coordinate).replace(",", ".")), float(str(factor_to_mm).replace(",", "."))
    except ValueError:
        raise ValueError("The clamp coordinate and the factor to mm must be numbers.") from None
    if not factor > 0.0:
        raise ValueError("The factor to mm must be positive.")
    if not data.coordinates:
        raise ValueError("The file gives no coordinates for its measured points.")
    index = "xyz".index(axis)
    return ", ".join(f"{point}:{abs(xyz[index] - clamp) * factor:.6g}" for point, xyz in data.coordinates)


def beam_measurement(kind: str, positions_text: str, signs_text: str, applied: str, transverse: bool, reciprocity: bool,
                     fixed_text: str, evidence: str) -> Optional[bae.Measurement]:
    """The measurement description, or None when nothing of it was entered (no shape comparison is then asked for).
    Raises ValueError for text that cannot be read."""
    entered = any(str(v).strip() for v in (positions_text, signs_text, fixed_text, evidence)) or kind or applied \
        or transverse or reciprocity
    if not entered:
        return None
    fixed = None
    if str(fixed_text).strip():
        try:
            fixed = float(str(fixed_text).replace(",", "."))
        except ValueError:
            raise ValueError("The position of the fixed point is not a number.") from None
    return bae.Measurement(kind or "", parse_beam_positions(positions_text), parse_beam_signs(signs_text),
                           {"applied": True, "raw": False}.get(applied), bool(transverse), bool(reciprocity), fixed,
                           str(evidence).strip())


def run_beam(data: BeamData, beam: bae.Beam, declared: dict, measurement: Optional[bae.Measurement],
             ranges: Optional[dict]) -> dict:
    """``beam_analytical_estimation.run_estimation`` once the modal file is confirmed to be the file that was read."""
    _standalone_unchanged(data.pset)
    shapes = None
    if measurement is not None:
        if data.pset.shapes is None:
            raise ReadFailed("The shapes of this file cannot be compared: " + (data.pset.shapes_problem or "none were read")
                             + " Remove the measurement description to estimate from frequencies only.")
        if len(set(data.pset.shapes.components)) != 1:
            raise ReadFailed("The file measures more than one component; one transverse component is supported.")
        shapes = (data.pset.shapes.point_ids, data.pset.shapes.values)
    return bae.run_estimation(data.pset.source, data.pset.records, beam, declared, shapes, measurement, ranges)


def _beam_value(quantity: str, item: dict) -> str:
    if item["value"] is None:
        return "NOT_AVAILABLE: needs " + ", ".join(item["missing"])
    value = item["value"]
    if quantity == "E":
        return f"{value / 1.0e9:.4f} GPa"
    if quantity == "density":
        return f"{value:.1f} kg/m³"
    if quantity == "mu":
        return f"{value:.6g} kg/m ({value * 1000.0:.5g} g/m)"
    return f"{value:.6g} {item['unit']}"


def beam_quantity_rows(block: dict) -> tuple:
    verdict = block["presentation"]["verdict"]
    return tuple((BEAM_QUANTITY_TEXT[q], _beam_value(q, block["quantities"][q]),
                  "NOT AVAILABLE" if block["quantities"][q]["value"] is None else (
                      block["quantities"][q]["status"] + ("" if verdict == bae.CONDITIONAL_ESTIMATE or
                                                          block["quantities"][q]["status"] == bae.COMPUTED
                                                          else ", DIAGNOSTIC ONLY")),
                  block["quantities"][q]["formula"]) for q in bae.QUANTITIES)


BEAM_QUANTITY_HEADERS = ("Quantity", "Value", "Category", "How it is obtained")
BEAM_FREQUENCY_HEADERS = ("EXP record", "Role", "Assigned bending mode", "EXP (Hz)", "Analytical (Hz)", "Error (model / EXP - 1)")
BEAM_SENSITIVITY_HEADERS = ("Quantity", "Input", "Exponent d ln(quantity) / d ln(input)", "Change for +1 % of the input")
BEAM_RANGE_HEADERS = ("Input", "End of the stated range", "EI / mu", "EI", "E", "Density", "Change of E")
BEAM_SHAPE_HEADERS = ("EXP record", "Role", "Assigned mode", "MAC with it", "Most alike analytical mode", "Real share",
                      "Shape check")


def beam_frequency_rows(block: dict) -> tuple:
    return tuple((str(r["record"]), r["role"], "—" if r["mode"] is None else str(r["mode"]), f"{r['exp_hz']:.4f}",
                  "—" if r["model_hz"] is None else f"{r['model_hz']:.4f}",
                  "—" if r["relative"] is None else f"{r['relative']:+.2%}") for r in block["rows"])


def beam_sensitivity_rows(block: dict) -> tuple:
    return tuple((BEAM_QUANTITY_TEXT[r["quantity"]], r["input"].replace("_", " "), f"{r['exponent']:+.3f}",
                  f"{r['change_for_plus_1_percent']:+.2%}") for r in block["sensitivity"] if r["exponent"] != 0.0)


def beam_range_rows(block: dict) -> tuple:
    def number(value, form) -> str:
        return "n/a" if value is None else form.format(value)

    return tuple((r["input"].replace("_", " "), f"{r['bound']}: {r['value']:g}", number(r["values"]["EI_per_mu"], "{:.6g}"),
                  number(r["values"]["EI"], "{:.6g}"), number(None if r["values"]["E"] is None else r["values"]["E"] / 1.0e9,
                                                             "{:.4f} GPa"),
                  number(r["values"]["density"], "{:.1f}"), number(r["change"]["E"], "{:+.2%}")) for r in block["range_rows"])


def beam_mac_headers(block: dict) -> tuple:
    hz = block["model_frequencies_hz"]
    return ("EXP record", "EXP (Hz)") + tuple(f"Bending {n}" + (f"\n{hz[n - 1]:.2f} Hz" if n <= len(hz) else "")
                                               for n in block["shapes"]["modes"])


def beam_mac_rows(block: dict) -> tuple:
    return tuple((str(record), f"{hz:.4f}") + tuple(f"{value:.3f}" for value in row)
                 for (record, hz), row in zip(block["records"], block["shapes"]["mac"]))


def beam_shape_rows(block: dict) -> tuple:
    return tuple((str(r["record"]), r["role"] or "—", "—" if r["mode"] is None else str(r["mode"]),
                  "—" if r["mac"] is None else f"{r['mac']:.3f}", f"mode {r['best_mode']} (MAC {r['best_mac']:.3f})",
                  f"{r['real_share']:.3f}", "—" if r["agrees"] is None else ("resembles its assigned mode most" if r["agrees"]
                                                                              else "RESEMBLES ANOTHER MODE MORE"))
                 for r in block["shapes"]["rows"])


def beam_presentation_text(block: dict) -> str:
    p = block["presentation"]
    return (BEAM_PRESENTATION_TEXT.get(p["verdict"], p["verdict"])
            + ((" Reasons: " + " ".join(p["reasons"])) if p["reasons"] else "") + " | " + block["label"])


def beam_notes_text(block: dict) -> str:
    estimate, beam = block["estimate"], block["beam"]
    parts = [f"EI / mu from {estimate['fit_count']} FIT record(s), closed form. Per record: "
             + ", ".join(f"{r['record']}: {r['relative_to_estimate']:+.2%}" for r in estimate["per_record"]) + "."]
    if beam.get("clamped_length_mm") is not None:
        parts.append(f"Total length {beam['free_length_mm'] + beam['clamped_length_mm']:g} mm = free "
                     f"{beam['free_length_mm']:g} + clamped {beam['clamped_length_mm']:g} mm.")
    if block.get("shapes"):
        parts += block["shapes"]["notes"]
    return " ".join(parts)


def beam_summary_text(block: dict, saved_from: str = "") -> str:
    """The readable record of a beam estimation. A rendering of the block; nothing is calculated for it."""
    s, beam = block["source"], block["beam"]
    categories = dict(beam.get("categories") or ())
    lines = ["RESEARCH SUMMARY - cantilever beam: measured modes against the analytical Euler-Bernoulli solution", "=" * 78,
             block["label"], ""]
    if saved_from:
        lines += [f"Rendered from the saved file {saved_from}; every number was recomputed from its saved inputs.", ""]
    lines += [f"Modal file: {s.get('experimental_file', '')}, SHA-256 {s.get('experimental_sha256', '')}; modal set "
              f"{s.get('modal_set_title', '')}.",
              "Entered: " + "; ".join(f"{caption} {beam[key + '_mm' if key != 'mass' else 'mass_g']:g} ({categories.get(key, '')})"
                                      for key, caption in BEAM_FIELDS
                                      if beam.get(key + "_mm" if key != "mass" else "mass_g") is not None) + ".",
              f"Source of these values: {beam.get('inputs_source', '')}" + (f" Note: {beam['note']}" if beam.get("note") else ""),
              "Status: " + beam_presentation_text(block), "Notes: " + beam_notes_text(block), ""]
    sections = [("Quantities", BEAM_QUANTITY_HEADERS, beam_quantity_rows(block)),
                ("Frequencies: FIT and HOLDOUT", BEAM_FREQUENCY_HEADERS, beam_frequency_rows(block)),
                ("Sensitivity to the entered inputs (exact exponents at fixed measured frequencies)", BEAM_SENSITIVITY_HEADERS,
                 beam_sensitivity_rows(block)),
                ("Values at the ends of the stated ranges (one input at a time; not a confidence interval)", BEAM_RANGE_HEADERS,
                 beam_range_rows(block)),
                ("Separate statements", ("Statement", "Verdict", "Basis"), tuple(tuple(row) for row in block["statements"]))]
    if block.get("shapes"):
        sections[2:2] = [("Shape check: MAC of the records with the analytical bending shapes (not an identity)",
                          beam_mac_headers(block), beam_mac_rows(block)),
                         ("Shape check by record", BEAM_SHAPE_HEADERS, beam_shape_rows(block))]
    for title, headers, rows in sections:
        lines += [title, "-" * len(title)] + (_text_table(headers, rows) if rows else ["(none)"]) + [""]
    lines += ["This summary is a research record. It releases no material property and changes no production status."]
    return "\n".join(lines) + "\n"


def write_beam(block: dict, path, protected=(), overwrite=()) -> tuple:
    """(the JSON file, the readable text beside it)."""
    return rft.write_pair(bae.export_document(block), beam_summary_text(block), path, protected, overwrite)


def open_beam(path) -> dict:
    """The block of a saved beam estimation, recomputed from its saved inputs and test-rendered. Only this file is read."""
    block = bae.block_from_export(rft.read_export(path))
    try:
        beam_summary_text(block)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
        raise rft.TuningRefused(f"The file is damaged and cannot be shown ({type(error).__name__}: {error}).") from None
    return block


def is_beam_export(path) -> bool:
    try:
        return rft.read_export(path).get("schema") == bae.SCHEMA
    except (rft.TuningRefused, OSError, ValueError, AttributeError):
        return False


# ================================================================================================ ISOTROPIC-PLATE-ESTIMATION-01

ISO_TITLE = "Isotropic plate: E and nu (Ex = Ey = E, G = E / (2 (1 + nu)))"
ISO_NOTE = ("Estimates Young's modulus of an ISOTROPIC plate from the same file, plate, roles and ranks as above, with the "
            "Kirchhoff-Ritz model. No modulus is entered. nu is either the value entered above, declared and held, or it is "
            "looked for on a bounded profile over the whole admissible range; then the nu entered above is only the "
            "REFERENCE nu at which the ranks of section 2 name the Ritz modes. A unique nu is reported only when the FIT "
            "records resolve it. With a point-coordinate document and its statements the shapes are compared as a "
            "diagnostic; they never enter the estimate. Fix the correspondence, then estimate.")
ISO_MODE_CHOICES = ((sip.NU_FIXED, "nu declared and held"), (sip.NU_ESTIMATED, "Estimate nu on a profile"))
ISO_RUN = "Estimate isotropic plate..."
ISO_FILTER = "Isotropic plate estimation (*.json)"
ISO_PRESENTATION_TEXT = {
    sip.CONDITIONAL_ESTIMATE: "CONDITIONAL ISOTROPIC RESEARCH ESTIMATE — of an ideal isotropic Kirchhoff plate; not a material "
                              "property.",
    sip.DIAGNOSTIC_ONLY: "DIAGNOSTIC ONLY — not a supported estimate.",
}
ISO_QUANTITY_HEADERS = ("Quantity", "Value", "Category", "Note")
ISO_FREQUENCY_HEADERS = ("EXP record", "Role", "Ritz rank at the reference nu", "Rank of that branch at the estimate",
                         "EXP (Hz)", "Ritz (Hz)", "Error (model / EXP - 1)", "Branch")
ISO_MINIMA_HEADERS = ("Minimum of the profile", "nu", "E (MPa)", "G (MPa)", "D (N m)", "FIT RMS (ln f)", "HOLDOUT RMS (ln f)",
                      "Kind")
ISO_PROFILE_HEADERS = ("nu", "E (MPa)", "D (N m)", "FIT RMS (ln f)", "HOLDOUT RMS (ln f)", "Branches not followed")
ISO_SENSITIVITY_HEADERS = ("Input", "d ln E / d ln input", "d ln D / d ln input", "d ln density / d ln input", "How")


def run_isotropic(pset: spe.PlateModalSet, plate: rre.Plate, observations, mode: str, nu: float, degree: int,
                  mapping: Optional[spe.PointMapping], statement: Optional[spe.MappingStatement],
                  cancel: threading.Event, progress) -> Optional[dict]:
    """``standalone_isotropic_plate.run_estimation`` once the files are confirmed to be the files that were read."""
    _standalone_unchanged(pset)
    changed = mapping_changed(mapping)
    if changed:
        raise ReadFailed(f"Not started: {changed} after it was read. Choose the document again.")
    return sip.run_estimation(pset, plate, observations, mode, nu, degree, mapping, statement, cancel, progress)


def isotropic_confirmation_text(pset: spe.PlateModalSet, plate: rre.Plate, observations, mode: str, degree: int,
                                shapes: bool) -> str:
    categories = dict(zip(rre.INPUT_NAMES, plate.categories))
    lowest = min(observations, key=lambda o: (o.hz, o.record))
    lines = ["Run ONE research estimation of an ISOTROPIC Kirchhoff-Ritz plate?", "",
             f"Modal file: {pset.source.get('experimental_file', '')}, SHA-256 "
             f"{str(pset.source.get('experimental_sha256', ''))[:16]}…, {pset.source.get('modal_set_title', '')}",
             "FE model: none. Material properties: none entered or assumed. Ex = Ey = E and G = E / (2 (1 + nu)).",
             (f"nu = {plate.nu12:g} is DECLARED AND HELD ({categories['nu12']}); E is the modulus that goes with it."
              if mode == sip.NU_FIXED else
              f"nu is ESTIMATED on a profile from {sip.NU_LOW:g} to {sip.NU_HIGH:g}; nu = {plate.nu12:g} is only the "
              "reference at which the ranks below name the Ritz modes. No unique nu is reported unless the FIT records "
              "resolve it."),
             "E follows in closed form at every nu (every frequency goes as sqrt(E)). No MAC enters the estimate.", "",
             "Fixed correspondence (the Ritz mode of this rank at the reference nu, followed by Ritz shape over nu):"]
    for o in sorted(observations, key=lambda item: item.record):
        lines.append(f"  record {o.record} ({o.hz:.4f} Hz): {o.role}" + ("" if o.role == rft.EXCLUDED else
                                                                         f", Ritz rank {o.surrogate_rank}"))
    lines.append(f"Lowest measured record {lowest.record}: {lowest.role}"
                 + (" BY YOUR CHOICE (the program does not drop it)." if lowest.role == rft.EXCLUDED else "."))
    lines += ["Shapes: " + ("compared at the documented points as a diagnostic (the mapping is declared, not verified)."
                            if shapes else "not compared: the ranks are an UNVERIFIED frequency-rank hypothesis."), "",
              f"Fixed inputs: length {plate.length_mm:g} mm ({categories['length']}), width {plate.width_mm:g} mm "
              f"({categories['width']}), thickness {plate.thickness_mm:g} mm ({categories['thickness']}), mass "
              f"{plate.mass_g:g} g ({categories['mass']}).", f"Source of these values: {plate.inputs_source}",
              f"Ritz basis degree {degree}.", "", "Model assumptions:"] + [f"  - {text}" for text in sip.ASSUMPTIONS]
    lines += ["", "Research only: a conditional estimate of an ideal isotropic plate. It is not a material property, it "
                  "changes no production status, and this confirmation is not a scientific approval of any value."]
    return "\n".join(lines)


def isotropic_presentation_text(block: dict) -> str:
    p = block["presentation"]
    return (ISO_PRESENTATION_TEXT.get(p["verdict"], p["verdict"]) + " nu: " + block["nu_resolution"]["verdict"] + "."
            + ((" Reasons: " + " ".join(p["reasons"])) if p["reasons"] else "") + " " + " ".join(p.get("conditions") or ())
            + " | " + block["label"])


def _iso_number(row: dict) -> str:
    unit = row.get("unit", "")
    if row["value"] is None:  # one range per separate region of nu; never one range over the gaps
        form = "{:.3f}" if row["quantity"] == "nu" else "{:.0f}" if unit == "MPa" else "{:.5g}"

        def spans(ranges, scale: float = 1.0, form: str = form) -> str:
            return " or ".join(form.format(low / scale) + ("" if low == high else " to " + form.format(high / scale))
                               for low, high in ranges)

        if not row["regions"]:
            return ("NOT RESOLVED: no supported range" + (f" (FIT branch not followed, not evidence: "
                                                          f"{spans(row['unsupported'])} {unit}".rstrip() + ")"
                                                          if row["unsupported"] else ""))
        text = spans(row["regions"])
        if row["quantity"] == "nu":
            return f"NOT RESOLVED: {text} not told apart"
        return f"{text} {unit}" + (f" ({spans(row['regions'], 1000.0, '{:.3f}')} GPa)" if unit == "MPa" else "")
    value = row["value"]
    if row["quantity"] == "nu":
        return f"{value:.4f}"
    if unit == "MPa":
        return f"{value:.1f} MPa ({value / 1000.0:.4f} GPa)"
    return f"{value:.5g} {unit}"


def isotropic_quantity_rows(block: dict) -> tuple:
    names = {"nu": "nu (Poisson ratio)", "E": "E (Young's modulus)", "G": "G (shear modulus)", "D": "D (flexural rigidity)",
             "density": "Density"}
    diagnostic = block["presentation"]["verdict"] == sip.DIAGNOSTIC_ONLY
    return tuple((names[r["quantity"]], _iso_number(r),
                  r["status"] + (", DIAGNOSTIC ONLY" if diagnostic and r["status"] == rre.ESTIMATE else ""), r["note"])
                 for r in block["quantities"])


def isotropic_frequency_rows(block: dict) -> tuple:
    return tuple((str(r["record"]), r["role"], "—" if r["rank"] is None else str(r["rank"]),
                  "—" if r["rank_now"] is None else str(r["rank_now"]), f"{r['exp_hz']:.4f}",
                  "—" if r["model_hz"] is None else f"{r['model_hz']:.4f}",
                  "—" if r["relative"] is None else f"{round(r['relative'], 6) + 0.0:+.2%}",
                  "—" if r["branch"] is None else f"{r['branch']} (lowest step MAC {r['lowest_step_mac']:.3f})")
                 for r in block["rows"])


def isotropic_minima_rows(block: dict) -> tuple:
    rows = []
    for number, m in enumerate(block["minima"], start=1):
        kind = ("BOUNDARY SOLUTION at the " + m["boundary"].lower() + " end of the range" if m.get("boundary") else
                "declared nu" if block["nu_mode"] == sip.NU_FIXED else
                "lowest minimum" if number == 1 else "competing minimum; not chosen")
        if m.get("lost_fit_records"):
            kind += "; FIT branch not followed"
        rows.append((str(number), f"{m['nu']:.4f}", f"{m['E']:.1f}", f"{m['G']:.1f}", f"{m['D']:.5g}", _rms(m["fit_rms_ln"]),
                     _rms(m["holdout_rms_ln"]) if m.get("holdout_rms_ln") is not None else "no HOLDOUT record", kind))
    return tuple(rows)


def isotropic_profile_rows(block: dict, every: int = 5) -> tuple:
    """The profile, thinned for reading (every ``every``-th point of the grid and both ends); the file holds every point."""
    points = block["profile"]
    kept = [p for i, p in enumerate(points) if i % every == 0 or i == len(points) - 1]
    return tuple((f"{p['nu']:.2f}", f"{p['E']:.1f}", f"{p['D']:.5g}", _rms(p["fit_rms_ln"]),
                  _rms(p["holdout_rms_ln"]) if p.get("holdout_rms_ln") is not None else "—",
                  ", ".join(f"rank {rank}" for rank in p["lost_branches"]) or "none") for p in kept)


def isotropic_sensitivity_rows(block: dict) -> tuple:
    """ISOTROPIC-PLATE-SENSITIVITY-FIX-01: an input whose FIT branches were not recognised or followed on the changed
    plate is NOT_ASSESSED with its reason; a lost HOLDOUT branch and a moved reference rank are said with the number."""
    rows = []
    for r in block["sensitivity"]:
        if r.get("status", sip.ASSESSED) != sip.ASSESSED or r["E"] is None:
            rows.append((r["input"], "NOT_ASSESSED", "NOT_ASSESSED", f"{r['density']:+.3f}",
                         "NOT_ASSESSED: " + (r.get("reason") or "no value") + " No number is given in its place."))
            continue
        how = r["method"]
        if r.get("reference_ranks_moved"):
            how += ("; the order of the reference modes changed with this input and the branches were recognised by shape, "
                    "not by rank (" + "; ".join(
                        f"x {factor}: " + ", ".join(f"record {record} rank {old} -> {new}" for record, (old, new) in moved.items())
                        for factor, moved in r["reference_ranks_moved"].items()) + ")")
        if r.get("holdout_flags"):
            how += ". HOLDOUT FLAG: " + " | ".join(r["holdout_flags"])
        rows.append((r["input"], f"{r['E']:+.3f}", f"{r['D']:+.3f}", f"{r['density']:+.3f}", how))
    return tuple(rows)


def isotropic_notes_text(block: dict) -> str:
    resolved, rank = block["nu_resolution"], block.get("identifiability")
    parts = []
    if resolved.get("interval"):
        span = resolved["interval"]
        regions = span["regions"]
        texts = [f"nu from {r['nu'][0]:.3f} to {r['nu'][1]:.3f} (E {r['E'][0]:.0f} to {r['E'][1]:.0f} MPa, D {r['D'][0]:.5g} "
                 f"to {r['D'][1]:.5g} N m)" for r in regions]
        parts.append(f"At the diagnostic level ({span['level_fit_rms_ln']:.1%} FIT RMS) " + (
            "no sampled nu is supported" if not regions else "the FIT records do not tell apart " + texts[0]
            if len(regions) == 1 else f"the FIT records support {len(regions)} separate regions, not one range: "
            + "; ".join(texts)) + ". This is not a confidence interval. " + span["sampling"])
    if rank and rank.get("statistical_sd") and resolved["verdict"] == sip.NU_NOT_RESOLVED:
        parts.append("Statistical SD: not given, nu is not resolved.")
    elif rank and rank.get("statistical_sd"):
        parts.append(f"Statistical SD (conditional on the model and the correspondence): nu ±{rank['statistical_sd']['nu']:.4f}, "
                     f"E ±{math.exp(rank['statistical_sd']['ln_E']) - 1.0:.2%}.")
    if rank:
        parts.append(rank["note"])
    parts.append(block["correspondence"]["statement"])
    parts.append(f"{block['solves']} Ritz solves.")
    return " ".join(parts)


def isotropic_profile_plot(block: dict, width: int = 900, height: int = 340, scale: float = 1.0) -> Optional[bytes]:
    """FIT and HOLDOUT residual RMS over nu, with every minimum marked, the points with a lost FIT branch shaded and the
    separate supported regions as bars on the axis. A drawing of the saved profile."""
    points = block["profile"]
    if len(points) < 2:
        return None
    figure = Figure(figsize=(width / DPI, height / DPI), dpi=DPI * scale, layout="constrained", facecolor="#ffffff")
    axis = figure.add_subplot(111)
    nu = [p["nu"] for p in points]
    axis.plot(nu, [100.0 * p["fit_rms_ln"] for p in points], color="#2563eb", linewidth=2.0, label="FIT")
    if points[0].get("holdout_rms_ln") is not None:
        axis.plot(nu, [100.0 * p["holdout_rms_ln"] for p in points], color="#9aa5b1", linewidth=2.0, label="HOLDOUT (not fitted)")
    half = (nu[-1] - nu[0]) / max(len(nu) - 1, 1) / 2.0
    lost = [p["nu"] for p in points if p["lost_fit_records"]]
    for k, place in enumerate(lost):
        axis.axvspan(place - half, place + half, color="#e4e7eb", linewidth=0,
                     label=None if k else "FIT branch not followed: not evidence")
    for k, region in enumerate((block["nu_resolution"].get("interval") or {}).get("regions") or []):
        axis.plot(region["nu"], [0.0, 0.0], color="#0f766e", linewidth=6.0, solid_capstyle="butt", clip_on=False, zorder=4,
                  marker="|", markersize=10, label=None if k else "supported at the diagnostic level, by region")
    axis.axhline(100.0 * rft.MISFIT_RMS, color="#3e4c59", linewidth=1.0, linestyle="--")
    axis.annotate("diagnostic level", (nu[0], 100.0 * rft.MISFIT_RMS), xytext=(4, 4), textcoords="offset points", fontsize=9,
                  color="#52606d")
    for number, m in enumerate(block["minima"], start=1):
        axis.plot([m["nu"]], [100.0 * m["fit_rms_ln"]], marker="o", markersize=8, color="#1f2933" if number == 1 else "#ffffff",
                  markeredgecolor="#1f2933", linestyle="none")
        axis.annotate(f"{number}", (m["nu"], 100.0 * m["fit_rms_ln"]), xytext=(0, 9), textcoords="offset points", ha="center",
                      fontsize=9, color="#3e4c59")
    axis.set_xlabel("nu (the whole range of the profile)", fontsize=10, color="#52606d")
    axis.set_ylabel("Residual RMS, % (ln f)", fontsize=10, color="#52606d")
    axis.set_title("Profile over nu: E is in closed form at every point; minima are numbered", fontsize=11, loc="left",
                   color="#3e4c59")
    axis.set_ylim(bottom=0.0)
    axis.grid(True, axis="y", color="#e4e7eb")
    axis.set_axisbelow(True)
    for side in ("top", "right"):
        axis.spines[side].set_visible(False)
    axis.legend(fontsize=9, frameon=False)
    FigureCanvasAgg(figure)
    out = io.BytesIO()
    figure.savefig(out, format="png", dpi=figure.dpi)
    return out.getvalue()


def isotropic_summary_text(block: dict, saved_from: str = "") -> str:
    """The readable record of an isotropic plate estimation. A rendering of the block; nothing is calculated for it."""
    s, plate = block["source"], block["plate"]
    lines = ["RESEARCH SUMMARY - standalone isotropic plate: measured frequencies against a Kirchhoff-Ritz plate", "=" * 78,
             block["label"], ""]
    if saved_from:
        lines += [f"Rendered from the saved file {saved_from}. Its profile is shown as saved; the resolution of nu, the "
                  "reported quantities and the status were computed again from it.", ""]
    lines += [f"Modal file: {s.get('experimental_file', '')}, SHA-256 {s.get('experimental_sha256', '')}; modal set "
              f"{s.get('modal_set_title', '')}.",
              f"Entered plate: {plate['length_mm']:g} x {plate['width_mm']:g} x {plate['thickness_mm']:g} mm, mass "
              f"{plate['mass_g']:g} g; source: {plate.get('inputs_source', '')}.",
              ("nu declared and held: " if block["nu_mode"] == sip.NU_FIXED else "nu estimated; reference nu: ")
              + f"{block['reference_nu']:g}.", "Status: " + isotropic_presentation_text(block),
              "Notes: " + isotropic_notes_text(block), ""]
    sections = [("Quantities", ISO_QUANTITY_HEADERS, isotropic_quantity_rows(block)),
                ("Minima of the profile (competing and boundary solutions are listed; none is chosen beyond the lowest)",
                 ISO_MINIMA_HEADERS, isotropic_minima_rows(block)),
                ("Frequencies: FIT and HOLDOUT", ISO_FREQUENCY_HEADERS, isotropic_frequency_rows(block)),
                ("Profile over nu (thinned)", ISO_PROFILE_HEADERS, isotropic_profile_rows(block)),
                ("Dimensional sensitivity at the estimated or declared nu, held", ISO_SENSITIVITY_HEADERS,
                 isotropic_sensitivity_rows(block)),
                ("Separate statements", ("Statement", "Verdict", "Basis"), tuple(tuple(row) for row in block["statements"]))]
    if block.get("shapes"):
        sections.insert(3, ("Measured against Ritz shapes at the reference nu and at the estimate (MAC; not an identity)",
                            MAC_CHANGE_HEADERS, mac_change_rows(block["shapes"])))
    for title, headers, rows in sections:
        lines += [title, "-" * len(title)] + (_text_table(headers, rows) if rows else ["(none)"]) + [""]
    lines += ["This summary is a research record. It releases no material property and changes no production status."]
    return "\n".join(lines) + "\n"


# ================================================================================================ GUI-PREVIEW-R2: the solutions side by side

def comparison_subject(block: dict, result: Optional[rft.TuningResult] = None) -> tuple:
    """(form, plate, solutions, observations, degree) of a shown standalone result of any of the three estimations, for
    ``standalone_plate_estimation.compare_solutions``: every listed minimum with its own number. The fixed ranks stand in
    ``ranks``; a tracked result gets the ranks of its followed branches in ``run_comparison``."""
    if block.get("schema") == sip.SCHEMA or block.get("schema") == onp.SCHEMA:
        nu12 = block.get("schema") == onp.SCHEMA
        plate = onp.plate_from_inputs(block["plate"]) if nu12 else rre.plate_from_document(block["plate"])
        hz = {int(record): float(value) for record, value in block.get("records", ())}
        observations = tuple(rft.Observation(int(a[0]), float(a[3]) if nu12 else hz[int(a[0])], a[1],
                                             0 if a[2] is None else int(a[2])) for a in block["assignments"])
        solutions = [{"number": k, "values": ({"E": m["E"], "G12": m["G12"], "nu12": m["nu"]} if nu12 else
                                              {"E": m["E"], "nu": m["nu"]}),
                      "ranks": {int(record): int(rank) for record, rank in m["rank_now"].items()}}
                     for k, m in enumerate(block["minima"], start=1)]
        form = "E_G12_NU12" if nu12 else "ISOTROPIC_NU_HELD" if block["nu_mode"] == sip.NU_FIXED else "ISOTROPIC"
        return form, plate, solutions, observations, int((block["request"] if nu12 else block)["degree"])
    plate, tied = rre.plate_from_document(block["plate"]), "E" in result.parameter_names
    observations = tuple(rft.Observation(int(o["record"]), float(o["hz"]), o["role"], int(o["surrogate_rank"] or 0))
                         for o in result.request["observations"])
    ranks = {o.record: o.surrogate_rank for o in observations if o.role != rft.EXCLUDED}
    solutions = [{"number": int(m["minimum"]), "values": {
                     **({"E": m["E1"]} if tied else {"E1": m["E1"], "E2": m["E2"]}), "G12": m["G12"],
                     "nu12": rft.minimum_nu(m, plate.nu12)},  # of this solution's own direction 1
                  "turned": rft.is_turned(m, plate.nu12), "ranks": dict(ranks)} for m in block["minima"]]
    return "E_G12" if tied else "E1_E2_G12", plate, solutions, observations, int(result.request["ritz_degree"])


def run_comparison(pset: spe.PlateModalSet, block: dict, result: Optional[rft.TuningResult], mapping, statement,
                   request: Optional[rft.TuningRequest], review: Optional[dict], tracking: Optional[tuple], cancel, progress):
    """The comparison of the solutions of ``block``, once the files are confirmed to be the files that were read."""
    _standalone_unchanged(pset)
    changed = mapping_changed(mapping)
    if changed:
        raise ReadFailed(f"Not compared: {changed} after it was read. Choose the document again.")
    form, plate, solutions, observations, degree = comparison_subject(block, result)
    if tracking is not None and request is not None:
        for solution, ranks in zip(solutions, spe.solution_ranks(pset, plate, request, block["minima"], review, tracking)):
            solution["ranks"] = ranks
    return spe.compare_solutions(pset, plate, form, solutions, observations, degree, mapping, statement, cancel, progress)


def saved_comparison(document: dict, block: dict, result: Optional[rft.TuningResult] = None) -> Optional[dict]:
    """The comparison an export holds, checked against its own result; None when it has none (an earlier export)."""
    part = document.get(spe.COMPARISON_KEY)
    return None if part is None else spe.comparison_from_document(part, comparison_subject(block, result)[2])


MODE_COUNT_KEY, BASIS_KEY = "mode_count_stability", "ritz_basis_checks"


def thickness_extras(profile, entered_mm: Optional[float], counts: Optional[dict], basis: Optional[dict] = None) -> dict:
    """What an export keeps beside a result: the thickness measurements of a variable-thickness result, the mode-count check and the
    basis checks."""
    extras = {} if profile is None else {td.EXPORT_KEY: td.document(profile, entered_mm)}
    if basis:
        extras[BASIS_KEY] = {str(number): part for number, part in basis.items()}
    return extras if counts is None else {**extras, MODE_COUNT_KEY: counts}


def saved_extras(document, block: dict) -> tuple:
    """(thickness profile or None, mode-count check or None) of an export; the profile must be the one of the result."""
    document = _read(document)
    plate = (onp.plate_from_inputs if block.get("schema") == onp.SCHEMA else rre.plate_from_document)(block["plate"])
    counts = document.get(MODE_COUNT_KEY)
    return td.profile_of_export(document, plate), None if counts is None else mcs.from_document(rft.restore_record_keys(counts))


def saved_basis(document) -> dict:
    """{solution number: its basis check} of an export; {} when it has none."""
    try:
        found = {int(k): dict(v, rows=[dict(r) for r in v["rows"]]) for k, v in (_read(document).get(BASIS_KEY) or {}).items()}
        for part in found.values():
            for row in part["rows"]:
                if row["link"] not in ts.mc.STATUSES or not math.isfinite(float(row["hz"])) or (row["change"] is None) != (
                        row["finer_hz"] is None) or row["change"] is not None and not math.isfinite(float(row["change"])):
                    raise ValueError("a row is not admissible")
            str(part["note"]), [int(v) for v in part["degrees"]], part["largest_change"]
        return found
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        raise rft.TuningRefused(f"The saved basis check is damaged ({error}).") from None


def live_basis_check(block: dict, result: Optional[rft.TuningResult], comparison: Optional[dict], number: int, cancel, tell) -> Optional[dict]:
    """The basis check of one solution of a shown result; of a tracked one with the modes its branches have there, which its
    comparison of the solutions holds."""
    _form, plate, solutions, observations, degree = comparison_subject(block, result)
    item = next(s for s in solutions if s["number"] == number)
    ranks = item["ranks"]
    if spe.is_tracked(block):
        own = next((s for s in (comparison or {}).get("solutions", ()) if s["number"] == number), None)
        if own is None:
            raise rft.TuningRefused("Compare the solutions first: the modes this solution follows are not known without it.")
        ranks = {r["record"]: r["rank"] for r in own["rows"]}
    used = {o.record for o in observations if o.role != rft.EXCLUDED}
    return ts.basis_check(plate, item["values"], {r: k for r, k in ranks.items() if r in used and k is not None}, degree, cancel, tell)


def is_thickness_study(path) -> bool:
    try:
        return rft.read_export(path).get("schema") == ts.SCHEMA
    except rft.TuningRefused:
        return False


def study_export_part(study: dict, method: str) -> dict:
    """The ordinary export of one result of a study, with the further checks the page made for it."""
    payload, extras = study["results"][method], study["extras"].get(method) or {}
    if study["form"] == ts.FIXED_FORM:
        block = payload[1] if extras.get("uncertainty") is None else dict(payload[1], uncertainty=extras["uncertainty"])
        part = spe.export_document(payload[0], block, extras.get("stability"))
    else:
        part = nu_export_document(payload, study["nu_source"]) if study["form"] == ts.NU_FORM else sip.export_document(payload)
    return part if extras.get("mode_counts") is None else {**part, MODE_COUNT_KEY: extras["mode_counts"]}


def study_open_part(form: str, part: dict) -> tuple:
    """(payload, comparison, extras) of one result of a saved study, by the ordinary checks of its kind."""
    extras, result = {}, None
    if form == ts.FIXED_FORM:
        result, extras["stability"], block, _sources = open_saved_fe(part)
        if block is None or not is_standalone(block):
            raise rft.TuningRefused("The thickness comparison holds a result of another kind; it is not opened.")
        extras["uncertainty"], payload = block.get("uncertainty"), (result, block)
    elif form == ts.NU_FORM:
        block, extras["nu_source"] = open_nu(part)
        payload = block
    else:
        block = payload = open_isotropic(part)
    counts = part.get(MODE_COUNT_KEY)
    extras["mode_counts"] = None if counts is None else mcs.from_document(rft.restore_record_keys(counts))
    return payload, saved_comparison(part, block, result), extras


def open_study(path) -> dict:
    study = ts.study_from_document(_read(path), study_open_part)
    if study["form"] == ts.NU_FORM:
        study["nu_source"] = study["extras"][ts.UNIFORM]["nu_source"]
    return study


def with_comparison(document: dict, comparison: Optional[dict]) -> dict:
    return document if comparison is None else dict(document, **{spe.COMPARISON_KEY: comparison})


def write_isotropic(block: dict, path, protected=(), overwrite=(), comparison: Optional[dict] = None,
                    extras: Optional[dict] = None) -> tuple:
    return rft.write_pair({**with_comparison(sip.export_document(block), comparison), **(extras or {})}, isotropic_summary_text(block), path, protected, overwrite)


def open_isotropic(path) -> dict:
    """The block of a saved isotropic estimation, checked, completed from its saved profile and test-rendered."""
    block = sip.block_from_export(_read(path))
    try:
        isotropic_summary_text(block), isotropic_profile_plot(block, 400, 200)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
        raise rft.TuningRefused(f"The file is damaged and cannot be shown ({type(error).__name__}: {error}).") from None
    return block


# ================================================================================================ ABM-SOLID-5: solid mode

SOLID_TITLE = "Solid offline FE — research"
SOLID_INTRO = ("This INP is a solid C3D8I model, which the Kirchhoff-Ritz tuning above does not read. Here its modal "
               "frequencies can be calculated offline, ONCE per confirmed request, at the INP's own material values, with "
               "the program's reference C3D8I element in a supervised background process. No Abaqus, no fitting, no "
               "parameter change.")
SOLID_LIMITS = ("Limits: the reference element follows published incompatible-mode theory (9 Wilson-Taylor modes); its "
                "equivalence to Abaqus C3D8I is NOT VERIFIED. One part, one instance, one material, one orientation, no "
                "boundary conditions (free-free). The result is a numerical forward result, not material properties and "
                "not a comparison with the experiment.")
SOLID_FE_FE_NOTE = ("FE-to-FE only, PROVISIONAL: offline FE against the Abaqus .dat beside the INP, paired by index after "
                    "the six lowest (rigid-body) modes. The .dat's provenance is UNVERIFIED: equal element and node counts "
                    "and total mass are consistency checks only and do not prove that the .dat was computed with this "
                    "INP's material constants or FE model. This says nothing about the experiment; experimental mode "
                    "shapes are compared on the Analyze and MAC / Points pages.")
SOLID_FREQUENCY_HEADERS = ("Elastic mode", "Offline FE (Hz)", "Abaqus .dat (Hz, PROVISIONAL)",
                           "Difference (Hz, PROVISIONAL)", "Difference (%, PROVISIONAL)")
SOLID_REFERENCE_PROVENANCE = "UNVERIFIED"  # nothing in the .dat ties it to this INP's material constants


@dataclass(frozen=True)
class SolidReference:
    dat_path: str
    consistent: bool         # mesh counts, mass and eigen table pass: a consistency diagnostic, never proof of identity
    checks: tuple            # (check, value, PASS/FAIL)
    elastic_hz: tuple        # .dat rows above the six lowest, as written
    rigid_marked: tuple      # modes Abaqus itself marked with '*'
    note: str
    provenance: str = SOLID_REFERENCE_PROVENANCE


@dataclass(frozen=True)
class SolidSummary:
    inp_path: str
    sha256: str
    element_count: int
    node_count: int
    dof_count: int
    instance: Optional[str]
    material_name: str
    material: dict
    density: float
    axes: tuple
    orientation: Optional[str]
    requested_eigenvalues: Optional[int]
    volume_mm3: float
    formulation: str
    abaqus_equivalence: str
    preflight: dict
    reference: Optional[SolidReference]


def _printed_resolution(text: str) -> float:
    """Half a unit in the last printed digit of an Abaqus number such as 1.1836072E-04."""
    mantissa, _, exponent = text.upper().partition("E")
    decimals = len(mantissa.split(".")[1]) if "." in mantissa else 0
    return 0.5 * 10.0 ** (int(exponent or 0) - decimals)


def read_solid_reference(dat_path, element_count: int, node_count: int, mass_t: float) -> SolidReference:
    """The .dat eigenvalue table, shown (as PROVISIONAL) only when its problem size and total mass match this INP's mesh
    and density. These are consistency diagnostics, not proof of model identity: the .dat does not echo the material
    constants, so its provenance stays UNVERIFIED."""
    import re

    text = Path(dat_path).read_text(encoding="latin-1", errors="replace")
    checks = []

    def number(pattern):
        found = re.search(pattern, text)
        return found.group(1) if found else None

    elements = number(r"NUMBER OF ELEMENTS IS\s+(\d+)")
    nodes = number(r"NUMBER OF NODES DEFINED BY THE USER\s+(\d+)")
    mass = number(r"TOTAL MASS OF MODEL\s+(\S+)")
    checks.append(("Elements in the .dat", elements or "not found", "PASS" if elements and int(elements) == element_count else "FAIL"))
    checks.append(("User nodes in the .dat", nodes or "not found", "PASS" if nodes and int(nodes) == node_count else "FAIL"))
    if mass:
        tolerance = _printed_resolution(mass) + 1e-12 * abs(mass_t)
        same = abs(float(mass) - mass_t) <= tolerance
        checks.append(("Total mass in the .dat", f"{mass} t (INP density × volume {mass_t:.7E} t, printed precision)",
                       "PASS" if same else "FAIL"))
    else:
        checks.append(("Total mass in the .dat", "not found", "FAIL"))
    start = text.find("E I G E N V A L U E    O U T P U T")
    rows = []
    if start >= 0:
        for line in text[start:].splitlines()[1:]:
            found = re.match(r"\s+(\d+)(\*?)\s+(\S+)\s+(\S+)\s+(\S+)", line)
            if found:
                rows.append((int(found.group(1)), found.group(2) == "*", float(found.group(5))))
            elif rows and not line.strip():
                break
    checks.append(("Eigenvalue rows in the .dat", str(len(rows)), "PASS" if len(rows) > 6 else "FAIL"))
    consistent = all(c[2] == "PASS" for c in checks)
    note = ("PROVISIONAL: mesh size and total mass are consistent with this INP, but that does not prove the same "
            "material or FE model; the .dat does not echo the material constants. Differences are shown as PROVISIONAL."
            if consistent else "Not used: the .dat is not consistent with this INP's mesh or mass.")
    return SolidReference(str(dat_path), consistent, tuple(checks), tuple(r[2] for r in rows[6:]),
                          tuple(r[0] for r in rows if r[1]), note)


def check_solid(inp_path) -> SolidSummary:
    """Read-only: import with the solid importer, its preflight and memory decision, and a matching .dat if any."""
    from services import solid_c3d8i_forward as sf
    from services import solid_c3d8i_model as sm
    from services import solid_forward_runner as sfr

    try:
        model = sm.load_solid_inp(inp_path)
    except (OSError, sf.SolidElementError) as error:
        raise ReadFailed(f"Solid offline FE is not available for this INP: {error}") from error
    x = model.coordinates[model.connectivity]
    geometries, inverse = np.unique((x - x[:, :1, :]).reshape(len(x), 24), axis=0, return_inverse=True)
    volumes = np.array([sf.element_volume(g.reshape(8, 3)) for g in geometries])
    volume = float(np.sum(volumes[np.asarray(inverse).reshape(-1)]))
    try:
        info = sfr.preflight(sfr.ForwardRequest(str(inp_path), model.source_sha256))
    except sfr.RunnerRefused as error:
        raise ReadFailed(f"Solid offline FE is not available: {error}") from error
    dat = Path(inp_path).with_suffix(".dat")
    reference = (read_solid_reference(dat, len(model.element_labels), len(model.node_labels), model.density * volume)
                 if dat.is_file() else None)
    m = model.material
    return SolidSummary(str(inp_path), model.source_sha256, len(model.element_labels), len(model.node_labels),
                        model.dof_count, model.instance_name, model.material_name,
                        {k: getattr(m, k) for k in ("e1", "e2", "e3", "nu12", "nu13", "nu23", "g12", "g13", "g23")},
                        model.density, tuple(map(tuple, model.material_axes.tolist())), model.orientation_name,
                        model.requested_eigenvalues, volume, model.formulation, model.abaqus_equivalence, info, reference)


def _gib(value) -> str:
    return "—" if value is None else f"{value / 1024 ** 3:.2f} GiB"


def solid_identity_rows(s: SolidSummary) -> tuple:
    return (("INP", s.inp_path), ("SHA-256", s.sha256), ("Instance", s.instance or "none (flat input)"),
            ("Elements", f"{s.element_count} C3D8I"), ("Nodes", str(s.node_count)), ("Degrees of freedom", str(s.dof_count)),
            ("Volume", f"{s.volume_mm3:.6g} mm³"), ("Mass (INP density × volume)", f"{s.density * s.volume_mm3 * 1e6:.3f} g"),
            ("Element formulation", s.formulation), ("Abaqus element equivalence", s.abaqus_equivalence))


def solid_material_rows(s: SolidSummary) -> tuple:
    m = s.material
    axes = "global axes" if np.allclose(s.axes, np.eye(3)) else "; ".join(
        f"{n} = ({', '.join(f'{v:.4g}' for v in row)})" for n, row in zip(("1", "2", "3"), s.axes))
    return ((f"E1 (original, used)", f"{m['e1']:g} MPa"), ("E2 (original, used)", f"{m['e2']:g} MPa"),
            ("G12 (original, used)", f"{m['g12']:g} MPa"), ("E3 (fixed)", f"{m['e3']:g} MPa"), ("nu12 (fixed)", f"{m['nu12']:g}"),
            ("nu13 (fixed)", f"{m['nu13']:g}"), ("nu23 (fixed)", f"{m['nu23']:g}"), ("G13 (fixed)", f"{m['g13']:g} MPa"),
            ("G23 (fixed)", f"{m['g23']:g} MPa"), ("Density (fixed)", f"{s.density:g} t/mm³"),
            ("Material axes", f"{s.orientation or 'no orientation'}: {axes}"))


def solid_resource_text(s: SolidSummary) -> str:
    p = s.preflight
    text = (f"Estimated peak {_gib(p['peak_bytes_estimate'])} (factor estimate {_gib(p['factor_bytes_estimate'])}); "
            f"available now {_gib(p['available_memory_bytes'])}; supervised limit {_gib(p['job_memory_limit_bytes'])} for "
            f"all worker processes; {_gib(p['reserve_free_memory_bytes'])} kept free for the system.")
    if p["decision"] != "ALLOW":
        text += " NOT ALLOWED: " + " ".join(p["decision_reasons"])
    return text


def solid_reference_rows(s: SolidSummary) -> tuple:
    if s.reference is None:
        return (("Abaqus .dat beside the INP", "none: no FE-to-FE comparison"),)
    r = s.reference
    rows = [("Abaqus .dat", r.dat_path)] + [(f"{name} (consistency)", f"{value}  [{state}]")
                                            for name, value, state in r.checks]
    rows.append(("Modes Abaqus marked rigid (*)", ", ".join(map(str, r.rigid_marked)) or "none marked"))
    rows.append(("Provenance (same material and FE model)",
                 f"{r.provenance}: the .dat does not echo the material constants; consistency checks are not proof"))
    rows.append(("Use", r.note))
    return tuple(rows)


def solid_confirmation_text(s: SolidSummary) -> str:
    m = s.material
    return (f"Run ONE offline FE calculation of this model?\n\n{s.inp_path}\nSHA-256 {s.sha256}\n"
            f"{s.element_count} C3D8I elements, {s.dof_count} degrees of freedom.\n\n"
            f"Material exactly as in the INP, unchanged: E1 {m['e1']:g}, E2 {m['e2']:g}, G12 {m['g12']:g} MPa; "
            f"E3 {m['e3']:g}, G13 {m['g13']:g}, G23 {m['g23']:g} MPa; nu12 {m['nu12']:g}, nu13 {m['nu13']:g}, "
            f"nu23 {m['nu23']:g}; density {s.density:g} t/mm³.\n\n"
            f"Scope: 6 rigid-body + 14 elastic + 4 guard modes, once. No fitting, no repetition, no Abaqus. "
            f"{solid_resource_text(s)}")


def solid_frequency_rows(result: dict, s: Optional[SolidSummary]) -> tuple:
    # differences against a consistent .dat are PROVISIONAL (headers and note say so); an inconsistent .dat is not used
    ref = s.reference.elastic_hz if s is not None and s.reference is not None and s.reference.consistent else ()
    rows = []
    for index, hz in enumerate(result["frequencies_hz"]):
        if index < len(ref):
            diff = hz - ref[index]
            rows.append((str(index + 1), f"{hz:.4f}", f"{ref[index]:g}", f"{diff:+.4f}", f"{100 * diff / ref[index]:+.3f}"))
        else:
            rows.append((str(index + 1), f"{hz:.4f}", "—", "—", "—"))
    return tuple(rows)


def _supervision_rows(outcome) -> list:
    return [("Status", outcome.status), ("Message", outcome.message),
            ("Worker process", f"PID {outcome.worker_pid}, verified inside the supervision job" if outcome.worker_in_job
             else f"PID {outcome.worker_pid}: NOT verified"),
            ("Launcher process", f"PID {outcome.launcher_pid}"),
            ("Peak memory, all worker processes (measured by Windows)", _gib(outcome.peak_job_memory_bytes) + (
                " — LIMIT REACHED: this figure includes the allocation Windows refused" if outcome.memory_limit_reached
                else "")),
            ("Peak memory of the solver process (its own report)", _gib(outcome.peak_worker_commit_bytes)),
            ("Available memory before / lowest during the run", f"{_gib(outcome.available_memory_before_bytes)} / "
                                                                f"{_gib(outcome.min_available_memory_bytes)}"),
            ("Worker processes still running after the run", "—" if outcome.active_processes_after is None
             else str(outcome.active_processes_after)),
            ("Runtime", f"{outcome.runtime_seconds:.1f} s")]


def solid_diagnostic_rows(outcome) -> tuple:
    rows = _supervision_rows(outcome)
    r = outcome.result
    if r and "frequencies_hz" in r:
        rigid = r["rigid"]
        seconds = r["seconds"]
        rows += [("Stages", ", ".join(f"{k} {v:.1f} s" for k, v in seconds.items())),
                 ("Factorisation", f"{r['factor_nonzeros']:,} nonzeros"),
                 ("Shift", f"{r['shift']:.6g} ({r['shift_source']}); {r['operator_applications']} operator applications"),
                 ("Largest backward error", f"{r['max_backward_error']:.2e}"),
                 ("Mass orthogonality error", f"{r['mass_orthogonality_error']:.2e}"),
                 ("Rigid-body modes", f"{'passed' if rigid['passed'] else 'FAILED'}: C2E0 {rigid['c2e0']}, "
                                      f"f_rigid,max / f_elastic,1 = {rigid['ratio']:.3g}, smallest span cosine "
                                      f"{rigid['min_span_cosine']:.12f}, largest rigid content of an elastic mode "
                                      f"{rigid['max_rigid_content_of_elastic']:.2e}"),
                 ("First elastic mode", f"{r['frequencies_hz'][0]:.4f} Hz (kept: the six lowest are the verified rigid-body modes)"),
                 ("Guard modes above the window", ", ".join(f"{v:.3f}" for v in r["guard_frequencies_hz"]) + " Hz"),
                 ("Closest neighbouring pair", f"{100 * min(r['relative_spacing']):.2f} % relative spacing"),
                 ("Material used", ", ".join(f"{k} {v:g}" for k, v in r["material"].items()) + f", density {r['density']:g}"),
                 ("Element", f"{r['formulation']}; Abaqus equivalence {r['abaqus_equivalence']}")]
    elif r:
        rows.append(("Failure diagnostics", "; ".join(f"{k}: {v}" for k, v in r.items() if k != "all_eigenvalues")))
    return tuple(rows)


# ================================================================================================ ABM-SOLID-6: What-If

WHATIF_TITLE = "Manual What-If: E1, E2, G12 (research)"
WHATIF_INTRO = ("Optional: enter up to three combinations of E1, E2 and G12 (MPa) to calculate their frequencies with this "
                "model. Every other engineering constant, the density, geometry, orientation and the free-free condition "
                "stay as in the INP. Each point is solved once, in the order entered, in one supervised worker. No search, "
                "no fitting, no automatic E1/E2 orientation, no pairing with measured modes.")
WHATIF_NOTE = ("Frequencies are listed in ascending order for each point and compared by that order, not by mode shape: "
               "if two modes change places between points, the comparison of that row compares different modes. A "
               "smaller difference from measured frequencies does not prove a material property.")
WHATIF_FIELDS = ("E1", "E2", "G12")


def solid_material_constants(s: SolidSummary):
    """The INP's engineering constants rebuilt from the checked summary (validated again; nothing is re-read)."""
    from services import solid_c3d8i_forward as sf

    return sf.OrthotropicEngineeringConstants(**s.material)


def parse_whatif(material, texts) -> tuple:
    """(points, problems): ``texts`` holds one (E1, E2, G12) text triple per row. A blank row is skipped; any other row
    must be complete and admissible. ``problems`` maps the row number (1-based) to its messages."""
    from services import solid_forward_runner as sfr

    points, problems = [], {}
    for row, triple in enumerate(texts, 1):
        cells = [str(t).strip() for t in triple]
        if not any(cells):
            continue
        if not all(cells):
            problems[row] = ["Enter all of E1, E2 and G12, or leave the row empty."]
            continue
        found = sfr.point_problems(material, cells)
        if found:
            problems[row] = found
        else:
            points.append(tuple(float(c) for c in cells))
    if not problems and len(set(points)) != len(points):
        problems[0] = ["Two rows are identical; each point is solved once, so enter distinct points."]
    return tuple(points), problems


def _change(value: float, original: float) -> str:
    return "unchanged" if value == original else f"{100 * (value - original) / original:+.2f} %"


def whatif_parameter_rows(s: SolidSummary, points) -> tuple:
    rows = []
    for name, key in zip(WHATIF_FIELDS, ("e1", "e2", "g12")):
        original = s.material[key]
        rows.append((f"{name} (MPa)", f"{original:g}",
                     *(f"{p[WHATIF_FIELDS.index(name)]:g} ({_change(p[WHATIF_FIELDS.index(name)], original)})"
                       for p in points)))
    m = s.material
    fixed = (f"E3 {m['e3']:g}, G13 {m['g13']:g}, G23 {m['g23']:g} MPa; nu12 {m['nu12']:g}, nu13 {m['nu13']:g}, "
             f"nu23 {m['nu23']:g}; density {s.density:g} t/mm³")
    rows.append(("Other constants, density", fixed, *("same as the INP" for _ in points)))
    rows.append(("Geometry, orientation, boundary", f"{s.element_count} C3D8I, {s.orientation or 'no orientation'}, "
                                                    "free-free", *("same as the INP" for _ in points)))
    return tuple(rows)


def whatif_parameter_headers(points) -> tuple:
    return ("Parameter", "Original INP", *(f"Point {i}" for i in range(1, len(points) + 1)))


def whatif_confirmation_text(s: SolidSummary, points) -> str:
    lines = [f"Point {i}: E1 {p[0]:g}, E2 {p[1]:g}, G12 {p[2]:g} MPa" for i, p in enumerate(points, 1)]
    m = s.material
    return (f"Run {len(points)} offline FE calculation{'s' if len(points) != 1 else ''} (one per What-If point, in this "
            f"order) of this model?\n\n{s.inp_path}\nSHA-256 {s.sha256}\n{s.element_count} C3D8I elements, "
            f"{s.dof_count} degrees of freedom.\n\nOriginal INP: E1 {m['e1']:g}, E2 {m['e2']:g}, G12 {m['g12']:g} MPa.\n"
            + "\n".join(lines) +
            f"\n\nUnchanged: E3 {m['e3']:g}, G13 {m['g13']:g}, G23 {m['g23']:g} MPa; nu12 {m['nu12']:g}, nu13 "
            f"{m['nu13']:g}, nu23 {m['nu23']:g}; density {s.density:g} t/mm³; geometry, orientation, free-free.\n\n"
            f"Total FE solves: {len(points)}, sequential, in one supervised worker. No search, no fitting, no repetition "
            f"of failed points, no Abaqus. {solid_resource_text(s)}")


def whatif_frequency_headers(outcome) -> tuple:
    points = outcome.points
    base = next((p["index"] for p in points if p["status"] == "SOLVED"), None)
    headers = ["Elastic mode"]
    for p in points:
        headers.append(f"Point {p['index']} (Hz)")
        if base is not None and p["index"] != base:
            headers.append(f"Point {p['index']} vs Point {base} (%)")
    return tuple(headers)


def whatif_frequency_rows(outcome) -> tuple:
    points = outcome.points
    solved = [p for p in points if p["status"] == "SOLVED"]
    if not solved:
        return ()
    base = solved[0]
    count = max(len(p["result"]["frequencies_hz"]) for p in solved)
    rows = []
    for mode in range(count):
        row = [str(mode + 1)]
        reference = base["result"]["frequencies_hz"][mode] if mode < len(base["result"]["frequencies_hz"]) else None
        for p in points:
            values = p["result"]["frequencies_hz"] if p["status"] == "SOLVED" else ()
            hz = values[mode] if mode < len(values) else None
            row.append(f"{hz:.4f}" if hz is not None else p["status"])
            if p is not base:
                row.append(f"{100 * (hz - reference) / reference:+.3f}" if hz is not None and reference else "—")
        rows.append(tuple(row))
    return tuple(rows)


def whatif_diagnostic_rows(outcome) -> tuple:
    rows = _supervision_rows(outcome)
    reuse = (outcome.result or {}).get("reuse")
    if reuse:
        rows.append(("Model reuse", f"one import, one forward model (unique-geometry cache); mass matrix reused for every "
                                    f"point: {'yes' if reuse['mass_matrix_reused_for_every_point'] else 'NO'}; "
                                    f"{reuse['points_attempted']} point(s) attempted"))
    for p in outcome.points:
        q = p["parameters"]
        head = f"Point {p['index']} (E1 {q['e1']:g}, E2 {q['e2']:g}, G12 {q['g12']:g})"
        if p["status"] != "SOLVED":
            error = p.get("error") or {}
            rows.append((head, f"{p['status']}" + (f": {error.get('kind')}: {error.get('message')}" if error else
                                                    ": not run") + " — not retried"))
            continue
        r = p["result"]
        rigid = r["rigid"]
        rows.append((head, f"SOLVED in {r['seconds'].get('total', 0.0):.1f} s; largest backward error "
                           f"{r['max_backward_error']:.2e}; mass orthogonality {r['mass_orthogonality_error']:.2e}; "
                           f"rigid-body modes {'passed' if rigid['passed'] else 'FAILED'} (C2E0 {rigid['c2e0']}); shift "
                           f"{r['shift']:.6g}; factor {r['factor_nonzeros']:,} nonzeros; closest pair "
                           f"{100 * min(r['relative_spacing']):.2f} %; guard modes up to {max(r['guard_frequencies_hz']):.3f} Hz; "
                           f"mass matrix reused: {'yes' if p.get('mass_matrix_reused') else 'NO'}"))
        used = r["material"]
        rows.append((f"Point {p['index']} material used", ", ".join(f"{k} {v:g}" for k, v in used.items())
                     + f", density {r['density']:g}"))
    if outcome.points and outcome.points[0].get("result"):
        r = outcome.points[0]["result"]
        rows.append(("Element", f"{r['formulation']}; Abaqus equivalence {r['abaqus_equivalence']}"))
    return tuple(rows)


__all__ = ["RANGES_NOTE", "RANGES_TITLE", "RANGE_HEADERS", "SENSITIVITY_HEADERS", "SUMMARY_FILTER", "UNCERTAINTY_INPUT_HEADERS",
           "UNCERTAINTY_NOTE", "parse_ranges", "run_uncertainty", "summary_rows", "summary_text", "uncertainty_input_rows",
           "uncertainty_range_rows", "uncertainty_sensitivity_rows", "uncertainty_text",
           "BRANCH_HEADERS", "CATEGORY_CHOICES", "CONSTANT_HEADERS", "CORRESPONDENCE_HEADERS", "FIX_CHECK", "FIX_TEXT", "GROUP_HEADERS",
           "LINK_CHECK", "LINK_TEXT", "PLATE_FIELDS", "REGISTERED_FREQUENCY_HEADERS", "REGISTERED_INTRO", "REGISTERED_NONE",
           "REGISTERED_TITLE", "STIFFNESS_HEADERS", "branch_rows", "confirmation_text", "constant_rows", "constants_note",
           "correspondence_summary_text", "correspondence_table_rows", "fe_extent_mm", "frame_rows", "group_rows",
           "load_registered", "open_saved_registered", "parse_plate", "presentation_text", "registered_identity_rows",
           "review_headers", "review_rows", "run_registered", "sources_unchanged", "statement_rows", "stiffness_rows",
           "CORRESPONDENCE_HINT", "STALE_TEXT", "candidate_headers", "candidate_note", "correspondence_preview",
           "correspondence_rows", "estimate_headers", "fit_quality_rows", "headline", "quality_of",
           "ANALYZE_NOTE", "check_model", "compatibility_notes", "compatibility_rows", "LABEL", "ReadFailed", "SAVED_NOTE", "Sources", "candidate_rows", "open_saved", "default_holdout", "diagnostic_rows", "error_plot",
           "frequency_rows", "input_rows", "minima_rows", "parse_declared", "read_sources", "sensitivity_rows",
           "surrogate_rows", "SOLID_FE_FE_NOTE", "SOLID_FREQUENCY_HEADERS", "SOLID_INTRO", "SOLID_LIMITS",
           "SOLID_REFERENCE_PROVENANCE", "SOLID_TITLE",
           "SolidReference", "SolidSummary", "check_solid", "read_solid_reference", "solid_confirmation_text",
           "solid_diagnostic_rows", "solid_frequency_rows", "solid_identity_rows", "solid_material_rows",
           "solid_reference_rows", "solid_resource_text", "WHATIF_FIELDS", "WHATIF_INTRO", "WHATIF_NOTE", "WHATIF_TITLE",
           "parse_whatif", "solid_material_constants", "whatif_confirmation_text", "whatif_diagnostic_rows", "whatif_frequency_headers",
           "whatif_frequency_rows", "whatif_parameter_headers", "whatif_parameter_rows"]


# ---------------------------------------------------------------------------------------------- ABM-RITZ-EXPORT-1
# The numerical candidates of a finished INP-route tuning as files for a MANUAL Abaqus run. Nothing is fitted here: the
# values are the tuning's own minima, written with every digit, and the Ritz frequencies of each are the same surrogate's.

ABAQUS_EXPORT = "Export for Abaqus (TXT/CSV)..."
ABAQUS_FIELD_CHARS = 20  # an Abaqus floating-point data item may use at most 20 characters
ABAQUS_FIELDS = ("E1", "E2", "E3", "nu12", "nu13", "nu23", "G12", "G13", "G23")  # the ENGINEERING CONSTANTS order
ABAQUS_STATUS = ("RESEARCH CANDIDATE FOR A MANUAL ABAQUS CHECK — NOT VALIDATED IN ABAQUS — NOT A MATERIAL PROPERTY")
ABAQUS_MIRROR = ("Axis assignment: NOT IDENTIFIABLE. Minimum A and minimum B have E1 and E2 exchanged; that is a similarity "
                 "of the parameters, not of the fit. The cost and the FIT residual RMS of each are given in its own files. "
                 "A lower cost does not say which plate axis is the stiff one. Both are exported, each in its own files; "
                 "neither is selected or preferred. The letters follow the order in which the tuning lists its minima.")
ABAQUS_USE = ("Use: put the *Elastic data lines below into a COPY of the INP, in place of the data lines of its *Elastic "
              "block, and run that copy in Abaqus yourself. Never edit the original INP. Only that Abaqus run can check "
              "the candidate; the Ritz frequencies below are values of the Kirchhoff plate surrogate, not FE results.")
ABAQUS_UNITS = "Units as written in the INP: MPa, t/mm^3, mm."


def full(value) -> str:
    """Every digit of a number: the shortest text that reads back as the same double."""
    return repr(float(value))


def abaqus_candidates(result: Optional[rft.TuningResult]) -> tuple:
    """The numerical candidates a result holds, in the tuning's own order: both mirror minima (none chosen), or the one
    oriented candidate. None for a status without a candidate, and none for a HIGH MISFIT fit, whose numbers stay
    diagnostic (the existing presentation rule)."""
    if result is None or quality_of(result).get("verdict") != rft.FIT_WITHIN:
        return ()
    if result.status == rft.MIRROR and len(result.axis_assignments) == 2:
        return tuple({"key": letter, "title": f"Ritz minimum {letter}", "E1": float(a["E1 (FE X)"]),
                      "E2": float(a["E2 (FE Y)"]), "G12": float(a["G12"]), "cost": float(a["cost"]),
                      "nu12": a.get("nu12 (along FE X)"), "orientation": a.get("orientation")}
                     for letter, a in zip("AB", result.axis_assignments))
    if result.status == rft.SUPPORTED and result.candidate:
        cost = float(result.minima[0]["cost"]) if result.minima else None
        return ({"key": "", "title": "Ritz candidate", "E1": float(result.candidate["E1"]),
                 "E2": float(result.candidate["E2"]), "G12": float(result.candidate["G12"]), "cost": cost,
                 "nu12": result.candidate.get("nu12"),
                 "orientation": (result.minima[0] if result.minima else {}).get("orientation")},)
    return ()


def abaqus_export_unavailable(result: Optional[rft.TuningResult], sources: Optional[Sources], registered: bool = False,
                              saved: bool = False) -> str:
    """Why the candidates cannot be exported for Abaqus now; "" when they can."""
    if result is None:
        return "Export for Abaqus: run the tuning first."
    if saved or sources is None:
        return ("Export for Abaqus: not available for a saved result, whose INP was not re-read. Choose the files and run "
                "the tuning.")
    if registered or sources.inputs is None or not sources.inputs.inp_path:  # a cancelled plate fit has no inputs
        return ("Export for Abaqus: not available for the registered route or a standalone plate, which have no INP material "
                "block to write.")
    if result.status == rft.CANCELLED:
        return "Export for Abaqus: the tuning was cancelled."
    if sources.inputs.elastic_type != "ENGINEERING CONSTANTS":
        return (f"Export for Abaqus: the INP defines *Elastic, type={sources.inputs.elastic_type}; E3, nu13 and nu23 are "
                "not in it, so an ENGINEERING CONSTANTS block cannot be written.")
    if not abaqus_candidates(result):
        if quality_of(result).get("verdict") == rft.HIGH_MISFIT:
            return ("Export for Abaqus: withheld. The spectral fit is a HIGH MISFIT, so the numbers are diagnostic only "
                    "and no Abaqus block is written for them.")
        return f"Export for Abaqus: no numerical candidate (optimizer status {result.status})."
    if result.specimen:  # MAT-5
        return "Export for Abaqus: " + rft.SPECIMEN_BLOCK_WITHHELD[0].lower() + rft.SPECIMEN_BLOCK_WITHHELD[1:]
    return ""


def abaqus_lines(inputs: rft.AbaqusPlateInputs, candidate: dict) -> tuple:
    """The *Elastic, type=ENGINEERING CONSTANTS block: E1, E2, E3, nu12, nu13, nu23, G12, G13 on the first data line and
    G23 on the second. E1, E2 and G12 are the candidate's; every other constant is the INP's."""
    values = rft.candidate_constants(inputs, candidate)
    texts = []
    for name in ABAQUS_FIELDS:
        if values[name] is None:
            raise rft.TuningRefused(f"The INP gives no {name}, so the ENGINEERING CONSTANTS block cannot be written.")
        text = full(values[name])
        if len(text) > ABAQUS_FIELD_CHARS:
            raise rft.TuningRefused(f"{name} = {text} is longer than the {ABAQUS_FIELD_CHARS} characters of an Abaqus data "
                                    "item.")
        texts.append(text)
    return ("*Elastic, type=ENGINEERING CONSTANTS", ", ".join(texts[:8]), texts[8] + ",")


def abaqus_frequency_rows(result: rft.TuningResult, inputs: rft.AbaqusPlateInputs, candidate: dict) -> tuple:
    """Each measured record against the Ritz frequency of its declared rank at the candidate's values: the same surrogate
    and the same correspondence as the tuning; nothing is fitted or re-matched."""
    ranks = [row["rank"] for row in result.rows if row["rank"] is not None]
    if not ranks:
        raise rft.TuningRefused("The result holds no record with a rank.")
    surrogate = rft.Surrogate(replace(inputs, nu12=rft.minimum_nu(candidate, inputs.nu12)), int(result.request["ritz_degree"]),
                              max(max(ranks) + 4, 12))
    spectrum = surrogate.frequencies(candidate["E1"], candidate["E2"], candidate["G12"])
    rows = []
    for row in result.rows:
        if row["rank"] is None:
            rows.append({"record": row["record"], "role": row["role"], "rank": None, "exp_hz": float(row["exp_hz"]),
                         "ritz_hz": None, "ln": None})
            continue
        ritz = float(spectrum[row["rank"] - 1])
        rows.append({"record": row["record"], "role": row["role"], "rank": row["rank"], "exp_hz": float(row["exp_hz"]),
                     "ritz_hz": ritz, "ln": float(np.log(ritz / row["exp_hz"]))})
    return tuple(rows)


def _role_rms(rows, role) -> tuple:
    found = [row["ln"] for row in rows if row["role"] == role and row["ln"] is not None]
    return (float(np.sqrt(np.mean(np.square(found)))) if found else None), len(found)


def _file_sha256(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def tuning_sources_changed(sources: Sources) -> str:
    """"" when the INP and the experimental file on disk are still the files the result was calculated from."""
    problems = []
    for what, path, expected in (("INP", sources.inputs.inp_path, sources.inputs.inp_sha256),
                                 ("experimental file", sources.unv_path, sources.unv_sha256)):
        try:
            now = _file_sha256(path)
        except OSError as error:
            problems.append(f"the {what} cannot be read ({error})")
            continue
        if now != expected:
            problems.append(f"the {what} changed on disk")
    return "; ".join(problems)


def abaqus_documents(result: rft.TuningResult, sources: Sources) -> tuple:
    """One document per candidate: {"key", "stem", "txt", "csv"}. The best minimum's Ritz frequencies must be the ones
    the tuning itself reported, or nothing is given."""
    reason = abaqus_export_unavailable(result, sources)
    if reason:
        raise rft.TuningRefused(reason)
    inputs, candidates = sources.inputs, abaqus_candidates(result)
    mirror = result.status == rft.MIRROR
    documents = []
    for index, candidate in enumerate(candidates):
        rows = abaqus_frequency_rows(result, inputs, candidate)
        if index == 0:
            for mine, theirs in zip(rows, result.rows):
                if mine["ritz_hz"] is not None and abs(mine["ritz_hz"] / theirs["ritz_after_hz"] - 1.0) > 1.0e-9:
                    raise rft.TuningRefused("The Ritz frequencies of the best minimum are not the ones the tuning reported; "
                                            "nothing was exported.")
        lines = abaqus_lines(inputs, candidate)
        fit_rms, fit_count = _role_rms(rows, rft.FIT)
        holdout_rms, holdout_count = _role_rms(rows, rft.HOLDOUT)
        tied = "E" in result.parameter_names
        constants = rft.candidate_constants(inputs, candidate)
        kept = ("INP, held in the fit; along X here, because the material is turned by 90° (nu12 E1 / E2)" if constants["turned"] else
                "INP, held in the fit")
        moved = "INP, directions 1 and 2 exchanged with the material (not part of the fit)" if constants["turned"] else (
            "INP, unchanged (not part of the fit)")
        fitted = "Ritz tuning (fitted" + (" as E1 = E2)" if tied else ")")
        table = [("E1", candidate["E1"], "MPa", fitted, inputs.E1), ("E2", candidate["E2"], "MPa", fitted, inputs.E2),
                 ("E3", inputs.E3, "MPa", "INP, unchanged (not part of the fit)", None),
                 ("nu12", constants["nu12"], "-", kept, None),
                 ("nu13", constants["nu13"], "-", moved, None),
                 ("nu23", constants["nu23"], "-", moved, None),
                 ("G12", candidate["G12"], "MPa", "Ritz tuning (fitted)", inputs.G12),
                 ("G13", constants["G13"], "MPa", moved, None),
                 ("G23", constants["G23"], "MPa", moved, None),
                 ("Density", inputs.density_t_mm3, "t/mm^3", "INP *Density, held in the fit", None),
                 ("Shell thickness", inputs.thickness_mm, "mm", "INP *Shell Section, held in the fit", None)]
        status = [("Label", result.label), ("Candidate status", ABAQUS_STATUS), ("Optimizer status", result.status),
                  ("Parameters fitted", ", ".join(result.parameter_names)),
                  ("Ritz cost of this candidate (half the sum of ln^2 over FIT)", "—" if candidate["cost"] is None else full(candidate["cost"])),
                  ("FIT residual RMS of this candidate (ln f)", "—" if fit_rms is None else f"{fit_rms:.4%} over {fit_count} record(s)"),
                  ("HOLDOUT residual RMS of this candidate (ln f)",
                   "no HOLDOUT record" if holdout_rms is None else f"{holdout_rms:.4%} over {holdout_count} record(s)"),
                  ("Physical validity", rft.NOT_ESTABLISHED), ("Abaqus", "NOT RUN for this candidate")]
        if mirror:
            status.append(("Mirror minima", ABAQUS_MIRROR))
        assumptions = list(result.assumptions) + [ABAQUS_UNITS, "Plan from the INP nodes: " + full(inputs.a_mm) + " x "
                                                  + full(inputs.b_mm) + " mm. Material: " + inputs.material + ". "
                                                  + ("*Orientation present." if inputs.has_orientation
                                                     else "No *Orientation: material axes are the global axes.")]
        origin = [("INP", sources.inputs.inp_path), ("INP SHA-256", sources.inputs.inp_sha256),
                  ("Experimental file", sources.unv_path), ("Experimental file SHA-256", sources.unv_sha256),
                  ("Modal set", sources.set_title), ("Ritz degree", str(result.request["ritz_degree"])),
                  ("Correspondence", str(result.request["correspondence"]))]
        title = candidate["title"].upper() + " — INPUT FOR A MANUAL ABAQUS RUN"

        text = [title, "=" * len(title), "", ABAQUS_USE, "", "1. Candidate status", ""]
        text += [f"{name}: {value}" for name, value in status]
        text += ["", "2. Parameters (every digit)", ""]
        text += _text_table(("Parameter", "Value", "Unit", "Origin", "INP value", "Change"),
                            [(name, full(value), unit, source, "" if original is None else full(original),
                              "" if original is None else f"{100.0 * (value / original - 1.0):+.3f} %")
                             for name, value, unit, source, original in table])
        text += ["", "3. Abaqus input lines", "", *lines, "*Density", full(inputs.density_t_mm3) + ",", "",
                 f"Shell thickness (the first item of the *Shell Section data line): {full(inputs.thickness_mm)}", "",
                 "Order of *Elastic, type=ENGINEERING CONSTANTS: E1, E2, E3, nu12, nu13, nu23, G12, G13 / G23.", "",
                 "4. Measured and Ritz frequencies", ""]
        text += _text_table(("EXP record", "Role", "Ritz rank", "EXP (Hz)", "Ritz at this candidate (Hz)", "Residual ln",
                             "Residual"),
                            [(str(r["record"]), r["role"], "—" if r["rank"] is None else str(r["rank"]), full(r["exp_hz"]),
                              "—" if r["ritz_hz"] is None else full(r["ritz_hz"]),
                              "—" if r["ln"] is None else f"{r['ln']:+.6e}",
                              "—" if r["ln"] is None else f"{100.0 * (r['ritz_hz'] / r['exp_hz'] - 1.0):+.4f} %")
                             for r in rows])
        text += ["", "Residual = Ritz / EXP − 1. A record is compared with the Ritz frequency of its declared rank: a "
                     "hypothesis, not a mode identity.", "", "5. Fixed assumptions", ""]
        text += [f"- {item}" for item in assumptions]
        if result.warnings or result.reasons:
            text += ["", "6. Reasons and warnings of the tuning", ""] + [f"- {item}" for item in [*result.reasons, *result.warnings]]
        text += ["", "7. Sources (read only)", ""] + [f"{name}: {value}" for name, value in origin] + [""]

        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        writer.writerow(("section", "item", "value", "unit", "note"))
        writer.writerow(("candidate", "name", candidate["title"], "", ""))
        for name, value in status:
            writer.writerow(("status", name, value, "", ""))
        for name, value, unit, source, original in table:
            writer.writerow(("parameter", name, full(value), unit, source))
        for name, _value, unit, _source, original in table:
            if original is not None:
                writer.writerow(("inp_value", name, full(original), unit, "the INP's own value, for comparison"))
        for number, line in enumerate(lines, 1):
            writer.writerow(("abaqus_elastic", f"line {number}", line, "", "E1, E2, E3, nu12, nu13, nu23, G12, G13 / G23"))
        writer.writerow(("abaqus_density", "line 1", "*Density", "", ""))
        writer.writerow(("abaqus_density", "line 2", full(inputs.density_t_mm3) + ",", "t/mm^3", ""))
        for r in rows:
            note = f"{r['role']}, Ritz rank {'none' if r['rank'] is None else r['rank']}"
            writer.writerow(("frequency_exp", f"record {r['record']}", full(r["exp_hz"]), "Hz", note))
            if r["ritz_hz"] is not None:
                writer.writerow(("frequency_ritz", f"record {r['record']}", full(r["ritz_hz"]), "Hz", note))
                writer.writerow(("residual_ln", f"record {r['record']}", full(r["ln"]), "ln(Ritz/EXP)", note))
        for item in assumptions:
            writer.writerow(("assumption", "", item, "", ""))
        for item in [*result.reasons, *result.warnings]:
            writer.writerow(("warning", "", item, "", ""))
        for name, value in origin:
            writer.writerow(("source", name, value, "", ""))
        stem = "ritz_candidate" + (f"_{candidate['key']}" if candidate["key"] else "") + "_abaqus"
        documents.append({"key": candidate["key"], "stem": stem, "txt": "\n".join(text), "csv": buffer.getvalue(),
                          "lines": lines, "rows": rows})
    return tuple(documents)


def export_abaqus(result: rft.TuningResult, sources: Sources, folder, stamp: str) -> tuple:
    """Write the .txt and .csv of every candidate into ``folder``; the paths written. The source files are hashed again
    first, a file that already exists is never replaced, and either every file is written or none (AUDIT-FIX-01)."""
    changed = tuning_sources_changed(sources)
    if changed:
        raise rft.TuningRefused(f"A source file is no longer the one the result was calculated from: {changed}.")
    documents = abaqus_documents(result, sources)
    folder = Path(folder)
    targets = [(folder / f"{d['stem']}_{stamp}.{kind}", d[kind]) for d in documents for kind in ("txt", "csv")]
    existing = [path.name for path, _text in targets if path.exists()]
    if existing:
        raise rft.TuningRefused("Not written, the file already exists: " + ", ".join(existing))
    try:
        rft.write_files([(path, text.encode("utf-8")) for path, text in targets])
    except rft.ExportRefused as error:
        raise rft.TuningRefused(str(error)) from error
    return tuple(path for path, _text in targets)


# ================================================================================ ABM-SANDWICH-SP13-1: the SP-13 sandwich trial

SANDWICH_TITLE = "SP-13 Sandwich Trial — exploratory face-sheet candidates"
SANDWICH_INTRO = ("For the SP-13 sandwich panel only. It reads the two files chosen in section 1 (the SP-13 Abaqus input and "
                  "the ROTATED PolyMAX set of 28 October 2026), compares the measured frequencies with the FE baseline and "
                  "calculates exploratory face-sheet values E (E1 = E2) and G12 from the archived FE response of this "
                  "exact model to +/-5 % changes of E and G12. The Kirchhoff-Ritz plate surrogate above is NOT used: a "
                  "sandwich panel is not a thin homogeneous plate. No Abaqus run, no FE solve, no MAC.")
SANDWICH_STEPS = ("Steps: 1) choose the .inp and the .unv in section 1; 2) Read SP-13 sources; 3) select the "
                  "correspondence and the role of each record; 4) Calculate exploratory candidates; 5) Export for Abaqus.")
SANDWICH_HYPOTHESIS_NOTE = ("Correspondence: which FE mode each measured record is compared with. Nothing is chosen until "
                            "you choose. Frequency rank compares the k-th record with the k-th elastic FE mode. Declared "
                            "list uses your own record:FE mode pairs; a record you do not list can only be EXCLUDED. "
                            "Record 1 is always kept in the table: its role says how it is used.")
SANDWICH_ROLE_NOTE = ("Roles: FIT records are fitted; HOLDOUT records are predicted only; EXCLUDED records are not used and "
                      "stay listed.")
SANDWICH_EXPORT = "Export for Abaqus (TXT/CSV)..."
SANDWICH_CALCULATE = "Calculate exploratory candidates"
SANDWICH_READ = "Read SP-13 sources"
SANDWICH_FOLDER = "Sensitivity archive folder..."
SANDWICH_HYPOTHESES = ((stc.FREQUENCY_ORDER, "Frequency rank"), (stc.DECLARED, "Declared list"))
SANDWICH_ROLES = stc.ROLES


@dataclass(frozen=True)
class SandwichSources:
    model: stc.FeModel
    evidence: stc.FaceSensitivityEvidence
    usable: bool  # the verified sensitivities belong to the loaded FE model
    binding_checks: tuple
    binding_reasons: tuple
    identity: stc.ExperimentalIdentity
    unv_path: str
    unv_sha256: str
    set_title: str
    records: tuple  # (record, Hz) of the curve-fitted set, all of them
    fe_modes: tuple  # (FE mode, Hz)
    fe_source: str
    archive_folder: str


def read_sandwich_sources(inp_path, unv_path, cancel: threading.Event, archive_folder=None) -> SandwichSources:
    """The experimental file (the program's own importer), the Abaqus input (identified by content; its face material
    record and the .dat beside it) and the archived face sensitivities with their checks. Read only; nothing is fitted."""
    outcome = pm.run_read(EXPERIMENTAL, unv_path, 0, cancel)
    if outcome.cancelled:
        raise ReadFailed("Cancelled.")
    if outcome.error:
        raise ReadFailed(outcome.error)
    fitted = [item for item in outcome.preview.sets if item.records and not any(r.provisional for r in item.records)]
    if not fitted:
        raise ReadFailed("The experimental file holds no curve-fitted modal set; FRF peak records are never used as modes.")
    identity = outcome.identity
    if not identity or not identity.get("sha256"):
        raise ReadFailed("The experimental file could not be identified (it changed while it was read).")
    chosen = fitted[0]
    records = tuple((int(r.number), float(r.frequency_hz)) for r in chosen.records)
    try:
        model = stc.read_fe_model(inp_path, cancel=cancel)
        roots = stc.archive_roots(archive_folder)
        evidence = stc.load_face_sensitivities(roots, cancel=cancel)
    except stc.TrialCancelled as error:
        raise ReadFailed("Cancelled.") from error
    usable, checks, reasons = stc.model_binding(model, evidence)
    modes, source = stc.fe_frequencies(model, evidence)
    return SandwichSources(model, evidence, usable, checks, reasons,
                           stc.classify_experimental(identity["sha256"], identity["size"]), str(unv_path),
                           str(identity["sha256"]), chosen.title + (
                               "" if len(fitted) == 1 else f" [the first of {len(fitted)} curve-fitted sets of the file]"),
                           records, modes, source,
                           str(roots.get(stc.ARCHIVE_STORE, "")))


def sandwich_blocked(sources: Optional[SandwichSources]) -> str:
    """Why no candidate can be calculated from these sources, or ""."""
    if sources is None:
        return "Read the SP-13 sources first."
    if not sources.identity.accepted:
        return f"No calculation: the experimental file is not the target series. {sources.identity.text}"
    if not sources.model.accepted:
        return "No calculation: the Abaqus input is not the accepted SP-13 FE model. " + " ".join(sources.model.reasons)
    if not sources.evidence.usable:
        return (f"No calculation ({sources.evidence.status}): " + " ".join(sources.evidence.reasons)
                + " The frequency comparison is still shown; no response model is assumed.")
    if not sources.usable:
        return "No calculation: " + " ".join(sources.binding_reasons)
    return ""


def sandwich_identity_rows(sources: SandwichSources) -> tuple:
    model, evidence = sources.model, sources.evidence
    rows = [("Experimental file", sources.unv_path), ("Experimental SHA-256", sources.unv_sha256),
            ("Measurement series", f"{sources.identity.status}: {sources.identity.text}"),
            ("Modal set", f"{sources.set_title}: {len(sources.records)} curve-fitted records"),
            ("Abaqus input", model.inp_path), ("Abaqus input SHA-256", model.sha256 or "not read"),
            ("FE model", (f"ACCEPTED SP-13 FE MODEL: {model.forward_model_id}" if model.accepted
                          else "NOT THE ACCEPTED SP-13 FE MODEL: " + " ".join(model.reasons))),
            ("FE frequencies", sources.fe_source),
            ("Face sensitivities", evidence.status + (": " + " ".join(evidence.reasons) if evidence.reasons else "")),
            ("Sensitivity archive folder", sources.archive_folder or "not configured")]
    if model.material is not None:
        m = model.material
        rows.append(("Face material", f"{m.name}, *Elastic type=ENGINEERING CONSTANTS, INP lines "
                                      f"{m.elastic_line}-{m.data_lines[-1]}: " + ", ".join(
                                          f"{name} {token}" for name, token in zip(stc.CONSTANT_NAMES, m.tokens))))
    rows += [("Checked", text) for text in model.checks + evidence.checks + sources.binding_checks]
    rows += [("NOT VERIFIED", text) for text in sources.binding_reasons if text not in model.reasons + evidence.reasons]
    return tuple(rows)


SANDWICH_FE_HEADERS = ("FE mode", "FE baseline (Hz)", "S_E = d ln f / d ln E", "S_G12 = d ln f / d ln G12",
                       "FE-to-FE branch in E+, E-, G12+, G12-")


def sandwich_fe_rows(sources: SandwichSources) -> tuple:
    rows = []
    for mode, hz in sources.fe_modes:
        item = sources.evidence.mode(mode) if sources.evidence.modes else None
        if item is None:
            rows.append((str(mode), f"{hz:.4f}", "—", "—", "no verified sensitivity"))
        elif item.resolved:
            lowest = min(mac for _m, mac, _hz in item.tracked.values())
            rows.append((str(mode), f"{hz:.4f}", f"{item.s_e:.4f}", f"{item.s_g12:.4f}",
                         f"resolved (lowest tracking MAC {lowest:.6f})"))
        else:
            rows.append((str(mode), f"{hz:.4f}", "—", "—", item.reason))
    return tuple(rows)


def parse_fe_modes(text: str) -> dict:
    """"1:7, 2:9" -> {1: 7, 2: 9}: experimental record -> FE mode. Raises ValueError."""
    mapping = {}
    for part in (p.strip() for p in str(text).split(",")):
        if not part:
            continue
        pieces = [piece.strip() for piece in part.split(":")]
        if len(pieces) != 2 or not all(piece.isdigit() for piece in pieces):
            raise ValueError(f"Declared list: '{part}' is not record:FE mode with two whole numbers.")
        record, mode = int(pieces[0]), int(pieces[1])
        if record in mapping:
            raise ValueError(f"Declared list: record {record} is given more than once.")
        mapping[record] = mode
    return mapping


def sandwich_hypotheses(sources: SandwichSources, declared_text: str) -> tuple:
    """(the stated correspondences, problem of the declared list or ""). The frequency-rank one is always stated; the
    declared one only when the list is not empty and valid."""
    stated = [stc.frequency_order_hypothesis(sources.records, sources.fe_modes)]
    problem = ""
    try:
        declared = parse_fe_modes(declared_text)
        if declared:
            stated.append(stc.declared_hypothesis(sources.records, declared))
    except ValueError as error:
        problem = str(error)
    return tuple(stated), problem


SANDWICH_RECORD_HEADERS = ("EXP record", "EXP (Hz)", "Role", "FE mode (your correspondence)", "FE baseline (Hz)",
                           "FE vs EXP")


def sandwich_record_texts(sources: SandwichSources, hypothesis: Optional[stc.Hypothesis]) -> dict:
    """{record: (FE mode, FE baseline Hz, signed difference)} under the selected correspondence. Without a selected
    correspondence there is no comparison: a record is never placed against an FE mode the user did not state."""
    fe = dict(sources.fe_modes)
    texts = {}
    for record, hz in sources.records:
        mode = None if hypothesis is None else hypothesis.fe_mode(record)
        if hypothesis is None:
            texts[record] = ("select a correspondence", "", "")
        elif mode is None:
            texts[record] = ("none stated", "", "")
        elif mode not in fe:
            texts[record] = (f"FE {mode}: not an FE mode of this model", "", "")
        else:
            texts[record] = (f"FE {mode}", f"{fe[mode]:.4f}", f"{(fe[mode] - hz) / hz:+.2%}")
    return texts


def run_sandwich_trial(sources: SandwichSources, roles: dict, declared_text: str, selected: str) -> stc.TrialResult:
    why = sandwich_blocked(sources)
    if why:
        raise ValueError(why)
    stated, problem = sandwich_hypotheses(sources, declared_text)
    if problem:
        raise ValueError(problem)
    if selected not in [h.key for h in stated]:
        raise ValueError("Select a correspondence first" + (": the declared list is empty." if selected == stc.DECLARED
                                                           else "."))
    return stc.calculate(sources.evidence, sources.records, roles, stated, selected)


SANDWICH_CANDIDATE_HEADERS = ("Face material input", "INP value (MPa)", "Trial value (MPa)", "Change", "What it is")


def sandwich_candidate_rows(result: stc.TrialResult) -> tuple:
    outcome = result.selected
    if not outcome.numerical:
        return ()
    rows = []
    for name, parameter in (("E1", "E_in_plane_mpa"), ("E2", "E_in_plane_mpa"), ("G12", "G12_mpa")):
        limit = parameter in outcome.at_limit
        rows.append((name, f"{result.baseline[parameter]:g}", stc.full(outcome.values[name]),
                     f"{outcome.change[parameter]:+.3%}",
                     "LIMIT of the verified +/-5 % interval: a next trial point, NOT a fitted value" if limit
                     else "exploratory trial value inside the verified interval"))
    return tuple(rows)


SANDWICH_FREQUENCY_HEADERS = ("EXP record", "Role", "FE mode", "EXP (Hz)", "FE baseline (Hz)", "Predicted (Hz)",
                              "FE vs EXP before", "Predicted vs EXP", "Note")


def sandwich_frequency_rows(outcome: stc.Outcome) -> tuple:
    def hz(value):
        return "—" if value is None else f"{value:.4f}"

    def pct(value):
        return "—" if value is None else f"{value:+.2%}"

    return tuple((str(r.record), r.role, "—" if r.fe_mode is None else str(r.fe_mode), hz(r.experimental_hz),
                  hz(r.baseline_hz), hz(r.predicted_hz), pct(r.before), pct(r.after), r.note) for r in outcome.rows)


def sandwich_diagnostic_rows(result: stc.TrialResult) -> tuple:
    outcome = result.selected

    def pct(value):
        return "—" if value is None else f"{value:.2%}"

    rows = [("Outcome", outcome.status), ("Correspondence", outcome.hypothesis.title),
            ("FIT records", str(outcome.fit_count)),
            ("Rank", f"{outcome.rank} of 2 parameters at rcond {stc.RCOND:g}"),
            ("Singular values", ", ".join(f"{s:.4g}" for s in outcome.singular_values) or "—"),
            ("Condition number", "—" if outcome.condition is None else f"{outcome.condition:.3g}"),
            ("Least determined combination", ", ".join(f"{k} {v:+.3f}" for k, v in outcome.weakest_direction.items()) or "—"),
            ("FIT residual RMS, before -> after", f"{pct(outcome.rms.get('FIT_before'))} -> {pct(outcome.rms.get('FIT_after'))}"),
            ("HOLDOUT residual RMS, before -> after",
             f"{pct(outcome.rms.get('HOLDOUT_before'))} -> {pct(outcome.rms.get('HOLDOUT_after'))}")]
    if outcome.unconstrained_change:
        rows.append(("Unbounded linear solution (diagnostic, NOT a value outside +/-5 %)", ", ".join(
            f"{stc.PARAMETER_TEXT[p]} {outcome.unconstrained_change[p]:+.1%}" for p in stc.PARAMETERS)))
    for other in result.alternatives:
        values = (f"E1 = E2 {stc.full(other.values['E1'])}, G12 {stc.full(other.values['G12'])} MPa" if other.numerical
                  else "no value")
        rows.append((f"Other stated correspondence, NOT selected: {other.hypothesis.title}",
                     f"{other.status}; {values}; FIT RMS after {pct(other.rms.get('FIT_after'))}. " + " ".join(other.reasons)))
    if result.competing:
        rows.append(("COMPETING SOLUTIONS", "Another stated correspondence gives other values. Frequency agreement does "
                                            "not decide between them; none is chosen."))
    return tuple(rows)


def sandwich_status_text(result: stc.TrialResult) -> str:
    outcome = result.selected
    return "\n".join([f"{outcome.status}. {stc.STATUS_TEXT[outcome.status]}", *outcome.reasons])


def sandwich_sources_changed(sources: SandwichSources) -> str:
    """"" when the INP and the experimental file on disk are still the files that were read."""
    problems = []
    for what, path, expected in (("INP", sources.model.inp_path, sources.model.sha256),
                                 ("experimental file", sources.unv_path, sources.unv_sha256)):
        try:
            now = _file_sha256(path)
        except OSError as error:
            problems.append(f"the {what} cannot be read ({error})")
            continue
        if now != expected:
            problems.append(f"the {what} changed on disk")
    return "; ".join(problems)


def sandwich_export_unavailable(result: Optional[stc.TrialResult], sources: Optional[SandwichSources]) -> str:
    return stc.export_unavailable(result, None if sources is None else sources.model)


def export_sandwich(result: stc.TrialResult, sources: SandwichSources, folder, stamp: str) -> tuple:
    """The .txt and .csv of the trial values for a manual Abaqus entry. Raises ValueError / OSError; never overwrites."""
    documents = stc.export_documents(result, sources.model, sources.evidence, {
        "path": sources.unv_path, "sha256": sources.unv_sha256, "set_title": sources.set_title,
        "identity": sources.identity.text})
    return stc.write_export(documents, folder, stamp, unchanged=lambda: sandwich_sources_changed(sources))


# ================================================================================================ WINDOWS-PREVIEW-02
# Presentation of results that the services already made: summary tiles and drawings. Nothing is computed beyond a
# percentage or a scaling for the drawing, nothing is paired and nothing is chosen.

WORKFLOW_ORTHOTROPIC, WORKFLOW_ISOTROPIC, WORKFLOW_BEAM, WORKFLOW_FE = ("ORTHOTROPIC_PLATE", "ISOTROPIC_PLATE",
                                                                         "CANTILEVER_BEAM", "FE_MODEL")
WORKFLOW_CHOICES = ((WORKFLOW_ORTHOTROPIC, "Orthotropic plate"), (WORKFLOW_ISOTROPIC, "Isotropic plate"),
                    (WORKFLOW_BEAM, "Cantilever beam"), (WORKFLOW_FE, "FE model (Abaqus)"))
WORKFLOW_TEXT = {
    WORKFLOW_ORTHOTROPIC: ("Free rectangular plate with measured modes: D11, D22, D66 and conditional Ex, Ey, Gxy; with "
                           "E1 = E2, nu12 can be estimated too. No FE model."),
    WORKFLOW_ISOTROPIC: "Free rectangular plate with measured modes: E and, when the records resolve it, nu. No FE model.",
    WORKFLOW_BEAM: "Clamped-free beam with measured bending modes: EI / mu; EI, E and density from the entered mass and "
                   "geometry. Analytical, no FE model.",
    WORKFLOW_FE: "Abaqus shell model (INP), a registered comparison from Analyze, solid and sandwich research modes."}
WARN, PLAIN = "warn", ""


def _tile_state(category: str) -> str:
    return WARN if any(word in category.upper() for word in ("DIAGNOSTIC", "NOT ", "COMPETING", "ALTERNATIVE", "WITHHELD",
                                                             "RANGE")) else PLAIN


def beam_tiles(block: dict) -> tuple:
    """((caption, value, category, state), ...): the quantities of the beam result and its residuals, as the tables give
    them."""
    short = {"EI_per_mu": "EI / mu", "mu": "mu (mass per length)", "EI": "EI", "E_per_rho": "E / density", "E": "E (Young's modulus)",
             "density": "Density"}
    tiles = []
    for (name, value, category, _how), quantity in zip(beam_quantity_rows(block), bae.QUANTITIES):
        missing = value.startswith("NOT_AVAILABLE")
        tiles.append((short.get(quantity, name), "not available" if missing else value,
                      value.replace("NOT_AVAILABLE: ", "") if missing else category, WARN if missing else _tile_state(category)))
    quality = block.get("fit_quality") or {}
    for caption, key in (("FIT residual RMS", "fit_rms_ln"), ("HOLDOUT residual RMS", "holdout_rms_ln")):
        if quality.get(key) is not None:
            tiles.append((caption, f"{quality[key]:.2%}", "ln f, against the analytical beam",
                          WARN if quality[key] > rft.MISFIT_RMS else PLAIN))
    return tuple(tiles)


def isotropic_tiles(block: dict) -> tuple:
    short = {"nu": "nu (Poisson ratio)", "E": "E (Young's modulus)", "G": "G (shear modulus)", "D": "D (flexural rigidity)",
             "density": "Density"}
    tiles = []
    for row, (_name, value, category, _note) in zip(block["quantities"], isotropic_quantity_rows(block)):
        open_ = row["value"] is None
        count = len(row.get("regions") or [])
        if open_:
            value = f"range in {count} separate regions" if count > 1 else value.replace("NOT RESOLVED: ", "")
            category = "NOT RESOLVED, " + ("range shown" if count else "no supported range")
        tiles.append((short.get(row["quantity"], row["quantity"]), value, category, WARN if open_ else _tile_state(category)))
    best = (block.get("minima") or [None])[0]
    if best:
        tiles.append(("FIT residual RMS", _rms(best["fit_rms_ln"]), "ln f, at the lowest minimum",
                      WARN if best["fit_rms_ln"] > rft.MISFIT_RMS else PLAIN))
        if best.get("holdout_rms_ln") is not None:
            tiles.append(("HOLDOUT residual RMS", _rms(best["holdout_rms_ln"]), "ln f, not fitted", PLAIN))
    return tuple(tiles)


def plate_tiles(block: dict) -> tuple:
    """The bending stiffnesses and the conditional constants of a plate result, as its tables give them."""
    tiles = [(name, f"{value} N m", category, _tile_state(category)) for name, value, category in stiffness_rows(block)[:6]]
    tiles += [(name, value, category, _tile_state(category)) for name, value, category in constant_rows(block)
              if category != "NOTE" and "over the stated thickness" not in name][:6]
    return tuple(tiles)


def _finish(figure) -> bytes:
    FigureCanvasAgg(figure)
    out = io.BytesIO()
    figure.savefig(out, format="png", dpi=figure.dpi)
    return out.getvalue()


def frequency_plot(rows, model: str, width: int = 900, height: int = 300, scale: float = 1.0) -> Optional[bytes]:
    """Signed frequency error of the model against every record that has a model frequency (``rows`` of a result:
    record, role, exp_hz, model_hz). FIT and HOLDOUT are drawn apart; a HOLDOUT record was not fitted."""
    rows = [r for r in rows if r.get("model_hz") is not None and r.get("exp_hz")]
    if not rows:
        return None
    figure = Figure(figsize=(width / DPI, height / DPI), dpi=DPI * scale, layout="constrained", facecolor="#ffffff")
    axis = figure.add_subplot(111)
    errors = [100.0 * (r["model_hz"] / r["exp_hz"] - 1.0) for r in rows]
    span = max(max(abs(e) for e in errors), 0.5)
    for role, colour, label in ((rft.FIT, "#2563eb", "FIT"), (rft.HOLDOUT, "#9aa5b1", "HOLDOUT (predicted, not fitted)")):
        places = [i for i, r in enumerate(rows) if r["role"] == role]
        if places:
            axis.bar(places, [errors[i] for i in places], 0.56, color=colour, label=label)
    for place, error in enumerate(errors):
        axis.annotate(f"{error:+.2f} %", (place, error), xytext=(0, 4 if error >= 0 else -4), textcoords="offset points",
                      ha="center", va="bottom" if error >= 0 else "top", fontsize=8, color="#3e4c59")
    axis.axhline(0.0, color="#3e4c59", linewidth=1.0)
    axis.set_ylim(-1.35 * span, 1.35 * span)
    axis.set_xticks(range(len(rows)), [f"rec {r['record']}\n{r['exp_hz']:.1f} Hz" for r in rows], fontsize=8)
    axis.set_ylabel("Model / EXP − 1, %", fontsize=10, color="#52606d")
    # THIN-PLATE-QUICK-ESTIMATION-01: in a narrow drawing the title goes onto a second line instead of being cut
    title = textwrap.fill(f"Frequency error of {model} against the measured records", max(24, int((width - 90) / 8.4)))
    axis.set_title(title, fontsize=11, loc="left", color="#3e4c59")
    axis.grid(True, axis="y", color="#e4e7eb")
    axis.set_axisbelow(True)
    axis.tick_params(colors="#52606d")
    for side in ("top", "right"):
        axis.spines[side].set_visible(False)
    axis.legend(fontsize=9, frameon=False, loc="upper right", ncols=2)
    return _finish(figure)


def mac_plot(row_labels, column_labels, matrix, title: str, width: int = 900, height: int = 320, scale: float = 1.0,
             x_label: str = "", y_label: str = "EXP record") -> Optional[bytes]:
    """A MAC matrix as a picture: one hue, light to dark, every value written in its cell. A drawing of the table; a MAC
    is a diagnostic and names no mode."""
    values = np.asarray(matrix, dtype=float)  # None, an undefined MAC, becomes NaN: an empty cell with a dash
    if values.ndim != 2 or not values.size:
        return None
    figure = Figure(figsize=(width / DPI, height / DPI), dpi=DPI * scale, layout="constrained", facecolor="#ffffff")
    axis = figure.add_subplot(111)
    image = axis.imshow(values, cmap="Blues", vmin=0.0, vmax=1.0, aspect="auto")
    size = 8 if values.shape[1] <= 12 else 6
    if values.size <= 400:
        for (row, column), value in np.ndenumerate(values):
            axis.text(column, row, "—" if math.isnan(value) else f"{value:.2f}", ha="center", va="center", fontsize=size,
                      color="#ffffff" if value > 0.6 else "#1f2933")
    axis.set_xticks(range(values.shape[1]), [str(label) for label in column_labels], fontsize=8)
    axis.set_yticks(range(values.shape[0]), [str(label) for label in row_labels], fontsize=8)
    axis.set_xlabel(x_label, fontsize=9, color="#52606d")
    axis.set_ylabel(y_label, fontsize=9, color="#52606d")
    axis.set_title(title, fontsize=11, loc="left", color="#3e4c59")
    axis.tick_params(length=0, colors="#52606d")
    for side in axis.spines.values():
        side.set_visible(False)
    bar = figure.colorbar(image, ax=axis, shrink=0.9, pad=0.02)
    bar.set_label("MAC", fontsize=9, color="#52606d")
    bar.ax.tick_params(labelsize=8, colors="#52606d")
    return _finish(figure)


def beam_mac_plot(block: dict, width: int = 900, height: int = 300, scale: float = 1.0) -> Optional[bytes]:
    shapes = block.get("shapes")
    if not shapes:
        return None
    return mac_plot([f"{record} ({hz:.1f} Hz)" for record, hz in block["records"]], [f"bending {n}" for n in shapes["modes"]],
                    shapes["mac"], "MAC: measured records against the analytical bending shapes (a diagnostic, not an identity)",
                    width, height, scale, "Analytical clamped-free mode")


def review_mac_plot(review: dict, width: int = 900, height: int = 340, scale: float = 1.0) -> Optional[bytes]:
    if not review or not review.get("mac"):
        return None
    return mac_plot([f"{record} ({hz:.1f} Hz)" for record, hz in review["records"]], review["ranks"], review["mac"],
                    "MAC: measured records against the Ritz modes at the reference constants (a diagnostic, not an identity)",
                    width, height, scale, "Ritz mode (rank at the reference constants)")


def beam_shape_plot(block: dict, width: int = 900, height: int = 260, scale: float = 1.0) -> Optional[bytes]:
    """Every record's measured shape (real part, as the service gives it) at the documented points, beside the
    analytical shape of its ASSIGNED bending mode. Both are scaled to their largest value and the analytical one is
    given the sign that agrees; nothing is fitted to draw it. A record without an assigned mode is drawn alone."""
    shapes = block.get("shapes")
    if not shapes or not shapes.get("measured_real"):
        return None
    x = np.asarray(shapes["positions_mm"], dtype=float)
    order = np.argsort(x)
    assigned = {r["record"]: r for r in shapes["rows"]}
    records = block["records"]
    figure = Figure(figsize=(width / DPI, height / DPI), dpi=DPI * scale, layout="constrained", facecolor="#ffffff")
    axes = figure.subplots(1, len(records), sharey=True, squeeze=False)[0]
    for axis, (record, hz), measured in zip(axes, records, shapes["measured_real"]):
        measured = np.asarray(measured, dtype=float)
        measured = measured / (float(np.max(np.abs(measured))) or 1.0)
        row = assigned.get(record) or {}
        mode = row.get("mode")
        title = f"rec {record}, {hz:.1f} Hz"
        if mode is not None and mode in shapes["modes"]:
            model = np.asarray(shapes["analytical"][shapes["modes"].index(mode)], dtype=float)
            model = model / (float(np.max(np.abs(model))) or 1.0)
            if float(measured @ model) < 0.0:
                model = -model
            axis.plot(x[order], model[order], color="#9aa5b1", linewidth=2.0, label="analytical, assigned mode")
            title += f"\nbending {mode}" + ("" if row.get("mac") is None else f", MAC {row['mac']:.3f}")
        else:
            title += "\nno mode assigned"
        axis.plot(x[order], measured[order], color="#2563eb", linewidth=0, marker="o", markersize=5, label="measured (real part)")
        axis.axhline(0.0, color="#3e4c59", linewidth=0.8)
        axis.set_title(title, fontsize=9, loc="left", color="#3e4c59")
        axis.set_xlabel("from the clamp, mm", fontsize=8, color="#52606d")
        axis.tick_params(labelsize=8, colors="#52606d")
        axis.grid(True, axis="y", color="#e4e7eb")
        axis.set_axisbelow(True)
        for side in ("top", "right"):
            axis.spines[side].set_visible(False)
    axes[0].set_ylabel("scaled to ±1", fontsize=9, color="#52606d")
    handles, labels = axes[0].get_legend_handles_labels()
    if handles:
        figure.legend(handles, labels, loc="outside lower center", ncols=2, fontsize=9, frameon=False)
    return _finish(figure)


# ================================================================================================ THIN-PLATE-QUICK-ESTIMATION-01
# A compact entry to the isotropic estimation: the same service call (``run_isotropic``, nu estimated on its profile),
# with the plate and the correspondence taken from a short form. Nothing is computed, paired or chosen here.

ISO_VIEW_QUICK, ISO_VIEW_DETAILED = "QUICK", "DETAILED"
ISO_VIEW_CHOICES = ((ISO_VIEW_QUICK, "Quick estimation"), (ISO_VIEW_DETAILED, "Detailed workflow"))
QUICK_FIELDS = (("length", "Length (mm)"), ("width", "Width (mm)"), ("thickness", "Thickness (mm)"), ("mass", "Mass (g)"))
QUICK_REFERENCE_NU = 0.3  # numerical only: the nu at which the ranks of the table name the Ritz modes; not a material value
QUICK_DEGREE = 14  # the Ritz basis degree the page has always started with
QUICK_RUN = "Calculate"
QUICK_NOTE = ("Quick estimation of a thin isotropic rectangular plate: a curve-fitted modal file (.unv / .uff), the length, "
              "width, thickness and mass, then Calculate. Young's modulus and, when the records resolve it, the Poisson ratio "
              "are estimated with the Kirchhoff-Ritz model of a plate free on all edges; no modulus, density or Poisson "
              "ratio is entered or assumed. Only frequencies are used. The result is a conditional research estimate of an "
              "ideal plate, not a material property. The detailed workflow adds the shape review at documented points, a "
              "declared and held nu, value categories and sources.")
QUICK_STATEMENT = ("The four values were measured on this plate, and the plate is treated as thin, homogeneous, isotropic "
                   "and rectangular, free on all edges.")
QUICK_CONFIRM = "I confirm this statement"  # short: a check box does not wrap its text
QUICK_CONFIRM_TEXT = ("By ticking this you state that the length, width, thickness and mass entered above were measured on "
                      "this plate, and that the plate is treated as thin, homogeneous, isotropic and rectangular, free on "
                      "all edges (free-free), as it was measured. The program verifies none of this. For a value that is an "
                      "assumption and not a measurement, use the detailed workflow, which records the category and the "
                      "source of every value.")
QUICK_SOURCE = ("Quick estimation: length, width, thickness and mass confirmed by the user as measured on this plate; the "
                "reference nu is a numerical setting")
QUICK_ADVANCED_TEXT = (f"Numerical settings, not material values. Reference nu (default {QUICK_REFERENCE_NU:g}): the nu at "
                       "which the ranks of the table name the Ritz modes; the estimate follows each of those modes by its "
                       "Ritz shape over the whole range of nu, so the reference is not the result. Ritz basis degree "
                       f"(default {QUICK_DEGREE}): the polynomial degree of the Kirchhoff-Ritz basis, a whole number from 4 "
                       "to 24.")
QUICK_RANK_NOTE = ("Proposed ranks: the frequency order of the records. This is an UNVERIFIED hypothesis: no shape was "
                   "compared and nothing was paired by fit. Check or correct the ranks and the roles, then confirm them.")
QUICK_RANK_TEXT = ("Rank: the place of the plate mode (elastic, counted from the lowest) that the record is taken to be. FIT: "
                   "the record is used for the estimate. HOLDOUT: it is predicted only. EXCLUDED: not used, by your choice; "
                   "the program excludes no record, the first one included, and no other record takes the place of an "
                   "excluded one. A missed or doubled mode in the file makes the frequency order wrong: correct the ranks "
                   "then. The plate's length and width are taken as entered; no orientation is inferred from frequencies.")
QUICK_FIX = "I confirm these ranks and roles"
QUICK_STATE_NONE = "Choose the modal file, enter the four values, confirm them and the ranks, then Calculate."
QUICK_STATE_READ = "Modal file read. Enter the four values, confirm them, check and confirm the ranks and roles, then Calculate."


def quick_plate(texts: dict, nu_text: str) -> tuple:
    """(plate or None, problems) of the quick form: four measured values and the numerical reference nu."""
    problems = []
    values = {key: _number(texts.get(key, ""), caption, problems) for key, caption in QUICK_FIELDS}
    nu = _number(nu_text, "Reference nu (Advanced settings)", problems)
    if problems:
        return None, problems
    plate = rre.Plate(values["length"], values["width"], values["thickness"], values["mass"], nu,
                      (rre.MEASURED,) * 4 + (rre.DECLARED,), QUICK_SOURCE, reference=spe.NEUTRAL_REFERENCE)
    problems = sip.plate_problems(plate) + sip.nu_problems(nu, "reference nu")
    return (None if problems else plate), problems


def quick_degree(text: str) -> Optional[int]:
    text = str(text).strip()
    return int(text) if text.isdigit() and 4 <= int(text) <= 24 else None


def quick_observations(records, rows: dict) -> tuple:
    """The observations the table states: ``rows`` {record: (rank text, role)}. Every record needs a role, and every
    record that is not EXCLUDED a whole rank; nothing is completed. Raises ValueError (the service's own refusals too)."""
    problems, declared, holdout, excluded = [], {}, [], []
    for record, _hz in records:
        text, role = rows.get(record, ("", ""))
        text = str(text).strip()
        if role == rft.EXCLUDED:
            excluded.append(record)
            continue
        if role not in (rft.FIT, rft.HOLDOUT):
            problems.append(f"record {record} has no role")
            continue
        if role == rft.HOLDOUT:
            holdout.append(record)
        if not text:
            problems.append(f"record {record} has no rank")
        elif not text.isdigit() or int(text) < 1:
            problems.append(f"record {record}: the rank '{text}' is not a whole number from 1")
        else:
            declared[record] = int(text)
    if problems:
        raise ValueError("The correspondence is incomplete: " + "; ".join(problems) + ".")
    observations = rft.observations_by_rank(records, holdout=holdout, excluded=excluded, declared=declared)
    rft.validate_correspondence(observations)
    return observations


# ================================================================================================ MATERIAL-ESTIMATION-NU-GUI-01
# The third estimation form of the orthotropic plate: E1 = E2, G12 and an estimated nu12, by the research service
# ``orthotropic_nu_profile`` (its own profile, its own persistence). Nothing is solved, paired or chosen here: the rows
# below render the service's block, and the saved file is the service's strict document inside a small envelope that
# keeps the identity of the experimental file.

NU_FORM = "E1=E2, G12, nu12 estimated"  # the third item of "Fitted inputs"; the first two are rft.TIED and rft.FREE
FORMS = (rft.TIED, rft.FREE, NU_FORM)
NU_REFERENCE_NU = 0.3  # numerical: where the fixed ranks name the Ritz modes; not a material value, not a start
NU_REFERENCE_RATIO = 0.1  # numerical G12 / E of that point: the geometric middle of the searched 0.001 to 10
NU_GRID_OPTIONS: dict = {}  # empty: the service's own grid; the page tests make it coarser (a test seam, no setting)
NU_GUI_SCHEMA = "material-estimation-nu-gui/1"
NU_FILTER = "Orthotropic nu12 estimation (*.json)"
NU_TITLE = "3. Result: E1 = E2, G12 and an estimated nu12"
NU_INTRO = ("Estimated from the FIT frequencies of a free orthotropic plate with E1 = E2 along the plate edges: the "
            "bending stiffnesses D11 = D22, D12, D66 and, when the FIT records resolve it, nu12 with E1 = E2 and G12. "
            "nu12 is searched over its whole numerical range; no nu12 is entered or assumed.")
NU_FORM_NOTE = ("nu12 is estimated in this form: the nu12 of the plate form is not used and is not saved. The shape "
                "review stays optional; no measured shape enters the estimate.")
NU_REFERENCE_CAPTION = "Reference nu12 (branch tracking only)"
NU_RATIO_CAPTION = "Reference G12 / E (branch tracking only)"
NU_SD_CAPTION = "Declared SD of ln f (optional)"
NU_REFERENCE_TEXT = (
    "Branch-tracking reference, not material values. The ranks of section 2 name the Ritz modes AT THIS POINT (nu12, "
    "G12 / E); each mode is then followed by its Ritz shape over the whole searched range, so the reference is neither "
    "the result nor a starting guess. Choose a point where the frequency order of the Ritz modes is the order you "
    f"assigned. Defaults: nu12 {NU_REFERENCE_NU:g} (the reference nu of the isotropic route) and G12 / E "
    f"{NU_REFERENCE_RATIO:g} (the geometric middle of the searched 0.001 to 10). A point near an end of the range leaves "
    "most of the plane unfollowable (inadmissible). Declared SD of ln f: the standard uncertainty of each measured ln f "
    "(for example 0.002), for a conditional statistical interval; empty: the interval from the FIT residuals only.")
NU_PRESENTATION_TEXT = {"CONDITIONAL_RESEARCH_ESTIMATE": "CONDITIONAL RESEARCH ESTIMATE (nu12 resolved)",
                        "DIAGNOSTIC_ONLY": "DIAGNOSTIC ONLY: no engineering constant is released"}
NU_QUANTITY_HEADERS = ("Quantity", "Value", "Category", "Diagnostic range (not a confidence interval)",
                       "Conditional 95 % interval")
NU_FREQUENCY_HEADERS = ("EXP record", "Role", "Ritz rank at the reference", "Rank at the estimate", "EXP (Hz)",
                        "Model (Hz)", "Error (model / EXP - 1)", "Branch")
NU_MINIMA_HEADERS = ("Minimum", "nu12", "G12 / E", "E1 = E2 (MPa)", "G12 (MPa)", "FIT RMS (ln f)", "HOLDOUT RMS (ln f)",
                     "Status")
NU_REJECTED_HEADERS = ("Rejected candidate", "nu12", "G12 / E", "FIT RMS (ln f)", "Why it is not evidence")
NU_INTERVAL_HEADERS = ("Kind", "Method", "nu12", "Status")
NU_SENSITIVITY_HEADERS = ("Input", "How", "Status", "d nu12 / d ln input", "d ln E / d ln input",
                          "d ln G12 / d ln input", "d ln D11 / d ln input", "d ln D66 / d ln input")
NU_INFLUENCE_HEADERS = ("FIT record", "d ln E / d ln f", "d ln G12 / d ln f", "d nu12 / d ln f")
NU_TRACKING_HEADERS = ("Branch tracking", "Value")
NU_POLICY_HEADERS = ("Numerical policy", "Value", "Status")
NU_KIND_HEADERS = ("What it is", "Kind", "Values")
NU_STATEMENT_HEADERS = ("Statement", "Value")


def nu_plate(texts: dict, categories: dict, choices: dict) -> tuple:
    """(plate or None, problems) of the standalone plate form for the estimated-nu12 form. Its nu12 is not an input
    here: a neutral number stands in its place for the form's own checks; the service neither reads nor saves it."""
    texts = {**texts, "nu12": "0"}
    categories = {**categories, "nu12": rre.DECLARED}
    return parse_plate(texts, categories, choices, standalone=True)


def nu_references(nu_text: str, ratio_text: str, sd_text: str) -> tuple:
    """({reference_nu, reference_ratio, frequency_sd_ln} or None, problems) of the advanced settings. Nothing is
    defaulted here; the fields start with the documented defaults."""
    problems = []
    nu = _number(nu_text, NU_REFERENCE_CAPTION, problems)
    ratio = _number(ratio_text, NU_RATIO_CAPTION, problems)
    sd = None
    if str(sd_text).strip():
        sd = _number(sd_text, "Declared SD of ln f", problems)
        if not problems and not 0.0 < sd < 0.5:
            problems.append("The declared SD of ln f must be above 0 and below 0.5.")
    return ({"reference_nu": nu, "reference_ratio": ratio, "frequency_sd_ln": sd} if not problems else None), problems


def nu_request(plate: rre.Plate, observations, references: dict, degree: int) -> onp.ProfileRequest:
    return onp.ProfileRequest(plate, tuple(observations), references["reference_nu"], references["reference_ratio"],
                              degree=degree, frequency_sd_ln=references["frequency_sd_ln"], **NU_GRID_OPTIONS)


def check_nu_request(request: onp.ProfileRequest) -> None:
    """The service's own check of a profile request, unchanged; raises ValueError with the reason."""
    onp.check_request(request)


def nu_request_of(block: dict) -> onp.ProfileRequest:
    """The request a shown estimated-nu12 result was made with."""
    asked = block["request"]
    observations = tuple(rft.Observation(int(a[0]), float(a[3]), a[1], int(a[2] or 0)) for a in block["assignments"])
    return onp.ProfileRequest(onp.plate_from_inputs(block["plate"]), observations, asked["reference_nu"], asked["reference_ratio"],
                              degree=int(asked["degree"]), nu_step=asked["nu_step"], ln_ratio_step=asked["ln_ratio_step"],
                              tracking_check=bool(asked["tracking_check"]))


def nu_source(pset: spe.PlateModalSet) -> dict:
    """The identity of the experimental file that is saved with a result (as read; never re-read when opened)."""
    s = pset.source
    return {"experimental_file": str(s.get("experimental_file", "")),
            "experimental_path": str(s.get("experimental_path", "")),
            "experimental_sha256": str(s.get("experimental_sha256", "")),
            "experimental_size": int(s.get("experimental_size", 0) or 0),
            "modal_set_title": str(s.get("modal_set_title", "")),
            "other_fitted_sets": [str(title) for title in s.get("other_fitted_sets", [])],
            "records": [[int(record), float(hz)] for record, hz in pset.records]}


def run_nu(pset: spe.PlateModalSet, request: onp.ProfileRequest, cancel: threading.Event, progress) -> Optional[dict]:
    """``orthotropic_nu_profile.run_profile`` once the experimental file is confirmed to be the file that was read."""
    _standalone_unchanged(pset)
    return onp.run_profile(request, cancel, progress)


def nu_confirmation_text(pset: spe.PlateModalSet, request: onp.ProfileRequest) -> str:
    plate = request.plate
    categories = dict(zip(rre.INPUT_NAMES, plate.categories))
    lowest = min(request.observations, key=lambda o: (o.hz, o.record))
    nu_grid, ln_grid = onp.grids(request)
    lines = ["Run ONE research estimation of an orthotropic Kirchhoff-Ritz plate with E1 = E2 and an UNKNOWN nu12?", "",
             f"Modal file: {pset.source.get('experimental_file', '')}, SHA-256 "
             f"{str(pset.source.get('experimental_sha256', ''))[:16]}…, {pset.source.get('modal_set_title', '')}",
             "FE model: none. Material properties: none entered or assumed. E1 = E2 along the plate edges (declared).",
             f"nu12 is ESTIMATED over {onp.NU_LOW:g} to {onp.NU_HIGH:g} ({len(nu_grid)} grid nodes), G12 / E over "
             f"{onp.RATIO_LOW:g} to {onp.RATIO_HIGH:g} ({len(ln_grid)} nodes); E follows in closed form at every point.",
             f"Branch-tracking reference (numerical, not a material value): nu12 {request.reference_nu:g}, G12 / E "
             f"{request.reference_ratio:g}.",
             "No unique nu12, E or G12 is reported unless the FIT records resolve nu12. No MAC enters the estimate.", "",
             "Fixed correspondence (the Ritz mode of this rank at the reference, followed by Ritz shape):"]
    for o in sorted(request.observations, key=lambda item: item.record):
        lines.append(f"  record {o.record} ({o.hz:.4f} Hz): {o.role}" + ("" if o.role == rft.EXCLUDED else
                                                                         f", Ritz rank {o.surrogate_rank}"))
    lines.append(f"Lowest measured record {lowest.record}: {lowest.role}"
                 + (" BY YOUR CHOICE (the program does not drop it)." if lowest.role == rft.EXCLUDED else "."))
    lines += ["Shapes: not compared; the ranks are an UNVERIFIED frequency-rank hypothesis.", "",
              f"Fixed inputs: length {plate.length_mm:g} mm ({categories['length']}), width {plate.width_mm:g} mm "
              f"({categories['width']}), thickness {plate.thickness_mm:g} mm ({categories['thickness']}), mass "
              f"{plate.mass_g:g} g ({categories['mass']}).", f"Source of these values: {plate.inputs_source}",
              f"Ritz basis degree {request.degree}. Declared SD of ln f: "
              + ("none" if request.frequency_sd_ln is None else f"{request.frequency_sd_ln:g}") + ".",
              "This takes one to a few minutes; progress is shown and it can be cancelled.", "",
              "Model assumptions:"] + [f"  - {text}" for text in onp.ASSUMPTIONS]
    lines += ["", "Research only: a conditional estimate of an ideal plate. It is not a material property, it changes no "
                  "production status, and this confirmation is not a scientific approval of any value."]
    return "\n".join(lines)


def nu_presentation_text(block: dict) -> str:
    p = block["presentation"]
    return (NU_PRESENTATION_TEXT.get(p["kind"], p["kind"]) + ". nu12: " + block["nu_resolution"]["verdict"] + ". "
            + " ".join(p["reasons"]) + " | " + block["label"])


def _released(block: dict) -> bool:
    return block["presentation"]["kind"] == "CONDITIONAL_RESEARCH_ESTIMATE"


def _span(values, form: str) -> str:
    return "—" if not values else f"{form.format(values[0])} to {form.format(values[1])}"


def _region_spans(rng: dict, key: str, form: str) -> str:
    """The extent of a quantity in every separate region of the diagnostic range; never one span over the gaps."""
    return " or ".join(form.format(r[key][0]) if r[key][0] == r[key][1] else _span(r[key], form)
                       for r in rng.get("regions") or []) or "—"


NU_REGION_END_TEXT = {onp.END_OF_RANGE: "end of the searched range", onp.ABOVE_LEVEL: "above the level",
                      onp.INADMISSIBLE_POINT: "inadmissible (not evidence)", onp.FAILED_POINT: "failed (not evidence)"}
NU_HISTORICAL = "HISTORICAL, UNVERIFIED"  # saved interval ends without a record of the admissibility of their refits
NU_HISTORICAL_TEXT = ("the ends are shown as they were saved by an earlier version, which did not record whether the refits at "
                      "them were admissible; not a currently justified confidence interval")


def _historical_ends(item: Optional[dict]) -> Optional[list]:
    """The saved ends of an interval of an earlier version (no admissibility record): values to show, never justified."""
    interval = (item or {}).get("interval") or {}
    return interval["nu12"] if interval.get("nu12") and "crossing_admissibility" not in interval else None


def _nu_statistical_text(block: dict) -> str:
    """The statistical cell of nu12: the justified interval, else the historical ends named so, else nothing given."""
    interval = _justified_interval(block)
    if interval and block["engineering_constants"]["best"] is not None:
        return f"{interval[0]:.4f} to {interval[1]:.4f}"
    stats = block.get("statistics") or {}
    for key, caption in (("declared_sd", "declared SD"), ("residual_sd", "SD of the FIT residuals")):
        ends = _historical_ends(stats.get(key))
        if ends:
            return f"not justified; {NU_HISTORICAL} ({caption}): {_span(ends, '{:.4f}')}"
    return "not given: not statistically justified"


def _justified_interval(block: dict) -> Optional[tuple]:
    """(low, high, method) of the first statistically justified nu12 interval, or None."""
    stats = block.get("statistics") or {}
    for key in ("declared_sd", "residual_sd"):
        item = stats.get(key)
        if item and item.get("justified") and (item.get("interval") or {}).get("nu12"):
            low, high = item["interval"]["nu12"]
            return low, high, item["method"]
    return None


def nu_quantity_rows(block: dict) -> tuple:
    """The bending stiffnesses first, then the engineering constants: a number only where the service reports one,
    with the diagnostic range beside it and a statistical interval only where it is justified."""
    stiffness = block["bending_stiffness"]["best"]
    constants = block["engineering_constants"]["best"]
    rng = block["nu_resolution"].get("diagnostic_range") or {}
    released = _released(block)
    bending_kind = "ESTIMATED (conditional)" if released else "DIAGNOSTIC ONLY"
    rows = []
    for name, key in (("D11 = D22", "D11"), ("D12", "D12"), ("D66", "D66"), ("H = D12 + 2 D66", "H")):
        rows.append((f"{name} (N m)", f"{stiffness[key]:.5g}", bending_kind, _region_spans(rng, key, "{:.5g}"), "—"))
    for name, key, form in (("E1 = E2 (MPa)", "E", "{:.0f}"), ("G12 (MPa)", "G12", "{:.0f}"), ("nu12", "nu12", "{:.4f}")):
        value = None if constants is None else constants["E1 = E2" if key == "E" else key]
        if value is None:
            shown, kind = "NOT RESOLVED", "NOT REPORTED: no unique value"
        else:
            shown, kind = form.format(value), "CONDITIONAL RESEARCH ESTIMATE" if released else "DIAGNOSTIC ONLY"
        rows.append((name, shown, kind, _region_spans(rng, key, form), _nu_statistical_text(block) if key == "nu12" else "—"))
    return tuple(rows)


def nu_tiles(block: dict) -> tuple:
    """((caption, value, category, state), ...): the quantities as the quantity table gives them, then the residuals."""
    tiles = []
    count = len((block["nu_resolution"].get("diagnostic_range") or {}).get("regions") or [])
    for name, value, kind, span, _stat in nu_quantity_rows(block):
        resolved = value != "NOT RESOLVED"
        shown = f"range {span}" if count < 2 else f"range in {count} separate regions"
        if not count:
            shown = "no supported range"
        tiles.append((name, value if resolved else shown, kind if resolved else
                      "NOT RESOLVED, " + ("range shown" if count else "no supported range"),
                      PLAIN if resolved and "DIAGNOSTIC" not in kind else WARN))
    quality = block["fit_quality"]
    tiles.append(("FIT residual RMS", _rms(quality["fit_rms_ln"]),
                  "ln f, at the best admissible point" if block["best"]["admissible"] else
                  "ln f, at an inadmissible point: not evidence",
                  WARN if quality["fit_rms_ln"] > rft.MISFIT_RMS else PLAIN))
    if quality.get("holdout_rms_ln") is not None:
        tiles.append(("HOLDOUT residual RMS", _rms(quality["holdout_rms_ln"]), "ln f, not fitted",
                      WARN if quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES else PLAIN))
    return tuple(tiles)


def nu_frequency_rows(block: dict) -> tuple:
    rows = []
    for r in block["rows"]:
        if r["role"] == rft.EXCLUDED:
            rows.append((str(r["record"]), r["role"], "—", "—", f"{r['exp_hz']:.4f}", "—", "—", "not used"))
            continue
        rows.append((str(r["record"]), r["role"], str(r["rank"]), str(r["rank_now"]), f"{r['exp_hz']:.4f}",
                     f"{r['model_hz']:.4f}", f"{math.expm1(r['ln_after']):+.3%}", r["branch"]))
    return tuple(rows)


def nu_frequency_plot_rows(block: dict) -> list:
    """The rows in the form ``frequency_plot`` draws."""
    return [{"record": r["record"], "role": r["role"], "rank": r["rank"], "exp_hz": r["exp_hz"], "ritz_hz": r["model_hz"],
             "ln_after": r["ln_after"]} for r in block["rows"]]


def nu_minima_rows(block: dict) -> tuple:
    competing = {round(m["nu"], 9) for m in block["nu_resolution"].get("competing") or []}
    rows = []
    for number, m in enumerate(block["minima"], start=1):
        status = ["lowest admissible minimum" if number == 1 else
                  "competing within the diagnostic level" if round(m["nu"], 9) in competing else "higher minimum"]
        if m.get("boundary"):
            status.append("at an end of the range: " + ", ".join(map(str, m["boundary"])))
        if m.get("next_to_inadmissible"):
            status.append("next to an inadmissible region")
        if not (m.get("refinement") or {}).get("settled", True):
            status.append("refinement not settled")
        rows.append((str(number), f"{m['nu']:.4f}", f"{m['ratio']:.4g}", f"{m['E']:.0f}", f"{m['G12']:.0f}",
                     _rms(m["fit_rms_ln"]), "—" if m.get("holdout_rms_ln") is None else _rms(m["holdout_rms_ln"]),
                     "; ".join(status) + ("" if number == 1 else "; not chosen")))
    return tuple(rows)


def nu_rejected_rows(block: dict) -> tuple:
    """Minima of the grid at points that are not evidence (a FIT branch not followed, or the two tracking paths
    disagree). They are listed apart and never chosen."""
    rows = []
    for number, m in enumerate(block.get("inadmissible_minima") or [], start=1):
        why = ", ".join(m.get("inadmissible_because") or ())
        if m.get("lost_fit_records"):
            why += "; FIT records not followed: " + ", ".join(map(str, m["lost_fit_records"]))
        rows.append((f"inadmissible minimum {number}", f"{m['nu']:.4f}", f"{m['ratio']:.4g}", _rms(m["fit_rms_ln"]), why))
    return tuple(rows)


def nu_interval_rows(block: dict) -> tuple:
    """The diagnostic range and the statistical intervals, each on its own row and never merged. A statistical
    interval that is not justified gives no numbers, except the saved ends of an earlier version, named as historical."""
    rows = []
    rng = block["nu_resolution"].get("diagnostic_range")
    if rng:
        regions = rng.get("regions") or []
        method = f"admissible profile points and refined minima within {rng['level_fit_rms_ln']:.1%} FIT RMS"
        if len(regions) > 1:
            rows.append(("DIAGNOSTIC RANGE, not a confidence interval", method, f"{len(regions)} separate regions",
                         f"NOT one interval; the outer extrema {_span(rng['nu12'], '{:.4f}')} are not a supported range: "
                         "the gaps are not supported"))
        for number, r in enumerate(regions, start=1):
            title = (f"DIAGNOSTIC REGION {number} of {len(regions)}, not a confidence interval" if len(regions) > 1 else
                     "DIAGNOSTIC RANGE, not a confidence interval")
            rows.append((title, method, _region_spans({"regions": [r]}, "nu12", "{:.4f}"),
                         ("" if len(regions) > 1 else "one region at the grid spacing; ")
                         + f"below it: {NU_REGION_END_TEXT[r['ends']['lower']]}; above it: "
                         + NU_REGION_END_TEXT[r["ends"]["upper"]]))
        if not regions:
            rows.append(("DIAGNOSTIC RANGE, not a confidence interval", method, "none", "no admissible point fits within the "
                         "level"))
    stats = block.get("statistics") or {}
    for key, caption in (("declared_sd", "with the declared SD"), ("residual_sd", "with the SD of the FIT residuals")):
        item = stats.get(key)
        title = f"CONDITIONAL STATISTICAL INTERVAL {caption}"
        if not item:
            rows.append((title, "—", "not given", "not made" + (": no SD was declared" if key == "declared_sd" else "")))
            continue
        nu12 = (item.get("interval") or {}).get("nu12")
        if item.get("justified") and nu12:
            rows.append((title, item["method"], _span(nu12, "{:.4f}"),
                         f"justified; {stats.get('confidence', 0.95):.0%}, conditional on the model and the correspondence"))
        elif _historical_ends(item):
            rows.append((title, item["method"], f"{NU_HISTORICAL}: {_span(nu12, '{:.4f}')}",
                         f"NOT JUSTIFIED: {NU_HISTORICAL_TEXT}. Reasons: " + "; ".join(item["not_justified_because"])))
        else:
            rows.append((title, item["method"], "not given",
                         "NOT JUSTIFIED: " + "; ".join(item.get("not_justified_because") or ["no interval"])))
    return tuple(rows)


def nu_sensitivity_rows(block: dict) -> tuple:
    rows = []
    for row in block["sensitivity"]["rows"]:
        values = row.get("values")
        cells = tuple("—" if values is None else f"{values[q]:+.4g}" for q in ("nu12", "ln_E", "ln_G12", "ln_D11", "ln_D66"))
        rows.append((row["input"], row["method"], row["status"]) + cells)
    return tuple(rows)


def nu_influence_rows(block: dict) -> tuple:
    frequency = block["sensitivity"].get("frequency")
    if not frequency:
        return ()
    matrix = frequency["d_parameter_d_ln_f"]
    return tuple((str(record),) + tuple(f"{matrix[i][column]:+.4g}" for i in range(3))
                 for column, record in enumerate(frequency["records"]))


def nu_tracking_rows(block: dict) -> tuple:
    t, s, ident = block["tracking"], block["search"], block["identifiability"]
    condition = ident.get("condition_number")
    return (("Grid nu12", f"{s['nu12']['searched'][0]:g} to {s['nu12']['searched'][1]:g}, step "
                          f"{s['nu12']['actual_step']:.4g}, {s['nu12']['nodes']} nodes"),
            ("Grid G12 / E", f"{s['G12_over_E']['searched'][0]:g} to {s['G12_over_E']['searched'][1]:g}, ln step "
                             f"{s['ln_G12_over_E']['actual_step']:.4g}, {s['ln_G12_over_E']['nodes']} nodes"),
            ("Tracking paths", ", ".join(t["paths"])), ("Grid nodes", str(t["nodes"])),
            ("Inadmissible nodes", f"{t['inadmissible_nodes']} ({t['inadmissible_fraction']:.0%})"),
            ("Nodes with a FIT branch not followed", str(t["fit_branch_lost_nodes"])),
            ("Nodes where the two paths disagree", str(t["path_disagreement_nodes"])),
            ("Degenerate nodes (close-mode clusters)", str(t["degenerate_nodes"])), ("Ritz solves", str(block["solves"])),
            (f"Convergence (Ritz degree + {onp.CONVERGENCE_DEGREES})", block["convergence"]["status"]
             + (f": {block['convergence']['reason']}" if block["convergence"].get("reason") else "")),
            ("Practical rank (ln E, ln G12, nu12)", f"{ident.get('practical_rank')} of 3"
             + ("" if condition is None else f", condition number {condition:.4g}")),
            ("Statement", t["statement"]))


def nu_policy_rows(block: dict) -> tuple:
    return tuple((p["name"], ", ".join(map(str, p["value"])) if isinstance(p["value"], list) else str(p["value"]),
                  p["status"]) for p in block["numerical_policies"])


def nu_kind_rows(block: dict) -> tuple:
    k = block["parameter_kinds"]
    ref, entered = k["numerical_reference"], k["entered_inputs"]
    prior = k["material_prior"]["declared"]
    return (("Branch-tracking reference", ref["kind"], f"nu12 {ref['nu12']:g}, G12 / E {ref['G12_over_E']:g}, Ritz "
                                                      f"degree {ref['ritz_degree']}"),
            ("Entered plate", entered["kind"], f"{entered['length_mm']:g} x {entered['width_mm']:g} x "
                                               f"{entered['thickness_mm']:g} mm, {entered['mass_g']:g} g; source: "
                                               f"{entered['source']}"),
            ("Model assumptions", k["model_assumptions"]["kind"], f"{len(k['model_assumptions']['items'])} statements"),
            ("Material prior", k["material_prior"]["kind"], "none declared" if prior is None else str(prior)),
            ("Estimated", k["estimated"]["kind"], ", ".join(k["estimated"].get("engineering_constants") or {})
             or "no engineering constant (nu12 not resolved)"))


def nu_statement_rows(block: dict) -> tuple:
    resolution = block["nu_resolution"]
    rows = [("Presentation", block["presentation"]["kind"]), ("nu12", resolution["verdict"])]
    rows += [("Why nu12 is not resolved", reason) for reason in resolution.get("reasons") or []]
    rows += [("Note", note) for note in resolution.get("notes") or []]
    rows += [("Sampling", (resolution.get("diagnostic_range") or {}).get("sampling") or "—"),
             ("Spectral fit", block["fit_quality"]["statement"]), ("Correspondence", block["correspondence"]["statement"]),
             ("Statistics", block["statistics"]["statement"]), ("Physical validity", block["validity"])]
    rows += [("Assumption", text) for text in block["assumptions"]]
    return tuple(rows)


def nu_counts_text(block: dict) -> str:
    """One line on the Results tab: what else the profile holds (its tables are on Diagnostics)."""
    competing = len(block["nu_resolution"].get("competing") or [])
    rejected = len(block.get("inadmissible_minima") or [])
    return (f"Minima: {len(block['minima'])} admissible ({competing} competing within the diagnostic level, none "
            f"chosen); {rejected} rejected at inadmissible points (not evidence). Inadmissible grid nodes: "
            f"{block['tracking']['inadmissible_fraction']:.0%}.")


def nu_profile_plot(block: dict, width: int = 900, height: int = 340, scale: float = 1.0) -> Optional[bytes]:
    """FIT and HOLDOUT residual RMS over nu12 at the admissible profile points; inadmissible stretches are shaded and
    break the line; the separate regions within the diagnostic level are bars on the axis; admissible minima are numbered,
    rejected ones crossed. A drawing of the saved profile."""
    points = block["profile"]
    if len(points) < 2:
        return None
    figure = Figure(figsize=(width / DPI, height / DPI), dpi=DPI * scale, layout="constrained", facecolor="#ffffff")
    axis = figure.add_subplot(111)
    nu = [p["nu"] for p in points]
    axis.plot(nu, [100.0 * p["fit_rms_ln"] if p["admissible"] else float("nan") for p in points], color="#2563eb",
              linewidth=2.0, label="FIT (admissible points)")
    if any(p.get("holdout_rms_ln") is not None for p in points):
        axis.plot(nu, [100.0 * p["holdout_rms_ln"] if p["admissible"] and p.get("holdout_rms_ln") is not None
                       else float("nan") for p in points], color="#9aa5b1", linewidth=2.0, label="HOLDOUT (not fitted)")
    half = (nu[-1] - nu[0]) / max(len(nu) - 1, 1) / 2.0
    shaded = False
    for p in points:
        if not p["admissible"]:
            axis.axvspan(p["nu"] - half, p["nu"] + half, color="#e4e7eb", linewidth=0,
                         label=None if shaded else "inadmissible: branch not followed")
            shaded = True
    axis.axhline(100.0 * rft.MISFIT_RMS, color="#3e4c59", linewidth=1.0, linestyle="--")
    axis.annotate("diagnostic level", (nu[0], 100.0 * rft.MISFIT_RMS), xytext=(4, 4), textcoords="offset points",
                  fontsize=9, color="#52606d")
    for number, m in enumerate(block["minima"], start=1):
        axis.plot([m["nu"]], [100.0 * m["fit_rms_ln"]], marker="o", markersize=8,
                  color="#1f2933" if number == 1 else "#ffffff", markeredgecolor="#1f2933", linestyle="none")
        axis.annotate(f"{number}", (m["nu"], 100.0 * m["fit_rms_ln"]), xytext=(0, 9), textcoords="offset points",
                      ha="center", fontsize=9, color="#3e4c59")
    for m in block.get("inadmissible_minima") or []:
        axis.plot([m["nu"]], [100.0 * m["fit_rms_ln"]], marker="x", markersize=8, color="#7b8794", linestyle="none")
    for number, region in enumerate((block["nu_resolution"].get("diagnostic_range") or {}).get("regions") or []):
        low, high = region["nu12"]  # one bar per region, on the axis: a gap between regions stays open
        axis.plot([low, high], [0.0, 0.0], color="#0f766e", linewidth=6.0, solid_capstyle="butt", clip_on=False, zorder=4,
                  marker="|", markersize=10, label=None if number else "within the diagnostic level, by region")
    axis.set_xlabel("nu12 (the whole searched range)", fontsize=10, color="#52606d")
    axis.set_ylabel("Residual RMS, % (ln f)", fontsize=10, color="#52606d")
    axis.set_title("Profile over nu12 (minima numbered, rejected ones crossed)", fontsize=11, loc="left",
                   color="#3e4c59")
    axis.set_ylim(bottom=0.0)
    axis.grid(True, axis="y", color="#e4e7eb")
    axis.set_axisbelow(True)
    for side in ("top", "right"):
        axis.spines[side].set_visible(False)
    axis.legend(fontsize=9, frameon=False)
    FigureCanvasAgg(figure)
    out = io.BytesIO()
    figure.savefig(out, format="png", dpi=figure.dpi)
    return out.getvalue()


def nu_summary_text(block: dict, source: dict, saved_from: str = "") -> str:
    """The readable record of an estimated-nu12 result. A rendering of the block; nothing is calculated for it."""
    plate, request = block["plate"], block["request"]
    lines = ["RESEARCH SUMMARY - orthotropic plate, E1 = E2, G12 and an estimated nu12 (Kirchhoff-Ritz)", "=" * 78,
             block["label"], ""]
    if saved_from:
        lines += [f"Rendered from the saved file {saved_from}. Its profile is shown as saved; the resolution of nu12, the "
                  "reported quantities and every verdict were computed again from it. No calculation was run.", ""]
    lines += [f"Modal file: {source['experimental_file']}, SHA-256 {source['experimental_sha256']}, "
              f"{source['experimental_size']} bytes; modal set {source['modal_set_title']}.",
              f"Entered plate: {plate['length_mm']:g} x {plate['width_mm']:g} x {plate['thickness_mm']:g} mm, mass "
              f"{plate['mass_g']:g} g; source: {plate['inputs_source']}.",
              f"Branch-tracking reference (numerical, not a material value): nu12 {request['reference_nu']:g}, G12 / E "
              f"{request['reference_ratio']:g}; Ritz degree {request['degree']}; declared SD of ln f: "
              + ("none" if request["frequency_sd_ln"] is None else f"{request['frequency_sd_ln']:g}") + ".",
              "Status: " + nu_presentation_text(block), nu_counts_text(block), ""]
    sections = [("Quantities", NU_QUANTITY_HEADERS, nu_quantity_rows(block)),
                ("Frequencies: FIT and HOLDOUT", NU_FREQUENCY_HEADERS, nu_frequency_rows(block)),
                ("Ranges and intervals (kept apart)", NU_INTERVAL_HEADERS, nu_interval_rows(block)),
                ("Admissible minima of the profile (none chosen beyond the lowest)", NU_MINIMA_HEADERS,
                 nu_minima_rows(block)),
                ("Rejected candidates at inadmissible points (not evidence)", NU_REJECTED_HEADERS, nu_rejected_rows(block)),
                ("Input sensitivity at the best point", NU_SENSITIVITY_HEADERS, nu_sensitivity_rows(block)),
                ("Frequency influence d p / d ln f (linearized)", NU_INFLUENCE_HEADERS, nu_influence_rows(block)),
                ("Branch tracking and convergence", NU_TRACKING_HEADERS, nu_tracking_rows(block)),
                ("What each number is", NU_KIND_HEADERS, nu_kind_rows(block)),
                ("Numerical policies (provisional research policies, not accepted thresholds)", NU_POLICY_HEADERS,
                 nu_policy_rows(block)),
                ("Statements", NU_STATEMENT_HEADERS, nu_statement_rows(block))]
    for title, headers, rows in sections:
        lines += [title, "-" * len(title)] + (_text_table(headers, rows) if rows else ["(none)"]) + [""]
    lines += ["This summary is a research record. It releases no material property and changes no production status."]
    return "\n".join(lines) + "\n"


_SOURCE_KEYS = {"experimental_file", "experimental_path", "experimental_sha256", "experimental_size", "modal_set_title",
                "other_fitted_sets", "records"}


def nu_export_document(block: dict, source: dict) -> dict:
    """The service's own strict document, unchanged, with the identity of the experimental file beside it."""
    document = {"schema": NU_GUI_SCHEMA, "label": onp.LABEL, "source": dict(source), "profile": onp.export_document(block)}
    json.dumps(document, allow_nan=False)
    return document


def is_nu_export(path) -> bool:
    try:
        return rft.read_export(path).get("schema") == NU_GUI_SCHEMA
    except rft.TuningRefused:
        return False


def _source_problems(source, block: dict) -> list:
    """What is wrong with the saved source part, against itself and against the saved observations."""
    if not isinstance(source, dict) or set(source) != _SOURCE_KEYS:
        return ["the source part does not have the expected fields"]
    problems = []
    sha = source["experimental_sha256"]
    if not (isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha)):
        problems.append("the SHA-256 of the experimental file is not a SHA-256")
    if (not all(isinstance(source[k], str) for k in ("experimental_file", "experimental_path", "modal_set_title"))
            or not isinstance(source["experimental_size"], int) or isinstance(source["experimental_size"], bool)
            or not isinstance(source["other_fitted_sets"], list)):
        problems.append("the source part is damaged")
    records = source["records"]
    if not (isinstance(records, list) and records and all(
            isinstance(r, list) and len(r) == 2 and isinstance(r[0], int) and not isinstance(r[0], bool)
            and isinstance(r[1], float) and math.isfinite(r[1]) and r[1] > 0.0 for r in records)):
        return problems + ["the records of the experimental file are damaged"]
    read = {r[0]: r[1] for r in records}
    used = {a[0]: a[3] for a in block["assignments"]}
    if len(read) != len(records) or read != used:
        problems.append("the observations are not the records of the saved experimental file")
    return problems


def write_nu(block: dict, source: dict, path, protected=(), overwrite=(), comparison: Optional[dict] = None,
             extras: Optional[dict] = None) -> tuple:
    return rft.write_pair({**with_comparison(nu_export_document(block, source), comparison), **(extras or {})}, nu_summary_text(block, source), path, protected, overwrite)


def open_nu(path) -> tuple:
    """(block, source) of a saved estimated-nu12 result. The envelope is checked; the service checks its own document
    and computes every verdict again; the source is checked against the saved observations; the result is test-rendered.
    Nothing is solved and no file named in it is read."""
    document = _read(path)
    if document.get("schema") != NU_GUI_SCHEMA or document.get("label") != onp.LABEL:
        raise rft.TuningRefused("The file is not an estimated-nu12 result of this version; it is not opened.")
    if set(document) - {spe.COMPARISON_KEY, td.EXPORT_KEY, MODE_COUNT_KEY} != {"schema", "label", "source", "profile"}:
        raise rft.TuningRefused("The file has unexpected or missing parts; it is not opened.")
    block = onp.block_from_export(document["profile"])
    problems = _source_problems(document["source"], block)
    if problems:
        raise rft.TuningRefused("The file is damaged: " + "; ".join(problems) + "; it is not opened.")
    source = document["source"]
    try:
        nu_summary_text(block, source), nu_profile_plot(block, 400, 200)
    except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
        raise rft.TuningRefused(f"The file is damaged and cannot be shown ({type(error).__name__}: {error}).") from None
    return block, source


# Rejected numerical candidates of the two fixed-nu12 forms: when the optimizer status or the presentation gives no
# estimate, the minima the starts reached are listed for diagnosis, with the search bounds and the reasons. They are
# never shown as engineering constants, none is chosen, and nothing is computed for them.

REJECTED_STATUSES = (rft.AT_BOUND, rft.STARTS_DISAGREE)
REJECTED_TITLE = "Numerical candidates that were NOT accepted (diagnostic only; not engineering constants)"
REJECTED_NOTE = ("DIAGNOSTIC ONLY — NOT AN ESTIMATE. The optimizer reached these points, but the result was refused for "
                 "the reason given; none of them is a material value and none is chosen. They show where the "
                 "frequencies pull the parameters.")
REJECTED_CANDIDATE_HEADERS = ("Candidate", "Values (MPa)", "Search bounds (MPa)", "At a bound", "Cost (½ Σ r², ln f)",
                              "FIT RMS (ln f)", "Why it is not accepted")


def rejected_candidates_shown(result: Optional[rft.TuningResult], block: Optional[dict] = None) -> bool:
    if result is None or result.status == rft.CANCELLED or not (result.minima or result.starts):
        return False
    verdict = ((block or {}).get("presentation") or {}).get("verdict")
    return result.status in REJECTED_STATUSES or verdict == rre.NO_ESTIMATE


def _parameter(name: str) -> str:
    return "E1 = E2" if name == "E" else name


def rejected_candidate_rows(result: Optional[rft.TuningResult], block: Optional[dict] = None) -> tuple:
    if not rejected_candidates_shown(result, block):
        return ()
    bounds = result.initialization.get("bounds", {})
    why = f"status {result.status}: " + (" ".join(result.reasons) or "no estimate is given")
    rows = []
    for number, m in enumerate(result.minima or result.starts, start=1):
        values = m["values"]
        at = [_parameter(n) for n, v in values.items() if n in bounds and v > 0.0
              and min(abs(math.log(v / bounds[n][0])), abs(math.log(bounds[n][1] / v))) < 1.0e-6]
        rows.append(("lowest cost" if number == 1 else f"further minimum {number}",
                     ", ".join(f"{_parameter(n)} {v:.0f}" for n, v in values.items()),
                     "; ".join(f"{_parameter(n)} {lo:.0f} to {hi:.0f}" for n, (lo, hi) in bounds.items()),
                     ", ".join(at) or "none", f"{m['cost']:.6g}",
                     "—" if number != 1 or result.rms_fit_after is None else _rms(result.rms_fit_after), why))
    return tuple(rows)
