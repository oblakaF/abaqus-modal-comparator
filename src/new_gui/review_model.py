"""GUI-UX-R1: the Review page's frequency-based candidate comparison and its plots, with no Qt.

The automatic columns are the frequency diagnostic's own, as shown or saved. A person may select another elastic FE mode for
a row to inspect it; the choice lives only here, is marked USER_REVIEW_HYPOTHESIS and reaches nothing else: the analysis,
its pairs, its MAC and a saved project do not change, and no registration or scientific gate reads it. Every plot draws
values that exist; an FRF curve is drawn only from FRF data the importer read.

MODAL-AUTO-MATCH-01: the person may show, instead of the nearest frequency, the exploratory correspondence of ONE usable
placement of the Trial MAC result (``services.trial_modal_assignment``): every row then takes that placement's FE mode, or
none. The placement is the person's choice; it is never chosen by MAC or frequency agreement. The correspondence is
marked TRIAL_MAC_CORRESPONDENCE, lives only here like a manual choice, and reaches no comparison, pair, export or saved
project. The frequency-only candidates stay in their own column and come back with Frequency only.
"""

from __future__ import annotations

from dataclasses import dataclass
import io
from typing import Mapping, Optional

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.patches import Rectangle

from new_gui import comparison_model as cm
from new_gui import shape_model as sm
from services import trial_modal_assignment as tma

USER_HYPOTHESIS = "USER_REVIEW_HYPOTHESIS"
TRIAL_ORIGIN = "TRIAL_MAC_CORRESPONDENCE"  # MODAL-AUTO-MATCH-01: exploratory, of one placement the person chose
FREQUENCY_ONLY = "Frequency only (original)"
TRIAL_SOURCE_CAPTION = "FE choice from"
TRIAL_SOURCE_TIP = ("Frequency only: the nearest-frequency candidates, as computed. A placement: the exploratory one-to-one "
                    "correspondence of that unconfirmed Trial MAC placement, by the comparator's own frequency and MAC "
                    "limits. No placement is chosen for you, and none is a registration.")
TRIAL_NONE = "Trial MAC correspondence: run Trial MAC on the MAC / Points page to offer it here."
TRIAL_NO_USABLE = "Trial MAC correspondence: the Trial MAC result has no usable placement."
TRIAL_SUMMARY = ("Trial MAC correspondence ({label}): {usable} usable placement{s} give {distinct} different "
                 "correspondence{t}. Choose a placement yourself: none is chosen by MAC or frequency agreement.")
TRIAL_APPLIED = ("Shown: the exploratory correspondence of placement {name} ({method}). EXPLORATORY: not a registration and "
                 "not a verified mode pair; it changes no comparison, export or saved result. Manual choices were reset.")
TRIAL_TITLE = "Trial MAC correspondence of the chosen placement (exploratory)"
TRIAL_HEADERS = ("EXP mode", "FE mode", "MAC", "Status", "Placements", "Δf (%)", "Nearest FE", "EXP (Hz)",
                 "FE (Hz)")  # the correspondence and its status first: a narrow pane scrolls to the frequencies
TRIAL_STATUS_TEXT = {tma.CANDIDATE: "Unique", tma.AMBIGUOUS: "Ambiguous", tma.GROUP: "Close group",
                     tma.UNMATCHED: "Unmatched"}  # the full verdict and its reason are the row's tooltip
TRIAL_AGREEMENT_TEXT = {tma.SAME_EVERYWHERE: "Same", tma.PLACEMENT_DEPENDENT: "Differs"}
TRIAL_HEADER_TIPS = {"Nearest FE": "The frequency-only candidate of this row (the original automatic choice).",
                     "Status": "Unique: one admissible FE mode, sound status. Ambiguous: another admissible candidate, a "
                               "weaker status or no MAC. Close group: inside a group of close modes. Unmatched: no FE mode.",
                     "Placements": "Same: every usable placement gives this row the same FE mode (or none). Differs: the "
                                   "FE mode depends on the placement, which MAC and frequency agreement cannot settle."}
TRIAL_SHOWN = ("Shown: EXP {exp} ({exp_hz} Hz) and FE {fe} ({fe_hz} Hz), the exploratory Trial MAC correspondence of "
               "placement {placement}. Not a verified mode pair.")
TRIAL_TINT_TEXT = "Pale blue row: the exploratory Trial MAC correspondence of the chosen placement."
LABEL_TRIAL = f"Trial MAC candidate ({TRIAL_ORIGIN})"
HEADERS = ("Row", "EXP mode", "EXP frequency (Hz)", "Selected FE mode", "Selected FE frequency (Hz)", "Δf (%)",
           "Nearest FE mode (automatic)")
TITLE = "Frequency-based candidate comparison"
LIMIT_TEXT = ("These are candidates chosen by frequency, not validated mode pairs. Δf (%) = 100 × (f_FE − f_EXP) / f_EXP. "
              "Mode identity needs a registration and MAC: see the MAC / Points page.")
PROVISIONAL_EXPLANATION = ("This experimental set holds FRF peak records, not fitted modes: each is a response snapshot at "
                           "an FRF peak. Its frequencies can be reviewed here, but MAC is not computed on them. The full "
                           "wording is in the details.")
FRF_NEEDS_SOURCE = "FRF curves are not kept in a saved project file. Check source files and Analyze again to show them."
FRF_NOT_IN_FILE = "This experimental file holds no FRF curves (dataset 58), so no spectrum is drawn: none is made up."
FRF_NOT_USABLE = ("This file holds dataset 58 records, but the importer formed no usable FRF curve from them, so no spectrum is "
                  "drawn: none is made up.")
FRF_PEAK_NOTE = ("Triangles: FRF peak records, response snapshots at detected peaks, not fitted modal shapes. Orange: the record "
                 "of the selected table row.")
FITTED_NOTE = ("Dashed lines: fitted modes of the chosen set at their frequencies. They are not peaks of this curve. Orange: the "
               "record of the selected table row.")
PLOTS_EXPLANATION = ("Each dot or bar is one table row: a frequency-based candidate, not a validated mode pair. Click a dot or "
                     "a bar to select its row and show its shapes. On the dashed line FE = EXP; above it FE is higher.")
CONFLICT_TEXT = ("Pink FE frequency: that FE mode is selected for more than one EXP record (not one-to-one). It is not a "
                 "frequency-error limit.")
MANUAL_TINT_TEXT = "Pale yellow row: your manual FE choice."
DETAIL_LIMIT = 10.0  # percent: the detailed view of the signed error; larger values stay drawn in full above it
LABEL_AUTOMATIC, LABEL_EQUAL = "Automatic nearest-frequency candidate", "Equal frequency line (FE = EXP)"
LABEL_MANUAL = f"Manual candidate ({USER_HYPOTHESIS})"
LABEL_SELECTED, LABEL_SELECTED_RECORD = "Selected table row", "Record of the selected row"
LABEL_FRF_PEAK, LABEL_FITTED = "FRF peak record, not fitted", "Fitted mode frequency"
SAVED_PLOTS_TEXT = ("Shown from the saved file: frequencies and the saved magnitude pictures. Other components and FRF curves "
                    "need the source files: Check source files on the Analyze page, then Analyze.")
SESSION_ONLY_TEXT = "Manual choices are kept for this session only: they are not saved and change no saved or computed result."
UNVERIFIED_TITLE = "Unverified frequency-based candidates"
PAIRED_TITLE = "Frequency-based candidates (the MAC pairs are on the MAC / Points page)"
STATUS_UNREGISTERED = ("No physical registration: the FE modes below are matched by frequency only and are unverified; "
                       "no mode pairs and no MAC.")
STATUS_FRF_PEAKS = ("FRF peak records, not fitted modes: the FE modes below are matched by frequency only and are "
                    "unverified; no mode pairs and no MAC.")
STATUS_FAILED = ("The registration check failed: the FE modes below are matched by frequency only and are unverified; "
                 "no mode pairs and no MAC.")
STATUS_CONFIRMED = ("Mode pairs and MAC use the registration you confirmed (see MAC / Points); this table is matched by "
                    "frequency only.")
STATUS_VERIFIED = ("Mode pairs and MAC use a verified physical registration (see MAC / Points); this table is matched by "
                   "frequency only.")
_DASH = "—"
_INK, _MUTED, _GRID = "#1f2933", "#52606d", "#e4e7eb"
_AUTOMATIC, _MANUAL = "#2563eb", "#b45309"
_TRIAL = "#0f766e"  # MODAL-AUTO-MATCH-01: the exploratory Trial MAC correspondence
LABEL_SPACING_POINTS = 11.0  # the width of one vertical FRF label, its bold form included


class DuplicateSelection(ValueError):
    """The FE mode is already selected for another row, and the caller did not accept a duplicate."""

    def __init__(self, rows: tuple):
        super().__init__(f"already selected for row {', '.join(str(row + 1) for row in rows)}")
        self.rows = rows


@dataclass(frozen=True)
class ReviewRow:
    row: int
    record: str
    exp_mode: str
    exp_text: str
    selected_mode: str
    selected_text: str
    difference_text: str
    nearest_mode: str
    manual: bool
    trial: bool = False  # MODAL-AUTO-MATCH-01: the selection is the chosen placement's correspondence

    def cells(self) -> tuple:
        return (str(self.row + 1), self.exp_mode, self.exp_text, self.selected_mode, self.selected_text,
                self.difference_text, self.nearest_mode)

    @property
    def origin(self) -> str:
        if self.manual:
            return USER_HYPOTHESIS
        return f"{TRIAL_ORIGIN} (exploratory)" if self.trial else "automatic nearest frequency"

    @property
    def kind(self) -> str:
        return "manual" if self.manual else ("trial" if self.trial else "automatic")


def _number(text) -> Optional[float]:
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


class ReviewState:
    """``fe_hz`` and ``exp_hz`` (by record name) are full-precision frequencies when known; the shown text is the fallback."""

    def __init__(self, analysis, fe_hz: Optional[Mapping] = None, exp_hz: Optional[Mapping] = None):
        self.nearest = tuple(analysis.nearest_rows)
        self.options = tuple((row[0], row[1]) for row in analysis.fe_rows if row[2] == "elastic")
        self.fe_hz = {number: float((fe_hz or {}).get(number, _number(text))) for number, text in self.options}
        self.exp_hz = {row[0]: (exp_hz or {}).get(row[0], _number(row[2])) for row in self.nearest}
        self.manual: dict = {}
        self.provisional = any(sm.PROVISIONAL_TEXT in str(row[-1]) for row in analysis.experimental_rows)
        self.assignments: Optional[tma.TrialAssignments] = None  # MODAL-AUTO-MATCH-01: offered, of the shown trial
        self.trial: Optional[tma.PlacementAssignment] = None  # the placement the person chose, or None
        self.trial_method = ""

    # ------------------------------------------------------------------------------ MODAL-AUTO-MATCH-01: Trial MAC

    def offer_trial(self, assignments: Optional[tma.TrialAssignments], method: str = "") -> None:
        """The correspondences of a Trial MAC result of this analysis, or None. Nothing is shown until a placement is
        chosen; a new offer (or none) goes back to the frequency-only candidates and drops the manual choices."""
        self.assignments, self.trial_method, self.trial = assignments, method, None
        self.manual.clear()

    def use_trial(self, name: Optional[str]) -> bool:
        """Show the correspondence of the named usable placement, or the frequency-only candidates (None). The manual
        choices belong to what was shown before and are dropped."""
        if name is None:
            changed = self.trial is not None
            self.trial = None
        else:
            if self.assignments is None or name not in self.assignments.names:
                return False
            changed = self.trial is None or self.trial.placement != name
            self.trial = self.assignments.placement(name)
        if changed:
            self.manual.clear()
        return changed

    def trial_row(self, index: int) -> Optional[tma.RowAssignment]:
        if self.trial is None:
            return None
        number = _integer(self.nearest[index][1])
        return None if number is None else self.trial.row(number)

    def _base(self, index: int) -> str:
        """The selection of a row without a manual choice: the chosen placement's FE mode ('' when unmatched or not in
        the trial), else the nearest-frequency candidate."""
        if self.trial is None:
            return self.nearest[index][3]
        found = self.trial_row(index)
        return "" if found is None or found.fe_mode is None else str(found.fe_mode)

    def _fe_text(self, mode: str) -> str:
        options = dict(self.options)
        if mode in options:
            return options[mode]
        return f"{self.fe_hz[mode]:.2f}" if mode in self.fe_hz else _DASH

    def __len__(self) -> int:
        return len(self.nearest)

    def row(self, index: int) -> ReviewRow:
        source = self.nearest[index]
        selected = self.manual.get(index)
        if selected is None and self.trial is not None:  # the chosen placement's correspondence, or none
            mode = self._base(index)
            if not mode:
                return ReviewRow(index, source[0], source[1], source[2], "", _DASH, _DASH, source[3], False, True)
            return ReviewRow(index, source[0], source[1], source[2], mode, self._fe_text(mode),
                             self._difference(mode, self.exp_hz[source[0]]), source[3], False, True)
        if selected is None:  # the service's own cells, untouched
            return ReviewRow(index, source[0], source[1], source[2], source[3], source[4], source[5], source[3], False)
        return ReviewRow(index, source[0], source[1], source[2], selected, dict(self.options)[selected],
                         self._difference(selected, self.exp_hz[source[0]]), source[3], True)

    def rows(self) -> tuple:
        return tuple(self.row(index) for index in range(len(self)))

    def _difference(self, mode: str, experimental: Optional[float]) -> str:
        if not experimental or mode not in self.fe_hz:
            return _DASH
        return f"{100.0 * (self.fe_hz[mode] - experimental) / experimental:+.2f}"

    def selected(self, index: int) -> str:
        return self.manual.get(index, self._base(index))

    def holders(self, mode: str, excluding: int = -1) -> tuple:
        return tuple(i for i in range(len(self)) if i != excluding and self.selected(i) == mode)

    def assign(self, index: int, mode: str, allow_duplicate: bool = False) -> None:
        """Select an elastic FE mode for one row; selecting the automatic mode again removes the manual mark."""
        if mode not in self.fe_hz:
            raise ValueError(f"FE mode {mode} is not an elastic mode of these results.")
        others = self.holders(mode, index)
        if others and not allow_duplicate:
            raise DuplicateSelection(others)
        self._set(index, mode)

    def _set(self, index: int, mode: str) -> None:
        if mode == self._base(index):
            self.manual.pop(index, None)
        else:
            self.manual[index] = mode

    def swap(self, first: int, second: int) -> bool:
        one, other = self.selected(first), self.selected(second)
        if one not in self.fe_hz or other not in self.fe_hz:
            return False
        self._set(first, other)
        self._set(second, one)
        return True

    def reset(self, index: Optional[int] = None) -> None:
        if index is None:
            self.manual.clear()
        else:
            self.manual.pop(index, None)

    def conflicts(self) -> dict:
        """FE mode -> table rows (from 1) of every FE mode selected more than once."""
        groups: dict = {}
        for index in range(len(self)):
            mode = self.selected(index)
            if mode in self.fe_hz:
                groups.setdefault(mode, []).append(index + 1)
        return {mode: rows for mode, rows in groups.items() if len(rows) > 1}

    def duplicate_warning(self) -> str:
        groups = self.conflicts()
        if not groups:
            return ""
        return "Not one-to-one: " + "; ".join(f"FE {mode} (rows {', '.join(str(r) for r in rows)})"
                                               for mode, rows in groups.items()) + "."

    def hypothesis_text(self) -> str:
        if not self.manual:
            return ""
        items = "; ".join(f"row {row.row + 1}: EXP {row.exp_mode} with FE {row.selected_mode}"
                          for row in self.rows() if row.manual)
        return f"{USER_HYPOTHESIS} (not a validated identity): {items}."


def _integer(text) -> Optional[int]:
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


def trial_summary(state: Optional[ReviewState]) -> str:
    """What the Trial MAC result offers, in one sentence; nothing is chosen."""
    if state is None or state.assignments is None:
        return TRIAL_NONE
    found = state.assignments
    usable, distinct = len(found.placements), found.distinct
    return TRIAL_SUMMARY.format(label=found.label, usable=usable, s="" if usable == 1 else "s", distinct=distinct,
                                t="" if distinct == 1 else "s")


def trial_rows(state: Optional[ReviewState]) -> tuple:
    """The chosen placement's correspondence beside the frequency-only candidate, row by row of the Review table."""
    if state is None or state.trial is None:
        return ()
    rows = []
    for index in range(len(state)):
        source = state.nearest[index]
        found = state.trial_row(index)
        number = _integer(source[1])
        agreement = state.assignments.agreement.get(number, "") if number is not None else ""
        experimental = state.exp_hz.get(source[0])
        exp_text = f"{experimental:.2f}" if experimental else source[2]
        if found is None:
            rows.append((source[1], _DASH, _DASH, "Not in trial", _DASH, _DASH, source[3], exp_text, _DASH))
            continue
        fe = _DASH if found.fe_mode is None else str(found.fe_mode)
        rows.append((source[1], fe, tma.mac_text(found.mac), TRIAL_STATUS_TEXT[found.verdict],
                     TRIAL_AGREEMENT_TEXT.get(agreement, _DASH),
                     _DASH if found.error_percent is None else f"{found.error_percent:+.2f}", source[3], exp_text,
                     _DASH if found.fe_hz is None else f"{found.fe_hz:.2f}"))
    return tuple(rows)


def trial_row_tip(state: Optional[ReviewState], index: int) -> str:
    found = state.trial_row(index) if state is not None else None
    if found is None:
        return ""
    status = f"; comparator status {found.status}" if found.status else ""
    group = f"; close-mode group {found.group}" if found.group else ""
    return f"{found.verdict}: {found.reason}{status}{group}."


def status_sentence(analysis, confirmed: bool) -> str:
    """The result's status in one sentence. Without a comparison every row is an unverified frequency candidate."""
    if analysis is None:
        return ""
    if analysis.comparison is not None:
        return STATUS_CONFIRMED if confirmed else STATUS_VERIFIED
    if any(sm.PROVISIONAL_TEXT in str(row[-1]) for row in analysis.experimental_rows):
        return STATUS_FRF_PEAKS
    return STATUS_FAILED if analysis.registration_outcome == "failed" else STATUS_UNREGISTERED


NEXT_FITTED = ("Next step: MAC and mode pairs need fitted modes, not FRF peak records; choose a fitted modal set of the "
               "file on Analyze, if it holds one.")
NEXT_REGISTRATION = ("Next step: MAC needs a registration (where each FE node lies on the measured points); set it up on "
                     "MAC / Points with Set up registration...")
NEXT_FAILED = "Next step: the registration check could not be completed; Details shows why."


def next_step(analysis) -> str:
    """WORKSPACE-UX-02: what the status asks of the person, in one short sentence ('' when mode pairs exist)."""
    status = status_sentence(analysis, False)
    return {STATUS_FRF_PEAKS: NEXT_FITTED, STATUS_UNREGISTERED: NEXT_REGISTRATION, STATUS_FAILED: NEXT_FAILED}.get(status, "")


def table_title(analysis) -> str:
    return PAIRED_TITLE if analysis is not None and analysis.comparison is not None else UNVERIFIED_TITLE


# PREVIEW-01-REVIEW-PAIR-CLARITY-01: the selected record's frequency candidate and its comparator pair, said apart
CANDIDATE_LEAD, PAIR_LEAD = "Frequency-based FE candidate", "Comparator-assigned FE pair"
SELECT_A_ROW = "Select a table row to see its frequency-based FE candidate and its comparator-assigned FE pair."
CANDIDATE_LIMIT = "Not a mode pair."
MANUAL_LIMIT = "Not a mode pair; it changes no comparator pair."
NO_PAIR = "none. The comparator assigned no FE mode to this record."
PAIR_UNAVAILABLE = "not available."
FRESH_ORIGIN = "Fresh result: computed from the source files in this session."
STORED_ORIGIN = "Stored comparison: the source files were not read in this session."
STORED_NO_COMPARISON = "Stored result: the source files were not read in this session."
NO_PAIR_REASONS = {  # by status_sentence: why no pair can be shown; none is ever made up from the frequency table
    STATUS_UNREGISTERED: "No physical registration applies, so no pair was assigned and no MAC was computed.",
    STATUS_FRF_PEAKS: "FRF peak records are not fitted modes, so no pair was assigned and no MAC was computed.",
    STATUS_FAILED: "The registration check failed, so no pair was assigned and no MAC was computed."}
VERDICT_GLOSS = {
    cm.CONFIRMED_VERDICT: "confirmed for the registration used",
    cm.GROUP_VERDICT: "a group of close modes; the individual mode is not identified",
    cm.AMBIGUOUS_VERDICT: "not a confirmed correspondence",
    cm.REJECTED_VERDICT: "no FE mode passes the comparator's limits"}
NO_VERDICT = "Verdict: not stored with this result."
# PREVIEW-01-REVIEW-PAIR-CLARITY-01-F1: the same two statements on one line of the page; their full wording is one hover away
CANDIDATE_SHORT_LEAD, PAIR_SHORT_LEAD = "Frequency candidate:", "Comparator pair:"
TRIAL_LEAD, TRIAL_SHORT_LEAD = "Trial MAC FE candidate", "Trial MAC candidate:"  # MODAL-AUTO-MATCH-01
FRESH_SHORT, STORED_SHORT = "fresh result", "saved snapshot"
VERDICT_PREFIX = "CORRESPONDENCE_"  # left out of the one line only; the full word is in the tooltip and the accessible text


@dataclass(frozen=True)
class RowStatements:
    """What the page says of the selected record: ``candidate`` is the frequency table's row (automatic or manual),
    ``pair`` the comparator's own pair of that record, or that there is none. ``pair_mode`` is the paired FE mode or
    None; ``verdict`` the comparator's verdict word; ``detail`` its full sentence as computed or saved."""

    candidate: str
    pair: str
    pair_mode: Optional[str] = None
    verdict: str = ""
    detail: str = ""
    differs: bool = False  # the paired FE mode is not the candidate's
    candidate_short: str = ""  # the same two statements for one line of the page: FE mode and origin of the candidate,
    pair_short: str = ""  # FE mode, MAC and verdict of the pair, fresh result or saved snapshot


def _short_verdict(word: str) -> str:
    return word[len(VERDICT_PREFIX):] if word.startswith(VERDICT_PREFIX) else (word or "no verdict stored")


def _verdict_words(text: str) -> tuple:
    """(verdict word, sentence for the page) of a verdict text as the comparison worded it; nothing is judged here."""
    text = str(text or "").strip()
    word = text.split(":")[0].strip()
    if word in VERDICT_GLOSS:
        return word, f"Verdict: {word} ({VERDICT_GLOSS[word]})."
    if not text or text == _DASH:
        return "", NO_VERDICT
    return word, f"Verdict: {word}."


def row_statements(analysis, state: Optional[ReviewState], index: Optional[int], saved: bool = False) -> Optional[RowStatements]:
    """The two statements of one table row, from the analysis as shown or saved. The pair is read from the comparison's
    own pair rows by the record's EXP mode; nothing is paired, re-ranked or computed here, and a manual candidate never
    reaches the pair. Without a comparison no pair is stated."""
    if analysis is None or state is None or index is None or not 0 <= index < len(state):
        return None
    row = state.row(index)
    if row.selected_mode in state.fe_hz:
        chosen = f"FE {row.selected_mode} ({row.selected_text} Hz, Δf {row.difference_text} %)"
        if row.manual:
            candidate = (f"{chosen}, your manual choice ({USER_HYPOTHESIS}); automatic nearest: FE {row.nearest_mode}. "
                         f"{MANUAL_LIMIT}")
        elif row.trial:
            found = state.trial_row(index)
            candidate = (f"{chosen}, exploratory Trial MAC correspondence of placement {state.trial.placement} "
                         f"(MAC {tma.mac_text(found.mac)}, {found.verdict}); frequency-only: FE {row.nearest_mode}. "
                         f"{CANDIDATE_LIMIT}")
        else:
            candidate = f"{chosen}, automatic nearest frequency. {CANDIDATE_LIMIT}"
        short = f"FE {row.selected_mode} ({f'manual choice; nearest FE {row.nearest_mode}' if row.manual else f'exploratory; nearest FE {row.nearest_mode}' if row.trial else 'nearest'})"
    elif row.trial:
        found = state.trial_row(index)
        why = found.reason if found is not None else "this record is not in the Trial MAC result"
        candidate = (f"none: no FE mode in the exploratory Trial MAC correspondence of placement {state.trial.placement} "
                     f"({why}); frequency-only: FE {row.nearest_mode}.")
        short = f"none (unmatched; nearest FE {row.nearest_mode})"
    else:
        candidate = "none: no elastic FE mode is selected for this record."
        short = "none selected"
    trial = row.trial and not row.manual  # MODAL-AUTO-MATCH-01: not a frequency candidate, said so in the lead
    short = f"{TRIAL_SHORT_LEAD if trial else CANDIDATE_SHORT_LEAD} {short}"
    candidate = f"{TRIAL_LEAD if trial else CANDIDATE_LEAD} for EXP {row.exp_mode}: {candidate}"
    lead = f"{PAIR_LEAD} for EXP {row.exp_mode}: "
    view = analysis.comparison
    if view is None:
        reason = NO_PAIR_REASONS.get(status_sentence(analysis, False), NO_PAIR_REASONS[STATUS_UNREGISTERED])
        origin = f" {STORED_NO_COMPARISON}" if saved else ""
        return RowStatements(candidate, f"{lead}{PAIR_UNAVAILABLE} {reason}{origin}", candidate_short=short,
                             pair_short=f"{PAIR_SHORT_LEAD} not available")
    origin = STORED_ORIGIN if saved else FRESH_ORIGIN
    tail = f" · {STORED_SHORT if saved else FRESH_SHORT}"
    source = state.nearest[index]
    pair = next((p for p in view.pair_rows if str(p.experimental_mode) == str(row.exp_mode).strip()), None)
    if pair is None:
        detail = str(source[10]) if len(source) > 10 else ""
        word, verdict = _verdict_words(detail)
        return RowStatements(candidate, f"{lead}{NO_PAIR} {verdict} {origin}", None, word, detail, False, short,
                             f"{PAIR_SHORT_LEAD} none ({_short_verdict(word)}){tail}")
    cells = pair.cells
    detail = str(cells[14]) if len(cells) > 14 else (str(source[10]) if len(source) > 10 else "")
    word, verdict = _verdict_words(detail)
    mode = str(pair.abaqus_mode)
    differs = mode != row.selected_mode
    note = f" Not the frequency-based candidate (FE {row.selected_mode})." if differs else ""
    mac = f"MAC {cells[6]}" if pair.mac is not None else str(cells[6])  # a MAC not computed says so in its own words
    return RowStatements(candidate, f"{lead}FE {mode} ({cells[1]} Hz, error {cells[5]} %, {mac}). {verdict}{note} "
                                    f"{origin}", mode, word, detail, differs, short,
                         f"{PAIR_SHORT_LEAD} FE {mode}, {mac}, {_short_verdict(word)}{tail}")


# ---------------------------------------------------------------------------------------------- plots


def _figure(size=(6.0, 3.6), dpi: float = 100.0) -> Figure:
    figure = Figure(figsize=size, dpi=dpi, constrained_layout=True)
    FigureCanvasAgg(figure)
    return figure


def _style(axis, xlabel: str, ylabel: str, title: str) -> None:
    axis.set_title(title, fontsize=10, color=_INK, loc="left")
    axis.set_xlabel(xlabel, fontsize=9, color=_MUTED, labelpad=4)
    axis.set_ylabel(ylabel, fontsize=9, color=_MUTED, labelpad=4)
    axis.tick_params(labelsize=8.5, colors=_MUTED, pad=3)
    axis.grid(True, color=_GRID, linewidth=0.8)
    axis.set_axisbelow(True)
    for side in ("top", "right"):
        axis.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axis.spines[side].set_color(_GRID)


def _png(figure: Figure, dpi: Optional[float] = 130) -> bytes:
    out = io.BytesIO()
    with sm._RENDER:
        figure.savefig(out, format="png", dpi=dpi or figure.dpi)
    return out.getvalue()


def _canvas(width: Optional[int], height: Optional[int], ratio: float, default=(6.0, 3.6)) -> Figure:
    """A figure of exactly ``width`` x ``height`` logical pixels at the screen's pixel ratio, so the PNG is shown without
    stretching. Without a size: the default size at 130 dpi, as before."""
    if width and height:
        return _figure((width / 100.0, height / 100.0), 100.0 * max(1.0, float(ratio)))
    return _figure(default, 130.0)


@dataclass(frozen=True)
class Chart:
    """A chart PNG and where its rows are drawn, in PNG pixels (origin top left): dots (row, x, y), or bar spans
    (row, x0, x1, y0, y1). ``pixel_ratio`` is PNG pixels per logical pixel."""

    png: bytes
    points: tuple = ()
    spans: tuple = ()
    pixel_ratio: float = 1.0
    note: str = ""


def _to_png_pixels(figure: Figure, axis, x: float, y: float) -> tuple:
    px, py = axis.transData.transform((x, y))
    return float(px), float(figure.bbox.height - py)


def _plotted(state: ReviewState) -> list:
    """(row, EXP Hz, selected FE Hz, difference %) of each row that has a selected FE mode with a frequency."""
    points = []
    for row in state.rows():
        experimental, fe, difference = _number(row.exp_text), _number(row.selected_text), _number(row.difference_text)
        if experimental is not None and fe is not None and difference is not None:
            points.append((row, experimental, fe, difference))
    return points


def _not_drawn(state: ReviewState, points) -> str:
    missing = len(state) - len(points)
    if not missing:
        return ""
    return (f"{missing} EXP record{'' if missing == 1 else 's'} without a selected FE frequency "
            f"{'is' if missing == 1 else 'are'} not drawn.")


def selected_point(state: ReviewState, current: Optional[int]):
    """The plotted point of the selected table row, or None."""
    return next((p for p in _plotted(state) if p[0].row == current), None)


def frequency_chart(state: ReviewState, current: Optional[int] = None, width: Optional[int] = None,
                    height: Optional[int] = None, ratio: float = 1.0) -> Chart:
    """FE against EXP frequency of every row with both, as stored; the dot of the selected row is ringed."""
    figure = _canvas(width, height, ratio)
    axis = figure.add_subplot(111)
    points = _plotted(state)
    for kind, colour, marker, label in (("automatic", _AUTOMATIC, "o", LABEL_AUTOMATIC), ("trial", _TRIAL, "s", LABEL_TRIAL),
                                        ("manual", _MANUAL, "D", LABEL_MANUAL)):
        chosen = [p for p in points if p[0].kind == kind]
        if chosen:
            axis.scatter([p[1] for p in chosen], [p[2] for p in chosen], s=46, c=colour, marker=marker, label=label, zorder=3,
                         edgecolors="white", linewidths=1.0)
    if points:
        low = min(min(p[1], p[2]) for p in points)
        high = max(max(p[1], p[2]) for p in points)
        axis.plot((low, high), (low, high), color=_MUTED, linewidth=1.0, linestyle="--", label=LABEL_EQUAL, zorder=1)
        pad = 0.04 * ((high - low) or 1.0)
        axis.set_xlim(low - pad, high + pad)
        axis.set_ylim(low - pad, high + pad)
    chosen = selected_point(state, current)
    if chosen is not None:
        axis.scatter([chosen[1]], [chosen[2]], s=190, facecolors="none", edgecolors=_INK, linewidths=2.0, zorder=4,
                     label=LABEL_SELECTED)
        low_x, high_x = axis.get_xlim()
        right = chosen[1] > (low_x + high_x) / 2
        axis.annotate(f"EXP {chosen[0].exp_mode} / FE {chosen[0].selected_mode}", (chosen[1], chosen[2]),
                      xytext=(-10 if right else 10, -14), textcoords="offset points", fontsize=8.5, color=_INK,
                      weight="bold", ha="right" if right else "left")
    _style(axis, "EXP frequency (Hz)", "Selected FE frequency (Hz)", "FE vs EXP frequency: candidates, not validated pairs")
    if points:
        axis.legend(fontsize=7.5, frameon=True, framealpha=0.92, edgecolor=_GRID, loc="upper left")
    figure.canvas.draw()
    hits = tuple((p[0].row, *_to_png_pixels(figure, axis, p[1], p[2])) for p in points)
    return Chart(_png(figure, figure.dpi if width else None), points=hits if width else (),
                 pixel_ratio=figure.dpi / 100.0, note=_not_drawn(state, points))


def frequency_plot(state: ReviewState, current: Optional[int] = None) -> bytes:
    return frequency_chart(state, current).png


def _bars(axis, points, current, limit: Optional[float] = None) -> None:
    for kind, colour, label in (("automatic", _AUTOMATIC, LABEL_AUTOMATIC), ("trial", _TRIAL, LABEL_TRIAL),
                                ("manual", _MANUAL, LABEL_MANUAL)):
        chosen = [p for p in points if p[0].kind == kind]
        if chosen:
            axis.bar([p[0].row + 1 for p in chosen], [p[3] for p in chosen], width=0.62, color=colour, label=label, zorder=3)
    axis.axhline(0.0, color=_MUTED, linewidth=1.0, zorder=2)
    chosen = next((p for p in points if p[0].row == current), None)
    if chosen is not None:
        axis.bar([chosen[0].row + 1], [chosen[3]], width=0.8, fill=False, edgecolor=_INK, linewidth=2.0, zorder=4,
                 label=LABEL_SELECTED)
    if limit is not None:
        edge = limit * 1.2
        axis.set_ylim(-edge, edge)
        for p in points:
            if abs(p[3]) > limit:  # cut at the view's edge, whole in the full-range view; its true value is written here
                sign = 1.0 if p[3] > 0 else -1.0
                axis.plot([p[0].row + 1], [sign * edge * 0.94], marker="^" if sign > 0 else "v", color=_INK, markersize=6,
                          zorder=5)
                axis.annotate(f"{p[3]:+.1f}", (p[0].row + 1, sign * edge * 0.94), xytext=(0, -13 if sign > 0 else 6),
                              textcoords="offset points", ha="center", fontsize=7.5, color=_INK, zorder=6)
    axis.set_xticks([p[0].row + 1 for p in points], [p[0].exp_mode for p in points])
    if len(points) > 14:
        axis.tick_params(axis="x", labelsize=7.5)


def difference_chart(state: ReviewState, current: Optional[int] = None, width: Optional[int] = None,
                     height: Optional[int] = None, ratio: float = 1.0) -> Chart:
    """The signed error 100 (f_FE - f_EXP) / f_EXP of every row, as stored. When some rows exceed DETAIL_LIMIT and others do
    not, a second view shows ±DETAIL_LIMIT %: the larger bars are cut at its edge, marked and labelled with their value, and
    stay whole in the full-range view above. No value is changed or left out."""
    points = _plotted(state)
    values = [abs(p[3]) for p in points]
    detail = bool(values) and max(values) > DETAIL_LIMIT and min(values) <= DETAIL_LIMIT
    figure = _canvas(width, height, ratio, (6.0, 5.2) if detail else (6.0, 3.6))
    if detail:
        full, close = figure.subplots(2, 1, sharex=True, height_ratios=(2, 3))
    else:
        full, close = figure.add_subplot(111), None
    _bars(full, points, current)
    _style(full, "" if close is not None else "EXP mode", "FE − EXP (%)",
           "Signed frequency error, full range" if close is not None else "Signed frequency error")
    if points:
        full.legend(fontsize=7.5, frameon=True, framealpha=0.92, edgecolor=_GRID)
    if close is not None:
        _bars(close, points, current, DETAIL_LIMIT)
        _style(close, "EXP mode", "FE − EXP (%)", f"Detail ±{DETAIL_LIMIT:g} %: larger bars are cut, value written")
    figure.canvas.draw()
    spans = []
    for axis in (full, close):
        if axis is None:
            continue
        y0, y1 = axis.get_ylim()
        for p in points:
            x0, top = _to_png_pixels(figure, axis, p[0].row + 1 - 0.45, y1)
            x1, bottom = _to_png_pixels(figure, axis, p[0].row + 1 + 0.45, y0)
            spans.append((p[0].row, x0, x1, top, bottom))
    return Chart(_png(figure, figure.dpi if width else None), spans=tuple(spans) if width else (),
                 pixel_ratio=figure.dpi / 100.0, note=_not_drawn(state, points))


def difference_plot(state: ReviewState, current: Optional[int] = None) -> bytes:
    return difference_chart(state, current).png


def rows_at(chart: Chart, x: float, y: float, reach: float = 9.0) -> tuple:
    """The rows under a click at (x, y) PNG pixels, nearest first: every dot within ``reach`` logical pixels (overlapping
    dots all count, so none is chosen for the person), then the bar span holding the click."""
    reach *= chart.pixel_ratio
    found = sorted((((px - x) ** 2 + (py - y) ** 2) ** 0.5, row) for row, px, py in chart.points)
    rows = [row for distance, row in found if distance <= reach]
    for row, x0, x1, top, bottom in chart.spans:
        if x0 <= x <= x1 and top <= y <= bottom and row not in rows:
            rows.append(row)
    return tuple(rows)


def frf_series(dataset) -> Optional[tuple]:
    """(frequency, indicator, coherence or None) the importer read from FRF data, or None: nothing is ever synthesized."""
    metadata = getattr(dataset, "metadata", None) or {}
    frequency = np.asarray(metadata.get("_frf_frequency_hz", ()), dtype=float)
    indicator = np.asarray(metadata.get("_frf_indicator", ()), dtype=float)
    if not len(frequency) or len(indicator) != len(frequency):
        return None
    coherence = np.asarray(metadata.get("_frf_mean_coherence", ()), dtype=float)
    return frequency, indicator, coherence if len(coherence) == len(frequency) else None


def spread_labels(positions, gap: float, low: float, high: float) -> list:
    """Label places in the order of ``positions``, at least ``gap`` apart and as near their positions as that allows.

    Only where a label is written: a marker stays at its own frequency, and a leader joins the two."""
    count = len(positions)
    if not count:
        return []
    order = sorted(range(count), key=lambda i: positions[i])
    gap = min(gap, (high - low) / max(1, count - 1))
    # with s = place - rank * gap, keeping the gaps is keeping s in order: the closest such s is a pooled running mean
    pools: list = []
    for rank, index in enumerate(order):
        pools.append([positions[index] - rank * gap, 1])
        while len(pools) > 1 and pools[-2][0] > pools[-1][0]:
            value, size = pools.pop()
            pools[-1] = [(pools[-1][0] * pools[-1][1] + value * size) / (pools[-1][1] + size), pools[-1][1] + size]
    shifted = [value for value, size in pools for _ in range(size)]
    shifted = [min(max(value, low), high - (count - 1) * gap) for value in shifted]
    places = [0.0] * count
    for rank, index in enumerate(order):
        places[index] = shifted[rank] + rank * gap
    return places


def _record_number(name: str) -> str:
    return name.split()[-1] if name.split() else name


def frf_figure(series: tuple, records=(), current: Optional[int] = None, provisional: bool = False,
               width: Optional[int] = None, height: Optional[int] = None, ratio: float = 1.0) -> Figure:
    """The imported FRF indicator, as read, with the set's records marked at their frequencies; coherence, when read, below.

    ``records`` are (name, Hz). FRF peak records are triangles on the curve; fitted modes are dashed lines, never peaks. Each
    record carries only its number above the curve (spread apart when close; a leader joins it to its frequency); the
    selected record carries its full name and frequency. Every record stays listed in the Review table."""
    frequency, indicator, coherence = series
    default = (9.0, 4.8) if coherence is not None else (9.0, 3.6)
    figure = _canvas(width, height, ratio, default)
    if coherence is not None:
        axis, lower = figure.subplots(2, 1, sharex=True, height_ratios=(3, 1))
    else:
        axis, lower = figure.add_subplot(111), None
    curve = np.maximum(indicator / max(float(np.max(indicator)), 1.0e-30), 1.0e-12)
    axis.semilogy(frequency, curve, color=_AUTOMATIC, linewidth=1.1, label="Imported FRF indicator")
    kind = LABEL_FRF_PEAK if provisional else LABEL_FITTED
    for index, (name, hz) in enumerate(records):
        selected = index == current
        colour, width_line = (_MANUAL, 1.8) if selected else (_MUTED, 0.7)
        label = kind if index == 0 else None
        if provisional:
            y = curve[int(np.argmin(np.abs(frequency - hz)))]
            axis.scatter([hz], [y], marker="v", s=70 if selected else 26, c=colour, zorder=4, label=label)
        else:
            axis.axvline(hz, color=colour, linewidth=width_line, linestyle="--", zorder=2, label=label, alpha=1.0 if selected else 0.7)
    if current is not None and 0 <= current < len(records):
        axis.axvline(records[current][1], color=_MANUAL, linewidth=1.8, zorder=3, label=LABEL_SELECTED_RECORD)
    _style(axis, "" if lower is not None else "Frequency (Hz)", "Normalized indicator", "")
    axis.legend(fontsize=7.5, frameon=True, framealpha=0.92, edgecolor=_GRID, loc="lower right")
    low, high = axis.get_xlim()
    axis.set_xlim(low, high)  # the labels are placed for this range
    room = axis.get_position().width * figure.get_figwidth() * 72.0
    places = spread_labels([hz for _name, hz in records], LABEL_SPACING_POINTS / room * (high - low), low, high)
    transform = axis.get_xaxis_transform()
    for index, ((name, hz), place) in enumerate(zip(records, places)):
        if index == current:
            continue
        axis.annotate(_record_number(name), xy=(hz, 1.0), xycoords=transform, xytext=(place, 1.025), textcoords=transform,
                      ha="center", va="bottom", fontsize=7, color=_MUTED, annotation_clip=False,
                      arrowprops={"arrowstyle": "-", "color": _GRID, "linewidth": 0.6, "shrinkA": 0, "shrinkB": 0})
    if current is not None and 0 <= current < len(records):
        name, hz = records[current]
        middle = min(max(hz, low + 0.12 * (high - low)), high - 0.12 * (high - low))
        axis.annotate(f"{name}: {hz:.2f} Hz", xy=(hz, 1.0), xycoords=transform, xytext=(middle, 1.11), textcoords=transform,
                      ha="center", va="bottom", fontsize=8.5, color=_INK, weight="bold", annotation_clip=False,
                      bbox={"boxstyle": "round,pad=0.25", "facecolor": "white", "edgecolor": _MANUAL, "linewidth": 1.0},
                      arrowprops={"arrowstyle": "-", "color": _MANUAL, "linewidth": 0.9, "shrinkA": 0, "shrinkB": 0})
    if lower is not None:
        lower.plot(frequency, coherence, color=_AUTOMATIC, linewidth=1.0)
        lower.set_ylim(0.0, 1.05)
        _style(lower, "Frequency (Hz)", "Mean coherence", "")
    return figure


def frf_chart(series: tuple, records=(), current: Optional[int] = None, provisional: bool = False,
              width: Optional[int] = None, height: Optional[int] = None, ratio: float = 1.0) -> Chart:
    """``frf_figure`` as a PNG with, per record, a narrow clickable column at its frequency over the indicator axis."""
    figure = frf_figure(series, records, current, provisional, width, height, ratio)
    figure.canvas.draw()
    axis = figure.axes[0]
    spans = []
    if width:
        y0, y1 = axis.get_ylim()
        reach = 5.0 * figure.dpi / 100.0
        for index, (_name, hz) in enumerate(records):
            x, top = _to_png_pixels(figure, axis, hz, y1)
            _x, bottom = _to_png_pixels(figure, axis, hz, y0)
            spans.append((index, x - reach, x + reach, top, bottom))
    return Chart(_png(figure, figure.dpi if width else None), spans=tuple(spans), pixel_ratio=figure.dpi / 100.0)


def frf_plot(series: tuple, records=(), current: Optional[int] = None, provisional: bool = False) -> bytes:
    return _png(frf_figure(series, records, current, provisional))


def frf_missing(dataset, saved: bool) -> str:
    """Why no curve can be drawn, in the file's own terms."""
    if saved:
        return FRF_NEEDS_SOURCE
    metadata = getattr(dataset, "metadata", None) or {}
    if 58 in tuple(metadata.get("dataset_types") or ()):
        return FRF_NOT_USABLE
    return FRF_NOT_IN_FILE


MAC_TITLE = ("MAC over the mapped measured DOFs", "outlined: assigned pairs")


def fit_title(figure, axis, parts=MAC_TITLE, size: float = 10.0):
    """WINDOWS-PREVIEW-03-F1: a title that is never cut by the edge of its picture. It is one line where the picture is
    wide enough for it, two lines where it is not, and smaller type only if two lines are still too wide. Every word of
    it is kept. Returns the title as it is drawn."""
    title = None
    one, two = "; ".join(parts), ";\n".join(parts)
    for text, points in ((one, size), (two, size), (two, size - 1.5), (two, size - 3.0)):
        title = axis.set_title(text, fontsize=points, color=_INK, loc="left")
        with sm._RENDER:
            figure.canvas.draw()
        box = title.get_window_extent()
        if box.x0 >= 0.0 and box.x1 <= figure.bbox.x1 - 2.0:
            break
    return title


def mac_figure(view) -> Figure:
    """The comparator's MAC matrix as computed or saved; a value not computed stays blank, assigned pairs are outlined."""
    fe, experimental = view.mac_fe_modes, view.mac_experimental_modes
    values = np.array([[np.nan if value is None else float(value) for value in row] for row in view.mac_values], dtype=float)
    figure = _figure((max(4.2, 1.8 + 0.34 * len(experimental)), max(3.2, 1.2 + 0.26 * len(fe))))
    axis = figure.add_subplot(111)
    image = axis.imshow(values, cmap="Blues", vmin=0.0, vmax=1.0, aspect="auto", interpolation="nearest")
    axis.set_xticks(range(len(experimental)), [str(mode) for mode in experimental], fontsize=8)
    axis.set_yticks(range(len(fe)), [str(mode) for mode in fe], fontsize=8)
    axis.set_xlabel("EXP mode", fontsize=9, color=_MUTED)
    axis.set_ylabel("FE mode", fontsize=9, color=_MUTED)
    for row, column in view.assigned_cells:
        axis.add_patch(Rectangle((column - 0.5, row - 0.5), 1, 1, fill=False, edgecolor=_MANUAL, linewidth=1.6))
    figure.colorbar(image, ax=axis, label="MAC")
    fit_title(figure, axis)  # after the colour bar: the room for the title is what is left beside it
    return figure


def mac_plot(view) -> bytes:
    return _png(mac_figure(view))


__all__ = ["DuplicateSelection", "FRF_NEEDS_SOURCE", "FRF_NOT_IN_FILE", "HEADERS", "LIMIT_TEXT", "PROVISIONAL_EXPLANATION",
           "ReviewRow", "ReviewState", "SAVED_PLOTS_TEXT", "SESSION_ONLY_TEXT", "TITLE", "USER_HYPOTHESIS", "difference_plot",
           "frequency_plot", "frf_plot", "frf_series", "mac_plot", "mac_figure", "fit_title", "MAC_TITLE", "Chart", "frequency_chart", "difference_chart",
           "frf_chart", "rows_at", "CONFLICT_TEXT", "MANUAL_TINT_TEXT", "DETAIL_LIMIT", "RowStatements", "row_statements",
           "FREQUENCY_ONLY", "TRIAL_HEADERS", "TRIAL_ORIGIN", "trial_rows", "trial_row_tip", "trial_summary"]
