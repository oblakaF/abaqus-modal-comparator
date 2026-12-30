"""What the Results page shows, from the finished result of any of the three estimation forms.

Pure functions of the services' own results: nothing is solved, chosen or judged again. The levels are the existing ones
(``MISFIT_RMS``, the HOLDOUT warning); a refused or diagnostic-only result stays refused or diagnostic-only here."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Callable, Optional

from new_gui import research_tuning_model as rm
from services import orthotropic_nu_profile as onp
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft
from services import standalone_isotropic_plate as sip
from services import standalone_plate_estimation as spe

USE = {rft.FIT: "Estimate", rft.HOLDOUT: "Check", rft.EXCLUDED: "Ignore"}  # the words of the preview for the three roles
ESTIMATED, FIXED, CALCULATED, NOT_RESOLVED = "Estimated", "Fixed", "Calculated", "Not resolved"
LIMITATION = ("Research result, conditional on the entered plate, the ideal thin-plate model and your mode assignment. Not a "
              "validated or accepted material property.")
RANK_ONLY = "The mode assignment is a frequency-order hypothesis; no mode shape was compared."
AT_LEVEL = f" (within the {rft.MISFIT_RMS:.0%} level)"
UNVERIFIED = "Diagnostic estimate: the mode assignment is not verified"
NO_CHECK = "No record was reserved for checking, so nothing outside the estimate was predicted."
PLAIN, WARN = "info", "warn"


@dataclass(frozen=True)
class Row:
    """One record: what was measured and what the model gives."""

    record: int
    use: str
    hz: float
    model_hz: Optional[float]
    rank: Optional[int]

    @property
    def error_hz(self) -> Optional[float]:
        return None if self.model_hz is None else self.model_hz - self.hz

    @property
    def error(self) -> Optional[float]:
        return None if self.model_hz is None else self.model_hz / self.hz - 1.0


@dataclass(frozen=True)
class Table:
    headers: tuple
    rows: tuple
    caption: str = ""
    note: str = ""


@dataclass(frozen=True)
class Section:
    key: str
    title: str
    tables: tuple = ()
    note: str = ""
    picture: Optional[Callable] = None  # (width, height, scale) -> PNG bytes or None


@dataclass(frozen=True)
class View:
    kind: str
    headline: str
    tone: str
    reasons: tuple
    parameters: tuple  # (name, value with its unit, treatment, range or uncertainty)
    rms_estimate: Optional[float]
    rms_check: Optional[float]
    rows: tuple
    solutions: Optional[Table]
    solutions_title: str
    sections: tuple
    calculation: str
    saved: bool = False
    review: Optional[dict] = field(default=None, compare=False)


def percent(value: Optional[float], digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}%}"


def modulus(value: float) -> str:
    """A modulus with four figures, in the unit engineers read: GPa from 1 GPa on."""
    return f"{_figures(value / 1000.0)} GPa" if abs(value) >= 1000.0 else f"{_figures(value)} MPa"


def _figures(value: float) -> str:
    return f"{value:#.4g}".rstrip(".")


def signed(value: float, digits: int = 3) -> str:
    """A difference with its sign; one that rounds to zero has none."""
    return f"{value:+.{digits}f}" if round(value, digits) else f"{0.0:.{digits}f}"


def _plain(text: str) -> str:
    """A status word of the service in sentence case."""
    return text[:1] + text[1:].lower()


def _span(low: float, high: float) -> str:
    """A range of a modulus that the frequencies do not tell apart, with its unit once."""
    if low >= 1000.0:
        return f"{_figures(low / 1000.0)} to {_figures(high / 1000.0)} GPa"
    return f"{modulus(low)} to {modulus(high)}"


def _count(number: int, word: str) -> str:
    return f"{number} {word}{'' if number == 1 else 's'}"


def _rows(items, model: str) -> tuple:
    return tuple(Row(int(r["record"]), USE[r["role"]], float(r["exp_hz"]), r.get(model), r.get("rank")) for r in items)


def frequency_table(rows) -> Table:
    return Table(("Record", "Use", "Model rank", "Experimental, Hz", "Model, Hz", "Difference, Hz", "Difference, %"), tuple(
        (str(r.record), r.use, "—" if r.rank is None or r.use == USE[rft.EXCLUDED] else str(r.rank), f"{r.hz:.3f}",
         "—" if r.model_hz is None else f"{r.model_hz:.3f}", "—" if r.model_hz is None else signed(r.error_hz),
         "—" if r.model_hz is None else signed(100.0 * r.error)) for r in rows))


def _quality_reasons(quality: dict) -> list:
    reasons = []
    if quality.get("verdict") == rft.HIGH_MISFIT:
        reasons.append(f"The estimation error {percent(quality['fit_rms_ln'])} is above the {rft.MISFIT_RMS:.0%} diagnostic "
                       "level: the model with this assignment does not reproduce the measured frequencies.")
    if quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES:
        reasons.append("Not predicted within the warning level: record " + ", ".join(
            map(str, quality.get("holdout_records_off", []))) + " (reserved for checking).")
    if quality.get("holdout_verdict") == rft.NO_HOLDOUT:
        reasons.append(NO_CHECK)
    return reasons


def _pairs(rows) -> tuple:
    return tuple((str(a), str(b)) for a, b, *_rest in rows)


# ------------------------------------------------------------------------------------------------- E1, E2, G12 with nu12 fixed

def _fixed_headline(result, block, within: int) -> tuple:
    """(headline, tone, short reasons) from the optimizer status, the fit quality and the presentation of the service."""
    status, quality, count = result.status, rm.quality_of(result), len(result.minima)
    high, off = quality.get("verdict") != rft.FIT_WITHIN, quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES
    reasons = _quality_reasons(quality)
    tracked = spe.is_tracked(block)
    if status == rft.AT_BOUND:
        return "No estimate: the solution lies at a search limit", WARN, list(result.reasons) + reasons
    if status == rft.NOT_IDENTIFIABLE:
        return "No estimate: these frequencies do not determine the parameters", WARN, list(result.reasons) + reasons
    if status == rft.NOT_CONVERGED:
        return "No estimate: the calculation did not converge", WARN, list(result.reasons) + reasons
    if status == rft.MIRROR:
        text = "Unresolved: two assignments of the stiff direction fit"
        reasons.insert(0, "E1 and E2 can be exchanged; a slightly lower error does not establish the material direction.")
    elif status == rft.STARTS_DISAGREE:
        if within == 0:
            text = "Unresolved: no solution reproduces the measured frequencies"
        elif within == 1:
            text = "Not unique: competing solutions exist, one reproduces the frequencies"
        else:
            text = f"Not unique: {within} solutions reproduce the frequencies"
        reasons.insert(0, f"{_count(count, 'solution')} found in the search range, {within} within the {rft.MISFIT_RMS:.0%} "
                          "diagnostic level. All are listed; none is chosen for you.")
    elif high:
        text = "Diagnostic only: the model does not reproduce the frequencies"
    elif off:
        text = "Diagnostic only: the reserved frequencies are not predicted"
    elif tracked:
        text = ("One conditional estimate, followed by mode shape" if block["presentation"].get("numerically_consistent") else
                "Diagnostic only: see the reasons")
        if not block["presentation"].get("numerically_consistent"):
            reasons += [r for r in block["presentation"]["reasons"][1:] if r not in reasons]
    else:
        text = UNVERIFIED
    calm = status == rft.SUPPORTED and tracked and bool(block["presentation"].get("numerically_consistent"))
    if not tracked:
        reasons.append(RANK_ONLY)
    return text, PLAIN if calm else WARN, reasons


def _fixed_solutions(result, block) -> tuple:
    """(table, title) of the solutions side by side, lowest error first; every one of them is in the diagnostics."""
    minima = block["minima"]
    if len(minima) < 2:
        return None, ""
    shown = minima[:4]
    tied = "E" in result.parameter_names
    names = (("E1 = E2", "E1"), ("G12", "G12")) if tied else (("E1", "E1"), ("E2", "E2"), ("G12", "G12"))
    rows = [(name, *(modulus(m[key]) for m in shown)) for name, key in names]
    rows += [("Estimation error (RMS)", *(percent(m.get("fit_rms_ln")) for m in shown)),
             ("Prediction error (RMS)", *(percent(m.get("holdout_rms_ln")) for m in shown)),
             (f"Within the {rft.MISFIT_RMS:.0%} level", *("yes" if (m.get("fit_rms_ln") or 0.0) <= rft.MISFIT_RMS else "no"
                                                          for m in shown))]
    heads = ("", *(f"Solution {m['minimum']}" + (" (lowest error)" if m["minimum"] == 1 else "") for m in shown))
    more = len(minima) - len(shown)
    return (Table(heads, tuple(rows), note=(f"{_count(more, 'further solution')} with larger errors: see Search and "
                                            "identifiability. " if more else "") + "The chart and the parameter table show "
                  "solution 1. A lower error alone does not establish a solution."), "Competing solutions")


def _search_tables(result) -> list:
    """Where the search started, what it covered, what became active, and what the frequencies can separate."""
    start, bounds = result.initialization.get("start") or {}, result.initialization.get("bounds") or {}
    domain = result.initialization.get("domain") or {}
    rows = []
    for name in result.parameter_names:
        low, high = bounds.get(name, (None, None))
        value = (result.minima[0]["values"] if result.minima else {}).get(name)
        rows.append(("E1 = E2" if name == "E" else name, "—" if name not in start else modulus(start[name]),
                     "—" if low is None else f"{modulus(low)} to {modulus(high)}",
                     "stated by you" if name in (domain.get("stated") or ()) else "from the frequencies",
                     "—" if value is None else modulus(value), "AT THE LIMIT" if name in result.active_bounds else "inside"))
    tables = [Table(("Parameter", "Start", "Search range", "Range is", "Solution 1", "Position"), tuple(rows), "Search range",
                    domain.get("rule", ""))]
    facts = [("Independent parameter combinations seen", f"{result.practical_rank} of {len(result.parameter_names)}"),
             ("Condition number", "—" if result.condition_number is None else f"{result.condition_number:.3g}")]
    if domain.get("largest_E2_over_E1"):
        facts.append(("Largest admissible E2 / E1 with this ν12", f"{domain['largest_E2_over_E1']:.4g}"))
    if domain.get("worse_minima_not_listed"):
        facts.append(("Further local solutions, worse than all listed", str(len(domain["worse_minima_not_listed"]))))
    facts.append(("Model solves", str(result.evaluations)))
    tables.append(Table(("Identifiability", "Value"), tuple(facts), "Identifiability"))
    return tables


def _fixed_parameters(result, block) -> tuple:
    status, sd = result.status, result.log_sd or {}
    shown = result.minima[0]["values"] if result.minima else (result.fitted or {})
    treatment = {rft.SUPPORTED: ESTIMATED, rft.STARTS_DISAGREE: "Estimated, not unique",
                 rft.MIRROR: "Estimated, axis unresolved"}.get(status, "Not an estimate")
    if rm.quality_of(result).get("verdict") != rft.FIT_WITHIN and status in (rft.SUPPORTED, rft.MIRROR):
        treatment = "Diagnostic only"
    rows = []
    for name in result.parameter_names:
        if name not in shown:
            continue
        spread = f"±{math.expm1(sd[name]):.2%} statistical" if name in sd and status in (rft.SUPPORTED, rft.MIRROR) else "—"
        if name in result.active_bounds:
            spread = "at the search limit"
        rows.append(({"E": "E1 = E2", "E1": "E1 (along length)", "E2": "E2 (along width)"}.get(name, name), modulus(shown[name]),
                     treatment, spread))
    plate = block["plate"]
    rows.append(("ν12", f"{plate['nu12']:g}", FIXED, "entered value, not estimated"))
    return tuple(rows)


def _fixed_stiffness(block) -> tuple:
    stiffness = block["stiffness"]
    names = (("D11 (length)", "D11"), ("D22 (width)", "D22"), ("D66 (twist)", "D66"), ("D12 (coupling)", "D12"))
    several = (stiffness.get("alternatives") or ())[:4]
    if several:
        heads = ("N·m", *(f"Solution {k}" for k in range(1, len(several) + 1)))
        rows = tuple((caption, *(f"{a[key]:.4g}" for a in several)) for caption, key in names)
    elif stiffness.get("values"):
        heads, rows = ("Stiffness", "N·m"), tuple((caption, f"{stiffness['values'][key]:.4g}") for caption, key in names)
    else:
        return ()
    return (Table(heads, rows, note="Follows from the frequencies, mass and plan size; independent of the thickness. "
                                    "D12 = ν12 · D22 rests on the fixed ν12."),)


def fixed_view(result: rft.TuningResult, block: dict, stability: Optional[dict] = None, uncertainty: Optional[dict] = None,
               saved: bool = False, review: Optional[dict] = None) -> View:
    """The view of an E1 / E2 / G12 (or E, G12) result with a fixed nu12."""
    within = sum((m.get("fit_rms_ln") or 0.0) <= rft.MISFIT_RMS for m in block["minima"])
    text, tone, reasons = _fixed_headline(result, block, within)
    solutions, title = _fixed_solutions(result, block)
    rows = _rows(result.rows, "ritz_after_hz")
    known = {r.record for r in rows}  # an ignored record has no row of its own in the service's table
    rows = tuple(sorted(rows + tuple(Row(int(o["record"]), USE[rft.EXCLUDED], float(o["hz"]), None, None)
                                     for o in result.request.get("observations", ()) if o["record"] not in known),
                        key=lambda r: r.record))
    unc = [Table(("Thickness, mass or density changed", "Moduli multiplied by"), rm.assumption_rows(result),
                 "Effect of the fixed inputs (exact)")]
    if uncertainty:
        unc += [Table(rm.UNCERTAINTY_INPUT_HEADERS, rm.uncertainty_input_rows(uncertainty), "Inputs and stated ranges"),
                Table(rm.SENSITIVITY_HEADERS, rm.uncertainty_sensitivity_rows(uncertainty), "Sensitivity to the inputs"),
                Table(rm.RANGE_HEADERS, rm.uncertainty_range_rows(uncertainty), "Change over the stated ranges")]
    if stability:
        unc += [Table(("Question", "Verdict", "Basis"), rm.assessment_rows(stability), "Leave-one-out stability"),
                Table(rm.stability_headers(stability), rm.stability_rows(stability), "Each estimation record left out once")]
    search = _search_tables(result)
    if len(block["minima"]) > 1:
        search.append(Table(rm.competing_headers(block), rm.competing_rows(block), "All solutions"))
    fold = [Section("stiffness", "Bending stiffness", _fixed_stiffness(block)),
            Section("frequencies", "Frequencies and errors", (frequency_table(rows),)),
            Section("shapes", "Mode shapes"),
            Section("uncertainty", "Uncertainty and sensitivity", tuple(t for t in unc if t.rows),
                    note=rm.uncertainty_text(uncertainty) if uncertainty else ""),
            Section("search", "Search and identifiability", tuple(search)),
            Section("details", "Statements, assumptions and all diagnostics", tuple(t for t in (
                Table(("Statement", "Verdict", "Basis"), rm.statement_rows(block), "What is and is not established"),
                Table(("Item", "Value"), rm.fit_quality_rows(result), "Fit quality"),
                Table(rm.identity_headers(block), rm.identity_rows(block), "Mode identity of each record"),
                Table(rm.QUANTITY_HEADERS, rm.quantity_rows(result), "Where every quantity comes from"),
                Table(("Check", "Value"), rm.first_mode_rows(result), "Influence of the lowest record"),
                Table(("Record", *result.parameter_names), rm.sensitivity_rows(result), "Sensitivity of each frequency"),
                Table(("Item", "Value"), rm.diagnostic_rows(result), "Numerical record")) if t.rows),
                note=rm.presentation_text(block))]
    request = result.request
    form = "E1 = E2 and G12" if "E" in result.parameter_names else "E1, E2 and G12"
    stated = [f"{n} start {v:g} MPa" for n, v in (request.get("initial") or {}).items()]
    stated += [f"{n} range {low:g} to {high:g} MPa" for n, (low, high) in (request.get("bounds") or {}).items()]
    calculation = (f"Estimated {form} with ν12 = {block['plate']['nu12']:g} fixed; basis degree {request['ritz_degree']}, search "
                   f"factor {request['search_factor']:g}" + ("; " + ", ".join(stated) if stated else "") + ".")
    return View("fixed", text, tone, tuple(reasons), _fixed_parameters(result, block), result.rms_fit_after,
                result.rms_holdout_after, rows, solutions, title, tuple(fold), calculation, saved, review)


# ------------------------------------------------------------------------------------------------- E1 = E2, G12 and nu12

def profile_view(block: dict, saved: bool = False) -> View:
    """The view of an estimated-nu12 result."""
    quality, resolved = block["fit_quality"], block["nu_resolution"]
    released = block["presentation"]["kind"] == "CONDITIONAL_RESEARCH_ESTIMATE"
    reasons = _quality_reasons(quality)
    if released:
        text, tone = "One conditional estimate, ν12 resolved by the frequencies", PLAIN
    elif resolved["verdict"] != onp.NU_RESOLVED:
        text, tone = "Unresolved: the frequencies do not determine ν12", WARN
        reasons = list(resolved["reasons"]) + reasons
    else:
        text, tone = "Diagnostic only: see the reasons", WARN
        reasons = [r for r in block["presentation"]["reasons"] if not r.startswith("FIT residual RMS")] + reasons
    reasons.append(RANK_ONLY)
    quantities = rm.nu_quantity_rows(block)
    parameters = []
    for (name, value, kind, spread, _interval), caption, unit in zip(quantities[4:], ("E1 = E2", "G12", "ν12"), ("MPa", "MPa", "")):
        shown = value if value == "NOT RESOLVED" or not unit else modulus(float(value))
        if spread != "—":
            ends = [tuple(float(v) for v in part.split(" to ")) for part in spread.split(" or ")]
            spread = " or ".join(_span(e[0], e[-1]) if unit else f"{e[0]:.3f} to {e[-1]:.3f}" for e in ends) + AT_LEVEL
        parameters.append((caption, "—" if shown == "NOT RESOLVED" else shown, NOT_RESOLVED if shown == "NOT RESOLVED" else
                           ESTIMATED if released else "Diagnostic only", spread))
    minima, solutions = block["minima"], None
    if len(minima) > 1:
        shown = minima[:4]
        rows = [("E1 = E2", *(modulus(m["E"]) for m in shown)), ("G12", *(modulus(m["G12"]) for m in shown)),
                ("ν12", *(f"{m['nu']:.3f}" for m in shown)),
                ("Estimation error (RMS)", *(percent(m["fit_rms_ln"]) for m in shown)),
                ("Prediction error (RMS)", *(percent(m.get("holdout_rms_ln")) for m in shown)),
                (f"Within the {rft.MISFIT_RMS:.0%} level", *("yes" if m["fit_rms_ln"] <= rft.MISFIT_RMS else "no" for m in shown))]
        solutions = Table(("", *(f"Solution {k}" + (" (lowest error)" if k == 1 else "") for k in range(1, len(shown) + 1))),
                          tuple(rows), note="The chart shows solution 1. None is chosen by a lower error alone.")
    rows = _rows(block["rows"], "model_hz")
    sections = (
        Section("stiffness", "Bending stiffness", (Table(("Stiffness", "N·m", "Status", "Range not told apart"),
                                                         tuple((r[0], r[1], _plain(r[2]), r[3]) for r in quantities[:4])),)),
        Section("frequencies", "Frequencies and errors", (frequency_table(rows),)),
        Section("shapes", "Mode shapes"),
        Section("uncertainty", "Uncertainty and sensitivity", (
            Table(rm.NU_INTERVAL_HEADERS, rm.nu_interval_rows(block), "Statistical intervals of ν12"),
            Table(rm.NU_SENSITIVITY_HEADERS, rm.nu_sensitivity_rows(block), "Sensitivity to the entered plate"),
            Table(rm.NU_INFLUENCE_HEADERS, rm.nu_influence_rows(block), "Influence of each estimation record"))),
        Section("search", "Search and identifiability", tuple(t for t in (
            Table(rm.NU_MINIMA_HEADERS, rm.nu_minima_rows(block), "All solutions"),
            Table(rm.NU_REJECTED_HEADERS, rm.nu_rejected_rows(block), "Rejected candidates"),
            Table(rm.NU_TRACKING_HEADERS, rm.nu_tracking_rows(block), "Following the modes over the search range")) if t.rows),
            note=rm.nu_counts_text(block), picture=lambda w, h, s: rm.nu_profile_plot(block, w, h, s)),
        Section("details", "Statements, assumptions and all diagnostics", (
            Table(rm.NU_STATEMENT_HEADERS, rm.nu_statement_rows(block), "What is and is not established"),
            Table(rm.NU_KIND_HEADERS, rm.nu_kind_rows(block), "What every value is"),
            Table(rm.NU_POLICY_HEADERS, rm.nu_policy_rows(block), "Numerical policies")), note=rm.nu_presentation_text(block)))
    request = block["request"]
    calculation = (f"Estimated E1 = E2, G12 and ν12; ν12 searched from {onp.NU_LOW:g} to {onp.NU_HIGH:g}, G12 / E from "
                   f"{onp.RATIO_LOW:g} to {onp.RATIO_HIGH:g}; basis degree {request['degree']}; ranks named at ν12 "
                   f"{request['reference_nu']:g}, G12 / E {request['reference_ratio']:g} (reference only).")
    return View("profile", text, tone, tuple(reasons), tuple(parameters), quality.get("fit_rms_ln"),
                quality.get("holdout_rms_ln"), rows, solutions, "Local solutions", sections, calculation, saved)


# ------------------------------------------------------------------------------------------------- isotropic

def isotropic_view(block: dict, saved: bool = False, review: Optional[dict] = None) -> View:
    """The view of an isotropic estimation, with nu estimated or held."""
    quality, resolved = block["fit_quality"], block["nu_resolution"]
    reasons = _quality_reasons(quality)
    held = block["nu_mode"] == sip.NU_FIXED
    unresolved = resolved["verdict"] == sip.NU_NOT_RESOLVED
    if unresolved:
        text, tone = "Unresolved: the frequencies do not determine ν", WARN
        reasons = list(resolved["reasons"]) + reasons
    elif quality.get("verdict") == rft.HIGH_MISFIT:
        text, tone = "Diagnostic only: the model does not reproduce the frequencies", WARN
    elif quality.get("holdout_verdict") == rft.HOLDOUT_DISAGREES:
        text, tone = "Diagnostic only: the reserved frequencies are not predicted", WARN
    elif block["presentation"]["verdict"] == sip.CONDITIONAL_ESTIMATE:
        text, tone = "One conditional estimate, checked against mode shapes", PLAIN
    elif block.get("shapes") is None:
        text, tone = UNVERIFIED, WARN
    else:
        text, tone = "Diagnostic only: see the reasons", WARN
        reasons += [r for r in block["presentation"]["reasons"] if "shape" in r or "Ritz" in r]
    if held:
        reasons.append(f"ν = {block['best']['nu']:g} is fixed: another ν gives another E.")
    if block.get("shapes") is None:
        reasons.append(RANK_ONLY)
    wanted = {"E (Young's modulus)": "E", "nu (Poisson ratio)": "ν", "G (shear modulus)": "G", "Density": "Density"}
    found = {name: (value, status, note) for name, value, status, note in rm.isotropic_quantity_rows(block)}
    raw = {q["quantity"]: q for q in block["quantities"]}
    parameters = []
    for name, caption in wanted.items():
        if name not in found:
            continue
        value, status, note = found[name]
        source = raw[{"E": "E", "ν": "nu", "G": "G", "Density": "density"}[caption]]
        if caption in ("E", "G") and source.get("value") is not None:
            value = modulus(source["value"])
        treatment = (FIXED if caption == "ν" and held else CALCULATED if status.startswith("COMPUTED") else
                     ESTIMATED if status.startswith(rre.ESTIMATE) else NOT_RESOLVED)
        parameters.append((caption, value, treatment, {"G": "from E and ν", "Density": "from mass and size"}.get(
            caption, "entered value, not estimated" if treatment == FIXED else _iso_range(block, caption, held))))
    rows = _rows(block["rows"], "model_hz")
    minima, solutions = block["minima"], None
    if len(minima) > 1:
        shown = minima[:4]
        solutions = Table(("", *(f"Solution {k}" + (" (lowest error)" if k == 1 else "") for k in range(1, len(shown) + 1))), (
            ("E", *(modulus(m["E"]) for m in shown)), ("ν", *(f"{m['nu']:.3f}" for m in shown)),
            ("Estimation error (RMS)", *(percent(m["fit_rms_ln"]) for m in shown)),
            ("Prediction error (RMS)", *(percent(m.get("holdout_rms_ln")) for m in shown))),
            note="The chart shows solution 1. None is chosen by a lower error alone.")
    stiffness = [(r[0], r[1], _plain(r[2]), r[3]) for r in rm.isotropic_quantity_rows(block) if r[0].startswith("D (")]
    details = [Table(("Statement", "Verdict", "Basis"), tuple(tuple(r) for r in block["statements"]), "What is and is not established")]
    if block.get("shapes"):
        details.append(Table(rm.MAC_CHANGE_HEADERS, rm.mac_change_rows(block["shapes"]), "MAC at the reference and the estimate"))
    search = [Table(rm.ISO_MINIMA_HEADERS, rm.isotropic_minima_rows(block), "All solutions")]
    if not held:
        search.append(Table(rm.ISO_PROFILE_HEADERS, rm.isotropic_profile_rows(block), "Error over ν"))
    sections = (
        Section("stiffness", "Bending stiffness", (Table(("Stiffness", "Value", "Status", "Note"), tuple(stiffness)),)),
        Section("frequencies", "Frequencies and errors", (frequency_table(rows),)),
        Section("shapes", "Mode shapes"),
        Section("uncertainty", "Uncertainty and sensitivity", (
            Table(rm.ISO_SENSITIVITY_HEADERS, rm.isotropic_sensitivity_rows(block), "Sensitivity to the entered plate"),),
            note=rm.isotropic_notes_text(block)),
        Section("search", "Search and identifiability", tuple(search),
                picture=None if held else (lambda w, h, s: rm.isotropic_profile_plot(block, w, h, s))),
        Section("details", "Statements, assumptions and all diagnostics", tuple(details), note=rm.isotropic_presentation_text(block)))
    calculation = ((f"Estimated E with ν = {block['best']['nu']:g} fixed" if held else
                    f"Estimated E and ν; ν searched from {block['nu_range'][0]:g} to {block['nu_range'][1]:g}, ranks named at "
                    f"ν {block['reference_nu']:g} (reference only)") + f"; basis degree {block['degree']}.")
    return View("isotropic", text, tone, tuple(reasons), tuple(parameters), quality.get("fit_rms_ln"),
                quality.get("holdout_rms_ln"), rows, solutions, "Competing solutions", sections, calculation, saved,
                review or (block.get("shapes") or {}).get("review"))


def _iso_range(block: dict, caption: str, held: bool) -> str:
    """What the frequencies do not tell apart at the diagnostic level, region by region."""
    regions = ((block["nu_resolution"].get("interval") or {}).get("regions") or ()) if not held else ()
    key = {"E": "E", "ν": "nu"}.get(caption)
    if key is None:
        return "—"
    texts = [(f"{r[key][0]:.2f} to {r[key][1]:.2f}" if key == "nu" else _span(*r[key]))
             for r in regions]
    return " or ".join(texts) + AT_LEVEL if texts else "—"


def view_of(engine) -> Optional[View]:
    """The view of the result ``engine`` (the existing page) holds for its sample type now; None when there is none."""
    if engine.workflow == rm.WORKFLOW_ISOTROPIC:
        return (None if engine.iso_block is None else
                isotropic_view(engine.iso_block, engine.iso_saved_path is not None, engine.review))
    if engine.workflow != rm.WORKFLOW_ORTHOTROPIC:
        return None
    if engine.nu_block is not None:
        return profile_view(engine.nu_block, engine.nu_saved_path is not None)
    if engine.result is None or engine.block is None or not rm.is_standalone(engine.block):
        return None
    return fixed_view(engine.result, engine.block, engine.stability, engine.uncertainty, engine.saved_path is not None,
                      engine.review or engine.block.get("shape_review"))
