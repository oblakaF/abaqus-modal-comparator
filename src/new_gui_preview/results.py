"""What the Results page shows, from the finished result of any of the three estimation forms.

Pure functions of the services' own results: nothing is solved, chosen or judged again. The levels are the existing ones
(``MISFIT_RMS``, the HOLDOUT warning); a refused or diagnostic-only result stays refused or diagnostic-only here."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import math
from typing import Callable, Optional

from new_gui import research_tuning_model as rm
from new_gui import thickness_model as tm
from services import orthotropic_nu_profile as onp
from services import registered_ritz_estimation as rre
from services import registered_ritz_uncertainty as rru
from services import research_frequency_tuning as rft
from services import standalone_isotropic_plate as sip
from services import standalone_plate_estimation as spe
from services import thickness_distribution as td
from services import thickness_study as ts

USE = {rft.FIT: "Estimate", rft.HOLDOUT: "Check", rft.EXCLUDED: "Ignore"}  # the words of the preview for the three roles
ESTIMATED, FIXED, CALCULATED, NOT_RESOLVED = "Estimated", "Fixed", "Calculated", "Not resolved"
LIMITATION = ("Research result, conditional on the entered plate, the ideal thin-plate model and your mode assignment. Not a "
              "validated or accepted material property.")
RANK_ONLY = "The mode assignment is a frequency-order hypothesis; mode shapes took no part in the estimate."
NAMES = {"E1": "E1", "E2": "E2", "E": "E", "G12": "G12", "nu12": "ν12", "nu": "ν", "G": "G"}
PRIMARY_STIFFNESS = (("D11 (length)", "D11"), ("D22 (width)", "D22"), ("D66 (twist)", "D66"), ("D12 (coupling)", "D12"))
NOT_COMPARED = "The model frequencies of this solution were not saved with the result."
EFFECTS = ("Exact scaling at fixed measured frequencies: every modulus goes with the mass and with thickness to the power −3 "
           "(mass held); the bending stiffnesses go with the mass and do not depend on the thickness. One input is changed at "
           "a time. These are not statistical confidence intervals and are not combined.")
NO_RANGE = "No measurement uncertainty is stated for {}: the effect of a change of 1 % is shown instead."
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
    heat: Optional[dict] = None  # rows, columns, values: a table of numbers drawn as a heat map
    shape_records: tuple = ()  # the records whose shapes ``shape_draw(record)`` draws
    shape_draw: Optional[Callable] = field(default=None, compare=False)
    spans: tuple = ()  # what ``widgets.SpanChart`` draws


@dataclass(frozen=True)
class Solution:
    """One solution of the estimation, with everything the page shows of it."""

    number: int
    values: dict  # {"E1": MPa, ..., "nu12": ...}
    parameters: tuple  # (name, value with its unit, treatment, range or uncertainty)
    rms_estimate: Optional[float]
    rms_check: Optional[float]
    rows: tuple
    stiffness: Optional[Table]
    bending: dict  # {"D11": N m, ...}; empty when none is given

    @property
    def letter(self) -> str:
        return chr(64 + self.number) if self.number <= 26 else str(self.number)

    @property
    def within(self) -> bool:
        return self.rms_estimate is not None and self.rms_estimate <= rft.MISFIT_RMS


@dataclass(frozen=True)
class View:
    kind: str
    headline: str
    tone: str
    reasons: tuple
    solutions: tuple  # every one of them, lowest error first
    current: Solution  # the one that is displayed: a view, never a selection
    sections: tuple
    calculation: str
    saved: bool = False
    review: Optional[dict] = field(default=None, compare=False)  # an earlier review at reference constants
    comparison: Optional[dict] = field(default=None, compare=False)
    status: tuple = ()  # (what, its state): always in view
    method: str = ""  # of a comparison of the thickness methods: the one on display

    parameters = property(lambda self: self.current.parameters)
    rows = property(lambda self: self.current.rows)
    rms_estimate = property(lambda self: self.current.rms_estimate)
    rms_check = property(lambda self: self.current.rms_check)

    @property
    def primary(self) -> tuple:
        """The solutions within the diagnostic level; the one with the lowest error when none is."""
        return tuple(s for s in self.solutions if s.within) or self.solutions[:1]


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


def _compared(comparison: Optional[dict], number: int) -> Optional[dict]:
    return next((s for s in comparison["solutions"] if s["number"] == number), None) if comparison else None


def _compared_rows(item: dict) -> tuple:
    return tuple(Row(int(r["record"]), USE[r["role"]], float(r["exp_hz"]), r["model_hz"], r["rank"]) for r in item["rows"])


def _bending(values: dict, thickness: float) -> dict:
    """The conversion the estimation itself uses, for the values of one solution."""
    E1, E2, G12, nu = spe.constants_of(values)
    found = rft.bending_stiffness(E1, E2, nu, G12, thickness)
    return {key: float(getattr(found, key)) for _caption, key in PRIMARY_STIFFNESS}


def _stiffness_table(bending: dict) -> Table:
    return Table(("Stiffness", "N·m"), tuple((caption, f"{bending[key]:.4g}") for caption, key in PRIMARY_STIFFNESS),
                 note="Follows from the frequencies, mass and plan size; independent of the thickness. D12 rests on the Poisson "
                      "ratio.")


def _shown(solutions: tuple, chosen: Optional[int]) -> Solution:
    """What is displayed first is the first solution within the level; the reader switches to any other."""
    return next((s for s in solutions if s.number == chosen), None) or next((s for s in solutions if s.within), solutions[0])


def solutions_table(solutions: tuple) -> Table:
    """Every solution with its values and errors, one line each."""
    names = [name for name in solutions[0].values if name in NAMES]
    rows = tuple((s.letter + (" (lowest error)" if k == 0 else ""),
                  *(modulus(s.values[n]) if n not in ("nu", "nu12") else f"{s.values[n]:.3f}" for n in names),
                  percent(s.rms_estimate), percent(s.rms_check), "yes" if s.within else "no") for k, s in enumerate(solutions))
    return Table(("Solution", *(NAMES[n] for n in names), "Estimation error", "Prediction error",
                  f"Within {rft.MISFIT_RMS:.0%}"), rows, "All solutions", "A lower error alone does not establish a solution.")


def sensitivity_section(current: Solution, comparison: Optional[dict], result=None) -> Optional[Section]:
    """How strongly each frequency answers to each parameter, at the displayed solution."""
    item = _compared(comparison, current.number)
    if item is not None:
        names, held = comparison["parameters"], comparison["held"]
        lines = [(r["record"], r["rank"], [r["sensitivity"][n] for n in names]) for r in item["rows"] if r["sensitivity"]]
    elif result is not None and current.number == 1 and result.sensitivity:
        names, held = list(result.parameter_names), []
        ranks = {r.record: r.rank for r in current.rows}
        lines = [(int(r["record"]), ranks.get(int(r["record"])), [r[n] for n in names]) for r in result.sensitivity]
    else:
        return None
    along = [(r["record"], r["rank"], [r["material_sensitivity"][n] for n in names]) for r in (item or {"rows": ()})["rows"]
             if r.get("material_sensitivity")]
    unit = (comparison or {}).get("nu_sensitivity") == spe.NU_PER_UNIT
    heads = [NAMES[n] + (" (per unit)" if unit and n.startswith("nu") else "") + (" (fixed)" if n in held else "") for n in names]
    top = max([abs(v) for _r, _k, values in lines for v in values if v is not None] + [0.5])
    return Section("sensitivity", "Sensitivity", heat={
        "rows": [f"Record {r}, mode {k}" for r, k, _v in lines], "columns": heads, "values": [v for _r, _k, v in lines],
        "top": top}, note="Relative change of each model frequency per relative change of one parameter, d ln f / d ln p. A "
        "parameter whose column is pale is hardly seen by the frequencies. 0.5 means: frequency goes with its square root."
        + (" For the Poisson ratio: per unit of ν, d ln f / d ν. A dash: modes of equal frequency, where one mode is not defined."
           if unit else ""),
        tables=(Table(("Record", "Model mode", *heads), tuple(
            (str(r), str(k), *("—" if v is None else f"{v:+.4f}" for v in values)) for r, k, values in lines),
            "Exact numbers" + (", along the plate axes" if along else ""), "Each value changes alone; ν12 along the length is held."
            if along else ""),) + ((Table(("Record", "Model mode", *heads), tuple(
                (str(r), str(k), *("—" if v is None else f"{v:+.4f}" for v in values)) for r, k, values in along),
                "Along the turned material", "The material's own ν12 is held, so ν12 along the length follows E1 and E2; the last column "
                "is per unit of the material's ν12."),) if along else ()))


def effects_section(solutions: tuple, plate: dict, ranges: dict) -> Optional[Section]:
    """What the measured mass and thickness do to every one of ``solutions``, each by itself (exact scaling, no solve)."""
    solutions = tuple(s for s in solutions if s.bending)
    if not solutions:
        return None
    inputs = (("mass", "Mass", float(plate["mass_g"]), "g"), ("thickness", "Thickness", float(plate["thickness_mm"]), "mm"))
    heads, factors = [], {}
    for name, caption, nominal, unit in inputs:
        if name in ranges:
            low, high = ranges[name]
            factors[name] = tuple(rru.input_effect(name, nominal, v) for v in (low, high))
            heads.append(f"{caption} {low:g} to {high:g} {unit}")
        else:
            factors[name] = (rru.input_effect(name, nominal, 1.01 * nominal),)
            heads.append(f"{caption} +1 %")
    rows, strips = [], []
    names = [n for n in solutions[0].values if n not in ("nu", "nu12")]

    def cell(name: str, kind: str, value: float, text: Callable) -> str:
        found = [f[kind] for f in factors[name]]
        if len(found) == 1:
            return "no change" if found[0] == 1.0 else f"{signed(100.0 * (found[0] - 1.0), 2)} %"
        return "no change" if found[0] == found[1] == 1.0 else " to ".join(text(v) for v in sorted(value * f for f in found))

    for s in solutions:
        for n in names:
            rows.append((s.letter, NAMES[n], modulus(s.values[n]), *(cell(i, "moduli", s.values[n], modulus) for i in factors)))
        for caption, key in PRIMARY_STIFFNESS[:3]:
            rows.append((s.letter, caption, f"{s.bending[key]:.4g} N·m",
                         *(cell(i, "stiffness", s.bending[key], lambda v: f"{v:.4g}") for i in factors)))
    if ranges:
        for n in names:
            spans = tuple((s.letter, s.values[n], tuple((i, *sorted(s.values[n] * f["moduli"] for f in factors[i]))
                                                        for i in factors if i in ranges)) for s in solutions)
            strips.append((NAMES[n], spans, modulus))
    absent = [caption.lower() for name, caption, _v, _u in inputs if name not in ranges]
    note = EFFECTS + (" " + NO_RANGE.format(" and ".join(absent)) if absent else "")
    return Section("inputs", "Effect of mass and thickness", (Table(("Solution", "Quantity", "Value", *heads), tuple(rows)),),
                   note=note, spans=tuple(strips))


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
                          "diagnostic level. None is chosen for you.")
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
    tables = [Table(("Parameter", "Start", "Search range", "Range is", "Solution A", "Position"), tuple(rows), "Search range",
                    domain.get("rule", ""))]
    facts = [("Independent parameter combinations seen", f"{result.practical_rank} of {len(result.parameter_names)}"),
             ("Condition number", "—" if result.condition_number is None else f"{result.condition_number:.3g}")]
    if domain.get("largest_E2_over_E1"):
        facts.append(("Largest admissible E2 / E1 with this ν12", f"{domain['largest_E2_over_E1']:.4g}"))
    if domain.get("worse_minima_not_listed"):
        facts.append(("Further local solutions, worse than all listed", str(len(domain["worse_minima_not_listed"]))))
    oriented = result.initialization.get("orientation_search") or {}
    if oriented.get("turned"):
        facts.append(("Starts as stated and turned by 90°", f"{oriented['stated']['starts']} and {oriented['turned']['starts']}"))
    if oriented:
        facts.append(("Orientation search", oriented["note"]))
    facts.append(("Model solves", str(result.evaluations)))
    tables.append(Table(("Identifiability", "Value"), tuple(facts), "Identifiability"))
    return tables


def _fixed_parameters(result, block, number: int, values: dict) -> tuple:
    status, own = result.status, result.minima[number - 1] if number <= len(result.minima) else {}
    facts = own.get("diagnostics")  # of this solution itself; an earlier file has them for the first one only
    sd = (facts.get("log_sd") or {}) if facts is not None else (result.log_sd or {}) if number == 1 else {}
    limits = facts.get("active_bounds") or () if facts is not None else result.active_bounds if number == 1 else ()
    treatment = {rft.SUPPORTED: ESTIMATED, rft.STARTS_DISAGREE: "Estimated, not unique",
                 rft.MIRROR: "Estimated, axis unresolved"}.get(status, "Not an estimate")
    if rm.quality_of(result).get("verdict") != rft.FIT_WITHIN and status in (rft.SUPPORTED, rft.MIRROR):
        treatment = "Diagnostic only"
    rows = []
    for name in result.parameter_names:
        if name not in values:
            continue
        spread = f"±{math.expm1(sd[name]):.2%} (1σ of the fit scatter)" if name in sd and status in spe.SHOWN_STATUSES else "—"
        if name in limits:
            spread = "at the search limit"
        rows.append(({"E": "E1 = E2", "E1": "E1 (along length)", "E2": "E2 (along width)"}.get(name, name), modulus(values[name]),
                     treatment, spread))
    categories = tuple(block["plate"].get("categories") or ())
    stated = {rre.MEASURED: "measured value", rre.DECLARED: "research assumption"}.get(categories[4] if len(categories) > 4 else "",
                                                                                       "entered value")
    nu, held = values.get("nu12", block["plate"]["nu12"]), float(block["plate"]["nu12"])
    turned = rft.is_turned({**own, "nu12": nu}, held)
    rows.append(("ν12 (along length)" if turned else "ν12", f"{nu:.4g}", FIXED,
                 f"from the stated {held:g}: material axis 1 lies along the width here" if turned else stated + ", not estimated"))
    return tuple(rows)


def _own_rows(result, number: int, first: tuple) -> tuple:
    """The frequencies of another solution from its own saved residuals; () in a file without them."""
    kept = {int(r["record"]): r for r in ((result.minima[number - 1].get("diagnostics") or {}).get("rows") or ())} if (
        number <= len(result.minima)) else {}
    return tuple(Row(r.record, r.use, r.hz, kept[r.record]["model_hz"] if r.record in kept else None,
                     kept[r.record]["rank"] if r.record in kept else None) for r in first) if kept else ()


def fixed_view(result: rft.TuningResult, block: dict, stability: Optional[dict] = None, uncertainty: Optional[dict] = None,
               saved: bool = False, review: Optional[dict] = None, comparison: Optional[dict] = None,
               ranges: Optional[dict] = None, chosen: Optional[int] = None) -> View:
    """The view of an E1 / E2 / G12 (or E, G12) result with a fixed nu12."""
    within = sum((m.get("fit_rms_ln") or 0.0) <= rft.MISFIT_RMS for m in block["minima"])
    text, tone, reasons = _fixed_headline(result, block, within)
    first = _rows(result.rows, "ritz_after_hz")
    known = {r.record for r in first}  # an ignored record has no row of its own in the service's table
    first = tuple(sorted(first + tuple(Row(int(o["record"]), USE[rft.EXCLUDED], float(o["hz"]), None, None)
                                       for o in result.request.get("observations", ()) if o["record"] not in known),
                         key=lambda r: r.record))
    tied, nu, thickness = "E" in result.parameter_names, block["plate"]["nu12"], float(block["plate"]["thickness_mm"])
    solutions = []
    for m in block["minima"] or ({"minimum": 1, **(result.fitted or {}), "fit_rms_ln": result.rms_fit_after,
                                  "holdout_rms_ln": result.rms_holdout_after},):
        number = int(m["minimum"])
        values = {"E": m.get("E1"), "G12": m.get("G12")} if tied else {n: m.get(n) for n in ("E1", "E2", "G12")}
        values = {n: float(v) for n, v in values.items() if v is not None}
        item = _compared(comparison, number)
        own = rft.minimum_nu(m, nu)
        bending = _bending({**values, "nu12": own}, thickness) if result.status in spe.SHOWN_STATUSES and len(values) > 1 else {}
        solutions.append(Solution(number, values, _fixed_parameters(result, block, number, {**values, "nu12": own}),
                                  result.rms_fit_after if number == 1 else m.get("fit_rms_ln"),
                                  result.rms_holdout_after if number == 1 else m.get("holdout_rms_ln"),
                                  first if number == 1 else _compared_rows(item) if item else _own_rows(result, number, first),
                                  _stiffness_table(bending) if bending else None, bending))
    solutions = tuple(solutions)
    current = _shown(solutions, chosen)
    statistics = []
    if uncertainty:
        statistics += [Table(rm.UNCERTAINTY_INPUT_HEADERS, rm.uncertainty_input_rows(uncertainty), "Inputs and stated ranges"),
                       Table(rm.SENSITIVITY_HEADERS, rm.uncertainty_sensitivity_rows(uncertainty), "Sensitivity to the inputs"),
                       Table(rm.RANGE_HEADERS, rm.uncertainty_range_rows(uncertainty), "Change over the stated ranges")]
    if stability:
        statistics += [Table(("Question", "Verdict", "Basis"), rm.assessment_rows(stability), "Leave-one-out stability"),
                       Table(rm.stability_headers(stability), rm.stability_rows(stability), "Each estimation record left out once")]
    own = tm.diagnostic_rows(result.minima[current.number - 1], result.parameter_names) if current.number <= len(result.minima) else ()
    advanced = [Table(tm.DIAGNOSTIC_HEADERS, own, "This solution: orientation, identifiability, limits")] + _search_tables(result) + [
        Table(("Statement", "Verdict", "Basis"), rm.statement_rows(block), "What is and is not established"),
        Table(("Item", "Value"), rm.fit_quality_rows(result), "Fit quality"),
        Table(rm.identity_headers(block), rm.identity_rows(block), "Mode identity of each record"),
        Table(rm.QUANTITY_HEADERS, rm.quantity_rows(result), "Where every quantity comes from"),
        Table(("Check", "Value"), rm.first_mode_rows(result), "Influence of the lowest record"),
        Table(("Item", "Value"), rm.diagnostic_rows(result), "Numerical record")]
    request = result.request
    form = "E1 = E2 and G12" if tied else "E1, E2 and G12"
    stated = [f"{n} start {v:g} MPa" for n, v in (request.get("initial") or {}).items()]
    stated += [f"{n} range {low:g} to {high:g} MPa" for n, (low, high) in (request.get("bounds") or {}).items()]
    calculation = (f"Estimated {form} with ν12 = {nu:g} fixed; basis degree {request['ritz_degree']}, search "
                   f"factor {request['search_factor']:g}" + ("; " + ", ".join(stated) if stated else "") + ".")
    view = View("fixed", text, tone, tuple(reasons), solutions, current, (), calculation, saved, review, comparison)
    return _with_sections(view, block["plate"], ranges or {}, (), statistics,
                          rm.uncertainty_text(uncertainty) if uncertainty else "", advanced, rm.presentation_text(block), result)


def _with_sections(view: View, plate: dict, ranges: dict, stiffness: tuple, statistics, statistics_note: str, advanced,
                   advanced_note: str, result=None, picture=None) -> View:
    """The parts of the page below the main one, all closed at first. ``stiffness``: tables that stand in the place of the
    plain one."""
    current = view.current
    several = len(view.solutions) > 1
    sections = [
        Section("stiffness", "Bending stiffness", stiffness or ((current.stiffness,) if current.stiffness else ())),
        Section("frequencies", "Frequency table", (frequency_table(current.rows),) if current.rows else (),
                note="" if current.rows else NOT_COMPARED),
        sensitivity_section(current, view.comparison, result),
        effects_section(view.primary if current in view.primary else (*view.primary, current), plate, ranges),
        Section("uncertainty", "Statistics and repeated fits", tuple(t for t in statistics if t.rows), note=statistics_note),
        Section("advanced", "Advanced diagnostics", ((solutions_table(view.solutions),) if several else ())
                + tuple(t for t in advanced if t.rows), note=advanced_note, picture=picture)]
    return replace(view, sections=tuple(s for s in sections if s is not None and (
        s.tables or s.note or s.key == "advanced" or (s.key == "uncertainty" and view.kind == "fixed"))))


# ------------------------------------------------------------------------------------------------- E1 = E2, G12 and nu12

def _residual_rows(block: dict, minimum: dict, first: tuple) -> tuple:
    """The rows of another minimum of a profile, from its saved residuals ln(model / measured)."""
    ranks = {int(k): v for k, v in minimum["rank_now"].items()}
    residual = {int(k): v for k, v in minimum["residual"].items()}
    return tuple(Row(r.record, r.use, r.hz, None if r.record not in residual else r.hz * math.exp(residual[r.record]),
                     ranks.get(r.record)) for r in first)


def profile_view(block: dict, saved: bool = False, comparison: Optional[dict] = None, ranges: Optional[dict] = None,
                 chosen: Optional[int] = None, review: Optional[dict] = None) -> View:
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
    first, thickness = _rows(block["rows"], "model_hz"), float(block["plate"]["thickness_mm"])
    several, solutions = len(block["minima"]) > 1, []
    for number, m in enumerate(block["minima"] or [block["best"]], start=1):
        values = {"E": float(m["E"]), "G12": float(m["G12"]), "nu12": float(m["nu"])}
        own = tuple((caption, modulus(values[key]) if key != "nu12" else f"{values[key]:.3f}", "Estimated, not unique",
                     parameters[k][3] if number == 1 else "—")
                    for k, (key, caption) in enumerate((("E", "E1 = E2"), ("G12", "G12"), ("nu12", "ν12"))))
        solutions.append(Solution(number, values, own if several and not released else tuple(parameters),
                                  quality.get("fit_rms_ln") if number == 1 else m["fit_rms_ln"],
                                  quality.get("holdout_rms_ln") if number == 1 else m.get("holdout_rms_ln"),
                                  first if number == 1 else _residual_rows(block, m, first), None,
                                  _bending(values, thickness)))
    solutions = tuple(replace(s, stiffness=_stiffness_table(s.bending)) for s in solutions)
    current = _shown(solutions, chosen)
    stiffness = (Table(("Stiffness", "N·m", "Status", "Range not told apart"),
                       tuple((r[0], r[1], _plain(r[2]), r[3]) for r in quantities[:4])),) if current.number == 1 else ()
    statistics = (Table(rm.NU_INTERVAL_HEADERS, rm.nu_interval_rows(block), "Statistical intervals of ν12"),
                  Table(rm.NU_SENSITIVITY_HEADERS, rm.nu_sensitivity_rows(block), "Sensitivity to the entered plate"),
                  Table(rm.NU_INFLUENCE_HEADERS, rm.nu_influence_rows(block), "Influence of each estimation record"))
    advanced = (Table(rm.NU_MINIMA_HEADERS, rm.nu_minima_rows(block), "All solutions, numerical record"),
                Table(rm.NU_REJECTED_HEADERS, rm.nu_rejected_rows(block), "Rejected candidates"),
                Table(rm.NU_TRACKING_HEADERS, rm.nu_tracking_rows(block), "Following the modes over the search range"),
                Table(rm.NU_STATEMENT_HEADERS, rm.nu_statement_rows(block), "What is and is not established"),
                Table(rm.NU_KIND_HEADERS, rm.nu_kind_rows(block), "What every value is"),
                Table(rm.NU_POLICY_HEADERS, rm.nu_policy_rows(block), "Numerical policies"))
    request = block["request"]
    calculation = (f"Estimated E1 = E2, G12 and ν12; ν12 searched from {onp.NU_LOW:g} to {onp.NU_HIGH:g}, G12 / E from "
                   f"{onp.RATIO_LOW:g} to {onp.RATIO_HIGH:g}; basis degree {request['degree']}; ranks named at ν12 "
                   f"{request['reference_nu']:g}, G12 / E {request['reference_ratio']:g} (reference only).")
    view = View("profile", text, tone, tuple(reasons), solutions, current, (), calculation, saved, review, comparison)
    return _with_sections(view, block["plate"], ranges or {}, stiffness, statistics, "", advanced,
                          rm.nu_counts_text(block) + "\n" + rm.nu_presentation_text(block),
                          picture=lambda w, h, s: rm.nu_profile_plot(block, w, h, s))


# ------------------------------------------------------------------------------------------------- isotropic

def isotropic_view(block: dict, saved: bool = False, review: Optional[dict] = None, comparison: Optional[dict] = None,
                   ranges: Optional[dict] = None, chosen: Optional[int] = None) -> View:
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
        text, tone = "One conditional estimate, compared with mode shapes", PLAIN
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
    first, thickness = _rows(block["rows"], "model_hz"), float(block["plate"]["thickness_mm"])
    several, solutions = len(block["minima"]) > 1, []
    for number, m in enumerate(block["minima"], start=1):
        values = {"E": float(m["E"]), "nu": float(m["nu"])}
        own = (("E", modulus(m["E"]), "Estimated, not unique", _iso_range(block, "E", held) if number == 1 else "—"),
               ("ν", f"{m['nu']:.3f}", "Estimated, not unique", _iso_range(block, "ν", held) if number == 1 else "—"),
               ("G", modulus(m["G"]), CALCULATED, "from E and ν"))
        bending = _bending(values, thickness)
        solutions.append(Solution(number, values, own if several and unresolved else tuple(parameters),
                                  quality.get("fit_rms_ln") if number == 1 else m["fit_rms_ln"],
                                  quality.get("holdout_rms_ln") if number == 1 else m.get("holdout_rms_ln"),
                                  first if number == 1 else _residual_rows(block, m, first), _stiffness_table(bending), bending))
    solutions = tuple(solutions)
    current = _shown(solutions, chosen)
    stiffness = (Table(("Stiffness", "Value", "Status", "Note"), tuple(
        (r[0], r[1], _plain(r[2]), r[3]) for r in rm.isotropic_quantity_rows(block) if r[0].startswith("D ("))),
        ) if current.number == 1 else ()
    statistics = (Table(rm.ISO_SENSITIVITY_HEADERS, rm.isotropic_sensitivity_rows(block), "Sensitivity to the entered plate"),)
    advanced = [Table(rm.ISO_MINIMA_HEADERS, rm.isotropic_minima_rows(block), "All solutions, numerical record")]
    if not held:
        advanced.append(Table(rm.ISO_PROFILE_HEADERS, rm.isotropic_profile_rows(block), "Error over ν"))
    advanced.append(Table(("Statement", "Verdict", "Basis"), tuple(tuple(r) for r in block["statements"]),
                          "What is and is not established"))
    if block.get("shapes"):
        advanced.append(Table(rm.MAC_CHANGE_HEADERS, rm.mac_change_rows(block["shapes"]), "MAC at the reference and the estimate"))
    calculation = ((f"Estimated E with ν = {block['best']['nu']:g} fixed" if held else
                    f"Estimated E and ν; ν searched from {block['nu_range'][0]:g} to {block['nu_range'][1]:g}, ranks named at "
                    f"ν {block['reference_nu']:g} (reference only)") + f"; basis degree {block['degree']}.")
    view = View("isotropic", text, tone, tuple(reasons), solutions, current, (), calculation, saved,
                review or (block.get("shapes") or {}).get("review"), comparison)
    return _with_sections(view, block["plate"], ranges or {}, stiffness, statistics, rm.isotropic_notes_text(block), advanced,
                          rm.isotropic_presentation_text(block),
                          picture=None if held else (lambda w, h, s: rm.isotropic_profile_plot(block, w, h, s)))


def _iso_range(block: dict, caption: str, held: bool) -> str:
    """What the frequencies do not tell apart at the diagnostic level, region by region."""
    regions = ((block["nu_resolution"].get("interval") or {}).get("regions") or ()) if not held else ()
    key = {"E": "E", "ν": "nu"}.get(caption)
    if key is None:
        return "—"
    texts = [(f"{r[key][0]:.2f} to {r[key][1]:.2f}" if key == "nu" else _span(*r[key]))
             for r in regions]
    return " or ".join(texts) + AT_LEVEL if texts else "—"


def _status(engine, view: View) -> tuple:
    """The five things a reader needs beside every value, whatever the result."""
    block, used = engine._compared_part() or {}, sum(r.use == "Check" for r in view.solutions[0].rows)
    if view.kind == "fixed":
        done = [s for s in engine.result.starts if "success" in s]
        search = f"{sum(bool(s['success']) for s in done)} of {len(done)} attempts converged" if done else "not stored"
        needed = len(engine.result.parameter_names)
        known = (f"{engine.result.practical_rank} of {needed} combinations" if engine.result.practical_rank is not None else "—")
        if len(view.primary) > 1:
            known += f"; {len(view.primary)} solutions fit"
    else:
        search = f"{_count(len(view.solutions), 'refined solution')} listed"
        known = {onp.NU_RESOLVED: "ν resolved", sip.NU_FIXED: "ν held"}.get(
            sip.NU_FIXED if block.get("nu_mode") == sip.NU_FIXED else block["nu_resolution"]["verdict"],
            "ν resolved" if block["nu_resolution"]["verdict"] == sip.NU_RESOLVED else "ν not resolved")
    return (("Search", search),
            ("Independent check", "not performed" if not used else f"{percent(view.rms_check)} on {_count(used, 'record')}"),
            ("Identifiability", known),
            ("Assignment", "follows reviewed shapes" if view.kind == "fixed" and spe.is_tracked(block) else "your hypothesis"),
            ("Validation", "none"))


def _thickness_sections(engine, view: View, pair: tuple) -> list:
    """The thickness methods side by side, the repeated estimation from fewer records, and the search itself."""
    study, sections, u_v = engine.thickness_study, [], pair
    profile = engine.result_profile()
    facts = td.evaluate(profile) if profile is not None else None
    if study is not None and ts.VARIABLE in study["results"]:
        counted = [s for s in (study["comparisons"].get(m) for m in (ts.UNIFORM, ts.VARIABLE)) if s]
        records = tuple(int(r) for r, _hz in (counted[0]["solutions"][0].get("shapes") or {}).get("records", ())) if counted else ()
        letters = tuple(chr(64 + n) for n in u_v)
        tables = [Table(tm.SUMMARY_HEADERS, tm.summary_rows(study, *u_v), f"Errors (U: solution {letters[0]}, V: solution {letters[1]})",
                        tm.SUMMARY_NOTE),
                  Table(tm.PARAMETER_HEADERS, tm.parameter_rows(study, *u_v), "Constants and bending stiffness", tm.control_text(study, u_v[0])),
                  Table(tm.METHOD_HEADERS, tm.method_rows(study, *u_v), "Frequencies, each method at its own constants",
                        "Error = calculated / measured − 1. MAC is a check of the shapes; it selects nothing. "
                        + ts.correspondence_text(study))]
        tables += [Table(tm.DIRECT_HEADERS, tm.direct_rows(item), f"Same constants for all three: {item['name']}",
                         "Only the thickness differs. Modes are followed by shape; a group {…} has no single frequencies to compare. "
                         + study["links_note"])
                   for item in study["direct"]]
        tables.append(Table(tm.INFLUENCE_HEADERS, tm.influence_rows(study, u_v[1]),
                            f"Influence of the thickness points on V, solution {letters[1]}"))
        sections.append(Section("thickness", "Uniform (U) and measured (V) thickness", tuple(t for t in tables if t.rows),
                                note=ts.NO_WINNER, picture=lambda w, h, s: tm.error_picture(study, *u_v, w, h, s),
                                shape_records=records, shape_draw=lambda record: lambda w, h, s: tm.shape_picture(
                                    study, *u_v, record, w, h, s)))
    if facts is not None:
        sections.append(Section("profile", "Measured thickness", (
            Table(("Quantity", "Value"), tm.statistics_rows(facts["statistics"]) + tm.fit_rows(facts), "Measurements and profile"),
            Table(tm.RESIDUAL_HEADERS, tm.residual_rows(facts), "Every measured place")),
            note=tm.terms_text(facts["fit"]["terms"]), picture=lambda w, h, s: tm.profile_picture(profile, facts, w, h, s)))
    counts = engine.mode_counts
    if counts is not None or not view.saved:
        sections.append(Section("counts", "Stability with the number of records", () if counts is None else (
            Table(tm.COUNT_HEADERS, tm.count_rows(counts), "The same estimation from fewer records"),),
            note="The displayed solution is estimated again from the lowest records only, more of them each time. The records kept back "
                 "are never fitted, and the ranks do not change.",
            picture=None if counts is None else (lambda w, h, s: tm.count_picture(counts, w, h, s))))
    basis = engine.basis_checks.get(view.current.number)
    if basis is not None or not view.saved:
        sections.append(Section("basis", "Finer Ritz basis and thickness points", () if basis is None else (
            Table(tm.BASIS_HEADERS, tm.basis_rows(basis), f"Solution {view.current.letter}"),), note=tm.basis_text(basis) or (
            "Repeats the displayed solution on a finer basis; for the measured thickness also without the points of one side.")))
    if view.kind == "fixed":
        result, minima = engine.result, engine.block["minima"]
        rows, drawn = tm.attempt_rows(result), tm.survey_of(result) is not None
        if rows or drawn:
            sections.append(Section("search", "Search map and attempts", (
                Table(tm.ATTEMPT_HEADERS, rows, "Every attempt, the unsuccessful ones included"),) if rows else (),
                note="The estimation error at every computed point. It is not a probability map.",
                picture=(lambda w, h, s: tm.survey_picture(result, minima, w, h, s)) if drawn else None))
    return sections


def thickness_name(engine, view: View) -> str:
    """Which thickness the displayed result was calculated with."""
    plate = (engine._compared_part() or {}).get("plate") or {}
    if plate.get("thickness_shape"):
        return f"Thickness: measured profile; its D values are area means (reference thickness {plate['thickness_mm']:.4g} mm)."
    return f"Thickness: uniform, {plate['thickness_mm']:g} mm." if plate else ""


def view_of(engine, ranges: Optional[dict] = None, chosen: Optional[int] = None, pair: tuple = (1, 1)) -> Optional[View]:
    """The view with the parts every form shares. ``pair``: the solutions of U and V that stand side by side."""
    view = _view_of(engine, ranges, chosen)
    if view is None:
        return None
    more = _thickness_sections(engine, view, pair)
    first = [s for s in more if s.key == "thickness"]  # what the calculation was started for comes first
    rest = [s for s in more if s.key != "thickness"]
    sections = [*first, *view.sections[:-1], *rest, *view.sections[-1:]]
    plate = (engine._compared_part() or {}).get("plate")
    words = [view.calculation, thickness_name(engine, view)] + ([rm.applicability_text(plate)] if plate else [])
    return replace(view, sections=tuple(sections), status=_status(engine, view), calculation=" ".join(w for w in words if w),
                   method=engine.shown_method if engine.thickness_study is not None else "")


def _view_of(engine, ranges: Optional[dict] = None, chosen: Optional[int] = None) -> Optional[View]:
    """The view of the result ``engine`` (the existing page) holds for its sample type now; None when there is none.
    ``ranges``: the stated ranges of mass and thickness; ``chosen``: the number of the solution to display."""
    more = {"comparison": engine.comparison(), "ranges": ranges, "chosen": chosen}
    if engine.workflow == rm.WORKFLOW_ISOTROPIC:
        return (None if engine.iso_block is None else
                isotropic_view(engine.iso_block, engine.iso_saved_path is not None, engine.review, **more))
    if engine.workflow != rm.WORKFLOW_ORTHOTROPIC:
        return None
    if engine.nu_block is not None:
        return profile_view(engine.nu_block, engine.nu_saved_path is not None, **more)
    if engine.result is None or engine.block is None or not rm.is_standalone(engine.block):
        return None
    return fixed_view(engine.result, engine.block, engine.stability, engine.uncertainty, engine.saved_path is not None,
                      engine.review or engine.block.get("shape_review"), **more)
