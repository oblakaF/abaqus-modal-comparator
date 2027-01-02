"""REAL-FIT.R1: the Research Tuning page (PySide6). Research-only frequency tuning of the assumed Abaqus CFRP inputs.

Reading and fitting run in one owned worker thread that touches no widget; outcomes return through a queued signal and are
shown only when they belong to the current job. Nothing here starts Abaqus or changes a file it reads.
"""

from __future__ import annotations

from dataclasses import replace
import json
import math
from pathlib import Path
import threading
import time
from types import SimpleNamespace
from typing import Callable, Optional

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFontDatabase, QGuiApplication, QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLayout, QLineEdit, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from new_gui import analyze_model as am
from new_gui import research_tuning_model as rm
from new_gui.diagnostic_panel import DiagnosticTable
from new_gui.shape_panel import ScrollSafeCombo, _label
from new_gui import thickness_model as tm
from new_gui.thickness_widgets import DrawnPicture, ThicknessEditor
from new_gui.tuning_widgets import (AssignmentGrid, Button, ConfirmDialog, Details, Fold, Linked, PageTabs, Picture, PointGrid,
                                     StatusLine, Tile, WrapCheck, level_tiles)
from services import registered_ritz_estimation as rre
from services import research_frequency_stability as rfs
from services import research_frequency_tuning as rft
from services import orthotropic_nu_profile as onp
from services import sandwich_trial_candidates as stc
from services import solid_forward_runner as sfr
from services import standalone_isotropic_plate as sip
from services import standalone_plate_estimation as spe
from services import mode_count_stability as mcs
from services import thickness_distribution as td
from services import thickness_study as ts

# AUDIT-FIX-01: the program itself asks about every existing file of an export (_write_safely), also the .txt beside it
ASKED_LATER = QFileDialog.Option.DontConfirmOverwrite
CANCELLABLE = ("fit", "registered_fit", "stability", "uncertainty", "isotropic", "nu_profile", "specimen_ends",
               "thickness_study", "mode_count", "comparison", "solution_check")
QUIET_JOBS = (None, "check", "solid_check")  # jobs that never hold the file choice
# MANUAL-USER-UX-01: the expandable part of a result that holds what its verdict rests on
VERDICT_FOLD = "Why this verdict: separate statements, reasons and status codes"
TWO_FILES, ONE_FILE = "Choose the two files.", "Choose the modal file."  # the state line before anything is read
# WORKSPACE-UX-02: the page is four tabs; every sample type puts its steps on the same four
SETUP_TAB, FREQUENCIES_TAB, RESULTS_TAB, DIAGNOSTICS_TAB = "Setup", "Frequencies", "Results", "Diagnostics"
TABS = (SETUP_TAB, FREQUENCIES_TAB, RESULTS_TAB, DIAGNOSTICS_TAB)
TAB_TIPS = {SETUP_TAB: "The modal file, the dimensions, the mass and where each value comes from.",
            FREQUENCIES_TAB: "The records with their roles, the proposed correspondence and Calculate.",
            RESULTS_TAB: "The estimated quantities, the verdict in one line, the frequency errors and the export.",
            DIAGNOSTICS_TAB: ("The separate statements, the optional shape review (also before a calculation), "
                              "sensitivity, uncertainty and stability.")}
NO_RESULT_YET = "No result yet. Calculate on the Frequencies tab: the result opens here."
# APP-READINESS-01-F1: how a result not yet exported is named when the program is closed
UNSAVED_FIT = "Material Estimation: the estimation result (Export on the Results tab)"
UNSAVED_NU = "Material Estimation: the estimated-nu12 result (Export on the Results tab)"
UNSAVED_ISOTROPIC = "Material Estimation: the isotropic plate result (Export on the Results tab)"
UNSAVED_BEAM = "Material Estimation: the cantilever beam result (Export on the Results tab)"
UNSAVED_SANDWICH = "Material Estimation: the sandwich face-material trial (Export for Abaqus)"
DIAGNOSTICS_NOTE = ("What a result rests on: separate statements, reasons and codes, sensitivity, uncertainty and stability. "
                    "The optional shape review of a plate can be done here before a calculation.")
GO_REVIEW = "Optional: review the shapes first (Diagnostics)"
# the place of each group of the page: the area above the tabs ("top") or a tab
PLACES = (("top", ("setup", "quick", "beam")), (SETUP_TAB, ("fe", "plate", "beam")),
          (FREQUENCIES_TAB, ("setup", "quick", "beam")), (RESULTS_TAB, ("results", "isotropic", "thickness", "beam")),
          (DIAGNOSTICS_TAB, ("review", "results", "isotropic", "beam")))

INTRO = ("The current exploratory workflow for real data: it refines the ASSUMED CFRP inputs (E1, E2, G12) of a supported "
         "shell FE model so that its Kirchhoff-Ritz plate surrogate matches fitted PolyMAX frequencies. Research only: no "
         "Abaqus run, no material property, no mode pairs.")
FILE_ROLES = ("INP: the FE model; its material, density, shell thickness and size are read, and the model check says why "
              "another kind of model cannot be used. UNV / UFF: the measured, curve-fitted PolyMAX frequencies (FRF peak "
              "records are never used). ODB, optional: its already extracted mode shapes tell rigid-body from elastic FE "
              "modes. The Kirchhoff-Ritz surrogate is a thin homogeneous plate: it does not automatically apply to a solid "
              "or sandwich FE model.")
FORMS_TEXT = ("E1=E2, G12: one in-plane modulus for both directions and the shear modulus (two unknowns). E1, E2, G12: "
              "separate moduli (three unknowns); then a second minimum with E1 and E2 exchanged may be found. In both, "
              "nu12 is fixed at the entered value. E1=E2, G12, nu12 estimated: orthotropic plate without an FE model "
              "only; nu12 is searched over its whole range with E1 = E2 and G12 (three unknowns, at least four FIT "
              "records), and is reported only when the FIT records resolve it. E1, E2, G12 and nu12 together are not "
              "estimated.")
KINDS_TEXT = ("Measured: the PolyMAX frequencies. Fixed: the INP's thickness, density, nu12 and other constants, assumed "
              "as written. Fitted: the exploratory E and G values, research estimates only.")
MIRROR_TEXT = ("Why two alternatives: the fit found two minima with E1 and E2 exchanged. Their parameters are similar; "
               "their fit need not be, so each is listed with its own cost. A lower cost or frequency agreement alone "
               "cannot tell which plate axis is stiff. Neither is chosen; deciding needs independent evidence of the fibre "
               "axes, such as a registered shape comparison or the layup record.")
ROLES = (rft.FIT, rft.HOLDOUT, rft.EXCLUDED)
RECORD_HEADERS = ("EXP record", "Frequency (Hz)", "Role", "Surrogate rank (hypothesis)")


ROLE_STYLE = ("QPushButton { padding: 3px 12px; border: 1px solid #cbd2d9; border-radius: 0px; background: #ffffff; "
              "color: #52606d; min-height: 22px; }"
              "QPushButton:checked { background: #1f2933; border-color: #1f2933; color: #ffffff; font-weight: 600; }"
              "QPushButton:disabled { color: #9aa5b1; }"
              "QPushButton:checked:disabled { background: #7b8794; border-color: #7b8794; color: #ffffff; }")
# WINDOWS-PREVIEW-02: the sample-type selector, the first choice on the page
WORKFLOW_STYLE = ("QPushButton { padding: 7px 18px; border: 1px solid #c4cdd5; border-radius: 0px; background: #ffffff; "
                  "color: #3e4c59; min-height: 24px; font-weight: 600; }"
                  "QPushButton:hover { border-color: #2563eb; }"
                  "QPushButton:checked { background: #2563eb; border-color: #2563eb; color: #ffffff; }")


class _Group(list):
    """WORKSPACE-UX-02: the parts of one group of controls, one on each tab that it uses, shown or hidden together.
    ``isVisible`` says whether the group is shown for the chosen sample type, whichever tab is open."""

    shown = False

    def setVisible(self, shown: bool) -> None:
        self.shown = bool(shown)
        for part in self:
            part.setVisible(self.shown)

    def isVisible(self) -> bool:
        return self.shown

    def isHidden(self) -> bool:
        return not self.shown


class _RoleChooser(QWidget):
    """The role of one record: FIT | HOLDOUT | EXCLUDED as three exclusive buttons (ABM-AUD-1). All three states are in
    view, a change takes one deliberate press (a role change clears the shown result; a drop-down under a scrolled page
    also changes with the mouse wheel), and every button is a named control that assistive technology can read and press.
    It answers ``currentData``, ``currentIndex``, ``setCurrentIndex`` and ``currentIndexChanged`` like the drop-down it
    replaces."""

    currentIndexChanged = Signal(int)

    def __init__(self, record: int, prefix: str = "tuningRole"):
        super().__init__()
        self.setObjectName(f"{prefix}_{record}")
        self.setStyleSheet(ROLE_STYLE)
        row = _WrapRow(0)  # WINDOWS-PREVIEW-03-F1: the three buttons go to the next line before they widen the page
        self.setLayout(row)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self.buttons = []
        for index, role in enumerate(ROLES):
            button = QPushButton(role)
            button.setCheckable(True)
            button.setObjectName(f"{prefix}_{record}_{role}")
            button.setAccessibleName(f"Record {record}: {role}")
            button.setToolTip({rft.FIT: "Fitted.", rft.HOLDOUT: "Predicted only, not fitted.",
                               rft.EXCLUDED: "Not used; its rank stays unmatched."}[role])
            self._group.addButton(button, index)
            row.addWidget(button)
            self.buttons.append(button)
        self.buttons[0].setChecked(True)
        self._group.idToggled.connect(lambda index, on: self.currentIndexChanged.emit(index) if on else None)

    def currentIndex(self) -> int:
        return self._group.checkedId()

    def currentData(self) -> str:
        return ROLES[self._group.checkedId()]

    def setCurrentIndex(self, index: int) -> None:
        self.buttons[index].setChecked(True)


class _Choice(QWidget):
    """ABM-AUD-5: one statement chosen among a few, as exclusive named buttons. Nothing is chosen until the user chooses
    (unless ``checked`` names a neutral option), so no option can pass for a statement the user did not make."""

    changed = Signal()

    def __init__(self, name: str, options, caption: str, checked=None, wrap: bool = False):
        super().__init__()
        self.setObjectName(name)
        self.setStyleSheet(ROLE_STYLE)
        if wrap:  # WINDOWS-PREVIEW-02: the options go to the next line instead of widening a narrow page
            row = _WrapRow(0)
            self.setLayout(row)
        else:
            row = QHBoxLayout(self)
            row.setSpacing(0)
        row.setContentsMargins(0, 0, 0, 0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._keys, self.buttons = [key for key, _text in options], []
        for index, (key, text) in enumerate(options):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setObjectName(f"{name}_{index}")
            button.setAccessibleName(f"{caption}: {text}")
            self._group.addButton(button, index)
            row.addWidget(button)
            self.buttons.append(button)
        if not wrap:
            row.addStretch(1)
        if checked is not None:
            self.buttons[self._keys.index(checked)].setChecked(True)
        self._group.idToggled.connect(lambda _index, on: self.changed.emit() if on else None)

    def value(self) -> str:
        index = self._group.checkedId()
        return self._keys[index] if index >= 0 else ""

    def set_value(self, key: str) -> None:
        self.buttons[self._keys.index(key)].setChecked(True)

    def clear(self) -> None:
        """Nothing chosen again (a choice that the route in use does not offer is not kept as a statement)."""
        self._group.setExclusive(False)
        for button in self.buttons:
            button.setChecked(False)
        self._group.setExclusive(True)
        self.changed.emit()


class _WrapRow(QLayout):
    """A row of controls, left to right, that continues on the next line when the page is narrower than the row.

    A plain horizontal row cannot be narrower than the sum of its controls, and then the whole page scrolls sideways.
    Here the row needs only the width of its widest control; every control keeps its own size and stays in view.
    ``addFilling`` adds a last control that takes the rest of its line (a progress bar).
    """

    def __init__(self, spacing: int = 6):
        super().__init__()
        self._items: list = []
        self._filling: set = set()
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item) -> None:
        self._items.append(item)

    def addFilling(self, widget: QWidget) -> None:
        self.addWidget(widget)
        self._filling.add(widget)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._place(QRect(0, 0, width, 0), False)

    def setGeometry(self, rect) -> None:
        super().setGeometry(rect)
        self._place(rect, True)

    def _shown(self) -> list:
        return [item for item in self._items if not item.isEmpty()]  # a hidden control takes no place

    def sizeHint(self) -> QSize:
        items = self._shown()
        width = sum(i.sizeHint().width() for i in items) + self.spacing() * max(0, len(items) - 1)
        return QSize(width, max([i.sizeHint().height() for i in items] or [0]))

    def minimumSize(self) -> QSize:
        items = self._shown()
        return QSize(max([i.minimumSize().width() for i in items] or [0]),
                     max([i.sizeHint().height() for i in items] or [0]))

    def lines(self, width: int) -> list:
        """The shown controls as lines of (item, width, height) for a row ``width`` wide."""
        lines, current, x = [], [], 0
        for item in self._shown():
            size = item.sizeHint()
            wide = min(size.width(), max(width, item.minimumSize().width()))
            if current and x + wide > width:
                lines.append(current)
                current, x = [], 0
            current.append((item, wide, size.height()))
            x += wide + self.spacing()
        return lines + ([current] if current else [])

    def _place(self, rect, move: bool) -> int:
        """Lay the shown controls out in ``rect``; returns the height used."""
        y = rect.y()
        for line in self.lines(rect.width()):
            height, x = max(h for _item, _wide, h in line), rect.x()
            for item, wide, h in line:
                if item is line[-1][0] and item.widget() in self._filling:
                    wide = max(wide, rect.x() + rect.width() - x)
                if move:
                    item.setGeometry(QRect(x, y + (height - h) // 2, wide, h))
                x += wide + self.spacing()
            y += height + self.spacing()
        return max(0, y - self.spacing() - rect.y())



def _card():
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 12, 16, 12)
    layout.setSpacing(8)
    return frame, layout


class WrappedTable(DiagnosticTable):
    """A table whose long words wrap in place of being cut: every row and the header are as tall as their text. Numbers
    keep one line while there is room. Only when the longest words themselves do not fit does the table scroll sideways."""

    WORDS, CAP = 180, 330  # the least width of the column that takes the free width, and the most of any other

    def __init__(self, headers, rows, stretch: int, text_columns=()):
        self._natural: list = []
        headers = [text.replace("N m", "N\u00a0m") for text in headers]  # a unit is never split
        super().__init__(headers, rows, stretch, text_columns=text_columns)
        header, metrics = self.horizontalHeader(), self.fontMetrics()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
        cells = [self.sizeHintForColumn(column) for column in range(len(headers))]
        self._natural = [min(self.CAP, max(cell, self._words(column) + 24)) for column, cell in enumerate(cells)]
        self._least = min(self.WORDS, max(cells[stretch], self._words(stretch) + 24))
        self._tight = [max([header.fontMetrics().horizontalAdvance(word) for word in headers[column].split(" ")]
                           + [metrics.horizontalAdvance(word) for row in rows for word in str(row[column]).split(" ")]) + 24
                       for column in range(len(headers))]
        for column in range(len(headers)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
        self.setWordWrap(True)
        self.fit()

    def _words(self, column: int) -> int:
        """The width at which the caption of a column takes two lines or so, and no word of it is cut."""
        text, metrics = self.horizontalHeaderItem(column).text(), self.horizontalHeader().fontMetrics()
        return max(metrics.horizontalAdvance(text) * 3 // 5, *(metrics.horizontalAdvance(word) for word in text.split()))

    def fit(self) -> None:
        if not self._natural:
            return
        header, room = self.horizontalHeader(), self.viewport().width()
        widths = list(self._natural)
        widths[self.stretch] = max(self._least, room - sum(widths) + widths[self.stretch])
        if sum(widths) > room:  # every column gives way in proportion, down to its longest word
            tight = [min(pair) for pair in zip(self._tight, widths)]
            give, over = sum(widths) - sum(tight), sum(widths) - room
            widths = [w - min((w - t) * over / give, w - t) if give else w for w, t in zip(widths, tight)]
            widths = [int(w) for w in widths]
        for column, width in enumerate(widths):
            header.resizeSection(column, width)
        lines = [header.fontMetrics().boundingRect(QRect(0, 0, width - 12, 1000), Qt.TextFlag.TextWordWrap,
                                                   self.horizontalHeaderItem(column).text()).height()
                 for column, width in enumerate(widths)]
        header.setFixedHeight(max(lines) + 14)
        self.resizeRowsToContents()
        overflow = sum(widths) > room
        height = (header.height() + self.verticalHeader().length() + 2 * self.frameWidth() + 2
                  + (self.horizontalScrollBar().sizeHint().height() if overflow else 0))
        if self.height() != height:
            self.setFixedHeight(height)


class _Bridge(QObject):
    done = Signal(int, str, object)
    solved = Signal(int, int)
    solid_event = Signal(int, object)


class ResearchTuningPanel(QWidget):
    """``ask_path(kind, start)``, ``ask_save(start)`` and ``ask_confirm(title, text)`` are replaced in tests.
    ``registered_source()`` (ABM-AUD-5) gives the validated source of the comparison shown on Analyze, or raises
    ``analyze_model.StepFailed`` with the reason there is none."""

    changed = Signal()  # GUI-PREVIEW-R1: something this page shows may have changed (another view of it can follow)

    def __init__(self, ask_path: Optional[Callable[[str, str], str]] = None, ask_save: Optional[Callable[[str], str]] = None,
                 ask_confirm: Optional[Callable[[str, str], bool]] = None,
                 registered_source: Optional[Callable[[], dict]] = None):
        super().__init__()
        self._registered_source = registered_source
        # ORTHOTROPIC-ESTIMATION-R2: the start and the ranges the user states for the search of a standalone plate, as
        # TuningRequest takes them; this page has no fields for them, the preview interface does (set_search)
        self.search_initial: tuple = ()
        self.search_bounds: tuple = ()
        self.registered: Optional[rre.RegisteredSet] = None  # ABM-AUD-5: the registered set in use
        self.registered_data: Optional[dict] = None  # what Analyze gave for it (its inputs are checked before a fit)
        # PLATE-DIRECT-ESTIMATION-01: True while ``registered`` holds a standalone plate's modal set (no FE model, no
        # registration, no shape review); the same form and result area serve it, with the FE-only parts hidden
        self.standalone = False
        self.plate_path = ""
        # PLATE-DIRECT-SHAPE-REVIEW-01: the point-coordinate document of the standalone plate, when one is chosen; a
        # shape review exists only with it and with the user's statements about it
        self.mapping: Optional[spe.PointMapping] = None
        self._review_key = None
        self.shape_plot_data = b""
        self._ask_points = self._dialog_points
        self._ask_save_beam = self._dialog_save_beam  # CANTILEVER-BEAM-ESTIMATION-01; replaced in tests
        self._ask_save_isotropic = self._dialog_save_isotropic  # ISOTROPIC-PLATE-ESTIMATION-01
        self._ask_open_isotropic = self._dialog_open_isotropic
        self._ask_open_beam = self._dialog_open_beam
        self._ask_save_review = self._dialog_save_review
        # ABM-PLATE-H-01: the measured thickness (shared by both windows), and a comparison of the two thickness methods
        self.thickness = tm.ThicknessEntry()
        self.thickness_study: Optional[dict] = None
        self.shown_method = ""
        self.shown_profile: Optional[td.Profile] = None  # of a single result calculated with a measured profile
        self.mode_counts: Optional[dict] = None
        self.basis_checks: dict = {}  # of the shown result: {solution number: basis check}
        self.thickness_pair = {ts.UNIFORM: 1, ts.VARIABLE: 1}  # the displayed solution of each thickness method
        self._run_entries = self._compare_points = None  # what was entered when the running job started
        self.repeated: dict = {}
        self._run_profile: Optional[td.Profile] = None
        self._run_entered: Optional[float] = None
        self._run_thickness: tuple = ()
        self._study_request = None
        self._switching = False
        self.review: Optional[dict] = None  # the shape review of the entered plate, when it is current
        self.review_table: Optional[dict] = None
        self.block: Optional[dict] = None  # the registered-estimation part of the shown result
        self._review_plate = self._run_plate = self._run_review = None
        self._run_tracking = None  # PLATE-DIRECT-TRACKED-FIT-01: (point mapping, statement) of a tracked standalone fit
        self._comparison = (None, None)  # GUI-PREVIEW-R2: (the result part it belongs to, the solutions side by side)
        self.keep_result_with_points = False  # the preview compares shapes after a calculation: placing points keeps it
        self._fixed_signature = None
        self.setObjectName("researchTuning")
        self._ask_path = ask_path or self._dialog_path
        self._ask_save = ask_save or self._dialog_save
        self._ask_confirm = ask_confirm or self._dialog_confirm
        self._ask_save_summary = self._dialog_save_summary  # ABM-AUD-6; replaced in tests
        self._ask_folder = self._dialog_folder  # ABM-RITZ-EXPORT-1; replaced in tests
        self.uncertainty: Optional[dict] = None  # the input assessment of the shown registered result, when it was made
        self.reg_ranges: dict = {}
        self.solid: Optional[rm.SolidSummary] = None  # ABM-SOLID-5: the checked solid model
        self.solid_outcome: Optional[sfr.RunnerOutcome] = None
        self.whatif_outcome: Optional[sfr.RunnerOutcome] = None  # ABM-SOLID-6
        self.solid_limits = sfr.RunnerLimits()
        self.sandwich: Optional[rm.SandwichSources] = None  # ABM-SANDWICH-SP13-1: what was read for the SP-13 trial
        self.sandwich_result: Optional[stc.TrialResult] = None
        self.sandwich_archive = ""  # the folder the user named for the shape packs; "" = the configured store
        self.paths = {"inp": "", "unv": "", "odb": ""}
        self.sources: Optional[rm.Sources] = None
        self.result: Optional[rft.TuningResult] = None
        self.request: Optional[rft.TuningRequest] = None
        self.saved_sources: dict = {}  # MAT-6: the names a saved INP-route result gives for its sources
        self.stability: Optional[dict] = None  # REAL-FIT.R2: the stability check of the shown result, when it was run
        self.plot_data = b""
        self.saved_path: Optional[str] = None  # set while a saved (exported) result is shown
        self._kept: dict = {}  # APP-READINESS-01-F1: per kind, the identity of the result last exported
        self._token = 0
        self._active: Optional[str] = None
        self._cancel: Optional[threading.Event] = None
        self._thread: Optional[threading.Thread] = None
        self._tables: dict = {}
        self._bridge = _Bridge(self)
        self._bridge.done.connect(self._done)
        self._bridge.solved.connect(self._solved)
        self._bridge.solid_event.connect(self._solid_event)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.banner = _label(rm.LABEL, "badge")
        self.banner.setProperty("state", "chosen")  # the label of the FE input route: shown with that route only
        # WINDOWS-PREVIEW-02: one sample type at a time; the cards of the other types are kept, not shown
        self.workflow = rm.WORKFLOW_ORTHOTROPIC
        layout.addWidget(self._build_workflow())
        # WORKSPACE-UX-02: the state and the messages of the type above the tabs (in view on every tab), then four tabs.
        # Each group of the page has one part per place; a part is shown with its group.
        self.top_area = QWidget()
        top = QVBoxLayout(self.top_area)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)
        layout.addWidget(self.top_area)
        self.tabs = PageTabs("estimationTabs")
        self.tab_pages = {}
        for tab in TABS:
            page = QWidget()
            page.setObjectName(f"estimation{tab}")
            box = QVBoxLayout(page)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(10)
            self.tabs.addTab(page, tab)
            self.tabs.tabBar().setTabToolTip(self.tabs.indexOf(page), TAB_TIPS[tab])
            self.tab_pages[tab] = page
        self.no_result = _label(NO_RESULT_YET, "hint")
        self.no_result.setObjectName("estimationNoResult")
        self.tab_pages[RESULTS_TAB].layout().addWidget(self.no_result)
        self.diagnostics_note = _label(DIAGNOSTICS_NOTE, "hint")
        self.diagnostics_note.setObjectName("estimationDiagnosticsNote")
        self.tab_pages[DIAGNOSTICS_TAB].layout().addWidget(self.diagnostics_note)
        self._parts: dict = {}
        self._groups = {}  # the groups of the sample types, as before; "quick" and "review" are parts of the tabs only
        self._tab_groups = {}
        for place, names in PLACES:
            for name in names:
                part = QWidget()
                part.setObjectName(f"part_{name}_{place}")
                box = QVBoxLayout(part)
                box.setContentsMargins(0, 0, 0, 0)
                box.setSpacing(4 if place == "top" else 10)
                (top if place == "top" else self.tab_pages[place].layout()).addWidget(part)
                self._parts[(name, place)] = box
                kept = self._tab_groups if name in ("quick", "review", "thickness") else self._groups
                kept.setdefault(name, _Group()).append(part)
        for page in self.tab_pages.values():
            page.layout().addStretch(1)
        layout.addWidget(self.tabs)
        self.tabs.currentChanged.connect(lambda _index: self._tab_changed())
        cards = {"files": self._build_files(), "registered": self._build_registered(),
                 "standalone": self._build_standalone(), "beam": self._build_beam(), "solid": self._build_solid(),
                 "sandwich": self._build_sandwich(), "setup": self._build_setup(), "results": self._build_results(),
                 "isotropic": self._build_isotropic_card(), "nu": self._build_nu_card(), "thickness": self._build_thickness_results()}
        fe = self._part("fe", SETUP_TAB)
        fe.addWidget(self.banner)
        fe.addWidget(Details(INTRO, "About the FE model routes", "Hide"))
        for name, place, members in (("fe", SETUP_TAB, ("files", "registered", "solid", "sandwich")),
                                     ("plate", SETUP_TAB, ("standalone",)), ("beam", SETUP_TAB, ("beam",)),
                                     ("setup", FREQUENCIES_TAB, ("setup",)), ("results", RESULTS_TAB, ("results", "nu")),
                                     ("isotropic", RESULTS_TAB, ("isotropic",)), ("thickness", RESULTS_TAB, ("thickness",))):
            for member in members:
                self._part(name, place).addWidget(cards[member])
        layout.addStretch(1)
        self._apply_workflow()
        self._refresh()

    def _part(self, group: str, place: str) -> QVBoxLayout:
        """The layout of ``group``'s part at ``place`` (the area above the tabs, or a tab)."""
        return self._parts[(group, place)]

    # ---------------------------------------------------------------------------------------------- the tabs

    def show_tab(self, name: str) -> None:
        """Choose a tab by its name; nothing entered, read or estimated changes."""
        self.tabs.setCurrentIndex(TABS.index(name))

    def current_tab(self) -> str:
        return TABS[self.tabs.currentIndex()]

    def reveal(self, widget: QWidget) -> None:
        """Choose the tab that holds ``widget`` (nothing else changes)."""
        index = self.tabs.page_of(widget)
        if index >= 0 and index != self.tabs.currentIndex():
            self.tabs.setCurrentIndex(index)

    def shown(self, widget: QWidget) -> bool:
        """Whether ``widget`` is shown on its tab: in view as soon as that tab is chosen (no fold to open)."""
        index = self.tabs.page_of(widget)
        if index < 0:
            return widget.isVisible()
        return self.tabs.isVisible() and widget.isVisibleTo(self.tabs.widget(index))

    def _tab_changed(self) -> None:
        self._show_no_result()

    def has_result(self) -> bool:
        """Whether a result of the shown sample type is on the Results tab."""
        if self.workflow == rm.WORKFLOW_BEAM:
            return getattr(self, "beam_block", None) is not None
        if self.workflow == rm.WORKFLOW_ISOTROPIC:
            return getattr(self, "iso_block", None) is not None
        card = getattr(self, "results_card", None)
        return (self.result is not None or getattr(self, "nu_block", None) is not None
                or (card is not None and not card.isHidden()))

    def _show_no_result(self) -> None:
        if hasattr(self, "no_result"):
            self.no_result.setVisible(not self.has_result())

    # ---------------------------------------------------------------------------------------------- the sample type

    def _build_workflow(self) -> QFrame:
        card, inner = _card()
        inner.addWidget(_label("Sample type", "cardTitle"))
        self.workflow_choice = _Choice("tuningWorkflow", rm.WORKFLOW_CHOICES, "Sample type", checked=self.workflow, wrap=True)
        self.workflow_choice.setStyleSheet(WORKFLOW_STYLE)
        self.workflow_choice.changed.connect(lambda: self.set_workflow(self.workflow_choice.value()))
        inner.addWidget(self.workflow_choice)
        self.workflow_note = _label(rm.WORKFLOW_TEXT[self.workflow], "hint")
        self.workflow_note.setObjectName("tuningWorkflowNote")
        inner.addWidget(self.workflow_note)
        return card

    def set_workflow(self, name: str) -> None:
        """Show the cards of one sample type. Only what is shown changes: nothing that was read, entered or estimated is
        cleared, and nothing is started."""
        if name not in rm.WORKFLOW_TEXT:
            raise ValueError(f"Unknown sample type: {name}")
        self.workflow = name
        if self.workflow_choice.value() != name:
            self.workflow_choice.set_value(name)
        self._apply_workflow()
        self._refresh()

    def _enter(self, *names: str) -> None:
        """An action of one sample type was asked for: its cards are shown (the first name, unless one is shown now)."""
        if self.workflow not in names:
            self.set_workflow(names[0])

    def _apply_workflow(self) -> None:
        now = self.workflow
        plate, iso = now in (rm.WORKFLOW_ORTHOTROPIC, rm.WORKFLOW_ISOTROPIC), now == rm.WORKFLOW_ISOTROPIC
        quick = self.quick_shown()  # THIN-PLATE-QUICK-ESTIMATION-01: the quick form stands in for the form and section 2
        self.workflow_note.setText(rm.WORKFLOW_TEXT[now])
        if self.state.text() in (TWO_FILES, ONE_FILE):  # WINDOWS-PREVIEW-03: a plate type takes one file, not two
            self.state.setText(ONE_FILE if plate else TWO_FILES)
        for name, shown in (("fe", now == rm.WORKFLOW_FE), ("plate", plate), ("beam", now == rm.WORKFLOW_BEAM),
                            ("setup", now != rm.WORKFLOW_BEAM and not quick),
                            ("results", now in (rm.WORKFLOW_FE, rm.WORKFLOW_ORTHOTROPIC)), ("isotropic", iso),
                            ("quick", quick), ("thickness", plate), ("review", now != rm.WORKFLOW_BEAM)):
            (self._groups.get(name) or self._tab_groups[name]).setVisible(shown)
        for widget in self._orthotropic_setup:
            widget.setVisible(not iso)
        for widget in self._isotropic_setup:
            widget.setVisible(iso)
        self.inp_fixed_note.setVisible(now == rm.WORKFLOW_FE)
        self.iso_open_button.setVisible(iso)
        self.plate_open_button.setVisible(now == rm.WORKFLOW_ORTHOTROPIC)
        self.standalone_title.setText(rm.ISO_CARD_TITLE if iso else rm.STANDALONE_TITLE)
        self.standalone_intro.setText(rm.QUICK_NOTE if quick else rm.ISO_NOTE if iso else rm.STANDALONE_INTRO)
        self.iso_view_choice.setVisible(iso)
        self.quick_area.setVisible(quick)
        self.iso_card_title.setText("2. Result: isotropic plate" if quick else "3. Result: isotropic plate")
        if self.standalone:  # the plate form of the detailed workflows is not shown with the quick form
            self.registered_form.setVisible(self.registered is not None and not quick)
        self._carry_plate_entries()
        self.setup_title.setText("2. Records, roles and settings" if plate else "2. Frequencies and settings")
        for area in getattr(self, "_orthotropic_form", ()):  # the plate form, once it exists
            area.setVisible(not iso)
        self._open_for_type(iso)
        self._show_fix_area()
        self._apply_nu_form()
        self._show_no_result()

    def _open_for_type(self, iso: bool) -> None:
        """MANUAL-USER-UX-01: the orthotropic plate's optional parts (point document, numerical settings) open with a
        click; the detailed isotropic workflow, which this task leaves as it was, shows them open. What the user opened
        or closed for the orthotropic plate is kept for it."""
        folds = [fold for fold in (getattr(self, "mapping_fold", None), self.numeric_fold) if fold is not None]
        if iso:
            for fold in folds:
                if fold not in self._orthotropic_folds:  # a part built while the isotropic type is shown counts too
                    self._orthotropic_folds[fold] = fold.toggle.isChecked()
                    fold.expand()
        else:
            for fold, opened in self._orthotropic_folds.items():
                fold.expand(opened or (fold is getattr(self, "mapping_fold", None) and self.mapping is not None))
            self._orthotropic_folds = {}

    # ---------------------------------------------------------------------------------------------- building

    def _build_files(self) -> QFrame:
        card, inner = _card()
        inner.addWidget(_label("1. Model and measurement", "cardTitle"))
        grid = QGridLayout()
        grid.setColumnStretch(1, 1)
        self.fields, self.buttons = {}, {}
        for row, (key, caption) in enumerate((("inp", "Abaqus model input (.inp)"), ("unv", "PolyMAX modal set (.unv / .uff)"),
                                              ("odb", "Abaqus results (.odb), optional: shape-based FE classification"))):
            grid.addWidget(_label(caption), 2 * row, 0, 1, 2)
            field = QLineEdit()
            field.setReadOnly(True)
            field.setPlaceholderText("not chosen")
            field.setMinimumWidth(80)
            grid.addWidget(field, 2 * row + 1, 0, 1, 2)
            button = Button("Choose file...")
            button.setObjectName(f"tuningChoose_{key}")
            button.clicked.connect(lambda _c=False, k=key: self.choose_file(k))
            grid.addWidget(button, 2 * row + 1, 2)
            self.fields[key], self.buttons[key] = field, button
        inner.addLayout(grid)
        self.roles_note = Details(FILE_ROLES, "What each file is used for", "Hide")
        inner.addWidget(self.roles_note)
        self.read_note = Details("The .dat beside the INP is listed unclassified. Rigid-body and elastic FE modes are told apart "
                                 "only by shape, from modes already extracted from the chosen ODB; Abaqus is never started.",
                                 "How the files are read", "Hide")
        inner.addWidget(self.read_note)
        self.compat_title = _label("Model check", "sectionTitle")
        self.compat_verdict = _label("", "hint")
        self.compat_box = QVBoxLayout()
        self.compat_notes = _label("", "hint")
        inner.addWidget(self.compat_title)
        inner.addWidget(self.compat_verdict)
        inner.addLayout(self.compat_box)
        inner.addWidget(self.compat_notes)
        self._clear_compatibility()
        self.inputs_box = QVBoxLayout()
        inner.addLayout(self.inputs_box)
        inner.addWidget(self._build_specimen())
        row = QHBoxLayout()
        self.open_button = Button("Open result...")
        self.open_button.setObjectName("tuningOpenResult")
        self.open_button.clicked.connect(lambda: self.open_result())
        row.addWidget(self.open_button)
        row.addStretch(1)
        inner.addLayout(row)
        return card

    # ---------------------------------------------------------------------------------------- MAT-5: specimen inputs

    def _build_specimen(self) -> QWidget:
        """The optional measured or declared values of the specimen, in place of the INP's. Nothing is filled in or chosen
        by the program; the INP, entered and derived values are listed apart as soon as the entries are complete."""
        self.specimen_fold = Fold(rm.SPECIMEN_FOLD, name="Specimen inputs")
        self.specimen_fold.setObjectName("tuningSpecimen")
        inner = self.specimen_fold.inner
        inner.addWidget(_label(rm.SPECIMEN_NOTE, "hint"))
        self.specimen_fields, self.specimen_kinds = {}, {}
        for name, caption in rm.SPECIMEN_FIELDS:
            inner.addWidget(_label(caption, "sectionTitle"))
            row = _WrapRow()
            cells = {}
            for key, hint, width in (("value", "value", 90), ("uncertainty", "± (optional)", 100),
                                     ("source", "source: instrument, date or document", 280)):
                field = QLineEdit()
                field.setObjectName(f"specimen_{name}_{key}")
                field.setAccessibleName(f"{caption}: {key}")
                field.setPlaceholderText(hint)
                field.setFixedWidth(width)
                field.textChanged.connect(lambda _t: self._specimen_changed())
                cells[key] = field
            kind = _Choice(f"specimen_{name}_kind", rm.SPECIMEN_KIND_CHOICES, caption)
            kind.changed.connect(self._specimen_changed)
            for widget in (cells["value"], cells["uncertainty"], kind, cells["source"]):
                row.addWidget(widget)
            inner.addLayout(row)
            self.specimen_fields[name], self.specimen_kinds[name] = cells, kind
        self.specimen_clear_button = Button("Use the INP values (clear the entries)")
        self.specimen_clear_button.setObjectName("specimenClear")
        self.specimen_clear_button.clicked.connect(lambda: self.clear_specimen())
        inner.addWidget(self.specimen_clear_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.specimen_message = _label("", "warnings")
        self.specimen_message.setObjectName("specimenMessage")
        self.specimen_message.setVisible(False)
        inner.addWidget(self.specimen_message)
        self.specimen_box = QVBoxLayout()
        inner.addLayout(self.specimen_box)
        self._specimen_quiet = False
        return self.specimen_fold

    def _build_bending(self) -> QWidget:
        """MAT-6: the bending stiffnesses of an INP-route result and what each number of it is."""
        self.bending_area = QWidget()
        self.bending_area.setObjectName("tuningBending")
        inner = QVBoxLayout(self.bending_area)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        inner.addWidget(_label(rm.BENDING_TITLE, "sectionTitle"))
        self.bending_note = _label("", "hint")
        inner.addWidget(self.bending_note)
        self.bending_boxes = {}
        for key in ("bending", "bending_kinds"):
            if key == "bending_kinds":
                self.bending_kinds_title = _label(rm.BENDING_KINDS_TITLE, "sectionTitle")
                inner.addWidget(self.bending_kinds_title)
            self.bending_boxes[key] = QVBoxLayout()
            inner.addLayout(self.bending_boxes[key])
        self.bending_area.setVisible(False)
        return self.bending_area

    def _show_bending(self, result: Optional[rft.TuningResult]) -> None:
        shown = result is not None and bool(result.bending) and self.block is None
        self._table("bending", self.bending_boxes["bending"], rm.BENDING_HEADERS, rm.bending_rows(result) if shown else (), 5, True)
        self._table("bending_kinds", self.bending_boxes["bending_kinds"], rm.BENDING_KIND_HEADERS,
                    rm.bending_kind_rows(result) if shown else (), 2, True)
        self.bending_kinds_title.setVisible("bending_kinds" in self._tables)
        self.bending_note.setText(rm.bending_note(result) if shown else "")
        self._mark_note(self.bending_note, shown and (result.bending["diagnostic_only"] or not result.bending["alternatives"]))
        self.bending_area.setVisible(shown)

    def _build_spread(self) -> QWidget:
        """MAT-6: the effect of the stated ±, shown for a fit with specimen inputs only."""
        self.spread_area = QWidget()
        self.spread_area.setObjectName("tuningSpecimenSpread")
        inner = QVBoxLayout(self.spread_area)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        inner.addWidget(_label(rm.SPREAD_TITLE, "sectionTitle"))
        self.spread_note = _label("", "hint")
        inner.addWidget(self.spread_note)
        self.spread_boxes, self.spread_captions = {}, {}
        for key, caption in rm.SPREAD_CAPTIONS.items():
            self.spread_captions[key] = _label(caption, "sectionTitle")
            inner.addWidget(self.spread_captions[key])
            self.spread_boxes[key] = QVBoxLayout()
            inner.addLayout(self.spread_boxes[key])
        self.spread_button = Button(rm.SPREAD_BUTTON)
        self.spread_button.setObjectName("tuningSpecimenEnds")
        self.spread_button.clicked.connect(lambda: self.run_specimen_ends())
        inner.addWidget(self.spread_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.spread_area.setVisible(False)
        return self.spread_area

    def _show_spread(self, result: Optional[rft.TuningResult]) -> None:
        block = {} if result is None else result.specimen_uncertainty
        for key, headers, rows, stretch in (("spread", rm.SPREAD_HEADERS, rm.spread_rows(block), 1),
                                            ("spread_ends", rm.SPREAD_END_HEADERS, rm.spread_end_rows(block), 2),
                                            ("spread_stiffness", rm.SPREAD_STIFFNESS_HEADERS, rm.spread_stiffness_rows(block), 1),
                                            ("spread_open", rm.SPREAD_OPEN_HEADERS, rm.spread_open_rows(block), 2)):
            self._table(key, self.spread_boxes[key], headers, rows, stretch, True)
            self.spread_captions[key].setVisible(bool(rows))
        self.spread_note.setText("" if result is None else rm.spread_note(result))
        self._mark_note(self.spread_note, bool(block) and block["diagnostic_only"])
        self.spread_area.setVisible(result is not None and bool(result.specimen))

    def _mark_note(self, label: QLabel, warning: bool) -> None:
        """A note that limits the use of the numbers beside it has the look of a warning, any other that of a hint."""
        label.setObjectName("warnings" if warning else "hint")
        label.style().unpolish(label)
        label.style().polish(label)

    # ------------------------------------------------------------------------- the ways through an INP-route result

    def _build_ways(self, names, prefix: str, captions=None) -> QWidget:
        """One row of buttons to the parts of the result. They move the view and change nothing."""
        area = QWidget()
        area.setObjectName(f"{prefix}Ways")
        row = _WrapRow()
        area.setLayout(row)
        self.way_buttons[prefix] = {}
        for key, caption, tip in rm.SECTIONS:
            if key in names:
                button = Button((captions or {}).get(key, caption))
                button.setObjectName(f"{prefix}Way_{key}")
                button.setToolTip(tip)
                button.clicked.connect(lambda _c=False, k=key: self.go_to(k))
                row.addWidget(button)
                self.way_buttons[prefix][key] = button
        area.setVisible(False)
        return area

    def _sections(self) -> dict:
        return {"estimates": self.estimate_title, "bending": self.bending_area, "spread": self.spread_area,
                "report": self.report_area, "frequencies": self.plot, "diagnostics": self.diagnostics_ways}

    def go_to(self, key: str) -> bool:
        """Bring a part of the shown INP-route result to the top of the view, on its own tab."""
        widget = self._sections()[key]
        if not self._fe_result() or widget.isHidden():
            return False
        self.reveal(widget)
        self._way = widget
        self._way_timer.start(0)  # after the tab has its layout
        return True

    def _show_way(self) -> None:
        widget = self._way
        area = widget.parentWidget()
        while area is not None and not hasattr(area, "ensureWidgetVisible"):
            area = area.parentWidget()
        if area is not None and area.widget() is not None:
            area.verticalScrollBar().setValue(max(0, widget.mapTo(area.widget(), QPoint(0, 0)).y() - 12))

    def _show_ways(self) -> None:
        shown = self._fe_result()
        self.results_ways.setVisible(shown)
        self.diagnostics_ways.setVisible(shown)
        self.report_ways.setVisible(shown)
        self.way_buttons["results"]["spread"].setVisible(shown and not self.spread_area.isHidden())

    def _show_report(self) -> None:
        """The report text in its part, when that part is open; it is made from what is on the page, never calculated."""
        text = self.summary_document() if self._fe_result() and self.report_fold.toggle.isChecked() else ""
        if text != self.report_view.toPlainText():
            self.report_view.setPlainText(text)

    def run_specimen_ends(self) -> bool:
        """The length and width scenarios of the shown result, in the background: at most four fits, on this action only."""
        result, request, sources = self.result, self.request, self.sources
        if (self._active is not None or self.saved_path is not None or request is None or sources is None
                or self.registered is not None or not rm.spread_fits(result)):
            return False
        self._say("")
        self.state.setText("Length and width scenarios...")
        return self._start("specimen_ends", lambda cancel, solved: rm.run_specimen_ends(sources.inputs, request, result, cancel,
                                                                                       solved))

    def specimen_texts(self) -> dict:
        return {name: (cells["value"].text(), self.specimen_kinds[name].value(), cells["source"].text(),
                       cells["uncertainty"].text()) for name, cells in self.specimen_fields.items()}

    def set_specimen(self, **values) -> None:
        """quantity=(value, kind, source[, uncertainty]) as the user would enter them."""
        self._specimen_quiet = True
        try:
            for name, (value, kind, source, *rest) in values.items():
                cells = self.specimen_fields[name]
                cells["value"].setText(str(value))
                cells["source"].setText(source)
                cells["uncertainty"].setText(str(rest[0]) if rest else "")
                self.specimen_kinds[name].set_value(kind) if kind else self.specimen_kinds[name].clear()
        finally:
            self._specimen_quiet = False
        self._specimen_changed()

    def clear_specimen(self, said: str = "") -> None:
        self.set_specimen(**{name: ("", "", "") for name in self.specimen_fields})
        self.specimen_message.setText(said)
        self.specimen_message.setVisible(bool(said))

    def _specimen_changed(self) -> None:
        """An entry was edited: the values in use are listed again, and a result of other entries is cleared."""
        if self._specimen_quiet:
            return
        record, problem = self._specimen_state()
        self.specimen_message.setText(problem)
        self.specimen_message.setVisible(bool(problem))
        self._table("specimen_entered", self.specimen_box, rm.SPECIMEN_HEADERS, rm.specimen_rows(record), 5)
        self._show_specimen_note()
        self._settings_changed()

    def _specimen_state(self) -> tuple:
        """(record of the entries against the INP that was read, why the entries cannot be used)."""
        if self.sources is None or self.registered is not None:  # no INP, or a route with its own plate form
            return {}, ""
        try:
            return rft.specimen_record(self.sources.inputs, rm.parse_specimen(self.specimen_texts())), ""
        except rft.TuningRefused as error:
            return {}, str(error)

    def _show_specimen_note(self) -> None:
        record, problem = self._specimen_state()
        self.inp_fixed_note.setText(f"The entered specimen inputs are not usable yet. {problem}" if problem else
                                    rm.specimen_note(record))

    # ------------------------------------------------------------------ CANTILEVER-BEAM-ESTIMATION-01: the beam route

    def _build_beam(self) -> QFrame:
        """The cantilever beam route: one modal file, an entered beam, explicit assignments and, optionally, the
        documented measurement for a shape check. Analytical and instant; it shares nothing with the plate routes
        but the file reader. Nothing in the form is filled or ticked by the program."""
        card, inner = _card()
        inner.addWidget(_label(rm.BEAM_TITLE, "cardTitle"))
        inner.addWidget(Details(rm.BEAM_INTRO, "About this estimate and its limits", "Hide"))
        self.beam: Optional[rm.BeamData] = None
        self.beam_block: Optional[dict] = None
        self.beam_saved_path: Optional[str] = None
        self.beam_path = ""
        self.beam_file_field = QLineEdit()
        self.beam_file_field.setObjectName("beamFile")
        self.beam_file_field.setAccessibleName("Cantilever beam: modal file")
        self.beam_file_field.setReadOnly(True)
        self.beam_file_field.setPlaceholderText("not chosen")
        self.beam_file_field.setMinimumWidth(80)
        inner.addWidget(self.beam_file_field)
        row = _WrapRow()  # two wide buttons: the second goes below the first on a narrow page
        self.beam_choose_button = Button(rm.BEAM_CHOOSE)
        self.beam_choose_button.setObjectName("beamChooseFile")
        self.beam_choose_button.clicked.connect(lambda: self.choose_beam_file())
        row.addWidget(self.beam_choose_button)
        self.beam_open_button = Button("Open beam result...")
        self.beam_open_button.setObjectName("beamOpen")
        self.beam_open_button.clicked.connect(lambda: self.open_beam_result())
        row.addWidget(self.beam_open_button)
        inner.addLayout(row)
        self.beam_state = _label(rm.BEAM_NONE, "hint")
        self.beam_state.setObjectName("beamState")
        inner.addWidget(self.beam_state)
        self.beam_identity_fold = Fold("Modal file details", name="Cantilever beam: modal file details")
        self.beam_identity_fold.setVisible(False)
        self.beam_boxes = {"beam_identity": self.beam_identity_fold.inner}
        inner.addWidget(self.beam_identity_fold)
        self.beam_form = Linked()  # WORKSPACE-UX-02: the beam (Setup); its assignments and shape check on other tabs
        form = QVBoxLayout(self.beam_form)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        # ------------------------------------------------------------ step: the beam
        form.addWidget(_label("Beam geometry and mass (no material property is entered)", "sectionTitle"))
        form.addWidget(Details(rm.BEAM_INPUT_NOTE, "Which values are needed", "Hide"))
        grid = QGridLayout()
        grid.setColumnMinimumWidth(0, 150)
        grid.setColumnStretch(3, 1)
        self.beam_fields, self.beam_categories = {}, {}
        for line, (key, caption) in enumerate(rm.BEAM_FIELDS):
            grid.addWidget(_label(caption), line, 0)
            field = QLineEdit()
            field.setObjectName(f"beam_{key}")
            field.setAccessibleName(caption)
            field.setMinimumWidth(70)
            field.setMaximumWidth(160)
            field.setPlaceholderText("" if key == "free_length" else "not entered")
            field.textChanged.connect(lambda _t: self._beam_changed())
            grid.addWidget(field, line, 1)
            choice = _Choice(f"beamCategory_{key}", rm.BEAM_CATEGORY_CHOICES, caption)
            choice.changed.connect(self._beam_changed)
            grid.addWidget(choice, line, 2)
            self.beam_fields[key], self.beam_categories[key] = field, choice

        def line_edit(key: str, caption: str, layout=form, placeholder: str = "") -> QLineEdit:
            layout.addWidget(_label(caption))
            field = QLineEdit()
            field.setObjectName(f"beam_{key}")
            field.setAccessibleName(caption)
            field.setMinimumWidth(80)
            field.setPlaceholderText(placeholder)
            field.textChanged.connect(lambda _t: self._beam_changed())
            layout.addWidget(field)
            self.beam_fields[key] = field
            return field

        form.addLayout(grid)
        form.addWidget(_label(rm.BEAM_VALUE_KINDS_TEXT, "hint"))  # WORKSPACE-UX-02
        form.addWidget(_label(rm.SOURCE_KIND_CAPTION))
        self.beam_source_kind = _Choice("beamSourceKind", rm.SOURCE_KINDS, "Where these values come from", wrap=True)
        self.beam_source_kind.changed.connect(self._beam_changed)
        form.addWidget(self.beam_source_kind)
        line_edit("source", rm.SOURCE_CAPTION)
        line_edit("note", "Note, optional (clamp, sensor; the model stays an ideal clamp)")
        self.beam_ranges_fold = Fold("Stated input ranges (optional)", name="Cantilever beam: stated input ranges")
        line_edit("ranges", rm.BEAM_RANGES_CAPTION, self.beam_ranges_fold.inner, "not stated")
        form.addWidget(self.beam_ranges_fold)
        self.beam_freq = QWidget()  # the assignments, the check and Estimate: on Frequencies
        self.beam_freq.setObjectName("beamFrequencies")
        form = QVBoxLayout(self.beam_freq)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        self._part("beam", FREQUENCIES_TAB).addWidget(self.beam_freq)
        self.beam_form.linked.append(self.beam_freq)
        # ------------------------------------------------------------ step: the correspondence
        form.addWidget(_label("Mode assignment (every record: its bending mode and role)", "sectionTitle"))
        form.addWidget(Details(rm.BEAM_ASSIGN_NOTE, "How records are assigned", "Hide"))
        self.beam_assign = AssignmentGrid()
        self.beam_assign.edited.connect(lambda text: self.beam_fields["assignments"].setText(text))
        form.addWidget(self.beam_assign)
        self.beam_assign_fold = Fold("Edit the assignments as text", name="Cantilever beam: assignments as text")
        line_edit("assignments", rm.BEAM_ASSIGN_CAPTION, self.beam_assign_fold.inner)
        self.beam_fields["assignments"].textChanged.connect(self.beam_assign.set_text)
        form.addWidget(self.beam_assign_fold)
        # ------------------------------------------------------------ step: the optional shape check
        self.beam_measurement_fold = Fold("Shape check (optional): where and how the shapes were measured",
                                          name="Cantilever beam: shape check")
        self.beam_measure = QWidget()  # the optional shape check: on Diagnostics, before or after an estimate
        self.beam_measure.setObjectName("beamShapeCheck")
        measure = QVBoxLayout(self.beam_measure)
        measure.setContentsMargins(0, 0, 0, 0)
        measure.addWidget(self.beam_measurement_fold)
        self._part("beam", DIAGNOSTICS_TAB).addWidget(self.beam_measure)
        self.beam_form.linked.append(self.beam_measure)
        part = self.beam_measurement_fold.inner
        part.addWidget(Details(rm.BEAM_MEASUREMENT_NOTE + " " + rm.BEAM_KIND_NOTE, "What is needed for a shape check", "Hide"))
        self.beam_kind = _Choice("beamKind", rm.BEAM_KIND_CHOICES, "How the shapes were measured")
        self.beam_kind.changed.connect(self._beam_changed)
        part.addWidget(self.beam_kind)
        self.beam_points = PointGrid()
        self.beam_points.edited.connect(self._beam_points_edited)
        self.beam_points.setVisible(False)
        part.addWidget(_label("Measured points: distance from the clamp and direction of each", "sectionTitle"))
        take = _WrapRow()  # several small controls: they go to the next line on a narrow page instead of widening it
        self.beam_axis = _Choice("beamAxis", (("x", "x"), ("y", "y"), ("z", "z")), "File axis along the beam")
        self.beam_axis.setMaximumWidth(150)
        take.addWidget(QLabel("Axis"))
        take.addWidget(self.beam_axis)
        for key, caption, width in (("clamp_coordinate", "Clamp coordinate (file units)", 110), ("factor", "Factor to mm", 80)):
            take.addWidget(QLabel(caption))
            field = QLineEdit()
            field.setObjectName(f"beam_{key}")
            field.setAccessibleName(caption)
            field.setMaximumWidth(width)
            take.addWidget(field)
            self.beam_fields[key] = field
        self.beam_take_button = Button("Take positions from the file")
        self.beam_take_button.setObjectName("beamTakePositions")
        self.beam_take_button.setToolTip(rm.BEAM_TAKE_NOTE)
        self.beam_take_button.clicked.connect(lambda: self.take_beam_positions())
        take.addWidget(self.beam_take_button)
        part.addLayout(take)
        part.addWidget(Details(rm.BEAM_TAKE_NOTE, "How positions are taken from the file", "Hide"))
        part.addWidget(self.beam_points)
        self.beam_points_fold = Fold("Edit positions and directions as text", name="Cantilever beam: positions as text")
        line_edit("positions", rm.BEAM_POSITIONS_CAPTION, self.beam_points_fold.inner, "not given")
        line_edit("signs", rm.BEAM_SIGNS_CAPTION, self.beam_points_fold.inner, "not given")
        for key in ("positions", "signs"):
            self.beam_fields[key].textChanged.connect(lambda _t: self.beam_points.set_texts(
                self.beam_fields["positions"].text(), self.beam_fields["signs"].text()))
        part.addWidget(self.beam_points_fold)
        self.beam_applied = _Choice("beamSignsApplied", rm.BEAM_APPLIED_CHOICES, "Directions and the file's values", wrap=True)
        self.beam_applied.changed.connect(self._beam_changed)
        part.addWidget(_label("Directions and the file's values"))
        part.addWidget(self.beam_applied)
        part.addWidget(Details(rm.BEAM_APPLIED_NOTE, "What the two options mean", "Hide"))
        self.beam_transverse = WrapCheck(rm.BEAM_TRANSVERSE_CHECK)
        self.beam_transverse.setObjectName("beamTransverse")
        self.beam_reciprocity = WrapCheck(rm.BEAM_RECIPROCITY_CHECK)
        self.beam_reciprocity.setObjectName("beamReciprocity")
        for check in (self.beam_transverse, self.beam_reciprocity):
            check.toggled.connect(lambda _on: self._beam_changed())
            part.addWidget(check)
        line_edit("fixed", rm.BEAM_FIXED_CAPTION, part, "not given")
        line_edit("evidence", rm.BEAM_EVIDENCE_CAPTION, part)
        self.beam_check = _label("", "warnings")
        self.beam_check.setObjectName("beamCheck")
        self.beam_check.setVisible(False)
        form.addWidget(self.beam_check)
        row = _WrapRow()
        self.beam_run_button = Button("Estimate (analytical)")
        self.beam_run_button.setObjectName("beamRun")
        self.beam_run_button.setProperty("kind", "primary")
        self.beam_run_button.setMinimumHeight(36)
        self.beam_run_button.clicked.connect(lambda: self.run_beam())
        row.addWidget(self.beam_run_button)
        self.beam_export_button = Button("Export beam result...")
        self.beam_export_button.setObjectName("beamExport")
        self.beam_export_button.setMinimumHeight(36)
        self.beam_export_button.clicked.connect(lambda: self.export_beam())
        form.addLayout(row)  # MANUAL-USER-UX-01: the export is with the result it writes
        self.beam_form.setVisible(False)
        inner.addWidget(self.beam_form)
        self.beam_message = _label("", "error")
        self.beam_message.setObjectName("beamMessage")
        self.beam_message.setVisible(False)
        self._part("beam", "top").addWidget(self.beam_message)
        # ------------------------------------------------------------ the result: on Results; the statements and
        # diagnostics on Diagnostics (WORKSPACE-UX-02)
        res, diag = self._part("beam", RESULTS_TAB), self._part("beam", DIAGNOSTICS_TAB)
        self.beam_result_title = _label("2. Result: cantilever beam", "cardTitle")
        self.beam_result_title.setVisible(False)
        res.addWidget(self.beam_result_title)
        self.beam_presentation = StatusLine("beamPresentation")  # WINDOWS-PREVIEW-03: words first, then the codes
        self.beam_presentation.setProperty("state", "blocked")
        self.beam_presentation.setVisible(False)
        res.addWidget(self.beam_presentation)
        self.beam_tiles = self._tile_row("beamTiles")
        res.addWidget(self.beam_tiles)
        self.beam_plots = {key: self._picture_label(name) for key, name in (("frequency", "beamFrequencyPlot"),
                                                                             ("mac", "beamMacPlot"), ("shape", "beamShapePlot"))}
        self.beam_plot_data = {}
        # MANUAL-USER-UX-01: the overview (verdict, quantities, FIT / HOLDOUT errors, drawing, export) is in view; the
        # separate statements with the reasons and the codes, the shape tables and the secondary tables open with a click
        self.beam_verdict_fold = Fold(VERDICT_FOLD, name="Cantilever beam: why this verdict")
        self.beam_detail_label = self._detail_label("beamPresentationDetail", self.beam_presentation)
        self.beam_verdict_fold.inner.addWidget(self.beam_detail_label)
        self.beam_shape_fold = Fold("Shape check tables", name="Cantilever beam: shape check tables")
        self.beam_detail_fold = Fold("Diagnostics: quantities table, sensitivity and stated ranges",
                                     name="Cantilever beam: diagnostics")
        folded = {"beam_statements": self.beam_verdict_fold, "beam_mac": self.beam_shape_fold,
                  "beam_shapes": self.beam_shape_fold, "beam_quantities": self.beam_detail_fold,
                  "beam_sensitivity": self.beam_detail_fold, "beam_ranges": self.beam_detail_fold}
        self.beam_titles = {}
        res.addWidget(self.beam_plots["frequency"])
        for key, title in (("beam_frequencies", "Frequencies: FIT and HOLDOUT against the analytical beam"),
                           ("beam_statements", "Separate statements (none implies another)"),
                           ("beam_mac", "Shape check: MAC of the records with the analytical bending shapes (not an identity)"),
                           ("beam_shapes", "Shape check by record"),
                           ("beam_quantities", "Quantities (each only from what was entered)"),
                           ("beam_sensitivity", "Sensitivity to the entered inputs (exact exponents)"),
                           ("beam_ranges", "Values at the ends of the stated ranges (one input at a time; not a confidence "
                                           "interval)")):
            target = folded[key].inner if key in folded else res
            caption = _label(title, "sectionTitle")
            caption.setVisible(False)
            target.addWidget(caption)
            self.beam_titles[key] = caption
            self.beam_boxes[key] = QVBoxLayout()
            target.addLayout(self.beam_boxes[key])
            if key == "beam_frequencies":
                row = QHBoxLayout()
                row.addWidget(self.beam_export_button)
                row.addStretch(1)
                res.addLayout(row)
                for name in ("mac", "shape"):
                    res.addWidget(self.beam_plots[name])
        for fold in (self.beam_verdict_fold, self.beam_shape_fold, self.beam_detail_fold):
            fold.setVisible(False)
            diag.addWidget(fold)
        self.beam_notes = _label("", "hint")
        self.beam_notes.setObjectName("beamNotes")
        self.beam_notes.setVisible(False)
        res.addWidget(self.beam_notes)
        self.beam_export_note = _label("", "hint")
        self.beam_export_note.setObjectName("beamExportNote")
        self.beam_export_note.setVisible(False)
        res.addWidget(self.beam_export_note)
        return card

    def _beam_points_edited(self, positions: str, signs: str) -> None:
        self.beam_fields["positions"].setText(positions)
        self.beam_fields["signs"].setText(signs)

    def _detail_label(self, name: str, line: StatusLine) -> QLabel:
        """MANUAL-USER-UX-01: the reasons and status codes of ``line``, word for word, in its "why this verdict" part."""
        label = _label("", "hint")
        label.setObjectName(name)
        line.detail_label = label
        return label

    def _tile_row(self, name: str) -> QWidget:
        holder = QWidget()
        holder.setObjectName(name)
        holder.setLayout(_WrapRow(8))
        holder.setVisible(False)
        return holder

    def _set_tiles(self, holder: QWidget, items) -> None:
        """Replace the summary tiles of a result. ``items``: ((caption, value, category, state), ...)."""
        layout = holder.layout()
        while layout.count():
            widget = layout.takeAt(0).widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        tiles = [Tile(caption, value, note, state) for caption, value, note, state in items]
        level_tiles(tiles)  # WINDOWS-PREVIEW-03: even rows
        for tile in tiles:
            layout.addWidget(tile)
        holder.setVisible(bool(items))
        layout.invalidate()

    def tile_texts(self, holder: QWidget) -> list:
        layout = holder.layout()
        return [(tile.caption.text(), tile.value.text(), tile.note.text())
                for tile in (layout.itemAt(i).widget() for i in range(layout.count())) if tile is not None]

    def _picture_label(self, name: str) -> QLabel:
        label = Picture(name)  # WINDOWS-PREVIEW-03: shown whole in a window made narrower after it was drawn
        label.setVisible(False)
        return label

    def _picture(self, label: QLabel, draw, height: int) -> bytes:
        """Draw a result into ``label``: ``draw(width, height, scale)`` gives PNG bytes or None (then nothing is shown)."""
        width = max(400, min(self.width(), 1200) - 60)
        ratio = self.devicePixelRatioF()
        data = draw(width, height, ratio) or b""
        pixmap = QPixmap()
        if data and pixmap.loadFromData(data, "PNG"):
            pixmap.setDevicePixelRatio(ratio)
            label.setPixmap(pixmap)
            label.setFixedHeight(height)
            label.setVisible(True)
        else:
            label.clear()
            label.setVisible(False)
        return data

    def _beam_say(self, text: str) -> None:
        self.beam_message.setText(text)
        self.beam_message.setVisible(bool(text))

    def _clear_beam_result(self) -> None:
        self.beam_block, self.beam_saved_path = None, None
        for key, caption in self.beam_titles.items():
            self._table(key, None, (), (), 0)
            caption.setVisible(False)
        for widget in (self.beam_presentation, self.beam_notes, self.beam_export_note, self.beam_result_title,
                       self.beam_verdict_fold, self.beam_shape_fold, self.beam_detail_fold, *self.beam_plots.values()):
            widget.setVisible(False)
        self._set_tiles(self.beam_tiles, ())
        self.beam_plot_data = {}
        self._show_no_result()


    def _beam_changed(self) -> None:
        """An entry of the beam form was edited: a result of other entries is cleared at once."""
        if self.beam_block is not None and self.beam_saved_path is None:
            self._clear_beam_result()
            self.beam_state.setText("The entries changed: the result shown before was cleared. Estimate again.")
        self._refresh()

    def choose_beam_file(self, path: Optional[str] = None) -> bool:
        """Choose the modal file of the beam and read its curve-fitted records in the background."""
        if self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_path("unv", str(Path(self.beam_path).parent) if self.beam_path else "")
        if not path:
            return False
        if self._active in ("check", "solid_check"):
            self._token += 1
            self._active, self._cancel = None, None
        self._enter(rm.WORKFLOW_BEAM)
        self._clear_beam_result()
        self._beam_say("")
        self.beam, self.beam_path = None, str(path)
        self._table("beam_identity", None, (), (), 0)
        self.beam_identity_fold.setVisible(False)
        self.beam_form.setVisible(False)
        self.beam_file_field.setText(Path(path).name)  # the whole path is the tooltip
        self.beam_file_field.setToolTip(str(path))
        self.beam_state.setText("Reading the curve-fitted records...")
        return self._start("beam_read", lambda cancel, _s: rm.read_beam(path, cancel))

    def _use_beam(self, data: rm.BeamData) -> None:
        self.beam = data
        self._table("beam_identity", self.beam_boxes["beam_identity"], ("Cantilever beam: modal set", "Value"),
                    rm.beam_identity_rows(data), 1)
        self.beam_identity_fold.setVisible(True)
        self.beam_assign.set_records(data.pset.records)
        self.beam_assign.set_text(self.beam_fields["assignments"].text())
        where = dict(data.coordinates)
        points = data.pset.shapes.point_ids if data.pset.shapes is not None else ()
        self.beam_points.set_points(tuple((point, "(" + ", ".join(f"{v:g}" for v in where[point]) + ")" if point in where
                                           else "—") for point in points))
        self.beam_points.set_texts(self.beam_fields["positions"].text(), self.beam_fields["signs"].text())
        self.beam_points.setVisible(bool(points))
        self.beam_form.setVisible(True)
        self.beam_state.setText(f"Modal file read: {len(data.pset.records)} curve-fitted records. Enter the beam and assign "
                                "every record a bending mode and a role.")

    def set_beam(self, **values) -> None:
        """Enter the beam form (for tests and scripted use): the text fields by name, ``categories`` {input: category},
        ``kind``, ``applied``, ``axis``, ``transverse`` and ``reciprocity``."""
        for key, value in values.items():
            if key == "categories":
                for name, category in value.items():
                    self.beam_categories[name].set_value(category)
            elif key in ("kind", "applied", "axis"):
                {"kind": self.beam_kind, "applied": self.beam_applied, "axis": self.beam_axis}[key].set_value(value)
            elif key == "source_kind":  # WORKSPACE-UX-02
                self.beam_source_kind.set_value(value) if value else self.beam_source_kind.clear()
            elif key in ("transverse", "reciprocity"):
                {"transverse": self.beam_transverse, "reciprocity": self.beam_reciprocity}[key].setChecked(bool(value))
            else:
                self.beam_fields[key].setText(str(value))
            if key in ("kind", "applied", "axis", "transverse", "reciprocity", "positions", "signs", "fixed", "evidence"):
                self.beam_measurement_fold.expand()  # what was entered is in view
            if key == "ranges" and str(value).strip():
                self.beam_ranges_fold.expand()

    def take_beam_positions(self) -> bool:
        """Write the positions from the file coordinates, with the axis, clamp coordinate and factor the user states."""
        if self.beam is None:
            return False
        try:
            text = rm.beam_positions_from_file(self.beam, self.beam_axis.value(), self.beam_fields["clamp_coordinate"].text(),
                                               self.beam_fields["factor"].text())
        except ValueError as error:
            self._beam_say(f"Not taken: {error}")
            return False
        self._beam_say("")
        self.beam_fields["positions"].setText(text)
        return True

    def _beam_request(self) -> tuple:
        """(beam, declared, measurement, ranges) of what is entered now. Raises ValueError with what is wrong."""
        texts = {key: field.text() for key, field in self.beam_fields.items()}
        texts["source"] = rm.compose_source(self.beam_source_kind.value(), texts["source"])  # WORKSPACE-UX-02
        beam, problems = rm.parse_beam(texts, {key: choice.value() for key, choice in self.beam_categories.items()})
        if problems:
            raise ValueError(" ".join(problems))
        declared = rm.parse_beam_assignments(texts["assignments"])
        if not declared:
            raise ValueError("No record is assigned: give every record a bending mode and a role.")
        measurement = rm.beam_measurement(self.beam_kind.value(), texts["positions"], texts["signs"],
                                          self.beam_applied.value(), self.beam_transverse.isChecked(),
                                          self.beam_reciprocity.isChecked(), texts["fixed"], texts["evidence"])
        return beam, declared, measurement, rm.parse_beam_ranges(texts["ranges"])

    def run_beam(self) -> bool:
        """The analytical estimate of what is entered. Closed form: it is made at once, and every refusal is said."""
        if self.beam is None or self._active not in QUIET_JOBS:
            return False
        self._enter(rm.WORKFLOW_BEAM)
        self._clear_beam_result()
        try:
            beam, declared, measurement, ranges = self._beam_request()
            block = rm.run_beam(self.beam, beam, declared, measurement, ranges)
        except (ValueError, rm.ReadFailed, rft.TuningRefused) as error:
            self._beam_say(f"Not estimated: {error}")
            self.beam_state.setText("Not estimated.")
            return False
        self._beam_say("")
        self._show_beam(block)
        self.beam_state.setText("Estimated analytically from " + str(block["estimate"]["fit_count"]) + " FIT record(s)"
                                + ("; shapes compared at the documented points." if block.get("shapes") else
                                   "; no shape was compared."))
        self._refresh()
        return True

    def _show_beam(self, block: dict) -> None:
        self.beam_block = block
        self.beam_result_title.setVisible(True)
        self.beam_presentation.setText(rm.beam_presentation_text(block))
        self.beam_presentation.setVisible(True)
        self._set_tiles(self.beam_tiles, rm.beam_tiles(block))
        records = len(block["records"])
        self.beam_plot_data = {
            "frequency": self._picture(self.beam_plots["frequency"], lambda w, h, s: rm.frequency_plot(
                block["rows"], "the analytical clamped-free beam", w, h, s), 280),
            "mac": self._picture(self.beam_plots["mac"], lambda w, h, s: rm.beam_mac_plot(block, w, h, s), 90 + 34 * records),
            "shape": self._picture(self.beam_plots["shape"], lambda w, h, s: rm.beam_shape_plot(block, w, h, s), 270)}
        tables = {"beam_quantities": (rm.BEAM_QUANTITY_HEADERS, rm.beam_quantity_rows(block), 3),
                  "beam_frequencies": (rm.BEAM_FREQUENCY_HEADERS, rm.beam_frequency_rows(block), 5),
                  "beam_sensitivity": (rm.BEAM_SENSITIVITY_HEADERS, rm.beam_sensitivity_rows(block), 2),
                  "beam_ranges": (rm.BEAM_RANGE_HEADERS, rm.beam_range_rows(block), 1),
                  "beam_statements": (("Statement", "Verdict", "Basis"), tuple(tuple(r) for r in block["statements"]), 2)}
        if block.get("shapes"):
            tables["beam_mac"] = (rm.beam_mac_headers(block), rm.beam_mac_rows(block), 0)
            tables["beam_shapes"] = (rm.BEAM_SHAPE_HEADERS, rm.beam_shape_rows(block), 6)
        for key, caption in self.beam_titles.items():
            headers, rows, stretch = tables.get(key, ((), (), 0))
            caption.setVisible(bool(rows))
            self._table(key, self.beam_boxes[key], headers, rows, stretch)
        self.beam_shape_fold.setVisible(bool(block.get("shapes")))
        self.beam_detail_fold.setVisible(True)
        self.beam_verdict_fold.setVisible(True)
        self.beam_notes.setText(rm.beam_notes_text(block))
        self.beam_notes.setVisible(True)
        self._show_no_result()
        self.show_tab(RESULTS_TAB)  # WORKSPACE-UX-02: a completed or opened result is shown


    def export_beam(self, path: Optional[str] = None) -> bool:
        if self.beam_block is None or self.beam_saved_path is not None or self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_save_beam("cantilever_beam_estimate.json")
        if not path:
            return False
        files = self._write_safely(path, rft.JSON_SUFFIX, True, self._beam_say,
                                   lambda *target: rm.write_beam(self.beam_block, *target))
        if files is None:
            return False
        written, text = files
        self.beam_export_note.setText(f"Exported: {written} and {text.name}")
        self.beam_export_note.setVisible(True)
        self._keep(UNSAVED_BEAM)
        return True

    def open_beam_result(self, path: Optional[str] = None) -> bool:
        """Show a saved beam estimation. Only that file is read, and every number is recomputed from its saved inputs."""
        if self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_open_beam(str(Path(self.beam_saved_path).parent)
                                                                 if self.beam_saved_path else "")
        if not path:
            return False
        self._enter(rm.WORKFLOW_BEAM)
        try:
            block = rm.open_beam(path)
        except rft.TuningRefused as error:
            self._beam_say(f"Not opened: {error}")
            return False
        self._beam_say("")
        self._clear_beam_result()
        self._show_beam(block)
        self.beam_saved_path = str(path)
        self.beam_state.setText(f"Saved beam result opened: {Path(path).name}. Every number was recomputed from the saved "
                                "inputs; the modal file was not re-read.")
        self._refresh()
        return True

    def _dialog_save_beam(self, start: str) -> str:
        path, _f = QFileDialog.getSaveFileName(self, "Export beam result", start, rm.BEAM_FILTER, options=ASKED_LATER)
        return path

    def _dialog_open_beam(self, start: str) -> str:
        path, _f = QFileDialog.getOpenFileName(self, "Open beam result", start, rm.BEAM_FILTER)
        return path

    def _build_solid(self) -> QFrame:
        """ABM-SOLID-5: the separate solid mode, shown only for an INP the solid importer reads."""
        self.solid_card, inner = _card()
        self.solid_card.setObjectName("card")
        inner.addWidget(_label(rm.SOLID_TITLE, "sectionTitle"))
        self.solid_badge = _label(sfr.RESULT_LABEL, "badge")
        self.solid_badge.setProperty("state", "blocked")
        inner.addWidget(self.solid_badge)
        inner.addWidget(_label(rm.SOLID_INTRO, "hint"))
        inner.addWidget(_label(rm.SOLID_LIMITS, "hint"))
        self.solid_boxes = {}
        for key, title in (("solid_identity", "Model identity"), ("solid_material", "Material (from the INP, unchanged)"),
                           ("solid_reference", "Abaqus reference beside the INP (FE, not experiment)")):
            inner.addWidget(_label(title, "sectionTitle"))
            box = QVBoxLayout()
            inner.addLayout(box)
            self.solid_boxes[key] = box
        self.solid_resources = _label("", "hint")
        inner.addWidget(self.solid_resources)
        row = _WrapRow()  # two wide buttons and the progress bar
        self.solid_run_button = Button("Calculate frequencies (one FE solve)...")
        self.solid_run_button.setObjectName("primary")
        self.solid_run_button.setMinimumHeight(36)
        self.solid_run_button.clicked.connect(lambda: self.run_solid())
        self.solid_cancel_button = Button("Stop calculation")
        self.solid_cancel_button.setMinimumHeight(36)
        self.solid_cancel_button.clicked.connect(lambda: self.cancel_solid())
        row.addWidget(self.solid_run_button)
        row.addWidget(self.solid_cancel_button)
        self.solid_progress = QProgressBar()
        self.solid_progress.setRange(0, 0)
        self.solid_progress.setTextVisible(False)
        self.solid_progress.setFixedHeight(10)
        self.solid_progress.setVisible(False)
        row.addFilling(self.solid_progress)
        inner.addLayout(row)
        self.solid_state = _label("")
        inner.addWidget(self.solid_state)
        self.solid_status = _label("", "badge")
        self.solid_status.setVisible(False)
        inner.addWidget(self.solid_status)
        self.solid_fe_note = _label(rm.SOLID_FE_FE_NOTE, "hint")
        self.solid_fe_note.setVisible(False)
        inner.addWidget(self.solid_fe_note)
        for key, title in (("solid_frequencies", "Elastic frequencies"), ("solid_diagnostics", "Supervision and numerical diagnostics")):
            caption = _label(title, "sectionTitle")
            caption.setVisible(False)
            inner.addWidget(caption)
            box = QVBoxLayout()
            inner.addLayout(box)
            self.solid_boxes[key] = box
            self.solid_boxes[key + "_caption"] = caption
        self._build_whatif(inner)
        self.solid_card.setVisible(False)
        return self.solid_card

    def _build_whatif(self, inner) -> None:
        """ABM-SOLID-6: up to three owner-entered E1/E2/G12 points, solved once each after one confirmation."""
        inner.addWidget(_label(rm.WHATIF_TITLE, "sectionTitle"))
        self.whatif_badge = _label(sfr.WHATIF_LABEL, "badge")
        self.whatif_badge.setProperty("state", "blocked")
        inner.addWidget(self.whatif_badge)
        inner.addWidget(_label(rm.WHATIF_INTRO, "hint"))
        grid = QGridLayout()
        for column, name in enumerate(rm.WHATIF_FIELDS, 1):
            grid.addWidget(_label(f"{name} (MPa)"), 0, column)
            grid.setColumnStretch(column, 1)
        self.whatif_fields = []
        for row in range(sfr.MAX_WHATIF_POINTS):
            grid.addWidget(_label(f"Point {row + 1}"), row + 1, 0)
            cells = []
            for column, name in enumerate(rm.WHATIF_FIELDS, 1):
                field = QLineEdit()
                field.setObjectName(f"whatif_{row + 1}_{name}")
                field.setMinimumWidth(60)
                field.textChanged.connect(lambda _t: self._whatif_changed())
                grid.addWidget(field, row + 1, column)
                cells.append(field)
            self.whatif_fields.append(cells)
        inner.addLayout(grid)
        self.whatif_check = _label("", "hint")
        inner.addWidget(self.whatif_check)
        self.whatif_parameters_box = QVBoxLayout()
        inner.addLayout(self.whatif_parameters_box)
        row = QHBoxLayout()
        self.whatif_button = Button("Calculate What-If points...")
        self.whatif_button.setMinimumHeight(36)
        self.whatif_button.clicked.connect(lambda: self.run_whatif())
        row.addWidget(self.whatif_button)
        row.addStretch(1)
        inner.addLayout(row)
        self.whatif_status = _label("", "badge")
        self.whatif_status.setVisible(False)
        inner.addWidget(self.whatif_status)
        self.whatif_note = _label(rm.WHATIF_NOTE, "hint")
        self.whatif_note.setVisible(False)
        inner.addWidget(self.whatif_note)
        for key, title in (("whatif_frequencies", "What-If frequencies by ascending order"),
                           ("whatif_diagnostics", "What-If supervision and numerical diagnostics, per point")):
            caption = _label(title, "sectionTitle")
            caption.setVisible(False)
            inner.addWidget(caption)
            box = QVBoxLayout()
            inner.addLayout(box)
            self.solid_boxes[key] = box
            self.solid_boxes[key + "_caption"] = caption
        self.whatif_points: tuple = ()
        self.whatif_problems: dict = {}
        self._whatif_result_points: tuple = ()  # the points of the displayed What-If result (ABM-SOLID-6-F1)

    def _build_sandwich(self) -> QFrame:
        """ABM-SANDWICH-SP13-1: the SP-13 sandwich trial, apart from the plate tuning. It uses the files of section 1."""
        self.sandwich_card, inner = _card()
        inner.addWidget(_label(rm.SANDWICH_TITLE, "sectionTitle"))
        self.sandwich_badge = _label(stc.LABEL, "badge")
        self.sandwich_badge.setProperty("state", "blocked")
        inner.addWidget(self.sandwich_badge)
        inner.addWidget(Details(rm.SANDWICH_INTRO, "About this trial and its limits", "Hide"))
        inner.addWidget(_label(rm.SANDWICH_STEPS, "hint"))
        row = _WrapRow()  # two wide buttons: the second goes below the first on a narrow page
        self.sandwich_read_button = Button(rm.SANDWICH_READ)
        self.sandwich_read_button.setObjectName("sandwichRead")
        self.sandwich_read_button.setMinimumHeight(32)
        self.sandwich_read_button.clicked.connect(lambda: self.read_sandwich())
        self.sandwich_folder_button = Button(rm.SANDWICH_FOLDER)
        self.sandwich_folder_button.setObjectName("sandwichArchiveFolder")
        self.sandwich_folder_button.setToolTip("The folder of the carbon project archive that holds fe_shapes (the validated "
                                               "FE shape packs of the +/-5 % states). Every pack is verified by content.")
        self.sandwich_folder_button.clicked.connect(lambda: self.choose_sandwich_archive())
        row.addWidget(self.sandwich_read_button)
        row.addWidget(self.sandwich_folder_button)
        inner.addLayout(row)
        self.sandwich_state = _label("Choose the SP-13 .inp and .unv in section 1, then read the sources.")
        self.sandwich_state.setObjectName("sandwichState")
        inner.addWidget(self.sandwich_state)
        self.sandwich_block = _label("", "warnings")
        self.sandwich_block.setObjectName("sandwichBlocked")
        self.sandwich_block.setVisible(False)
        inner.addWidget(self.sandwich_block)
        self.sandwich_body = QWidget()
        body = QVBoxLayout(self.sandwich_body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        self.sandwich_boxes = {}
        for key, title in (("sw_identity", "Selected files and their identity"),
                           ("sw_fe", "FE baseline frequencies and verified face sensitivities")):
            body.addWidget(_label(title, "sectionTitle"))
            box = QVBoxLayout()
            body.addLayout(box)
            self.sandwich_boxes[key] = box
        body.addWidget(_label("Measured records and the correspondence", "sectionTitle"))
        self.sandwich_warning = _label(stc.CORRESPONDENCE_WARNING, "warnings")
        self.sandwich_warning.setObjectName("sandwichCorrespondenceWarning")
        body.addWidget(self.sandwich_warning)
        body.addWidget(_label(rm.SANDWICH_HYPOTHESIS_NOTE, "hint"))
        self.sandwich_hypothesis = _Choice("sandwichHypothesis", rm.SANDWICH_HYPOTHESES, "Correspondence")
        self.sandwich_hypothesis.changed.connect(self._sandwich_changed)
        body.addWidget(self.sandwich_hypothesis)
        self.sandwich_declared = QLineEdit()
        self.sandwich_declared.setObjectName("sandwichDeclared")
        self.sandwich_declared.setPlaceholderText("declared list, record:FE mode, e.g. 1:7, 2:9, 3:8, 4:10")
        self.sandwich_declared.textChanged.connect(lambda _t: self._sandwich_changed())
        body.addWidget(self.sandwich_declared)
        self.sandwich_declared_note = _label("", "error")
        self.sandwich_declared_note.setVisible(False)
        body.addWidget(self.sandwich_declared_note)
        body.addWidget(_label(rm.SANDWICH_ROLE_NOTE, "hint"))
        self.sandwich_records_box = QVBoxLayout()
        body.addLayout(self.sandwich_records_box)
        row = QHBoxLayout()
        self.sandwich_run_button = Button(rm.SANDWICH_CALCULATE)
        self.sandwich_run_button.setObjectName("sandwichCalculate")
        self.sandwich_run_button.setMinimumHeight(36)
        self.sandwich_run_button.clicked.connect(lambda: self.run_sandwich())
        row.addWidget(self.sandwich_run_button)
        row.addStretch(1)
        body.addLayout(row)
        self.sandwich_message = _label("", "error")
        self.sandwich_message.setObjectName("sandwichMessage")
        self.sandwich_message.setVisible(False)
        body.addWidget(self.sandwich_message)
        self.sandwich_result_body = QWidget()
        result = QVBoxLayout(self.sandwich_result_body)
        result.setContentsMargins(0, 0, 0, 0)
        result.setSpacing(8)
        result.addWidget(_label("Exploratory result", "sectionTitle"))
        self.sandwich_status = _label("", "warnings")
        self.sandwich_status.setObjectName("sandwichStatus")
        result.addWidget(self.sandwich_status)
        for key, title in (("sw_candidate", "Face material trial values (E1 = E2 and G12 only)"),
                           ("sw_frequencies", "Measured, FE baseline and predicted frequencies"),
                           ("sw_diagnostics", "Rank, conditioning and other stated correspondences")):
            caption = _label(title, "sectionTitle")
            result.addWidget(caption)
            box = QVBoxLayout()
            result.addLayout(box)
            self.sandwich_boxes[key] = box
            self.sandwich_boxes[key + "_caption"] = caption
        self.sandwich_warnings = _label("", "hint")
        self.sandwich_warnings.setObjectName("sandwichWarnings")
        result.addWidget(self.sandwich_warnings)
        row = QHBoxLayout()
        self.sandwich_export_button = Button(rm.SANDWICH_EXPORT)
        self.sandwich_export_button.setObjectName("sandwichExport")
        self.sandwich_export_button.clicked.connect(lambda: self.export_sandwich())
        row.addWidget(self.sandwich_export_button)
        row.addStretch(1)
        result.addLayout(row)
        self.sandwich_export_note = _label("", "hint")
        self.sandwich_export_note.setObjectName("sandwichExportNote")
        result.addWidget(self.sandwich_export_note)
        self.sandwich_result_body.setVisible(False)
        body.addWidget(self.sandwich_result_body)
        self.sandwich_body.setVisible(False)
        inner.addWidget(self.sandwich_body)
        return self.sandwich_card

    def _build_setup(self) -> QFrame:
        card, inner = _card()
        self.setup_title = _label("2. Frequencies and settings", "cardTitle")
        inner.addWidget(self.setup_title)
        inner.addWidget(_label("FIT: fitted. HOLDOUT: predicted only. EXCLUDED: not used. Records are compared by rank: a "
                               "frequency hypothesis, not mode identity.", "hint"))
        self.records_box = QVBoxLayout()
        inner.addLayout(self.records_box)
        self.correspondence_note = _label("", "error")  # ABM-AUD-1: why the correspondence shown above cannot be fitted
        self.correspondence_note.setVisible(False)
        inner.addWidget(self.correspondence_note)
        self.parameterization = QComboBox()
        self.parameterization.setObjectName("tuningParameterization")
        for text in rm.FORMS:  # MATERIAL-ESTIMATION-NU-GUI-01: the third form estimates nu12 (orthotropic plate only)
            self.parameterization.addItem(text, text)
        self.parameterization.setToolTip(FORMS_TEXT)
        self.declared = QLineEdit()
        self.declared.setObjectName("tuningDeclared")
        self.declared.setPlaceholderText("optional, e.g. 3:4, 4:3 (record:rank)")
        self.search = QLineEdit("10")
        self.search.setObjectName("tuningSearch")
        self.search.setToolTip("Range: the data-scaled start divided and multiplied by this factor; E1 and E2 share one range. The INP values do not "
                               "set the start or the bounds.")
        self.degree = QLineEdit("14")
        self.parameterization.currentIndexChanged.connect(lambda _i: self._settings_changed())
        self.parameterization.currentIndexChanged.connect(lambda _i: self._apply_nu_form())
        for field in (self.declared, self.search, self.degree):
            field.textChanged.connect(lambda _t: self._settings_changed())
        self.declared.setToolTip("Record:rank pairs you declare, for records whose Ritz rank is not their order among "
                                 "the used records. Nothing is paired by the program.")
        self.degree.setToolTip("Polynomial degree of the Kirchhoff-Ritz basis, a whole number from 4 to 24.")
        self._orthotropic_setup, self._isotropic_setup = [], []  # WINDOWS-PREVIEW-02: shown for one sample type only

        def pair(layout, caption, widget, orthotropic=False, width=None):
            row = QHBoxLayout()
            label = _label(caption)
            label.setMinimumWidth(150)
            row.addWidget(label)
            if width:
                widget.setMaximumWidth(width)
            row.addWidget(widget, 1)
            layout.addLayout(row)
            if orthotropic:
                self._orthotropic_setup += [label, widget]

        # MANUAL-USER-UX-01: the declared ranks, then the confirmation of the correspondence, right under the table
        pair(inner, "Declared ranks", self.declared)
        self.correspondence_hint = Details(rm.CORRESPONDENCE_HINT, "How records and ranks correspond", "Hide")
        inner.addWidget(self.correspondence_hint)
        self.fix_area = QWidget()  # the confirmation of the plate routes (the plate form puts it here when it is built)
        self.fix_area.setObjectName("tuningFixArea")
        fix = QVBoxLayout(self.fix_area)
        fix.setContentsMargins(0, 0, 0, 0)
        fix.setSpacing(6)
        self.fix_area.setVisible(False)
        inner.addWidget(self.fix_area)
        self.go_review = QPushButton(GO_REVIEW)  # WORKSPACE-UX-02: the optional shape review is on Diagnostics
        self.go_review.setObjectName("detailsToggle")
        self.go_review.setToolTip(TAB_TIPS[DIAGNOSTICS_TAB])
        self.go_review.clicked.connect(lambda: self.show_tab(DIAGNOSTICS_TAB))
        self.go_review.setVisible(False)
        inner.addWidget(self.go_review, 0, Qt.AlignmentFlag.AlignLeft)
        pair(inner, "Fitted inputs", self.parameterization, orthotropic=True)
        forms = Details(FORMS_TEXT, "About the fitted inputs", "Hide")
        inner.addWidget(forms)
        self._orthotropic_setup.append(forms)
        self.numeric_fold = Fold("Numerical settings (optional): Ritz basis degree, search range",
                                 name="Numerical settings")
        self._orthotropic_folds = {}  # the open state of the orthotropic parts while the isotropic type is shown
        pair(self.numeric_fold.inner, "Ritz basis degree", self.degree, width=120)
        pair(self.numeric_fold.inner, "Search range (× data-scaled start)", self.search, orthotropic=True, width=120)
        # MATERIAL-ESTIMATION-NU-GUI-01: the branch-tracking reference of the estimated-nu12 form (numerical values,
        # shown with that form only)
        self.nu_reference = QLineEdit(f"{rm.NU_REFERENCE_NU:g}")
        self.nu_reference.setObjectName("nuReference")
        self.nu_ratio = QLineEdit(f"{rm.NU_REFERENCE_RATIO:g}")
        self.nu_ratio.setObjectName("nuReferenceRatio")
        self.nu_sd = QLineEdit()
        self.nu_sd.setObjectName("nuFrequencySd")
        self.nu_sd.setPlaceholderText("empty: none declared")
        self._nu_setup = []
        for caption, field in ((rm.NU_REFERENCE_CAPTION, self.nu_reference), (rm.NU_RATIO_CAPTION, self.nu_ratio),
                               (rm.NU_SD_CAPTION, self.nu_sd)):
            field.setToolTip(rm.NU_REFERENCE_TEXT)
            field.textChanged.connect(lambda _t: self._settings_changed())
            before = self.numeric_fold.inner.count()
            pair(self.numeric_fold.inner, caption, field, width=120)
            row = self.numeric_fold.inner.itemAt(before).layout()
            self._nu_setup += [row.itemAt(0).widget(), field]
        self.nu_reference_note = Details(rm.NU_REFERENCE_TEXT, "About the branch-tracking reference", "Hide")
        self.numeric_fold.inner.addWidget(self.nu_reference_note)
        self._nu_setup.append(self.nu_reference_note)
        inner.addWidget(self.numeric_fold)
        self.nu_form_note = _label(rm.NU_FORM_NOTE, "hint")
        self.nu_form_note.setObjectName("nuFormNote")
        inner.addWidget(self.nu_form_note)
        self._nu_setup.append(self.nu_form_note)
        self.inp_fixed_note = _label(rm.SPECIMEN_INP_NOTE, "hint")
        inner.addWidget(self.inp_fixed_note)
        self._build_isotropic_controls(inner)
        row = QHBoxLayout()
        self.run_button = Button("Run tuning")
        self.run_button.setObjectName("primary")
        self.run_button.setMinimumHeight(36)
        self.run_button.clicked.connect(lambda: self.run())
        self.cancel_button = Button("Cancel")
        self.cancel_button.setMinimumHeight(36)
        self.cancel_button.clicked.connect(lambda: self.cancel())
        row.addWidget(self.run_button)
        row.addWidget(self.iso_run_button)
        row.addWidget(self.cancel_button)
        self._orthotropic_setup.append(self.run_button)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.progress.setVisible(False)
        row.addWidget(self.progress, 1)
        inner.addLayout(row)
        self.state = _label(TWO_FILES)  # WORKSPACE-UX-02: above the tabs, in view on each of them
        self.state.setObjectName("tuningState")
        self._part("setup", "top").addWidget(self.state)
        self.message = _label("", "error")
        self.message.setVisible(False)
        self._part("setup", "top").addWidget(self.message)
        return card

    def _build_results(self) -> QFrame:
        self.results_card = Linked()  # WORKSPACE-UX-02: its diagnostic part is on Diagnostics, shown with it
        self.results_card.setObjectName("card")
        inner = QVBoxLayout(self.results_card)
        inner.setContentsMargins(16, 12, 16, 12)
        inner.setSpacing(8)
        self.results_diag = QWidget()
        self.results_diag.setObjectName("tuningResultDiagnostics")
        diag = QVBoxLayout(self.results_diag)
        diag.setContentsMargins(0, 0, 0, 0)
        diag.setSpacing(8)
        self.way_buttons: dict = {}
        self._way_timer = QTimer(self)
        self._way_timer.setSingleShot(True)
        self._way_timer.timeout.connect(self._show_way)
        self.diagnostics_ways = self._build_ways(("estimates", "report"), "diagnostics", {"estimates": "Back to the estimates"})
        diag.addWidget(self.diagnostics_ways)
        self._part("results", DIAGNOSTICS_TAB).addWidget(self.results_diag)
        self.results_card.linked.append(self.results_diag)
        inner.addWidget(_label("3. Result", "cardTitle"))
        self.saved_note = _label("", "warnings")
        self.saved_note.setVisible(False)
        inner.addWidget(self.saved_note)
        self.results_ways = self._build_ways([key for key, _caption, _tip in rm.SECTIONS], "results")
        inner.addWidget(self.results_ways)
        # MANUAL-USER-UX-01: the statements a verdict rests on are one part. For an INP result it is open at the top, as
        # before; for a plate result it is closed under the overview (see _place_verdict).
        self.verdict_fold = Fold(VERDICT_FOLD, name="Result: why this verdict")
        self.verdict_top, self.verdict_bottom = QVBoxLayout(), QVBoxLayout()
        inner.addLayout(self.verdict_top)
        self.verdict_top.addWidget(self.verdict_fold)
        verdict = self.verdict_fold.inner
        # ABM-AUD-1: three separate statements, each on its own line: the optimizer, the spectral fit, physical validity
        self.status = _label("", "badge")
        verdict.addWidget(self.status)
        self.quality = _label("", "badge")
        verdict.addWidget(self.quality)
        self.validity = _label("", "badge")
        self.validity.setProperty("state", "blocked")
        verdict.addWidget(self.validity)
        self.reasons = _label("", "warnings")
        verdict.addWidget(self.reasons)
        self.registered_results = self._build_registered_results()  # ABM-AUD-5: shown for a registered result only
        inner.addWidget(self.registered_results)
        self.result_warnings = _label("", "warnings")  # a warning of the fit stays in view when its part is closed
        self.result_warnings.setObjectName("tuningResultWarnings")
        self.result_warnings.setVisible(False)
        inner.addWidget(self.result_warnings)
        self.mirror_note = _label(MIRROR_TEXT, "hint")
        self.mirror_note.setVisible(False)
        inner.addWidget(self.mirror_note)
        self.inp_notes = [_label(rm.SURROGATE_NOTE, "hint"), _label(KINDS_TEXT, "hint")]  # they speak of the INP route
        for note in self.inp_notes:
            inner.addWidget(note)
        self.accuracy = _label("", "warnings")
        inner.addWidget(self.accuracy)
        self.estimate_box, self.axis_box = QVBoxLayout(), QVBoxLayout()
        self.estimate_title = _label("Numerical research estimates", "sectionTitle")
        inner.addWidget(self.estimate_title)
        self.estimate_note = _label(rm.DIAGNOSTIC_ESTIMATE_NOTE, "warnings")
        self.estimate_note.setVisible(False)
        inner.addWidget(self.estimate_note)
        inner.addLayout(self.estimate_box)
        inner.addLayout(self.axis_box)
        inner.addWidget(self._build_bending())
        self.specimen_title = _label(rm.SPECIMEN_TITLE, "sectionTitle")  # MAT-5: with specimen inputs only
        self.specimen_title.setVisible(False)
        inner.addWidget(self.specimen_title)
        self.specimen_result_box = QVBoxLayout()
        inner.addLayout(self.specimen_result_box)
        inner.addWidget(self._build_spread())
        self.candidate_title = _label(rm.CANDIDATE_TITLE, "sectionTitle")
        inner.addWidget(self.candidate_title)
        self.candidate_none = _label("", "hint")
        inner.addWidget(self.candidate_none)
        self.candidate_box = QVBoxLayout()
        inner.addLayout(self.candidate_box)
        # MATERIAL-ESTIMATION-NU-GUI-01: a refused fit keeps its numerical candidates in view, apart and never as constants
        self.rejected_title = _label(rm.REJECTED_TITLE, "sectionTitle")
        self.rejected_title.setObjectName("tuningRejectedTitle")
        self.rejected_note = _label(rm.REJECTED_NOTE, "warnings")
        self.rejected_note.setObjectName("tuningRejectedNote")
        self.rejected_box = QVBoxLayout()
        for widget in (self.rejected_title, self.rejected_note):
            widget.setVisible(False)
            inner.addWidget(widget)
        inner.addLayout(self.rejected_box)
        self.report_area = QWidget()  # MAT-6: the overview and the report of an INP-route result
        self.report_area.setObjectName("tuningReport")
        report = QVBoxLayout(self.report_area)
        report.setContentsMargins(0, 0, 0, 0)
        report.setSpacing(8)
        report.addWidget(_label(rm.REPORT_TITLE, "sectionTitle"))
        self.overview_fold = Fold(rm.OVERVIEW_FOLD, True, "Result overview")
        self.overview_fold.setVisible(False)
        self.overview_frame: Optional[QFrame] = None
        report.addWidget(self.overview_fold)
        self.report_fold = Fold(rm.REPORT_FOLD, name="Scientific report: full text")
        self.report_view = QPlainTextEdit()
        self.report_view.setObjectName("tuningReportText")
        self.report_view.setAccessibleName("Scientific report text")
        self.report_view.setReadOnly(True)
        self.report_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.report_view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.report_view.setFixedHeight(460)
        self.report_fold.inner.addWidget(self.report_view)
        self.report_fold.toggle.toggled.connect(lambda _on: self._show_report())
        report.addWidget(self.report_fold)
        self.report_area.setVisible(False)
        inner.addWidget(self.report_area)
        row = _WrapRow()  # three wide buttons; F1: beside the estimates, not at the end of the page
        self.export_button = Button("Export proposal (JSON)...")
        self.export_button.setObjectName("tuningExport")
        self.export_button.clicked.connect(lambda: self.export())
        row.addWidget(self.export_button)
        self.summary_button = Button("Export readable summary (.txt)...")  # ABM-AUD-6: a registered result only
        self.summary_button.setObjectName("tuningExportSummary")
        self.summary_button.clicked.connect(lambda: self.export_summary())
        row.addWidget(self.summary_button)
        self.abaqus_button = Button(rm.ABAQUS_EXPORT)  # ABM-RITZ-EXPORT-1: every candidate, for a manual run
        self.abaqus_button.setObjectName("tuningExportAbaqus")
        self.abaqus_button.clicked.connect(lambda: self.export_abaqus())
        row.addWidget(self.abaqus_button)
        inner.addLayout(row)
        self.abaqus_note = _label("", "hint")
        self.abaqus_note.setObjectName("tuningExportAbaqusNote")
        inner.addWidget(self.abaqus_note)
        self.export_note = _label("", "hint")
        inner.addWidget(self.export_note)
        self.report_ways = self._build_ways(("estimates", "diagnostics"), "report", {"estimates": "Back to the estimates"})
        inner.addWidget(self.report_ways)
        self.plot = Picture("tuningPlot")  # WINDOWS-PREVIEW-03: never cut in a narrower window
        inner.addWidget(self.plot)
        self.plot_reference = WrapCheck(rm.REFERENCE_SHOW)  # MANUAL-USER-UX-01: the fitted errors alone by default
        self.plot_reference.setObjectName("tuningPlotReference")
        self.plot_reference.setVisible(False)
        self.plot_reference.toggled.connect(lambda _on: self._draw_error_plot())
        inner.addWidget(self.plot_reference)
        self.result_boxes = {}
        # WINDOWS-PREVIEW-03-F1: the frequency residuals (drawing and table) stay in view; every other table of the fit
        # is one press away, in a part that opens with a click. No table is removed.
        self.fit_fold = Fold("Fit details: spectral fit quality, fitted correspondence, measured / assumed / fitted quantities",
                             name="Result: fit details")
        self.diagnostics_fold = Fold("Diagnostics: lowest record, fixed inputs, minima, convergence, sensitivity, surrogate",
                                     name="Result diagnostics")
        folded = {"fit_quality": self.fit_fold, "correspondence": self.fit_fold, "quantities": self.fit_fold}
        for key, title in (("frequencies", "Frequencies: FIT and HOLDOUT"),
                           ("fit_quality", "Spectral fit quality (separate from the optimizer status)"),
                           ("correspondence", "Frequency correspondence that was fitted (a hypothesis, not mode identity)"),
                           ("quantities", "What is measured, assumed, fitted and fixed"),
                           ("first_mode", "Dependence on the lowest experimental record (it stays in the fit)"),
                           ("assumptions", "What the fixed inputs carry: factor on the estimated moduli"),
                           ("minima", "Minima reached from the starts"),
                           ("diagnostics", "Convergence, rank and coupling"),
                           ("sensitivity", "Sensitivity d ln f / d ln p (FIT rows, at the fitted point)"),
                           ("surrogate", "Surrogate check: Ritz against the stored Abaqus frequencies at the INP values")):
            target = inner if key == "frequencies" else folded.get(key, self.diagnostics_fold).inner
            target.addWidget(_label(title, "sectionTitle"))
            box = QVBoxLayout()
            target.addLayout(box)
            self.result_boxes[key] = box
        inner = diag  # WORKSPACE-UX-02: what the result rests on, on Diagnostics
        inner.addLayout(self.verdict_bottom)
        inner.addWidget(self.registered_details)  # the plate's own folded tables and their notes
        inner.addWidget(self.fit_fold)
        inner.addWidget(self.diagnostics_fold)
        inner.addWidget(_label("4. Stability: leave one FIT record out", "sectionTitle"))
        inner.addWidget(Details(rm.STABILITY_NOTE, "What the stability check does", "Hide"))
        row = QHBoxLayout()
        self.stability_button = Button("Check stability")
        self.stability_button.setObjectName("tuningStability")
        self.stability_button.setMinimumHeight(32)
        self.stability_button.clicked.connect(lambda: self.run_stability())
        row.addWidget(self.stability_button)
        row.addStretch(1)
        inner.addLayout(row)
        self.stability_statement = _label("", "warnings")
        self.stability_statement.setVisible(False)
        inner.addWidget(self.stability_statement)
        self.stability_boxes = {}
        for key, title in (("stability_assessment", "The 10 % objective: three separate questions"),
                           ("stability_loo", "Refits without one FIT record (changes against the full-data estimates)"),
                           ("stability_control", "Which records control each estimate"),
                           ("stability_influence", "Local influence d ln p / d ln f_exp (from the full fit's sensitivity matrix)"),
                           ("stability_fixed", "Exact dependence on the assumed thickness and density")):
            caption = _label(title, "sectionTitle")
            caption.setVisible(False)
            inner.addWidget(caption)
            box = QVBoxLayout()
            inner.addLayout(box)
            self.stability_boxes[key] = (caption, box)
        self.influence_note = _label("", "hint")
        self.influence_note.setVisible(False)
        for label in (self.reasons, self.result_warnings, self.accuracy, self.spread_note, self.bending_note,
                      self.stability_statement, self.influence_note):  # words of a saved file are never read as rich text
            label.setTextFormat(Qt.TextFormat.PlainText)
        self.stability_boxes["stability_influence"][1].addWidget(self.influence_note)
        self.results_card.setVisible(False)
        return self.results_card

    # ---------------------------------------------------------------------------------------------- ABM-AUD-5

    def _build_registered(self) -> QFrame:
        """The registered route: the modal set of the Analyze comparison, the declared plate and the shape review."""
        card, inner = _card()
        inner.addWidget(_label(rm.REGISTERED_TITLE, "cardTitle"))
        inner.addWidget(Details(rm.REGISTERED_INTRO, "About this route", "Hide"))
        row = QHBoxLayout()
        self.use_registered_button = Button("Use the comparison shown on Analyze")
        self.use_registered_button.setObjectName("tuningUseRegistered")
        self.use_registered_button.clicked.connect(lambda: self.use_registered())
        row.addWidget(self.use_registered_button)
        row.addStretch(1)
        inner.addLayout(row)
        self.registered_state = _label(rm.REGISTERED_NONE, "hint")
        self.registered_state.setObjectName("tuningRegisteredState")
        inner.addWidget(self.registered_state)
        self.registered_identity_box = QVBoxLayout()
        inner.addLayout(self.registered_identity_box)
        self.registered_form = Linked()  # filled by _build_registered_form when a registered set is first taken
        self.reg_fields, self.reg_categories, self.reg_axes, self.review_boxes = {}, {}, {}, {}
        self._fe_only: list = []  # the form's widgets that speak of the FE frame, the shape review or a material axis
        self.registered_form_box = inner
        inner.addWidget(self.registered_form)
        self.registered_form.setVisible(False)
        return card

    def _build_standalone(self) -> QFrame:
        """PLATE-DIRECT-ESTIMATION-01: the standalone plate route: one modal file and an entered plate, no FE model."""
        card, inner = _card()
        self.standalone_title = _label(rm.STANDALONE_TITLE, "cardTitle")
        inner.addWidget(self.standalone_title)
        self.standalone_intro = Details(rm.STANDALONE_INTRO, "About this estimate and its limits", "Hide")
        inner.addWidget(self.standalone_intro)
        self.iso_view = rm.ISO_VIEW_QUICK  # THIN-PLATE-QUICK-ESTIMATION-01: what the isotropic sample type opens with
        self.iso_view_choice = _Choice("isoView", rm.ISO_VIEW_CHOICES, "Isotropic plate workflow", checked=self.iso_view,
                                       wrap=True)
        for button in self.iso_view_choice.buttons:  # the chosen option is drawn in a heavier font: room for it
            button.setMinimumWidth(button.sizeHint().width() + 18)
        self.iso_view_choice.changed.connect(lambda: self.set_isotropic_view(self.iso_view_choice.value()))
        inner.addWidget(self.iso_view_choice)
        self.plate_field = QLineEdit()
        self.plate_field.setObjectName("tuningPlateFile")
        self.plate_field.setAccessibleName("Standalone plate: modal file")
        self.plate_field.setReadOnly(True)
        self.plate_field.setPlaceholderText("not chosen")
        self.plate_field.setMinimumWidth(80)
        inner.addWidget(self.plate_field)
        row = _WrapRow()  # two wide buttons: the second goes below the first on a narrow page
        self.plate_button = Button(rm.STANDALONE_CHOOSE)
        self.plate_button.setObjectName("tuningChoosePlateFile")
        self.plate_button.clicked.connect(lambda: self.choose_plate_file())
        row.addWidget(self.plate_button)
        self.iso_open_button = Button("Open isotropic result...")  # ISOTROPIC-PLATE-ESTIMATION-01
        self.iso_open_button.setObjectName("isoOpen")
        self.iso_open_button.clicked.connect(lambda: self.open_isotropic_result())
        row.addWidget(self.iso_open_button)
        self.plate_open_button = Button("Open result...")  # the saved result of an orthotropic plate
        self.plate_open_button.setObjectName("tuningOpenPlateResult")
        self.plate_open_button.clicked.connect(lambda: self.open_result())
        row.addWidget(self.plate_open_button)
        inner.addLayout(row)
        self.standalone_state = _label(rm.STANDALONE_NONE, "hint")
        self.standalone_state.setObjectName("tuningStandaloneState")
        inner.addWidget(self.standalone_state)
        self.set_choice = ScrollSafeCombo()  # ABM-PLATE-H-01: several curve-fitted sets in one file
        self.set_choice.setObjectName("tuningFittedSet")
        self.set_choice.setAccessibleName("Curve-fitted set of the modal file")
        self.set_choice.setVisible(False)
        self.set_choice.activated.connect(lambda index: self.choose_plate_file(self.plate_path, index))
        inner.addWidget(self.set_choice)
        self.repeated_note = _label("", "hint")
        self.repeated_note.setObjectName("tuningRepeatedRecords")
        self.repeated_note.setVisible(False)
        inner.addWidget(self.repeated_note)
        self.standalone_identity_fold = Fold("Modal file details", name="Standalone plate: modal file details")
        self.standalone_identity_box = self.standalone_identity_fold.inner
        self.standalone_identity_fold.setVisible(False)
        inner.addWidget(self.standalone_identity_fold)
        inner.addWidget(self._build_quick())
        self.standalone_form_box = inner  # the plate form is moved here while the standalone route is in use
        return card

    # ------------------------------------------------------------------ THIN-PLATE-QUICK-ESTIMATION-01: the quick form

    def _build_quick(self) -> QWidget:
        """The quick form of the isotropic plate: four measured values, one confirmation, the proposed ranks and roles
        with their confirmation, and one Calculate. It starts the same estimation as the detailed workflow."""
        self.quick_area = QWidget()  # WORKSPACE-UX-02: the plate part (Setup); the modes and Calculate are on Frequencies
        box = QVBoxLayout(self.quick_area)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        box.addWidget(_label("Plate", "sectionTitle"))
        grid = QGridLayout()
        self.quick_fields = {}
        for index, (key, caption) in enumerate(rm.QUICK_FIELDS):
            grid.addWidget(_label(caption), index // 2, 2 * (index % 2))
            field = QLineEdit()
            field.setObjectName(f"quick_{key}")
            field.setAccessibleName(caption)
            field.setMinimumWidth(70)
            field.setMaximumWidth(160)
            field.textChanged.connect(lambda _t: self._quick_changed(values=True))
            grid.addWidget(field, index // 2, 2 * (index % 2) + 1)
            self.quick_fields[key] = field
        for column in (0, 2):
            grid.setColumnMinimumWidth(column, 110)  # the captions wrap and never ask for a width of their own
        grid.setColumnStretch(4, 1)
        box.addLayout(grid)
        self.quick_statement = _label(rm.QUICK_STATEMENT)
        self.quick_statement.setObjectName("quickStatement")
        box.addWidget(self.quick_statement)
        self.quick_confirm = WrapCheck(rm.QUICK_CONFIRM)  # never ticked by the program
        self.quick_confirm.setObjectName("quickConfirm")
        self.quick_confirm.toggled.connect(lambda _on: self._refresh())
        box.addWidget(self.quick_confirm)
        box.addWidget(Details(rm.QUICK_CONFIRM_TEXT, "What this confirmation states", "Hide"))
        self.quick_advanced = Fold("Advanced settings", name="Quick estimation: advanced settings")
        advanced = QGridLayout()
        self.quick_nu, self.quick_degree = QLineEdit(f"{rm.QUICK_REFERENCE_NU:g}"), QLineEdit(str(rm.QUICK_DEGREE))
        for column, (field, name, caption) in enumerate(((self.quick_nu, "quickReferenceNu", "Reference nu (numerical)"),
                                                         (self.quick_degree, "quickDegree", "Ritz basis degree"))):
            advanced.addWidget(_label(caption), 0, 2 * column)
            field.setObjectName(name)
            field.setAccessibleName(caption)
            field.setMinimumWidth(60)
            field.setMaximumWidth(100)
            field.textChanged.connect(lambda _t: self._quick_changed())
            advanced.addWidget(field, 0, 2 * column + 1)
            advanced.setColumnMinimumWidth(2 * column, 130)
        advanced.setColumnStretch(4, 1)
        self.quick_advanced.inner.addLayout(advanced)
        self.quick_advanced.inner.addWidget(_label(rm.QUICK_ADVANCED_TEXT, "hint"))
        box.addWidget(self.quick_advanced)
        self.quick_modes = QWidget()  # shown once a modal file was read
        modes = QVBoxLayout(self.quick_modes)
        modes.setContentsMargins(0, 0, 0, 0)
        modes.setSpacing(8)
        modes.addWidget(_label("Modes: ranks and roles", "sectionTitle"))
        self.quick_rank_note = _label(rm.QUICK_RANK_NOTE, "warnings")
        self.quick_rank_note.setObjectName("quickRankNote")
        modes.addWidget(self.quick_rank_note)
        modes.addWidget(Details(rm.QUICK_RANK_TEXT, "How ranks and roles are used", "Hide"))
        self.quick_records_box = QVBoxLayout()
        modes.addLayout(self.quick_records_box)
        self.quick_fixed = WrapCheck(rm.QUICK_FIX)  # never ticked by the program
        self.quick_fixed.setObjectName("quickFixed")
        self.quick_fixed.toggled.connect(lambda _on: self._refresh())
        modes.addWidget(self.quick_fixed)
        self.quick_modes.setVisible(False)
        self.quick_run_area = QWidget()
        self.quick_run_area.setObjectName("quickRunArea")
        box = QVBoxLayout(self.quick_run_area)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        self._part("quick", FREQUENCIES_TAB).addWidget(self.quick_run_area)
        box.addWidget(self.quick_modes)
        self.quick_rank_fields, self.quick_role_combos = {}, {}
        row = QHBoxLayout()
        self.quick_run_button = Button(rm.QUICK_RUN)
        self.quick_run_button.setObjectName("quickCalculate")
        self.quick_run_button.setProperty("kind", "primary")
        self.quick_run_button.setMinimumHeight(36)
        self.quick_run_button.clicked.connect(lambda: self.run_quick())
        row.addWidget(self.quick_run_button)
        self.quick_cancel_button = Button("Cancel")
        self.quick_cancel_button.setObjectName("quickCancel")
        self.quick_cancel_button.setMinimumHeight(36)
        self.quick_cancel_button.clicked.connect(lambda: self.cancel())
        row.addWidget(self.quick_cancel_button)
        self.quick_progress = QProgressBar()
        self.quick_progress.setRange(0, 0)
        self.quick_progress.setTextVisible(False)
        self.quick_progress.setFixedHeight(10)
        self.quick_progress.setVisible(False)
        row.addWidget(self.quick_progress, 1)
        box.addLayout(row)
        self.quick_state = _label("")
        self.quick_state.setObjectName("quickState")
        self._part("quick", "top").addWidget(self.quick_state)
        self.quick_message = _label("", "error")
        self.quick_message.setObjectName("quickMessage")
        self.quick_message.setVisible(False)
        self._part("quick", "top").addWidget(self.quick_message)
        return self.quick_area

    def set_isotropic_view(self, name: str) -> None:
        """Quick estimation or the detailed workflow of the isotropic plate. Only what is shown changes; a value entered
        in one form is carried to an empty field of the other, and nothing is started."""
        if name not in dict(rm.ISO_VIEW_CHOICES):
            raise ValueError(f"Unknown isotropic workflow: {name}")
        self.iso_view = name
        if self.iso_view_choice.value() != name:
            self.iso_view_choice.set_value(name)
        self._apply_workflow()
        self._refresh()

    def quick_shown(self) -> bool:
        return self.workflow == rm.WORKFLOW_ISOTROPIC and self.iso_view == rm.ISO_VIEW_QUICK

    def _carry_plate_entries(self) -> None:
        """The four plate values, from the form that has them to an empty field of the form that is shown."""
        if not self.reg_fields or self.workflow != rm.WORKFLOW_ISOTROPIC:
            return
        self._carrying = True  # the same value in the other form is not an edit: a shown result stays
        try:
            for key, field in self.quick_fields.items():
                source, target = (self.reg_fields[key], field) if self.quick_shown() else (field, self.reg_fields[key])
                if source.text().strip() and not target.text().strip():
                    target.setText(source.text())
        finally:
            self._carrying = False

    def set_quick(self, **values) -> None:
        """Fill the quick form (tests and checks): ``length``, ``width``, ``thickness``, ``mass``, ``reference_nu``,
        ``degree``, ``ranks`` {record: rank}, ``roles`` {record: role}, ``confirmed``, ``fixed``."""
        for key, field in self.quick_fields.items():
            if key in values:
                field.setText(values[key] if isinstance(values[key], str) else f"{values[key]:g}")
        for key, field in (("reference_nu", self.quick_nu), ("degree", self.quick_degree)):
            if key in values:
                field.setText(str(values[key]))
        for record, rank in values.get("ranks", {}).items():
            self.quick_rank_fields[record].setText(str(rank))
        for record, role in values.get("roles", {}).items():
            self.quick_role_combos[record].setCurrentIndex(ROLES.index(role))
        if "confirmed" in values:
            self.quick_confirm.setChecked(bool(values["confirmed"]))
        if "fixed" in values:
            self.quick_fixed.setChecked(bool(values["fixed"]))

    def quick_rows(self) -> dict:
        """{record: (rank text, role)} as the table shows it now."""
        return {record: (self.quick_rank_fields[record].text(), combo.currentData())
                for record, combo in self.quick_role_combos.items()}

    def _show_quick_records(self) -> None:
        """The records of the standalone plate's file as rows of the quick table. The ranks are the frequency order of
        the full set and the roles the page's usual proposal: a hypothesis the user confirms or corrects. No record is
        excluded by the program."""
        old = self._tables.pop("quick_records", None)
        if old is not None:
            old.hide()  # never a stray window
            old.setParent(None)
            old.deleteLater()
        self.quick_rank_fields, self.quick_role_combos = {}, {}
        for check in (self.quick_confirm, self.quick_fixed):  # a confirmation never outlives the file it was made for
            check.blockSignals(True)
            check.setChecked(False)
            check.blockSignals(False)
        records = self.registered.records if self.standalone and self.registered is not None else ()
        self.quick_modes.setVisible(bool(records))
        if not records:
            return
        table = QFrame()
        table.setObjectName("entryGrid")
        grid = QGridLayout(table)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(10)  # the table stays inside a 900 px window with any font
        grid.setVerticalSpacing(4)
        for column, (text, width) in enumerate((("Record", 50), ("Frequency (Hz)", 95), ("Plate mode rank", 95), ("Role", 0))):
            grid.addWidget(_label(text, "gridHead"), 0, column)
            grid.setColumnMinimumWidth(column, width)
        grid.setColumnStretch(4, 1)
        proposed, holdout = rft.default_ranks(records), set(rm.default_holdout(records))
        for row, (record, hz) in enumerate(records, start=1):
            grid.addWidget(_label(str(record)), row, 0)
            grid.addWidget(_label(f"{hz:.4f}"), row, 1)
            rank = QLineEdit(str(proposed[record]))
            rank.setObjectName(f"quickRank_{record}")
            rank.setAccessibleName(f"Record {record}: plate mode rank")
            rank.setMaximumWidth(80)
            rank.textChanged.connect(lambda _t: self._quick_changed(correspondence=True))
            grid.addWidget(rank, row, 2)
            combo = _RoleChooser(record, "quickRole")
            combo.setCurrentIndex(ROLES.index(rft.HOLDOUT if record in holdout else rft.FIT))
            combo.currentIndexChanged.connect(lambda _i: self._quick_changed(correspondence=True))  # after the proposal
            grid.addWidget(combo, row, 3)
            self.quick_rank_fields[record], self.quick_role_combos[record] = rank, combo
        self._tables["quick_records"] = table
        self.quick_records_box.addWidget(table)

    def _quick_changed(self, values: bool = False, correspondence: bool = False) -> None:
        """An entry of the quick form was edited. The confirmation that covered it is withdrawn (it was given for other
        entries), and a live result of other entries is cleared at once."""
        for changed, check in ((values, self.quick_confirm), (correspondence, self.quick_fixed)):
            if changed and check.isChecked():
                check.blockSignals(True)
                check.setChecked(False)
                check.blockSignals(False)
        self._stale_isotropic()

    def run_quick(self) -> bool:
        """The isotropic estimation of the quick form, in the background: nu estimated on the service's profile, no
        point document, the ranks and roles of the table. Every refusal is said; nothing is completed or assumed."""
        if not self.standalone or self.registered is None or self._active is not None:
            return False
        self._enter(rm.WORKFLOW_ISOTROPIC)
        plate, problems = rm.quick_plate({key: field.text() for key, field in self.quick_fields.items()}, self.quick_nu.text())
        degree = rm.quick_degree(self.quick_degree.text())
        if degree is None:
            problems = [*problems, "The Ritz basis degree (Advanced settings) must be a whole number between 4 and 24."]
        if problems:
            self._say("Not calculated: " + " ".join(problems))
            return False
        if not self.quick_confirm.isChecked():
            self._say("Not calculated: confirm the statement about the measured values and the plate model first (the "
                      "check box below the four values).")
            return False
        pset = self.registered
        try:
            observations = rm.quick_observations(pset.records, self.quick_rows())
            sip.check_request(pset, plate, observations, sip.NU_ESTIMATED, plate.nu12, degree)
        except (ValueError, KeyError) as error:
            self._say(f"Not calculated: {error}")
            return False
        if not self.quick_fixed.isChecked():
            self._say("Not calculated: the ranks and roles of the table are a proposal until you confirm them. Check or "
                      "correct them and tick the confirmation; a calculation never starts on a correspondence nobody "
                      "confirmed.")
            return False
        self._say("")
        self._clear_isotropic()
        self._run_profile = None  # the quick form is for one uniform thickness
        self.state.setText("Checking the source file and solving the profile over nu...")
        return self._start("isotropic", lambda cancel, solved: rm.run_isotropic(
            pset, plate, observations, sip.NU_ESTIMATED, plate.nu12, degree, None, None, cancel, solved))

    def _mirror_state(self) -> None:
        """The quick form shows the page's state line (the card that holds it is not shown with the quick form)."""
        text = self.state.text()
        if text in (TWO_FILES, ONE_FILE):  # nothing was read yet
            text = rm.QUICK_STATE_NONE
        elif text.startswith("Modal file read."):
            text = rm.QUICK_STATE_READ
        self.quick_state.setText(text)

    def _build_isotropic_card(self) -> QFrame:
        """WINDOWS-PREVIEW-02: the isotropic result has a card of its own, below the records and settings."""
        card, inner = _card()
        self.iso_card_title = _label("3. Result: isotropic plate", "cardTitle")
        inner.addWidget(self.iso_card_title)
        inner.addWidget(self._build_isotropic_results())
        self.iso_card = card
        card.setVisible(False)
        return card

    def _build_registered_form(self) -> None:
        """The form of the registered route, built once, when it is first needed: a window that never takes a registered
        set carries none of its widgets (every window of the program holds this page)."""
        if self.reg_fields:
            return
        form = QVBoxLayout(self.registered_form)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        form.addWidget(_label("Plate: measured and fixed inputs", "sectionTitle"))
        self.category_note = Details(rm.CATEGORY_NOTE, "About the categories", "Hide")
        form.addWidget(self.category_note)
        grid = QGridLayout()
        grid.setColumnMinimumWidth(0, 130)  # the captions wrap and never ask for a width of their own
        grid.setColumnStretch(3, 1)
        self.reg_marks = {}  # MANUAL-USER-UX-01: what is missing or invalid, said beside the value after a refusal
        for line, (key, caption) in enumerate(rm.PLATE_FIELDS):
            grid.addWidget(_label(caption), line, 0)
            field = QLineEdit()
            field.setObjectName(f"reg_{key}")
            field.setAccessibleName(caption)
            field.setMinimumWidth(70)
            field.setMaximumWidth(160)
            field.textChanged.connect(lambda _t: self._registered_changed())
            field.textEdited.connect(lambda _t, k=key: self._unmark(k))
            grid.addWidget(field, line, 1)
            choice = _Choice(f"regCategory_{key}", rm.CATEGORY_CHOICES, caption)
            choice.changed.connect(self._registered_changed)
            choice.changed.connect(lambda k=key: self._unmark(k))
            grid.addWidget(choice, line, 2)
            mark = _label("", "error")
            mark.setObjectName(f"regMark_{key}")
            mark.setVisible(False)
            grid.addWidget(mark, line, 3)
            self.reg_fields[key], self.reg_categories[key], self.reg_marks[key] = field, choice, mark
        form.addLayout(grid)
        self.value_kinds = _label(rm.VALUE_KINDS_TEXT, "hint")  # WORKSPACE-UX-02: what each kind of value means
        self.value_kinds.setObjectName("tuningValueKinds")
        form.addWidget(self.value_kinds)
        form.addWidget(_label(rm.SOURCE_KIND_CAPTION))
        self.reg_source_kind = _Choice("regSourceKind", rm.SOURCE_KINDS, "Where these values come from", wrap=True)
        self.reg_source_kind.changed.connect(self._registered_changed)
        self.reg_source_kind.changed.connect(lambda: self._unmark("source"))
        form.addWidget(self.reg_source_kind)
        self._line(form, "source", rm.SOURCE_CAPTION)
        self.reg_fields["source"].setPlaceholderText(rm.SOURCE_PLACEHOLDER)
        self.reg_fields["source"].textEdited.connect(lambda _t: self._unmark("source"))
        self.reg_marks["source"] = _label("", "error")
        self.reg_marks["source"].setObjectName("regMark_source")
        self.reg_marks["source"].setVisible(False)
        form.addWidget(self.reg_marks["source"])
        self._orthotropic_form = []  # WINDOWS-PREVIEW-02: the parts of the form an isotropic estimate does not use
        self.ranges_fold = Fold(rm.RANGES_TITLE, name="Stated input ranges")
        self._orthotropic_form.append(self.ranges_fold)
        outer, form = form, self.ranges_fold.inner
        outer.addWidget(self.ranges_fold)
        form.addWidget(_label(rm.RANGES_NOTE, "hint"))
        self.standalone_ranges_note = _label(rm.STANDALONE_RANGES_NOTE, "hint")
        form.addWidget(self.standalone_ranges_note)
        ranges = QGridLayout()
        ranges.setColumnMinimumWidth(0, 130)
        ranges.setColumnStretch(3, 1)
        ranges.addWidget(_label("lowest"), 0, 1)
        ranges.addWidget(_label("highest"), 0, 2)
        for line, (key, caption) in enumerate(rm.PLATE_FIELDS, start=1):
            ranges.addWidget(_label(caption), line, 0)
            for column, end in enumerate(("low", "high"), start=1):
                field = QLineEdit()
                field.setObjectName(f"reg_{end}_{key}")
                field.setAccessibleName(f"{caption}: {'lowest' if end == 'low' else 'highest'} value")
                field.setPlaceholderText("not stated")
                field.setMinimumWidth(70)
                field.setMaximumWidth(160)
                field.textChanged.connect(lambda _t: self._ranges_changed())
                ranges.addWidget(field, line, column)
                self.reg_ranges[f"{end}_{key}"] = field
        form.addLayout(ranges)
        self.ranges_check = _label("", "warnings")
        self.ranges_check.setObjectName("tuningRangesCheck")
        self.ranges_check.setVisible(False)
        form.addWidget(self.ranges_check)
        form = outer
        self._line(form, "suspension", "Support note, optional (the model is free on all edges)")
        form.removeWidget(self.ranges_fold)  # MANUAL-USER-UX-01: the optional ranges come after the inputs they qualify
        form.addWidget(self.ranges_fold)

        def fe_only(widget):
            self._fe_only.append(widget)
            return widget

        self.thickness_fold = Fold("Thickness distribution (optional)", name="Measured thickness distribution")
        self.thickness_fold.inner.addWidget(ThicknessEditor(self))
        form.addWidget(self.thickness_fold)
        form.addWidget(fe_only(_label("Position in the registered FE frame", "sectionTitle")))
        axes = QGridLayout()
        axes.setColumnMinimumWidth(0, 200)
        axes.setColumnStretch(2, 1)
        for line, (key, caption) in enumerate((("length_axis", "Length a runs along FE axis"),
                                               ("width_axis", "Width b runs along FE axis"))):
            axes.addWidget(fe_only(_label(caption)), line, 0)
            choice = _Choice(f"reg_{key}", rm.AXIS_CHOICES, caption)
            choice.changed.connect(self._registered_changed)
            axes.addWidget(fe_only(choice), line, 1)
            self.reg_axes[key] = choice
        form.addLayout(axes)
        row = QHBoxLayout()
        self.take_fe_button = Button("Take length and width from the FE model")
        self.take_fe_button.setObjectName("regTakeFe")
        self.take_fe_button.clicked.connect(lambda: self.take_fe_dimensions())
        row.addWidget(fe_only(self.take_fe_button))
        row.addStretch(1)
        form.addLayout(row)
        self.reg_linked = WrapCheck(rm.LINK_CHECK)
        self.reg_linked.setObjectName("regLinked")
        self.reg_linked.toggled.connect(lambda _on: self._registered_changed())
        form.addWidget(fe_only(self.reg_linked))
        form.addWidget(fe_only(Details(rm.LINK_TEXT, "What this statement means", "Hide")))
        form.addWidget(fe_only(_label("Material axis 1 (needed only to name E1 and E2)", "sectionTitle")))
        self.reg_material_axis = _Choice("regMaterialAxis", rm.MATERIAL_AXIS_CHOICES, "Material axis 1", checked="")
        self.reg_material_axis.changed.connect(self._registered_changed)
        form.addWidget(fe_only(self.reg_material_axis))
        self._line(form, "axis_evidence", "Evidence of that direction (for example the layup record)", fe_only)
        self.reference_fold = Fold(rm.REFERENCE_FOLD, name="Reference constants")
        self.reference_area = QWidget()
        self._orthotropic_form.append(self.reference_fold)
        outer, form = form, QVBoxLayout(self.reference_area)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        outer.addWidget(self.reference_fold)
        self.reference_fold.inner.addWidget(self.reference_area)
        self.reference_note = Details(rm.REFERENCE_NOTE, "About the reference constants", "Hide")
        form.addWidget(self.reference_note)
        reference = QGridLayout()
        self.reference_captions = {}
        for column, key in enumerate(("E1", "E2", "G12")):
            self.reference_captions[key] = _label(f"Reference {key} (MPa)")
            reference.addWidget(self.reference_captions[key], 0, column)  # F1: the caption above its field
            field = QLineEdit()
            field.setObjectName(f"reg_{key}")
            field.setAccessibleName(f"Reference {key} (MPa)")
            field.setMinimumWidth(70)
            field.textChanged.connect(lambda _t: self._registered_changed())
            field.textEdited.connect(lambda _t, k=key: self._unmark(k))
            reference.addWidget(field, 1, column)
            reference.setColumnStretch(column, 1)
            reference.setColumnMinimumWidth(column, 110)  # a wrapping caption asks for no width of its own
            self.reg_fields[key] = field
        form.addLayout(reference)
        self.reg_marks["reference"] = _label("", "error")
        self.reg_marks["reference"].setObjectName("regMark_reference")
        self.reg_marks["reference"].setVisible(False)
        form.addWidget(self.reg_marks["reference"])
        form = outer
        self.registered_check = _label("", "warnings")
        self.registered_check.setObjectName("tuningRegisteredCheck")
        form.addWidget(self.registered_check)
        self.mapping_fold = Fold(rm.MAPPING_FOLD, name="Measurement points for a shape check")
        # WORKSPACE-UX-02: the optional shape check (point document, review, branch tracking) is on Diagnostics, where
        # it can be done before a calculation; it is shown and hidden with the form
        self.review_part = QWidget()
        self.review_part.setObjectName("tuningShapeReviewPart")
        review = QVBoxLayout(self.review_part)
        review.setContentsMargins(0, 0, 0, 0)
        review.setSpacing(8)
        self._part("review", DIAGNOSTICS_TAB).addWidget(self.review_part)
        self.registered_form.linked.append(self.review_part)
        self.review_part.setVisible(not self.registered_form.isHidden())
        form = review
        form.addWidget(self.mapping_fold)
        self._build_mapping(self.mapping_fold.inner)
        self._standalone_only.append(self.mapping_fold)
        self.review_area = QWidget()  # the shape review and what follows from it: not used by an isotropic estimate
        self._orthotropic_form.append(self.review_area)
        outer, form = form, QVBoxLayout(self.review_area)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        outer.addWidget(self.review_area)
        form.addWidget(_label("Shape review", "sectionTitle"))
        row = QHBoxLayout()
        self.review_button = Button("Review Ritz shapes")
        self.review_button.setObjectName("regReview")
        self.review_button.setMinimumHeight(32)
        self.review_button.clicked.connect(lambda: self.review_shapes())
        row.addWidget(self.review_button)
        row.addStretch(1)
        form.addLayout(row)
        self.review_note = _label(rm.RANK_ONLY_NOTE, "hint")
        self.review_note.setObjectName("tuningReviewNote")
        form.addWidget(self.review_note)
        for key, title in (("reg_frame", "How the Ritz rectangle is tied to the registered frame"),
                           ("reg_mac", "Shape review: MAC of the records against the Ritz modes"),
                           ("plate_shape_records", rm.SHAPE_RECORD_TITLE),
                           ("plate_shape_ambiguous", rm.SHAPE_AMBIGUOUS_TITLE),
                           ("plate_shape_groups", rm.SHAPE_GROUP_TITLE),
                           ("reg_correspondence", "The correspondence of section 2 against the reviewed shapes"),
                           ("reg_groups", "Close Ritz modes: individual and group agreement, kept apart")):
            caption = _label(title, "sectionTitle")
            caption.setVisible(False)
            form.addWidget(caption)
            box = QVBoxLayout()
            form.addLayout(box)
            self.review_boxes[key] = (caption, box)
            if key == "reg_mac":
                self.review_mac_plot = self._picture_label("tuningReviewMacPlot")
                form.addWidget(self.review_mac_plot)
                self._build_shape_view(form)
        self.review_summary = _label("", "warnings")
        self.review_summary.setObjectName("tuningReviewSummary")
        self.review_summary.setVisible(False)
        form.addWidget(self.review_summary)
        self.shape_limits = _label("", "warnings")
        self.shape_limits.setObjectName("tuningShapeLimits")
        self.shape_limits.setVisible(False)
        form.addWidget(self.shape_limits)
        row = QHBoxLayout()
        self.shape_export_button = Button("Export shape review...")
        self.shape_export_button.setObjectName("tuningExportShapeReview")
        self.shape_export_button.clicked.connect(lambda: self.export_shape_review())
        self.shape_export_button.setVisible(False)
        row.addWidget(self.shape_export_button)
        row.addStretch(1)
        form.addLayout(row)
        self.shape_export_note = _label("", "hint")
        self.shape_export_note.setObjectName("tuningShapeExportNote")
        self.shape_export_note.setVisible(False)
        form.addWidget(self.shape_export_note)
        self.track_check = WrapCheck(rm.TRACK_CHECK)  # PLATE-DIRECT-TRACKED-FIT-01; never ticked by the program
        self.track_check.setObjectName("tuningTrackBranches")
        self.track_check.toggled.connect(lambda _on: self._track_toggled())
        self.track_note = Details(rm.TRACK_TEXT, "What this statement means", "Hide")
        for widget in (self.track_check, self.track_note):
            self._standalone_only.append(widget)
            form.addWidget(widget)
        form = self.fix_area.layout()  # MANUAL-USER-UX-01: right under the table of records and ranks it confirms
        form.addWidget(_label("Correspondence", "sectionTitle"))
        self.reg_fixed = WrapCheck(rm.FIX_CHECK)
        self.reg_fixed.setObjectName("regFixed")
        self.reg_fixed.toggled.connect(lambda on: self._fix_toggled(on))
        self.reg_fixed.toggled.connect(lambda _on: self._unmark("fixed"))
        form.addWidget(self.reg_fixed)
        self.reg_marks["fixed"] = _label("", "error")
        self.reg_marks["fixed"].setObjectName("regMark_fixed")
        self.reg_marks["fixed"].setVisible(False)
        form.addWidget(self.reg_marks["fixed"])
        form.addWidget(Details(rm.FIX_TEXT, "What this statement means", "Hide"))
        for area in self._orthotropic_form:
            area.setVisible(self.workflow != rm.WORKFLOW_ISOTROPIC)

    # ------------------------------------------------------------------ ISOTROPIC-PLATE-ESTIMATION-01: the isotropic option

    def _build_isotropic_controls(self, form) -> None:
        """The isotropic option of the standalone plate form: how nu is treated and the button. It uses the plate, the
        roles and the ranks entered above; nothing here is chosen by the program."""
        title = _label("Poisson ratio: " + rm.ISO_TITLE.split(": ", 1)[-1], "sectionTitle")
        self.iso_mode = _Choice("isoNuMode", rm.ISO_MODE_CHOICES, "How nu is treated", wrap=True)
        self.iso_mode.changed.connect(self._stale_isotropic)
        self.iso_mode.setToolTip("Declared and held: the nu entered with the plate is used as it is. Estimated on a profile: "
                                 "nu is looked for over the whole admissible range, and the nu entered with the plate is only "
                                 "the reference at which the ranks name the Ritz modes.")
        self.iso_run_button = Button(rm.ISO_RUN)
        self.iso_run_button.setObjectName("isoRun")
        self.iso_run_button.setProperty("kind", "primary")
        self.iso_run_button.setMinimumHeight(36)
        self.iso_run_button.clicked.connect(lambda: self.run_isotropic())
        for widget in (title, self.iso_mode):
            form.addWidget(widget)
        self._isotropic_setup += [title, self.iso_mode, self.iso_run_button]

    def _build_isotropic_results(self) -> QWidget:
        """The result of the isotropic option, below the form in the standalone card; also for a saved result."""
        self.iso_block: Optional[dict] = None
        self.iso_saved_path: Optional[str] = None
        self.iso_plot_data = b""
        self.iso_results = Linked()  # WORKSPACE-UX-02: its statements and diagnostics are on Diagnostics, shown with it
        inner = QVBoxLayout(self.iso_results)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        self.iso_state = _label("", "hint")
        self.iso_state.setObjectName("isoState")
        inner.addWidget(self.iso_state)
        self.iso_presentation = StatusLine("isoPresentation")
        self.iso_presentation.setProperty("state", "blocked")
        inner.addWidget(self.iso_presentation)
        self.iso_tiles = self._tile_row("isoTiles")
        inner.addWidget(self.iso_tiles)
        self.iso_frequency_plot = self._picture_label("isoFrequencyPlot")
        self.iso_frequency_plot_data = b""
        self.iso_fold = Fold("Diagnostics: quantities table, profile table, shape tracking, dimensional sensitivity",
                             name="Isotropic plate: diagnostics")
        # MANUAL-USER-UX-01: verdict, quantities, FIT / HOLDOUT errors, drawing and export first; the minima over nu stay
        # in view (competing solutions are part of the result); statements, reasons and codes open with a click
        self.iso_verdict_fold = Fold(VERDICT_FOLD, name="Isotropic plate: why this verdict")
        self.iso_detail_label = self._detail_label("isoPresentationDetail", self.iso_presentation)
        self.iso_verdict_fold.inner.addWidget(self.iso_detail_label)
        folded = {"iso_statements": self.iso_verdict_fold, "iso_quantities": self.iso_fold, "iso_mac": self.iso_fold,
                  "iso_profile": self.iso_fold, "iso_sensitivity": self.iso_fold}
        self.iso_titles, self.iso_boxes = {}, {}
        self.iso_export_button = Button("Export isotropic result...")
        self.iso_export_button.setObjectName("isoExport")
        self.iso_export_button.clicked.connect(lambda: self.export_isotropic())
        inner.addWidget(self.iso_frequency_plot)
        for key, title in (("iso_frequencies", "Frequencies: FIT and HOLDOUT against the isotropic Ritz plate"),
                           ("iso_minima", "Minima of the profile over nu: competing and boundary solutions are listed"),
                           ("iso_statements", "Separate statements (none implies another)"),
                           ("iso_quantities", "Isotropic plate: quantities (no unique nu unless the FIT records resolve it)"),
                           ("iso_mac", rm.MAC_CHANGE_TITLE),
                           ("iso_profile", "Profile over nu (thinned; the exported file holds every point)"),
                           ("iso_sensitivity", "Dimensional sensitivity (nu held)")):
            target = folded[key].inner if key in folded else inner
            caption = _label(title, "sectionTitle")
            target.addWidget(caption)
            self.iso_titles[key] = caption
            self.iso_boxes[key] = QVBoxLayout()
            target.addLayout(self.iso_boxes[key])
            if key == "iso_frequencies":
                row = QHBoxLayout()
                row.addWidget(self.iso_export_button)
                row.addStretch(1)
                inner.addLayout(row)
            if key == "iso_minima":
                self.iso_plot = Picture("isoProfilePlot")  # WINDOWS-PREVIEW-03: never cut in a narrower window
                inner.addWidget(self.iso_plot)
        self.iso_diag = QWidget()
        self.iso_diag.setObjectName("isoDiagnostics")
        diag = QVBoxLayout(self.iso_diag)
        diag.setContentsMargins(0, 0, 0, 0)
        diag.setSpacing(8)
        diag.addWidget(self.iso_verdict_fold)
        diag.addWidget(self.iso_fold)
        self._part("isotropic", DIAGNOSTICS_TAB).addWidget(self.iso_diag)
        self.iso_results.linked.append(self.iso_diag)
        self.iso_notes = _label("", "hint")
        self.iso_notes.setObjectName("isoNotes")
        inner.addWidget(self.iso_notes)
        self.iso_export_note = _label("", "hint")
        self.iso_export_note.setObjectName("isoExportNote")
        inner.addWidget(self.iso_export_note)
        self.iso_results.setVisible(False)
        return self.iso_results

    def _clear_isotropic(self) -> None:
        self._clear_thickness()
        self.iso_block, self.iso_saved_path, self.iso_plot_data = None, None, b""
        for key in self.iso_titles:
            self._table(key, None, (), (), 0)
        self.iso_plot.clear()
        self.iso_export_note.setText("")
        self.iso_results.setVisible(False)
        self.iso_card.setVisible(False)
        self._set_tiles(self.iso_tiles, ())
        self.iso_frequency_plot.setVisible(False)
        self.iso_frequency_plot_data = b""
        self._show_no_result()


    def _stale_isotropic(self) -> None:
        """An entry the isotropic result rests on was edited: a live result of other entries is cleared at once."""
        if getattr(self, "_carrying", False):  # THIN-PLATE-QUICK-ESTIMATION-01: a value carried between the two forms
            return
        if self.iso_block is not None and self.iso_saved_path is None and self._active != "isotropic":
            self._clear_isotropic()
        self._refresh()

    def _points_edited(self) -> None:
        """The measurement points or a statement about them changed: an isotropic result that was checked against shapes
        rested on them. One of frequencies only is kept when the page compares shapes on its own."""
        self._outdate_shapes()
        if not self.keep_result_with_points or (self.iso_block or {}).get("shapes") is not None:
            self._stale_isotropic()

    def _outdate_shapes(self) -> None:
        """The shape part of a live comparison rested on other measurement points: it is taken away, the rest stays."""
        part, found = self._comparison
        if found is not None and found["display"] is not None and part is self._compared_part() and not (
                self.saved_path or self.nu_saved_path or self.iso_saved_path):
            self._comparison = (part, spe.without_shapes(found, "The stated positions of the measurement points changed after "
                                                                "the comparison. Compare the shapes again."))

    def run_isotropic(self) -> bool:
        """The isotropic estimation of what is entered, in the background, after the user fixed the correspondence and
        confirmed. Every refusal is said, and nothing of another route is used in its place."""
        if not self.standalone or self.registered is None or self._active is not None:
            return False
        self._enter(rm.WORKFLOW_ISOTROPIC)
        plate, problems = self._plate()
        if problems:
            self._say("Not estimated: " + " ".join(problems))
            self._mark_problems(problems)
            return False
        mode = self.iso_mode.value()
        if not mode:
            self._say("Not estimated: state whether nu is declared and held, or estimated on a profile.")
            return False
        degree = self._degree()
        if degree is None:
            self._say("Not estimated: the Ritz basis degree must be a whole number between 4 and 24.")
            return False
        try:
            observations = self.build_request().observations
            sip.check_request(self.registered, plate, observations, mode, plate.nu12, degree)
            mapping = self.mapping
            statement = self.mapping_statement() if mapping is not None else None
            if mapping is not None:
                spe.check_review(self.registered, mapping, statement, sip.isotropic_plate(plate, plate.nu12))
        except (ValueError, KeyError) as error:
            self._say(f"Not estimated: {error}" + (" (Remove the point-coordinate document to estimate from frequencies "
                                                    "only.)" if self.mapping is not None and "State" in str(error) else ""))
            return False
        if not self.reg_fixed.isChecked() or self._fixed_signature != self._correspondence_signature():
            self._unfix()
            self._say("Not estimated: the record -> Ritz rank correspondence is not fixed. Tick the fixing statement; an "
                      "estimation never starts on a correspondence nobody fixed.")
            self._mark_problems((), fixed=False)
            return False
        pset = self.registered
        text = rm.isotropic_confirmation_text(pset, plate, observations, mode, degree, mapping is not None) + self._thickness_text(plate)
        if not self._ask_confirm("Run one isotropic estimation", text):
            self._say("")
            self.state.setText("Not started: the calculation was not confirmed.")
            return False
        self._say("")
        self._clear_isotropic()
        self._note_profile(plate)
        self._run_plate = plate
        if self.thickness.method == ts.COMPARE:
            return self._start_study(ts.ISOTROPIC_FORM, plate, SimpleNamespace(observations=observations, degree=degree),
                                     lambda p, r, cancel, told: sip.run_estimation(
                                         pset, p, r.observations, mode, p.nu12, r.degree, mapping, statement, cancel, told), mapping,
                                     statement)
        self.state.setText("Checking the source files and solving the profile over nu...")
        return self._start("isotropic", lambda cancel, solved: rm.run_isotropic(pset, plate, observations, mode, plate.nu12,
                                                                                degree, mapping, statement, cancel, solved))

    def _show_isotropic(self, block: dict) -> None:
        self.iso_block = block
        self.iso_results.setVisible(True)
        self.iso_card.setVisible(True)
        self._set_tiles(self.iso_tiles, rm.isotropic_tiles(block))
        self.iso_frequency_plot_data = self._picture(self.iso_frequency_plot, lambda w, h, s: rm.frequency_plot(
            block["rows"], "the isotropic Ritz plate", w, h, s), 280)
        self.iso_presentation.setText(rm.isotropic_presentation_text(block))
        self.iso_presentation.setProperty("state", "blocked")
        tables = {"iso_quantities": (rm.ISO_QUANTITY_HEADERS, rm.isotropic_quantity_rows(block), 3),
                  "iso_minima": (rm.ISO_MINIMA_HEADERS, rm.isotropic_minima_rows(block), 7),
                  "iso_frequencies": (rm.ISO_FREQUENCY_HEADERS, rm.isotropic_frequency_rows(block), 7),
                  "iso_profile": (rm.ISO_PROFILE_HEADERS, rm.isotropic_profile_rows(block)
                                  if block["nu_mode"] == sip.NU_ESTIMATED else (), 5),
                  "iso_sensitivity": (rm.ISO_SENSITIVITY_HEADERS, rm.isotropic_sensitivity_rows(block), 4),
                  "iso_statements": (("Statement", "Verdict", "Basis"), tuple(tuple(r) for r in block["statements"]), 2),
                  "iso_mac": (rm.MAC_CHANGE_HEADERS, rm.mac_change_rows(block["shapes"]) if block.get("shapes") else (), 10)}
        for key, caption in self.iso_titles.items():
            headers, rows, stretch = tables[key]
            caption.setVisible(bool(rows))
            self._table(key, self.iso_boxes[key], headers, rows, stretch)
        self.iso_notes.setText(rm.isotropic_notes_text(block))
        width = max(400, self.iso_plot.width() or 900)
        ratio = self.devicePixelRatioF()
        self.iso_plot_data = rm.isotropic_profile_plot(block, width, 340, ratio) or b""
        pixmap = QPixmap()
        if self.iso_plot_data and pixmap.loadFromData(self.iso_plot_data, "PNG"):
            pixmap.setDevicePixelRatio(ratio)
            self.iso_plot.setPixmap(pixmap)
            self.iso_plot.setFixedHeight(340)
        else:
            self.iso_plot.clear()
            self.iso_plot.setFixedHeight(0)
        self._show_no_result()
        self.show_tab(RESULTS_TAB)  # WORKSPACE-UX-02: a completed or opened result is shown


    def _thickness_extras(self) -> dict:
        return rm.thickness_extras(self.shown_profile, self._run_entered, self.mode_counts, self.basis_checks)

    def export_isotropic(self, path: Optional[str] = None) -> bool:
        if self.thickness_study is not None:
            return self.export_thickness(path)
        if self.iso_block is None or self.iso_saved_path is not None or self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_save_isotropic("isotropic_plate_estimate.json")
        if not path:
            return False
        files = self._write_safely(path, rft.JSON_SUFFIX, True, self._say,
                                   lambda *target: rm.write_isotropic(
                                       self.iso_block, *target, comparison=self._comparison_to_save(self.iso_block),
                                       extras=self._thickness_extras()))
        if files is None:
            return False
        written, text = files
        self.iso_export_note.setText(f"Exported: {written} and {text.name}")
        self._keep(UNSAVED_ISOTROPIC)
        return True

    def open_isotropic_result(self, path: Optional[str] = None) -> bool:
        """Show a saved isotropic estimation. Only that file is read; its status is computed again from its profile."""
        if self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_open_isotropic(str(Path(self.iso_saved_path).parent)
                                                                      if self.iso_saved_path else "")
        if not path:
            return False
        if rm.is_thickness_study(path):
            return self.open_thickness_study(path)
        self._enter(rm.WORKFLOW_ISOTROPIC)
        try:
            block = rm.open_isotropic(path)
            comparison = rm.saved_comparison(rft.read_export(path), block)
            (profile, counts), basis = rm.saved_extras(path, block), rm.saved_basis(path)
        except rft.TuningRefused as error:
            self._say(f"Not opened: {error}")
            return False
        self._say("")
        self._clear_isotropic()
        self._show_isotropic(block)
        self._comparison = (block, comparison)
        self.iso_saved_path = str(path)
        self.shown_profile, self.mode_counts, self.basis_checks = profile, counts, basis
        self._show_thickness()
        self.iso_state.setText(f"Saved isotropic result opened: {Path(path).name}. Its profile is shown as saved; the "
                               "resolution of nu and the status were computed again. No calculation was run.")
        self._refresh()
        return True

    def _dialog_save_isotropic(self, start: str) -> str:
        path, _f = QFileDialog.getSaveFileName(self, "Export isotropic result", start, rm.ISO_FILTER, options=ASKED_LATER)
        return path

    def _dialog_open_isotropic(self, start: str) -> str:
        path, _f = QFileDialog.getOpenFileName(self, "Open isotropic result", start, rm.ISO_FILTER)
        return path

    # ---------------------------------------------------------------------------------------------- MATERIAL-ESTIMATION-NU-GUI-01
    # The estimated-nu12 form of the orthotropic plate: the service ``orthotropic_nu_profile`` in the page's worker, its
    # result on Results (compact) and Diagnostics (everything it rests on), saved and reopened with its strict document.

    def _build_nu_card(self) -> QFrame:
        self.nu_block: Optional[dict] = None
        self.nu_source: Optional[dict] = None
        self.nu_saved_path: Optional[str] = None
        self.nu_plot_data = b""
        self._nu_signature = self._nu_run_signature = self._nu_run_source = None
        self._ask_save_nu = self._dialog_save_nu
        card, inner = _card()
        self.nu_card = card
        inner.addWidget(_label(rm.NU_TITLE, "cardTitle"))
        self.nu_results = Linked()  # its diagnostic part is on Diagnostics and is shown with it
        box = QVBoxLayout(self.nu_results)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        inner.addWidget(self.nu_results)
        self.nu_saved_note = _label("", "warnings")
        self.nu_saved_note.setObjectName("nuSavedNote")
        self.nu_saved_note.setVisible(False)
        box.addWidget(self.nu_saved_note)
        self.nu_state = _label("", "hint")
        self.nu_state.setObjectName("nuState")
        box.addWidget(self.nu_state)
        self.nu_presentation = StatusLine("nuPresentation")
        self.nu_presentation.setProperty("state", "blocked")
        box.addWidget(self.nu_presentation)
        self.nu_tiles = self._tile_row("nuTiles")
        box.addWidget(self.nu_tiles)
        self.nu_counts = _label("", "hint")
        self.nu_counts.setObjectName("nuCounts")
        box.addWidget(self.nu_counts)
        row = QHBoxLayout()
        self.nu_export_button = Button("Export result (JSON and readable .txt)...")
        self.nu_export_button.setObjectName("nuExport")
        self.nu_export_button.clicked.connect(lambda: self.export_nu())
        row.addWidget(self.nu_export_button)
        row.addStretch(1)
        box.addLayout(row)
        self.nu_export_note = _label("", "hint")
        self.nu_export_note.setObjectName("nuExportNote")
        box.addWidget(self.nu_export_note)
        self.nu_plot = Picture("nuProfilePlot")
        box.addWidget(self.nu_plot)
        self.nu_titles, self.nu_boxes = {}, {}
        for key, title in (("nu_quantities", "Quantities: bending stiffnesses first; constants only when nu12 is resolved"),
                           ("nu_frequencies", "Frequencies: FIT and HOLDOUT against the Ritz plate at the best point"),
                           ("nu_sensitivity", "Input sensitivity at the best point (d / d ln input)")):
            caption = _label(title, "sectionTitle")
            box.addWidget(caption)
            self.nu_titles[key] = caption
            self.nu_boxes[key] = QVBoxLayout()
            box.addLayout(self.nu_boxes[key])
        self.nu_diag = QWidget()
        self.nu_diag.setObjectName("nuDiagnostics")
        diag = QVBoxLayout(self.nu_diag)
        diag.setContentsMargins(0, 0, 0, 0)
        diag.setSpacing(8)
        diag.addWidget(_label("Estimated nu12: what the result rests on", "cardTitle"))
        self.nu_verdict_fold = Fold(VERDICT_FOLD, name="Estimated nu12: why this verdict")
        self.nu_detail_label = self._detail_label("nuPresentationDetail", self.nu_presentation)
        self.nu_verdict_fold.inner.addWidget(self.nu_detail_label)
        diag.addWidget(self.nu_verdict_fold)
        self.nu_fold = Fold("Ranges and intervals, minima, rejected candidates, frequency influence, branch tracking, "
                            "parameter kinds, numerical policies", expanded=True, name="Estimated nu12: diagnostics")
        diag.addWidget(self.nu_fold)
        for key, title, target in (
                ("nu_statements", "Separate statements (none implies another)", self.nu_verdict_fold.inner),
                ("nu_intervals", "Diagnostic range and conditional statistical intervals (kept apart)", self.nu_fold.inner),
                ("nu_minima", "Admissible minima of the profile (competing ones are listed; none is chosen)",
                 self.nu_fold.inner),
                ("nu_rejected", "Rejected numerical candidates: minima at inadmissible points (not evidence, never "
                                "chosen)", self.nu_fold.inner),
                ("nu_influence", "Frequency influence d p / d ln f of each FIT record (linearized)", self.nu_fold.inner),
                ("nu_tracking", "Search grid, branch tracking and convergence", self.nu_fold.inner),
                ("nu_kinds", "What each number is: reference, inputs, assumptions, prior, estimate", self.nu_fold.inner),
                ("nu_policies", "Numerical policies: provisional research policies, not accepted thresholds",
                 self.nu_fold.inner)):
            caption = _label(title, "sectionTitle")
            target.addWidget(caption)
            self.nu_titles[key] = caption
            self.nu_boxes[key] = QVBoxLayout()
            target.addLayout(self.nu_boxes[key])
        self._part("results", DIAGNOSTICS_TAB).addWidget(self.nu_diag)
        self.nu_results.linked.append(self.nu_diag)
        self.nu_results.setVisible(False)
        card.setVisible(False)
        return card

    def nu_form(self) -> bool:
        return self.parameterization.currentData() == rm.NU_FORM

    def _apply_nu_form(self) -> None:
        """Show the settings of the estimated-nu12 form with it; the plate's nu12 is not an input then."""
        nu = self.nu_form() and self.workflow != rm.WORKFLOW_ISOTROPIC
        for widget in self._nu_setup:
            widget.setVisible(nu)
        fields, categories = getattr(self, "reg_fields", {}), getattr(self, "reg_categories", {})
        if "nu12" in fields:
            off = nu and self.workflow == rm.WORKFLOW_ORTHOTROPIC
            fields["nu12"].setEnabled(not off)
            fields["nu12"].setToolTip(rm.NU_FORM_NOTE if off else "")
            if "nu12" in categories:
                categories["nu12"].setEnabled(not off)
        if hasattr(self, "run_button"):
            self._refresh()

    def _nu_plate(self) -> tuple:
        categories = {key: choice.value() for key, choice in self.reg_categories.items()}
        return self._with_thickness(*rm.nu_plate(self._plate_texts(), categories, {}))

    def _nu_inputs(self) -> tuple:
        """What an estimated-nu12 result rests on, as entered now: a result of other inputs is never shown as theirs."""
        texts = self._plate_texts() if getattr(self, "reg_fields", None) else {}
        categories = getattr(self, "reg_categories", {})
        return (self.parameterization.currentData(), tuple(sorted(self.roles().items())), self.declared.text().strip(),
                self.degree.text().strip(), self.nu_reference.text().strip(), self.nu_ratio.text().strip(),
                self.nu_sd.text().strip(),
                tuple((key, str(texts.get(key, "")).strip()) for key in ("length", "width", "thickness", "mass", "source")),
                tuple((key, categories[key].value()) for key in ("length", "width", "thickness", "mass") if key in categories),
                None if self.registered is None else str(getattr(self.registered, "source", {}).get("experimental_sha256")))

    def _stale_nu(self) -> None:
        """An input of a live estimated-nu12 result was edited: the result is cleared at once."""
        if (getattr(self, "nu_block", None) is not None and self.nu_saved_path is None and self._active != "nu_profile"
                and self._nu_signature != self._nu_inputs()):
            self._clear_nu()
            self.state.setText(rm.STALE_TEXT)

    def _clear_nu(self) -> None:
        if not hasattr(self, "nu_card"):
            return
        self.nu_block = self.nu_source = self.nu_saved_path = None
        self._nu_signature = None
        self.nu_plot_data = b""
        for key in self.nu_titles:
            self._table(key, None, (), (), 0)
        self._set_tiles(self.nu_tiles, ())
        self.nu_plot.clear()
        self.nu_plot.setFixedHeight(0)
        for label in (self.nu_state, self.nu_counts, self.nu_export_note, self.nu_saved_note):
            label.setText("")
        self.nu_saved_note.setVisible(False)
        self.nu_presentation.setText("")
        self.nu_results.setVisible(False)
        self.nu_card.setVisible(False)
        self._show_no_result()

    def run_nu(self) -> bool:
        """The estimated-nu12 form of what is entered, in the background, after the user fixed the correspondence and
        confirmed. Every refusal is said; nothing of another form is run in its place."""
        if self._active is not None:
            return False
        if not (self.standalone and self.registered is not None):
            self._say("Not started: the estimated-nu12 form is for an orthotropic plate without an FE model. Choose the "
                      "plate's modal file (Orthotropic plate), or choose a fixed-nu12 form.")
            return False
        self._enter(rm.WORKFLOW_ORTHOTROPIC)
        plate, problems = self._nu_plate()
        if problems:
            self._say("Not started: " + " ".join(problems))
            self._mark_problems(problems)
            return False
        references, problems = rm.nu_references(self.nu_reference.text(), self.nu_ratio.text(), self.nu_sd.text())
        if problems:
            self._say("Not started: " + " ".join(problems) + " (Numerical settings)")
            return False
        degree = self._degree()
        if degree is None:
            self._say("Not started: the Ritz basis degree must be a whole number between 4 and 24.")
            return False
        if self.tracked_chosen():
            self._say("Not started: 'Follow the reviewed Ritz branches' belongs to the fixed-nu12 fit. The estimated-nu12 "
                      "form follows every branch by its Ritz shape over its own grid; untick it to estimate nu12.")
            return False
        try:
            observations = self.build_request().observations
            if {o.record for o in observations} != {record for record, _hz in self.registered.records}:
                raise ValueError("The correspondence does not name exactly the records of the modal set.")
            request = rm.nu_request(plate, observations, references, degree)
            rm.check_nu_request(request)
        except (ValueError, KeyError) as error:
            self._say(f"Not started: {error}")
            return False
        if not self.reg_fixed.isChecked() or self._fixed_signature != self._correspondence_signature():
            self._unfix()
            self._say("Not started: the record -> Ritz rank correspondence is not fixed. Tick the fixing statement; an "
                      "estimation never starts on a correspondence nobody fixed.")
            self._mark_problems((), fixed=False)
            return False
        pset = self.registered
        if not self._ask_confirm("Run one estimation of nu12", rm.nu_confirmation_text(pset, request) + self._thickness_text(plate)):
            self._say("")
            self.state.setText("Not started: the calculation was not confirmed.")
            return False
        self._say("")
        self._clear_result()  # the fixed-nu12 result and an earlier estimated-nu12 result alike
        self._nu_run_signature, self._nu_run_source = self._nu_inputs(), rm.nu_source(pset)
        self._note_profile(plate)
        if self.thickness.method == ts.COMPARE:
            return self._start_study(ts.NU_FORM, plate, request,
                                     lambda p, r, cancel, told: onp.run_profile(replace(r, plate=p), cancel, told))
        self.state.setText("Checking the modal file and solving the profile over nu12 and G12 / E...")
        return self._start("nu_profile", lambda cancel, solved: rm.run_nu(pset, request, cancel, solved))

    def _nu_done(self, value) -> None:
        if value is None:
            self.state.setText("Estimation of nu12 cancelled. No result.")
            return
        self._show_nu(value, self._nu_run_source)
        self._nu_signature = self._nu_run_signature
        if self._nu_signature != self._nu_inputs():  # an input changed while it ran: never shown as theirs
            self._clear_nu()
            self.state.setText(rm.STALE_TEXT)
            return
        self.nu_state.setText(f"Estimated: {value['nu_resolution']['verdict']}; {value['solves']} Ritz solves.")
        self.state.setText("Estimation of nu12 finished; the result is on the Results tab.")

    def _show_nu(self, block: dict, source: dict) -> None:
        self.nu_block, self.nu_source = block, source
        self.nu_card.setVisible(True)
        self.nu_results.setVisible(True)
        self.nu_presentation.setText(rm.nu_presentation_text(block))
        self.nu_presentation.setProperty("state", "chosen" if block["presentation"]["kind"] ==
                                         "CONDITIONAL_RESEARCH_ESTIMATE" else "blocked")
        self.nu_presentation.style().unpolish(self.nu_presentation)
        self.nu_presentation.style().polish(self.nu_presentation)
        self._set_tiles(self.nu_tiles, rm.nu_tiles(block))
        self.nu_counts.setText(rm.nu_counts_text(block) + " The tables they rest on are on Diagnostics.")
        tables = {"nu_quantities": (rm.NU_QUANTITY_HEADERS, rm.nu_quantity_rows(block), 3),
                  "nu_frequencies": (rm.NU_FREQUENCY_HEADERS, rm.nu_frequency_rows(block), 7),
                  "nu_sensitivity": (rm.NU_SENSITIVITY_HEADERS, rm.nu_sensitivity_rows(block), 1),
                  "nu_statements": (rm.NU_STATEMENT_HEADERS, rm.nu_statement_rows(block), 1),
                  "nu_intervals": (rm.NU_INTERVAL_HEADERS, rm.nu_interval_rows(block), 3),
                  "nu_minima": (rm.NU_MINIMA_HEADERS, rm.nu_minima_rows(block), 7),
                  "nu_rejected": (rm.NU_REJECTED_HEADERS, rm.nu_rejected_rows(block), 4),
                  "nu_influence": (rm.NU_INFLUENCE_HEADERS, rm.nu_influence_rows(block), 0),
                  "nu_tracking": (rm.NU_TRACKING_HEADERS, rm.nu_tracking_rows(block), 1),
                  "nu_kinds": (rm.NU_KIND_HEADERS, rm.nu_kind_rows(block), 2),
                  "nu_policies": (rm.NU_POLICY_HEADERS, rm.nu_policy_rows(block), 0)}
        for key, caption in self.nu_titles.items():
            headers, rows, stretch = tables[key]
            caption.setVisible(bool(rows))
            self._table(key, self.nu_boxes[key], headers, rows, stretch)
        self._draw_nu_plot()
        self._show_no_result()
        self.show_tab(RESULTS_TAB)  # a completed or opened result is shown
        self._refresh()

    def _draw_nu_plot(self) -> None:
        if self.nu_block is None:
            return
        width = max(400, self.nu_plot.width() if self.shown(self.nu_plot) and self.nu_plot.isVisible() else
                    min(self.width(), 1200) - 60)
        ratio = self.devicePixelRatioF()
        self.nu_plot_data = rm.nu_profile_plot(self.nu_block, width, 340, ratio) or b""
        pixmap = QPixmap()
        if self.nu_plot_data and pixmap.loadFromData(self.nu_plot_data, "PNG"):
            pixmap.setDevicePixelRatio(ratio)
            self.nu_plot.setPixmap(pixmap)
            self.nu_plot.setFixedHeight(340)
        else:
            self.nu_plot.clear()
            self.nu_plot.setFixedHeight(0)

    def export_nu(self, path: Optional[str] = None) -> bool:
        """The shown live result as the service's strict JSON (with the modal file's identity) and a readable .txt."""
        if self.thickness_study is not None:
            return self.export_thickness(path)
        if self.nu_block is None or self.nu_saved_path is not None or self._active not in QUIET_JOBS:
            return False
        changed = (rm.standalone_sources_changed(self.registered) if self.registered is not None
                   else "the modal file is no longer in use")
        if changed:  # the result no longer belongs to the file on disk: it is not exported and not kept
            self._clear_nu()
            self._say(f"Not exported: {changed}; the result was cleared.")
            return False
        path = path if path is not None else self._ask_save_nu("orthotropic_nu12_estimate.json")
        if not path:
            return False
        files = self._write_safely(path, rft.JSON_SUFFIX, True, self._say,
                                   lambda *target: rm.write_nu(
                                       self.nu_block, self.nu_source, *target, comparison=self._comparison_to_save(self.nu_block),
                                       extras=self._thickness_extras()))
        if files is None:
            return False
        written, text = files
        self.nu_export_note.setText(f"Exported: {written} and {text.name}")
        self._keep(UNSAVED_NU)
        return True

    def open_nu_result(self, path) -> bool:
        """Show a saved estimated-nu12 result. Only that file is read; nothing is solved; every verdict is computed
        again from its saved profile by the service."""
        if self._active not in QUIET_JOBS:
            return False
        try:
            block, source = rm.open_nu(path)
            comparison = rm.saved_comparison(rft.read_export(path), block)
            (profile, counts), basis = rm.saved_extras(path, block), rm.saved_basis(path)
        except rft.TuningRefused as error:
            self._say(f"Not opened: {error}")
            return False
        self._say("")
        if self.registered is not None:  # a saved result is not this session's modal set
            self.release_registered()
        if self._active in ("check", "solid_check"):
            self._token += 1
            self._active, self._cancel = None, None
        self._clear_result()
        self._enter(rm.WORKFLOW_ORTHOTROPIC)
        index = self.parameterization.findData(rm.NU_FORM)
        if index >= 0:  # the setting shown matches the saved result
            self.parameterization.setCurrentIndex(index)
        self._show_nu(block, source)
        self._comparison = (block, comparison)
        self.nu_saved_path = str(path)
        self.shown_profile, self.mode_counts, self.basis_checks = profile, counts, basis
        self._show_thickness()
        name = Path(path).name
        self.nu_saved_note.setText(f"SAVED RESULT, shown as exported from {name}. The experimental file "
                                   f"{source['experimental_file']} (SHA-256 {source['experimental_sha256'][:16]}…) was not "
                                   "re-read. The profile is shown as saved; the resolution of nu12, the reported quantities "
                                   "and every verdict were computed again from it. No calculation was run.")
        self.nu_saved_note.setVisible(True)
        self.state.setText(f"Saved result opened: {name}. No calculation was run.")
        self._refresh()
        return True

    def _dialog_save_nu(self, start: str) -> str:
        path, _f = QFileDialog.getSaveFileName(self, "Export estimated-nu12 result", start, rm.NU_FILTER, options=ASKED_LATER)
        return path

    def _build_mapping(self, form) -> None:
        """PLATE-DIRECT-SHAPE-REVIEW-01: the point-coordinate document of a standalone plate and what the user states
        about it. Shown for a standalone plate only; nothing here is ticked or filled by the program."""
        self._standalone_only: list = []

        def only(widget):
            self._standalone_only.append(widget)
            return widget

        form.addWidget(only(_label(rm.MAPPING_TITLE, "sectionTitle")))
        form.addWidget(only(Details(rm.MAPPING_INTRO, "What the point-coordinate document must hold", "Hide")))
        self.points_field = QLineEdit()
        self.points_field.setObjectName("tuningPointsFile")
        self.points_field.setAccessibleName("Standalone plate: point-coordinate document")
        self.points_field.setReadOnly(True)
        self.points_field.setPlaceholderText("not chosen")
        self.points_field.setMinimumWidth(80)
        form.addWidget(only(self.points_field))
        row = QHBoxLayout()
        self.points_button = Button(rm.MAPPING_CHOOSE)
        self.points_button.setObjectName("tuningChoosePoints")
        self.points_button.clicked.connect(lambda: self.choose_points_file())
        row.addWidget(only(self.points_button))
        self.points_clear_button = Button("Remove the document")
        self.points_clear_button.setObjectName("tuningClearPoints")
        self.points_clear_button.clicked.connect(lambda: self.clear_points())
        row.addWidget(only(self.points_clear_button))
        row.addStretch(1)
        form.addLayout(row)
        self.points_state = _label(rm.MAPPING_NONE, "hint")
        self.points_state.setObjectName("tuningPointsState")
        form.addWidget(only(self.points_state))
        self.points_identity_box = QVBoxLayout()
        form.addLayout(self.points_identity_box)
        self.map_fields, self.map_checks = {}, {}
        for key, caption in (("evidence", rm.MAPPING_EVIDENCE), ("carryover", rm.MAPPING_CARRYOVER)):
            field = QLineEdit()
            field.setObjectName(f"tuningMap_{key}")
            field.setAccessibleName(caption)
            field.setMinimumWidth(80)
            field.textChanged.connect(lambda _t: self._mapping_edited())
            self.map_fields[key] = (only(_label(caption)), only(field))
        for key, caption, hint in (("frame", rm.MAPPING_FRAME_CHECK, rm.MAPPING_FRAME_TEXT),
                                   ("normal", rm.MAPPING_NORMAL_CHECK, ""),
                                   ("session", rm.MAPPING_SESSION_CHECK, rm.MAPPING_SESSION_TEXT)):
            check = WrapCheck(caption)
            check.setObjectName(f"tuningMap_{key}")
            check.toggled.connect(lambda _on: self._mapping_edited())
            check.setToolTip(hint)
            self.map_checks[key] = (only(check), only(Details(hint, "What this statement means", "Hide")) if hint else None)
        for widget in (*self.map_fields["evidence"], *self.map_checks["frame"], self.map_checks["normal"][0],
                       *self.map_checks["session"], *self.map_fields["carryover"]):
            form.addWidget(widget)

    def _build_shape_view(self, form) -> None:
        """One measured shape beside one Ritz shape, chosen by the reader. A drawing of the review; it selects nothing."""
        row = _WrapRow()  # F1: the two drop-downs go to the next line before they widen the page
        self.shape_record = QComboBox()
        self.shape_record.setObjectName("tuningShapeRecord")
        self.shape_record.setAccessibleName("Shape drawing: experimental record")
        self.shape_rank = QComboBox()
        self.shape_rank.setObjectName("tuningShapeRank")
        self.shape_rank.setAccessibleName("Shape drawing: Ritz mode")
        self.shape_caption = QLabel("Draw EXP record")  # plain labels: a wrapping label gets no width beside a drop-down
        self.shape_rank_caption = QLabel("beside Ritz mode")
        for widget in (self.shape_caption, self.shape_record, self.shape_rank_caption, self.shape_rank):
            row.addWidget(widget)
        form.addLayout(row)
        self.shape_record.currentIndexChanged.connect(lambda _i: self._shape_record_changed())
        self.shape_rank.currentIndexChanged.connect(lambda _i: self._show_shape_plot())
        self.shape_plot = Picture("tuningShapePlot")  # WINDOWS-PREVIEW-03: never cut in a narrower window
        form.addWidget(self.shape_plot)
        self._shape_view = (self.shape_caption, self.shape_record, self.shape_rank_caption, self.shape_rank, self.shape_plot)
        for widget in self._shape_view:
            widget.setVisible(False)

    # ------------------------------------------------------------------ MANUAL-USER-UX-01: what a refusal is about

    def _unmark(self, key: str) -> None:
        mark = getattr(self, "reg_marks", {}).get(key)
        if mark is not None and mark.text():
            mark.setText("")
            mark.setVisible(False)
        for widget in (self.reg_fields.get(key), self.reg_categories.get(key)):
            if widget is not None and widget.property("invalid"):
                widget.setProperty("invalid", False)
                widget.style().unpolish(widget)
                widget.style().polish(widget)

    def marked(self) -> dict:
        """{key: what is said beside it} of the plate form after a refusal."""
        return {key: mark.text() for key, mark in getattr(self, "reg_marks", {}).items() if mark.text()}

    def _mark_problems(self, problems, fixed: bool = True) -> None:
        """Say beside each value what the refusal found wrong with it, and put the cursor in the first one. The problems
        are those of the existing validation (``rm.plate_marks`` only reads them); nothing is checked here."""
        for key in list(getattr(self, "reg_marks", {})):
            self._unmark(key)
        texts = self._plate_texts()
        categories = {key: choice.value() for key, choice in self.reg_categories.items()}
        marks = rm.plate_marks(problems, texts, categories)
        if not fixed:
            marks["fixed"] = rm.FIX_MARK
        first = None
        for key in rm.MARK_ORDER:
            if key not in marks:
                continue
            if key in self.reg_marks:
                self.reg_marks[key].setText(marks[key])
                self.reg_marks[key].setVisible(True)
            on_value, on_category = rm.mark_targets(marks[key])
            field, choice = self.reg_fields.get(key), self.reg_categories.get(key)
            widget = (field if on_value and field is not None else choice.buttons[0] if on_category and choice is not None
                      else self.reg_fixed if key == "fixed" else field)
            for target, wrong in ((field, on_value), (choice, on_category)):
                if target is not None and wrong:
                    target.setProperty("invalid", True)
                    target.style().unpolish(target)
                    target.style().polish(target)
            if key in ("E1", "E2", "G12", "reference"):
                self.reference_fold.expand()
            if first is None and widget is not None:
                first = widget
        if first is not None:
            self._bring_into_view(first)  # WORKSPACE-UX-02: on its tab first; a hidden field takes no focus
            first.setFocus(Qt.FocusReason.OtherFocusReason)

    def _bring_into_view(self, widget: QWidget) -> None:
        self.reveal(widget)
        parent = widget.parentWidget()
        while parent is not None and not hasattr(parent, "ensureWidgetVisible"):
            parent = parent.parentWidget()
        if parent is not None:
            parent.ensureWidgetVisible(widget, 40, 120)

    def _line(self, layout, key: str, caption: str, mark=lambda widget: widget) -> None:
        layout.addWidget(mark(_label(caption)))
        field = QLineEdit()
        field.setObjectName(f"reg_{key}")
        field.setAccessibleName(caption)
        field.setMinimumWidth(80)
        field.textChanged.connect(lambda _t: self._registered_changed())
        layout.addWidget(mark(field))
        self.reg_fields[key] = field

    def _apply_form_mode(self) -> None:
        """PLATE-DIRECT-ESTIMATION-01: the one plate form in the card of the route in use. For a standalone plate the
        parts that speak of the FE frame, the shape review and a material axis are hidden, a value cannot be marked
        'From FE', and the reference constants are optional and named by the plate edges."""
        self._build_registered_form()
        standalone = self.standalone
        target = self.standalone_form_box if standalone else self.registered_form_box
        if target.indexOf(self.registered_form) < 0:
            shown = not self.registered_form.isHidden()
            (self.registered_form_box if standalone else self.standalone_form_box).removeWidget(self.registered_form)
            target.addWidget(self.registered_form)
            self.registered_form.setVisible(shown)
        for widget in self._fe_only:
            widget.setVisible(not standalone)
        for widget in (*self._standalone_only, self.thickness_fold):
            widget.setVisible(standalone)
        self.review_button.setText(rm.SHAPE_REVIEW_BUTTON if standalone else "Review Ritz shapes")
        for choice in self.reg_categories.values():
            choice.buttons[-1].setVisible(not standalone)  # "From FE"
            if standalone and choice.value() == rre.IMPORTED_FE:
                choice.clear()
        self.standalone_ranges_note.setVisible(standalone)
        self.category_note.setText(rm.STANDALONE_CATEGORY_NOTE if standalone else rm.CATEGORY_NOTE)
        self.reference_note.setText(rm.STANDALONE_REFERENCE_NOTE if standalone else rm.REFERENCE_NOTE)
        for key, caption in self.reference_captions.items():
            name = {"E1": "Ex", "E2": "Ey", "G12": "Gxy"}[key] if standalone else key
            caption.setText(f"Reference {name} (MPa)")
            self.reg_fields[key].setPlaceholderText("optional" if standalone else "")
        if standalone:  # statements of the registered route are not carried into a standalone plate
            self.reg_linked.setChecked(False)
            self.reg_material_axis.set_value("")
            self.reg_fields["axis_evidence"].setText("")
        self.review_note.setText(rm.STANDALONE_RANK_NOTE if standalone else rm.RANK_ONLY_NOTE)
        # MANUAL-USER-UX-01: the reference constants are required on the registered route: there they are always open
        if not standalone or any(self.reg_fields[key].text().strip() for key in ("E1", "E2", "G12")):
            self.reference_fold.expand()
        self._open_for_type(self.workflow == rm.WORKFLOW_ISOTROPIC)
        self._show_fix_area()

    def _show_fix_area(self) -> None:
        """The confirmation of the correspondence is shown under the records whenever the plate form is in use."""
        if self.reg_fields:
            self.fix_area.setVisible(self.registered is not None and not self.registered_form.isHidden()
                                     and not self.quick_shown())
            self.go_review.setVisible(not self.fix_area.isHidden() and self.workflow != rm.WORKFLOW_ISOTROPIC)

    def _build_registered_results(self) -> QFrame:
        """The registered route's own statements, above the common tables; hidden for an INP result.

        WINDOWS-PREVIEW-03-F1: the verdict (status statement, tiles, the seven statements) is the part returned here.
        Everything else of the plate result is in ``registered_details``, placed under the frequency residuals: the
        notes and warnings stay in view, and each group of tables opens with a click. No table, note or value is
        removed; ``registered_result_boxes`` holds the same boxes under the same keys."""
        frame = QFrame()
        inner = QVBoxLayout(frame)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        self.presentation = StatusLine("tuningPresentation")
        inner.addWidget(self.presentation)
        self.plate_tiles = self._tile_row("tuningPlateTiles")
        inner.addWidget(self.plate_tiles)
        self.registered_result_boxes = boxes = {}
        self._registered_titles, self._standalone_titles = [], []  # shown for one route only

        def part(target, key, title, only=None):
            caption = _label(title, "sectionTitle")
            target.addWidget(caption)
            if only is not None:
                only.append(caption)
            boxes[key] = QVBoxLayout()
            target.addLayout(boxes[key])
            return caption

        # MANUAL-USER-UX-01: the FIT and HOLDOUT errors in words, from the result's own statements 3 and 4
        self.error_line = _label("", "hint")
        self.error_line.setObjectName("tuningErrorLine")
        inner.addWidget(self.error_line)
        self.presentation_detail = self._detail_label("tuningPresentationDetail", self.presentation)
        self.verdict_fold.inner.addWidget(self.presentation_detail)
        self.statements_title = part(self.verdict_fold.inner, "reg_statements",
                                     "Seven separate statements (none implies another)")
        self.registered_details = QFrame()
        inner = QVBoxLayout(self.registered_details)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        # a tracked fit: how each measured shape agrees before and after it (PLATE-DIRECT-TRACKED-FIT-01), in view
        self.mac_change_title = _label(rm.MAC_CHANGE_TITLE, "sectionTitle")
        self.mac_change_title.setVisible(False)
        inner.addWidget(self.mac_change_title)
        boxes["plate_mac_change"] = QVBoxLayout()
        inner.addLayout(boxes["plate_mac_change"])
        # stiffness and constants: the condition of the constants stays in view
        self.constants_note = _label("", "warnings")
        self.constants_note.setObjectName("tuningConstantsNote")
        inner.addWidget(self.constants_note)
        self.stiffness_fold = Fold("Bending stiffness and engineering constants (tables)", name="Plate result: stiffness and constants")
        inner.addWidget(self.stiffness_fold)
        part(self.stiffness_fold.inner, "reg_stiffness", "Bending stiffness of the plate (in its edge axes)")
        self.stiffness_note = _label("", "hint")
        boxes["reg_stiffness"].addWidget(self.stiffness_note)
        part(self.stiffness_fold.inner, "reg_constants", "Engineering constants, conditional")
        # minima and identities of a standalone plate: the ambiguity statement stays in view
        self.identity_statement = _label("", "warnings")
        self.identity_statement.setObjectName("tuningIdentityStatement")
        inner.addWidget(self.identity_statement)
        self.identity_fold = Fold("Minima reached from the starts and mode identities (tables)", name="Plate result: minima and identities")
        inner.addWidget(self.identity_fold)
        self._standalone_titles += [self.identity_statement, self.identity_fold]
        part(self.identity_fold.inner, "plate_minima", "Minima reached from the starts: competing hypotheses, none is chosen",
             self._standalone_titles)
        part(self.identity_fold.inner, "plate_identities", "Mode identities and ambiguity: every identity is unresolved",
             self._standalone_titles)
        # input uncertainty: its command and its state stay in view
        row = QHBoxLayout()
        self.uncertainty_button = Button("Assess input sensitivity and ranges")
        self.uncertainty_button.setObjectName("tuningUncertainty")
        self.uncertainty_button.setMinimumHeight(32)
        self.uncertainty_button.clicked.connect(lambda: self.run_uncertainty())
        row.addWidget(self.uncertainty_button)
        row.addStretch(1)
        inner.addLayout(row)
        self.uncertainty_note = _label(rm.UNCERTAINTY_NONE, "warnings")
        self.uncertainty_note.setObjectName("tuningUncertaintyNote")
        inner.addWidget(self.uncertainty_note)
        self.uncertainty_fold = Fold("Input uncertainty: what was stated, local sensitivity, ends of the stated ranges (tables)",
                                     name="Plate result: input uncertainty")
        inner.addWidget(self.uncertainty_fold)
        self.uncertainty_fold.inner.addWidget(_label(rm.UNCERTAINTY_NOTE, "hint"))
        part(self.uncertainty_fold.inner, "reg_unc_inputs", "Input uncertainty: what was stated")
        part(self.uncertainty_fold.inner, "reg_unc_sensitivity", "Local sensitivity of the estimates to each input")
        part(self.uncertainty_fold.inner, "reg_unc_ranges", "Estimates at the ends of the stated ranges (one input at a time)")
        # WINDOWS-PREVIEW-03: the ten-point summary repeats the tables; it opens with a click
        self.summary_fold = Fold("Research summary in ten points (the same facts as the tables)", name="Plate result: research summary")
        boxes["reg_summary"] = QVBoxLayout()
        self.summary_fold.inner.addLayout(boxes["reg_summary"])
        inner.addWidget(self.summary_fold)
        self.branch_fold = Fold("Branch tracking and shape tables at the fitted values", name="Plate result: shape tables")
        inner.addWidget(self.branch_fold)
        inner = self.branch_fold.inner
        for key, title in (("reg_branch", "Fixed branches: from the reviewed reference to the fitted values"),
                           ("reg_fitted", "The fixed correspondence against the Ritz shapes at the fitted values"),
                           ("reg_fitted_groups", "Close Ritz modes at the fitted values"),
                           ("reg_reference", "The fixed correspondence against the reviewed shapes (reference constants)"),
                           ("reg_result_frame", "How the Ritz rectangle was tied to the registered frame")):
            caption = part(inner, key, title, self._registered_titles)
        self.result_frame_title = caption
        self.branch_statement = _label("", "hint")
        self.branch_statement.setObjectName("tuningBranchStatement")
        boxes["reg_branch"].addWidget(self.branch_statement)
        self._registered_titles.append(self.branch_statement)
        frame.setVisible(False)
        self.registered_details.setVisible(False)
        return frame

    def _plate_texts(self) -> dict:
        """The entered texts; the source is the statement made of the user's chosen kind and words (WORKSPACE-UX-02)."""
        texts = {key: field.text() for key, field in self.reg_fields.items()}
        texts["source"] = rm.compose_source(self.reg_source_kind.value(), texts.get("source", ""))
        return texts

    def _plate(self) -> tuple:
        """(plate or None, problems) of what is entered now."""
        texts = self._plate_texts()
        categories = {key: choice.value() for key, choice in self.reg_categories.items()}
        choices = {"length_axis": self.reg_axes["length_axis"].value(), "width_axis": self.reg_axes["width_axis"].value(),
                   "linked": self.reg_linked.isChecked(), "material_axis": self.reg_material_axis.value()}
        return self._with_thickness(*rm.parse_plate(texts, categories, choices, self.standalone))

    # ---------------------------------------------------------------------------------------------- ABM-PLATE-H-01

    def plate_size(self) -> tuple:
        """(length, width) in mm as entered now, None for one that is not usable."""
        found = []
        for key in ("length", "width"):
            try:
                value = float(self.reg_fields[key].text().strip().replace(",", "."))
            except (KeyError, ValueError):
                value = math.nan
            found.append(value if math.isfinite(value) and value > 0.0 else None)
        return tuple(found)

    def _entered(self, key: str) -> Optional[float]:
        try:
            value = float(self.reg_fields[key].text().strip().replace(",", "."))
        except (KeyError, ValueError):
            return None
        return value if math.isfinite(value) and value > 0.0 else None

    def plate_thickness(self) -> Optional[float]:
        return self._entered("thickness")

    def plate_mass(self) -> Optional[float]:
        return self._entered("mass")

    def busy_with_result(self) -> bool:
        return self._active not in QUIET_JOBS

    def thickness_profile(self, plate: Optional[rre.Plate]) -> tuple:
        """(the entered profile or None, problems) for this plate."""
        if plate is None:
            return None, []
        profile, problems = self.thickness.profile(plate.length_mm, plate.width_mm)
        if profile is not None:
            problems = td.evaluate(profile, plate.thickness_mm)["problems"]
        return (None if problems else profile), ["Thickness profile: " + text for text in problems]

    def _with_thickness(self, plate: Optional[rre.Plate], problems: list) -> tuple:
        """The plate of the chosen thickness method. The uniform plate needs nothing of the measured points; for a comparison the
        entered uniform plate is returned, once the profile can be used."""
        if not self.standalone or self.thickness.method == ts.UNIFORM or plate is None:
            return plate, problems
        profile, found = self.thickness_profile(plate)
        if found:
            return None, list(problems) + found
        return (td.variable_plate(plate, profile) if self.thickness.method == ts.VARIABLE else plate), problems

    def _thickness_text(self, plate: rre.Plate) -> str:
        """What the confirmation says about the thickness; "" for the uniform plate."""
        if not self.standalone or self.thickness.method == ts.UNIFORM:
            return ""
        entered = self.plate_thickness()
        return tm.confirmation_text(self.thickness.method, self.thickness.profile(plate.length_mm, plate.width_mm)[0], entered)

    def _note_profile(self, plate: rre.Plate) -> None:
        """Before a start: the measurements this run uses, and the state of the entries it belongs to."""
        self._run_profile = self.thickness.profile(plate.length_mm, plate.width_mm)[0] if (
            self.thickness.method != ts.UNIFORM and self.standalone) else None
        self._run_entered = self.plate_thickness()
        self._run_entries = self._entries() if self.standalone else None
        self._run_thickness = self.thickness.signature()

    def _entries(self) -> tuple:
        """What a running estimation of a standalone plate rests on, as entered now, without the thickness points, which have their
        own state: a result of other entries is never shown as theirs."""
        categories = getattr(self, "reg_categories", {})
        return (self.workflow, self._nu_inputs(), self.search.text().strip(), self.search_initial, self.search_bounds,
                str(self._plate_texts().get("nu12", "")).strip() if getattr(self, "reg_fields", None) else "",
                categories["nu12"].value() if "nu12" in categories else "", self.iso_mode.value() if hasattr(self, "iso_mode") else "",
                None if self.registered is None else self.registered.identity)

    def _entries_changed(self) -> bool:
        return self._run_entries is not None and self._run_entries != self._entries()

    def thickness_edited(self) -> None:
        """The thickness entries changed. A uniform result does not rest on them and stays; of a comparison its uniform part
        stays; a result with the earlier profile is cleared."""
        if self._active in QUIET_JOBS and not (self.saved_path or self.nu_saved_path or self.iso_saved_path):
            study = self.thickness_study
            if study is not None and self._run_thickness != self.thickness.signature():
                self._keep_uniform("The thickness points changed: the variable-thickness part was removed. The uniform result stays.")
            elif study is None and self._run_profile is not None and self._run_thickness != self.thickness.signature():
                self._drop_thickness_result()
        plate, problems = self._plate() if self.reg_fields else (None, [])
        if self.registered is not None:
            if self.review is not None and plate is not None and plate != self._review_plate:
                self._drop_review(unfix=False)
            self.registered_check.setText("Not ready: " + " ".join(problems) if problems else "")
            self.registered_check.setVisible(bool(problems))
        self._refresh()

    def _drop_thickness_result(self) -> None:
        if self.workflow == rm.WORKFLOW_ISOTROPIC:
            self._clear_isotropic()
        else:
            self._clear_result()
            self.request = None
        self._run_profile = None
        self.state.setText(rm.STALE_TEXT)

    def _keep_uniform(self, said: str) -> None:
        """Of the shown comparison only its uniform result is left, as an ordinary result."""
        study = self.thickness_study
        self.show_method(ts.UNIFORM)
        self.thickness_study = None
        self._run_profile = None
        self._show_thickness()
        self.state.setText(said)

    def _start_study(self, form: str, plate: rre.Plate, request, estimate: Callable, mapping=None, statement=None, review=None,
                     tracking=None) -> bool:
        """Both thickness methods in one background job, then their comparison."""
        pset, profile = self.registered, self._run_profile
        self._study_request = request
        self.thickness_pair = {ts.UNIFORM: 1, ts.VARIABLE: 1}
        self.state.setText("Estimating with the uniform thickness, then with the measured profile...")

        def work(cancel, solved):
            rm._standalone_unchanged(pset)
            return ts.run(pset, plate, profile, form, request, lambda p, r, told: estimate(p, r, cancel, told), mapping, statement,
                          cancel, solved, review, tracking)

        return self._start("thickness_study", work)

    def _study_done(self, study: Optional[dict]) -> None:
        if study is None:
            self._run_profile = None
            self.state.setText("Comparison cancelled. No result.")
            return
        if self._entries_changed():  # another entry changed while it ran: neither part is a result of what is entered now
            self._run_profile = None
            self.state.setText(rm.STALE_TEXT)
            return
        if study["form"] == ts.NU_FORM:
            study["nu_source"] = self._nu_run_source
        self.thickness_study, self.shown_method = study, ""
        if self._run_thickness != self.thickness.signature():  # a late answer for other measurements
            self._keep_uniform("The thickness points changed during the calculation: only the uniform result is shown.")
            return
        self.show_method(ts.UNIFORM)
        self.state.setText(("Comparison incomplete. " + study["incomplete"]) if study["incomplete"] else
                           "Both estimations finished; neither thickness method is chosen.")

    def _sync_extras(self) -> None:
        study = self.thickness_study
        if study is not None and self.shown_method:
            study["extras"][self.shown_method] = {"stability": self.stability, "uncertainty": self.uncertainty,
                                                  "mode_counts": self.mode_counts}
            if self.basis_checks:
                study["convergence"][self.shown_method] = self.basis_checks

    def show_method(self, method: str) -> bool:
        """Show the result of one method of the comparison; both stay as they were calculated."""
        study = self.thickness_study
        if study is None or method not in study["results"] or self._active not in QUIET_JOBS:
            return False
        self._sync_extras()
        saved, extras = study.get("path"), dict(study["extras"].get(method) or {})
        payload, comparison = study["results"][method], study["comparisons"].get(method)
        self._switching = True
        try:
            if study["form"] == ts.ISOTROPIC_FORM:
                self._clear_isotropic()
                self._show_isotropic(payload)
                self.iso_saved_path, part = saved, payload
            else:
                self._clear_result()
                if study["form"] == ts.NU_FORM:
                    self._show_nu(payload, study["nu_source"])
                    self.nu_saved_path, part = saved, payload
                    self._nu_signature = self._nu_inputs()
                else:
                    result, part = payload
                    self.block, self.saved_path = part, saved
                    self._run_plate, self._run_review, self._run_tracking = (
                        study["plates"][method], (study.get("reviews") or {}).get(method), study.get("tracking"))
                    self.request = None
                    if not saved:
                        self.request = study["requests"][method]
                        self._use_inputs(self._run_plate)
                    self._show_result(result)
                    if extras.get("stability"):
                        self._show_stability(extras["stability"])
                    if extras.get("uncertainty"):
                        self._show_uncertainty(extras["uncertainty"])
            self._run_plate = study["plates"][method]
            self._comparison, self.mode_counts, self.shown_method = (part, comparison), extras.get("mode_counts"), method
            self.basis_checks = study["convergence"].get(method, {})
        finally:
            self._switching = False
        self._show_thickness()
        self._refresh()
        return True

    def _use_inputs(self, plate: rre.Plate) -> None:
        """The stability check and the export read the plate inputs of the shown result."""
        self.sources = rm.Sources(rre.plate_inputs(plate), *tuple(
            getattr(self.sources, name) for name in ("dat_path", "dat_rows", "fe_elastic", "fe_classification", "unv_path",
                                                     "unv_sha256", "set_title", "records")))

    def _clear_thickness(self) -> None:
        """With a result its comparison and its mode-count check go."""
        if not self._switching:
            self.thickness_study, self.shown_method, self.shown_profile = None, "", None
            self.thickness_pair = {ts.UNIFORM: 1, ts.VARIABLE: 1}
        self.mode_counts, self.basis_checks = None, {}
        self._show_thickness()

    def result_profile(self) -> Optional[td.Profile]:
        """The thickness measurements of the shown result: of a saved one as saved."""
        return self.thickness_study["profile"] if self.thickness_study is not None else self.shown_profile

    def shown_solution(self) -> int:
        """The number of the solution that the further checks are made for: the displayed one."""
        part = self._compared_part()
        return min(self.thickness_pair[self.shown_method or ts.UNIFORM], max(len(part["minima"]), 1)) if part is not None else 1

    def show_solution(self, number: int) -> None:
        """Display another solution in the thickness part of the page. A view: nothing is selected."""
        part = self._compared_part()
        if part is not None and 1 <= number <= len(part["minima"]) and number != self.shown_solution():
            self.thickness_pair[self.shown_method or ts.UNIFORM] = int(number)
            self._show_thickness()
            self._refresh()

    def _live_part(self) -> Optional[dict]:
        part = self._compared_part()
        return None if part is None or self._active is not None or self.registered is None or not part["minima"] or (
            self.saved_path or self.iso_saved_path or self.nu_saved_path) else part

    def check_problem(self, number: Optional[int] = None) -> str:
        """Why the geometry and basis check of the displayed solution cannot start; "" when it can."""
        part, number = self._live_part(), number or self.shown_solution()
        if part is None:
            return "It needs a result calculated in this session."
        if number in self.basis_checks and not self._influence_missing(number):
            return "It is done for this solution."
        if spe.is_tracked(part) and self.comparison() is None:
            return "Compare the solutions first: it needs the modes that this solution follows."
        return ""

    def _influence_missing(self, number: int) -> bool:
        study = self.thickness_study
        return study is not None and self.shown_method == ts.VARIABLE and ts.VARIABLE in study["results"] and number not in study["influence"]

    def run_solution_check(self, number: Optional[int] = None) -> bool:
        """For the displayed solution, in the background: the frequencies on a finer Ritz basis, and for the measured profile what
        leaving out the points of one side changes."""
        number = number or self.shown_solution()
        if self.check_problem(number):
            return False
        part, study, result, comparison = self._compared_part(), self.thickness_study, self.result, self.comparison()
        missing, count = self._influence_missing(number), [0]
        self._say("")
        self.state.setText("Checking the basis and the thickness points for this solution...")

        def work(cancel, solved):
            def tell(more: int) -> None:
                count[0] += more
                solved(count[0])

            basis = rm.live_basis_check(part, result, comparison, number, cancel, tell)
            rows = ts.influence(study, number, cancel, tell) if missing and basis is not None else None
            return part, number, basis, rows, basis is None or missing and rows is None

        return self._start("solution_check", work)

    def run_mode_count(self, number: Optional[int] = None) -> bool:
        """The displayed solution estimated again from fewer records, in the background; HOLDOUT is never fitted."""
        part, number = self._live_part(), number or self.shown_solution()
        if part is None:
            return False
        pset, plate, minimum = self.registered, self._run_plate, part["minima"][min(number, len(part["minima"])) - 1]
        self._say("")
        if self.iso_block is not None and self.workflow == rm.WORKFLOW_ISOTROPIC:
            hz = {int(r): float(v) for r, v in part["records"]}
            observations = tuple(rft.Observation(int(r), hz[int(r)], role, 0 if rank is None else int(rank))
                                 for r, role, rank in part["assignments"])
            request = SimpleNamespace(observations=observations, degree=int(part["degree"]))
            self.state.setText("Estimating again from fewer records...")
            return self._start("mode_count", lambda cancel, solved: (part, mcs.run_isotropic(
                pset, plate, request, part["nu_mode"], part["reference_nu"], minimum, cancel, solved)))
        if self.nu_block is not None:
            self.state.setText("Estimating E, G12 and nu12 again from fewer records...")
            return self._start("mode_count", lambda cancel, solved: (part, mcs.run_nu(rm.nu_request_of(part), minimum, cancel, solved)))
        if self.result is None or self.request is None:
            return False
        if spe.is_tracked(part):
            self._say("Not started: this check is for a fit by fixed ranks; a fit that follows reviewed branches has its own "
                      "leave-one-out check.")
            return False
        names = rft.PARAMETERIZATIONS[self.request.parameterization]
        found = self.result.minima[int(minimum["minimum"]) - 1]
        bounds = tuple((n, *self.result.initialization["bounds"][n]) for n in names)
        request = self.request
        self.state.setText("Estimating again from fewer records...")
        return self._start("mode_count", lambda cancel, solved: (part, mcs.run_fixed(plate, request, found, bounds, cancel, solved)))

    def export_thickness(self, path: Optional[str] = None) -> bool:
        """Both results, the thickness measurements and the comparison in one file."""
        study = self.thickness_study
        if study is None or study.get("path") or self._active not in QUIET_JOBS:
            return False
        changed = (rm.standalone_sources_changed(self.registered) if self.registered is not None else
                   "the modal file is no longer in use")
        if changed:
            self._say(f"Not exported: {changed}.")
            return False
        path = path if path is not None else self._ask_save("plate_thickness_comparison.json")
        if not path:
            return False
        self._sync_extras()
        written = self._write_safely(path, rft.JSON_SUFFIX, False, self._say, lambda *target: rft.write_export(
            ts.export_document(study, lambda method: rm.study_export_part(study, method)), *target))
        if written is None:
            return False
        for note in (self.export_note, self.nu_export_note, self.iso_export_note):
            note.setText(f"Exported: {written}")
        for name in (UNSAVED_FIT, UNSAVED_NU, UNSAVED_ISOTROPIC):
            self._keep(name)
        return True

    def open_thickness_study(self, path) -> bool:
        """Show a saved comparison of the two thickness methods. Nothing is solved."""
        try:
            study = rm.open_study(path)
        except rft.TuningRefused as error:
            self._say(f"Not opened: {error}")
            return False
        self._say("")
        if self.registered is not None:
            self.release_registered()
        self._clear_result()
        self._clear_isotropic()
        self._build_registered_form()
        self._enter(rm.WORKFLOW_ISOTROPIC if study["form"] == ts.ISOTROPIC_FORM else rm.WORKFLOW_ORTHOTROPIC)
        study["path"] = str(path)
        self.request = None
        self.thickness_study, self.shown_method = study, ""
        self.show_method(ts.UNIFORM)
        text = f"Saved thickness comparison opened: {Path(path).name}. No calculation was run."
        for note in (self.saved_note, self.nu_saved_note):
            note.setText(text)
            note.setVisible(True)
        self.iso_state.setText(text)
        self.state.setText(text)
        return True

    def use_saved_thickness(self) -> bool:
        """Take the measurements of the shown result into the entries."""
        profile = self.result_profile()
        if profile is None:
            return False
        self.thickness.load(profile)
        self.thickness_edited()
        return True

    def _build_thickness_results(self) -> QWidget:
        """The comparison of the thickness methods and the further checks, on the Results tab."""
        holder, inner = _card()
        self.thickness_card = holder
        inner.addWidget(_label("Plate thickness", "cardTitle"))
        self.thickness_method = _Choice("thicknessShown", ((ts.UNIFORM, "Uniform (U)"), (ts.VARIABLE, "Measured profile (V)")),
                                        "Result shown")
        self.thickness_method.changed.connect(lambda: self.show_method(self.thickness_method.value()))
        inner.addWidget(self.thickness_method)
        self.thickness_solution = ScrollSafeCombo()
        self.thickness_solution.setObjectName("tuningThicknessSolution")
        self.thickness_solution.setAccessibleName("Solution the checks and the pictures belong to")
        self.thickness_solution.activated.connect(lambda _i: self.show_solution(int(self.thickness_solution.currentData() or 1)))
        inner.addWidget(self.thickness_solution)
        self.thickness_note = _label("", "hint")
        inner.addWidget(self.thickness_note)
        self.thickness_parts = {}
        self.thickness_details = Fold("Thickness, modes and search in detail", name="Plate thickness: details")
        more = self.thickness_details.inner
        front = ("summary", "parameters", "counts")
        for key, title in (("summary", "Errors of both methods"), ("parameters", "Constants and bending stiffness"),
                           ("records", "Frequencies, each method at its own constants"),
                           ("direct", "Same constants, only the thickness differs"), ("influence", "Influence of the thickness points"),
                           ("diagnostics", "This solution: orientation, identifiability, limits"),
                           ("basis", "This solution on a finer Ritz basis"),
                           ("residuals", "Thickness measurements"), ("counts", "Stability with the number of records"),
                           ("attempts", "Every attempt of the search")):
            caption, box = _label(title, "sectionTitle"), QVBoxLayout()
            place = inner if key in front else more
            place.addWidget(caption)
            place.addLayout(box)
            self.thickness_parts[key] = (caption, box)
        self.thickness_pictures = {}
        for key, height in (("errors", 280), ("profile", 300), ("counts", 240), ("survey", 320)):
            self.thickness_pictures[key] = DrawnPicture(f"tuningThickness_{key}", height)
            (inner if key in ("errors", "counts") else more).addWidget(self.thickness_pictures[key])
        self.thickness_record = ScrollSafeCombo()
        self.thickness_record.setObjectName("tuningThicknessRecord")
        self.thickness_record.setAccessibleName("Record whose shapes are compared")
        self.thickness_record.activated.connect(lambda _index: self._draw_thickness_shapes())
        more.addWidget(self.thickness_record)
        self.thickness_shapes = DrawnPicture("tuningThickness_shapes", 250)
        more.addWidget(self.thickness_shapes)
        inner.addWidget(self.thickness_details)
        self.mode_count_button = Button("Check stability with the number of records")
        self.mode_count_button.setObjectName("tuningModeCount")
        self.mode_count_button.clicked.connect(lambda: self.run_mode_count())
        row = QHBoxLayout()
        row.addWidget(self.mode_count_button)
        self.solution_check_button = Button("Check thickness points and basis")
        self.solution_check_button.setObjectName("tuningSolutionCheck")
        self.solution_check_button.clicked.connect(lambda: self.run_solution_check())
        row.addWidget(self.solution_check_button)
        row.addStretch(1)
        inner.addLayout(row)
        holder.setVisible(False)
        return holder

    def _draw_thickness_shapes(self) -> None:
        """Experiment, U and V of one record in one colour scale."""
        study, record = self.thickness_study, self.thickness_record.currentData()
        self.thickness_shapes.show_drawing(None if study is None or record is None else (
            lambda w, h, s: tm.shape_picture(study, *self._pair(), record, w, h, s)))

    def _pair(self) -> tuple:
        return self.thickness_pair[ts.UNIFORM], self.thickness_pair[ts.VARIABLE]

    def _show_thickness(self) -> None:
        if not hasattr(self, "thickness_card"):
            return
        study, profile, result = self.thickness_study, self.result_profile(), self.result
        plate_result = result is not None and rm.is_standalone(self.block)
        shown = study is not None or profile is not None or self.mode_counts is not None or plate_result or (
            self.iso_block is not None or self.nu_block is not None)
        self.thickness_card.setVisible(shown)
        self.thickness_method.setVisible(study is not None)
        tables = dict.fromkeys(self.thickness_parts, ((), ()))
        pictures = dict.fromkeys(self.thickness_pictures)
        said = []
        if study is not None:
            if self.shown_method:
                self.thickness_method.set_value(self.shown_method)
            self.thickness_method.buttons[1].setEnabled(ts.VARIABLE in study["results"])
            said.append("Comparison incomplete: " + study["incomplete"] if study["incomplete"] else ts.NO_WINNER)
            u, v = self._pair()
            if study["links_note"]:
                said.append(study["links_note"])
            if ts.VARIABLE in study["results"]:
                tables.update(summary=(tm.SUMMARY_HEADERS, tm.summary_rows(study, u, v)),
                              parameters=(tm.PARAMETER_HEADERS, tm.parameter_rows(study, u, v)),
                              records=(tm.METHOD_HEADERS, tm.method_rows(study, u, v)),
                              direct=(tm.DIRECT_HEADERS, tm.direct_rows(study["direct"][0]) if study["direct"] else ()),
                              influence=(tm.INFLUENCE_HEADERS, tm.influence_rows(study, v)))
                pictures["errors"] = lambda w, h, s: tm.error_picture(study, u, v, w, h, s)
                said += [ts.correspondence_text(study), tm.SUMMARY_NOTE, tm.control_text(study, u)]
        if profile is not None:
            facts = td.evaluate(profile)
            tables["residuals"] = (tm.RESIDUAL_HEADERS, tm.residual_rows(facts))
            pictures["profile"] = lambda w, h, s: tm.profile_picture(profile, facts, w, h, s)
            said.append(tm.terms_text(facts["fit"]["terms"]))
        part = self._compared_part()
        if part is not None and (plate_result or self.iso_block is not None or self.nu_block is not None):
            said.append(rm.applicability_text(part["plate"]))
        number = self.shown_solution()
        solutions = range(1, len(part["minima"]) + 1) if part is not None and shown else ()
        if self.thickness_solution.count() != len(solutions):
            self.thickness_solution.clear()
            for k in solutions:
                self.thickness_solution.addItem(f"Solution {k}", k)
        self.thickness_solution.setVisible(len(solutions) > 1)
        self.thickness_solution.setCurrentIndex(number - 1 if solutions else -1)
        basis = self.basis_checks.get(number)
        if basis is not None:
            tables["basis"] = (tm.BASIS_HEADERS, tm.basis_rows(basis))
            said.append(tm.basis_text(basis))
        if plate_result and len(result.minima) >= number:
            tables["diagnostics"] = (tm.DIAGNOSTIC_HEADERS, tm.diagnostic_rows(result.minima[number - 1], result.parameter_names))
        if self.mode_counts is not None:
            counts = self.mode_counts
            tables["counts"] = (tm.COUNT_HEADERS, tm.count_rows(counts))
            pictures["counts"] = lambda w, h, s: tm.count_picture(counts, w, h, s)
        if plate_result:
            tables["attempts"] = (tm.ATTEMPT_HEADERS, tm.attempt_rows(result))
            block = self.block
            if tm.survey_of(result) is not None:
                pictures["survey"] = lambda w, h, s: tm.survey_picture(result, block["minima"], w, h, s)
        self.thickness_note.setText("\n".join(text for text in said if text))
        for key, (caption, box) in self.thickness_parts.items():
            headers, rows = tables[key]
            caption.setVisible(bool(rows))
            self._table(f"thickness_{key}", box if rows else None, headers, rows, max(len(headers) - 1, 0))
        for key, picture in self.thickness_pictures.items():
            picture.show_drawing(pictures[key])
        compared = (study["comparisons"].get(ts.UNIFORM) or {}) if study is not None and ts.VARIABLE in study["results"] else {}
        records = [int(r) for r, _hz in ((compared.get("solutions") or [{}])[0].get("shapes") or {}).get("records", ())]
        if records != [self.thickness_record.itemData(k) for k in range(self.thickness_record.count())]:
            self.thickness_record.clear()
            for record in records:
                self.thickness_record.addItem(f"Shapes of record {record}", record)
        self.thickness_record.setVisible(bool(records))
        self._draw_thickness_shapes()
        self.thickness_details.setVisible(any(tables[k][1] for k in tables if k not in ("summary", "parameters", "counts"))
                                          or any(pictures[k] for k in ("profile", "survey")))

    def set_ranges(self, **values) -> None:
        """Fill range fields (tests and checks): ``low_length=...``, ``high_length=...`` and so on; "" clears one."""
        self._build_registered_form()
        if any(str(value).strip() for value in values.values()):
            self.ranges_fold.expand()  # what was entered is in view
        for key, value in values.items():
            self.reg_ranges[key].setText(value if isinstance(value, str) else f"{value:g}")

    def set_plate(self, **values) -> None:
        """Fill the registered form (tests and checks): field texts by key, ``categories`` {name: category},
        ``length_axis``, ``width_axis``, ``linked``, ``material_axis``."""
        self._build_registered_form()
        for key, choice in self.reg_categories.items():
            if key in values.get("categories", {}):
                choice.set_value(values["categories"][key])
        for key in ("length_axis", "width_axis"):
            if key in values:
                self.reg_axes[key].set_value(values[key])
        if "material_axis" in values:
            self.reg_material_axis.set_value(values["material_axis"])
        if "linked" in values:
            self.reg_linked.setChecked(bool(values["linked"]))
        if "source_kind" in values:  # WORKSPACE-UX-02: where the values come from, as the user chose it
            if values["source_kind"]:
                self.reg_source_kind.set_value(values["source_kind"])
            else:
                self.reg_source_kind.clear()
        for key, field in self.reg_fields.items():
            if key in values:
                field.setText(values[key] if isinstance(values[key], str) else f"{values[key]:g}")
        if any(str(values.get(key, "")).strip() for key in ("E1", "E2", "G12")):
            self.reference_fold.expand()  # what was entered is in view

    def use_registered(self) -> bool:
        """Take the modal set, sources and registration of the comparison shown on Analyze. A refusal says what is
        missing; nothing is taken from a saved snapshot or from a comparison without a registration."""
        if self._active not in QUIET_JOBS:
            return False
        self._enter(rm.WORKFLOW_FE)
        if self._registered_source is None:
            self.registered_state.setText("Not available: this page is not connected to an Analyze page.")
            return False
        try:
            source = self._registered_source()
            rset = rm.load_registered(source)
        except (am.StepFailed, ValueError) as error:  # a refusal of the registered service is a ValueError
            self.release_registered(f"Not available: {error}")
            return False
        if self._active in ("check", "solid_check"):
            self._token += 1
            self._active, self._cancel = None, None
        for kind in self.paths:  # one source at a time: the INP route's files are released
            self.paths[kind] = ""
            self.fields[kind].setText("")
            self.fields[kind].setToolTip("")
        self._clear_result()
        self._clear_compatibility()
        self._clear_solid()
        self._table("inputs", None, (), (), 0)
        self._say("")
        if self.standalone:  # one source at a time: the standalone plate's file is released
            self._leave_standalone(rm.STANDALONE_NONE)
        self._apply_form_mode()
        self.registered, self.registered_data = rset, source
        self._drop_review()
        self.sources = rm.Sources(None, None, (), (), "", str(rset.source.get("experimental_file", "")),
                                  str(rset.source.get("experimental_sha256", "")), str(rset.source.get("modal_set_title", "")),
                                  rset.records)
        self._table("registered_identity", self.registered_identity_box, ("Registered set", "Value"),
                    rm.registered_identity_rows(rset), 1)
        self.registered_form.setVisible(True)
        self.registered_state.setText(f"Registered set in use: {len(rset.records)} records, {len(rset.labels)} measured "
                                      f"DOFs, registration {str(rset.registration.get('registration_hash', ''))[:12]}….")
        self._show_records()
        self._registered_changed()
        self.state.setText("Registered set taken. Enter the inputs, review the shapes and fix the correspondence.")
        self._refresh()
        return True

    def _leave_standalone(self, text: str) -> None:
        self.standalone, self.plate_path = False, ""
        if self.iso_block is not None and self.iso_saved_path is None:
            self._clear_isotropic()
        if self.nu_block is not None and self.nu_saved_path is None:
            self._clear_nu()
        self._forget_points()
        self.plate_field.setText("")
        self.plate_field.setToolTip("")
        self._table("standalone_identity", None, (), (), 0)
        self.standalone_identity_fold.setVisible(False)
        self.standalone_state.setText(text)
        self._show_quick_records()

    def fitted_sets(self) -> tuple:
        """(titles of the curve-fitted sets of the file in use, the place of the chosen one)."""
        source = self.registered.source if self.standalone and self.registered is not None else {}
        return tuple(source.get("fitted_sets") or ()), int(source.get("fitted_set_index") or 0)

    def choose_plate_file(self, path: Optional[str] = None, wanted: int = 0) -> bool:
        """PLATE-DIRECT-ESTIMATION-01: choose the modal file of a standalone plate and read its curve-fitted records in
        the background. Nothing else is needed: no INP, no ODB, no comparison on Analyze."""
        if self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_path("unv", str(Path(self.plate_path).parent) if self.plate_path else "")
        if not path:
            return False
        self._enter(rm.WORKFLOW_ORTHOTROPIC, rm.WORKFLOW_ISOTROPIC)
        if self._active in ("check", "solid_check"):
            self._token += 1
            self._active, self._cancel = None, None
        if self.registered is not None:
            self.release_registered()
        for kind in self.paths:  # one source at a time: the INP route's files are released
            self.paths[kind] = ""
            self.fields[kind].setText("")
            self.fields[kind].setToolTip("")
        self.sources = None
        self._clear_result()
        self._clear_compatibility()
        self._clear_solid()
        self._clear_sandwich()
        self._table("inputs", None, (), (), 0)
        self._say("")
        self.plate_path = str(path)
        self.plate_field.setText(Path(path).name)
        self.plate_field.setToolTip(str(path))
        self.standalone_state.setText("Reading the curve-fitted records...")
        self.state.setText("Reading the modal file...")
        return self._start("plate_read", lambda cancel, _s: rm.read_standalone(path, cancel, *((wanted,) if wanted else ())))

    def _use_standalone(self, pset: spe.PlateModalSet) -> None:
        """The records were read: the standalone plate route is in use, with the plate form in its card."""
        self.standalone = True
        self._apply_form_mode()
        self.registered, self.registered_data = pset, None
        self._drop_review()
        self.sources = rm.Sources(None, None, (), (), "", str(pset.source.get("experimental_path", "")),
                                  str(pset.source.get("experimental_sha256", "")), str(pset.source.get("modal_set_title", "")),
                                  pset.records)
        self._table("standalone_identity", self.standalone_identity_box, ("Standalone plate: modal set", "Value"),
                    rm.standalone_identity_rows(pset), 1)
        self.standalone_identity_fold.setVisible(True)
        self.registered_form.setVisible(True)
        self.registered_state.setText(rm.REGISTERED_NONE)
        self._forget_points()
        self.standalone_state.setText(f"Standalone plate in use: {len(pset.records)} curve-fitted records of "
                                      f"{pset.source.get('modal_set_title', '')}. The fit uses frequencies only; mode "
                                      "shapes are compared only in a shape review, with a point-coordinate document.")
        self._show_records()
        self._show_quick_records()
        self._apply_workflow()
        self._registered_changed()
        self.state.setText("Modal file read. Enter the plate, set the roles and fix the correspondence hypothesis.")

    def release_registered(self, text: str = "") -> None:
        """Forget the registered set (or the standalone plate's modal set), its review and its live result."""
        had = self.registered is not None
        self.registered, self.registered_data = None, None
        self._drop_review()
        self._table("registered_identity", None, (), (), 0)
        self.registered_form.setVisible(False)
        if self.standalone:
            self._leave_standalone(text or rm.STANDALONE_NONE)
            text = ""
        self.registered_state.setText(text or rm.REGISTERED_NONE)
        if had:
            self.sources = None
            self._clear_result()
            old = self._tables.pop("records", None)
            if old is not None:
                old.hide()  # never a stray window
                old.setParent(None)
                old.deleteLater()
            self.role_combos, self.rank_items = {}, {}
            self.state.setText("Choose the two files, take the comparison from Analyze, or choose a standalone plate's "
                               "modal file.")
        self._refresh()

    def analysis_changed(self) -> None:
        """The Analyze page changed. A registered set stays only while it is that page's current comparison."""
        if self.registered is None or self._registered_source is None or self.standalone:
            return
        try:
            now = self._registered_source()
            same = now["inputs"] is self.registered_data["inputs"] and now["analysis"] is self.registered_data["analysis"]
        except (am.StepFailed, ValueError, KeyError):
            same = False
        if not same:
            if self._cancel is not None and self._active in ("review", "registered_fit", "stability"):
                self._cancel.set()
                self._token += 1
                self._active, self._cancel = None, None
            self.release_registered("Released: the comparison on Analyze is no longer the one this set was taken from. "
                                    "Nothing of it is carried into a new calculation; take the current comparison again.")

    def take_fe_dimensions(self) -> bool:
        """An explicit import: the FE extents along the two chosen axes become the length and width, marked as such."""
        if self.registered is None or self.standalone:
            return False
        length = rm.fe_extent_mm(self.registered, self.reg_axes["length_axis"].value())
        width = rm.fe_extent_mm(self.registered, self.reg_axes["width_axis"].value())
        if length is None or width is None or length <= 0.0 or width <= 0.0:
            self.registered_check.setText("Not taken: choose the two FE axes first (the registration must state the FE "
                                          "length unit, and the FE model must have an extent along them).")
            return False
        self.set_plate(length=f"{length:.6g}", width=f"{width:.6g}",
                       categories={"length": rre.IMPORTED_FE, "width": rre.IMPORTED_FE})
        return True

    def _correspondence_signature(self) -> tuple:
        tracked = self.tracked_chosen()  # a standalone review fixes nothing unless its branches are to be followed
        return (tuple(sorted(self.roles().items())), self.declared.text().strip(), tracked,
                None if self.review is None or (self.standalone and not tracked)
                else (self.review["set_identity"], self.review["plate_identity"]))

    def tracked_chosen(self) -> bool:
        return bool(self.standalone and self.reg_fields and self.track_check.isChecked())

    def _track_toggled(self) -> None:
        """Following the branches was chosen or withdrawn: what was fixed before meant something else, so the fixing
        goes and a live result of the other kind of fit is cleared."""
        self._unfix()
        self._stale_registered_result()
        self._refresh()

    def _fix_toggled(self, on: bool) -> None:
        self._fixed_signature = self._correspondence_signature() if on else None
        self._stale_registered_result()
        self._refresh()

    def _unfix(self) -> None:
        self._fixed_signature = None
        if self.reg_fields and self.reg_fixed.isChecked():
            self.reg_fixed.blockSignals(True)
            self.reg_fixed.setChecked(False)
            self.reg_fixed.blockSignals(False)

    def _drop_review(self, unfix: bool = True) -> None:
        """``unfix`` False: a standalone plate's review went out of date. Its hypothesis of section 2 never rested on
        the review, so the fixing stays."""
        self.review, self._review_plate, self._review_key = None, None, None
        self.review_table = None
        self.shape_plot_data = b""
        for key, (caption, _box) in self.review_boxes.items():
            self._table(key, None, (), (), 0)
            caption.setVisible(False)
        if self.reg_fields:
            self.review_summary.setVisible(False)
            self.review_note.setText(rm.STANDALONE_RANK_NOTE if self.standalone else rm.RANK_ONLY_NOTE)
            for widget in (*self._shape_view, self.shape_limits, self.shape_export_button, self.shape_export_note,
                           self.review_mac_plot):
                widget.setVisible(False)
            self.shape_plot.clear()
            self.review_mac_plot.clear()
        if self.reg_fields and self.track_check.isChecked():  # the choice rested on the review that is gone
            self.track_check.blockSignals(True)
            self.track_check.setChecked(False)
            self.track_check.blockSignals(False)
            unfix = True
            self._stale_registered_result()
        if unfix:
            self._unfix()

    def _stale_registered_result(self) -> None:
        if self.registered is not None and self.result is not None and self.saved_path is None and self._active is None:
            self._clear_result()
            self.request = None
            self.state.setText(rm.STALE_TEXT)

    def _registered_changed(self) -> None:
        """An input of the registered form was edited: the review made for other inputs, the fixing and a live result of
        other inputs are dropped at once, and what is still missing is said."""
        if self.registered is None:
            return
        plate, problems = self._plate()
        if self.review is not None and (plate is None or plate != self._review_plate):
            self._drop_review(unfix=not self.standalone)
        self._stale_registered_result()
        self._stale_isotropic()
        self._stale_nu()
        if self.standalone and self.nu_form() and self.workflow == rm.WORKFLOW_ORTHOTROPIC:
            problems = self._nu_plate()[1]  # nu12 is not an input of the estimated-nu12 form
        self.registered_check.setText("Not ready: " + " ".join(problems) if problems else "")
        self.registered_check.setVisible(bool(problems))
        self._refresh()

    def review_shapes(self) -> bool:
        """The MAC of every record against every Ritz rank at the reference constants, in the background."""
        if self.registered is None or self._active is not None:
            return False
        plate, problems = self._plate()
        if problems:
            self._say("Not reviewed: " + " ".join(problems))
            return False
        if self.standalone:
            return self._review_standalone(plate)
        try:
            degree = int(self.degree.text())
            if not 4 <= degree <= 24:
                raise ValueError
        except ValueError:
            self._say("Not reviewed: the Ritz basis degree must be a whole number between 4 and 24.")
            return False
        self._say("")
        self._drop_review()
        rset = self.registered
        self._review_plate = plate
        self.state.setText("Evaluating the Ritz shapes at the registered points...")
        return self._start("review", lambda _cancel, _s: rre.shape_review(rset, plate, degree))

    # ------------------------------------------------------------------ PLATE-DIRECT-SHAPE-REVIEW-01: the standalone review

    def _dialog_points(self, start: str) -> str:
        path, _f = QFileDialog.getOpenFileName(self, "Choose the point-coordinate document", start, rm.POINTS_FILTER)
        return path

    def _dialog_save_review(self, start: str) -> str:
        path, _f = QFileDialog.getSaveFileName(self, "Export shape review", start, rm.SHAPE_REVIEW_FILTER, options=ASKED_LATER)
        return path

    def _forget_points(self) -> None:
        self.mapping = None
        self._outdate_shapes()
        if getattr(self, "iso_block", None) is not None and self.iso_saved_path is None and (
                not self.keep_result_with_points or self.iso_block.get("shapes") is not None or self.registered is None
                or self.iso_block.get("set_identity") != self.registered.identity):
            self._clear_isotropic()
        if not self.reg_fields:
            return
        self.points_field.setText("")
        self.points_field.setToolTip("")
        self.points_state.setText(rm.MAPPING_NONE)
        self._table("points_identity", None, (), (), 0)
        for _caption, field in self.map_fields.values():
            field.blockSignals(True)
            field.setText("")
            field.blockSignals(False)
        for check, _hint in self.map_checks.values():  # a statement about one document is never carried to another
            check.blockSignals(True)
            check.setChecked(False)
            check.blockSignals(False)

    def choose_points_file(self, path: Optional[str] = None) -> bool:
        """Choose the document that gives the measurement points their x, y on the plate. It is read once, with its
        SHA-256; every statement about an earlier document is cleared."""
        if not self.standalone or self.registered is None or self._active not in QUIET_JOBS:
            return False
        start = str(Path(self.mapping.source["path"]).parent) if self.mapping is not None else ""
        path = path if path is not None else self._ask_points(start)
        if not path:
            return False
        self._drop_review(unfix=False)
        self._forget_points()
        try:
            mapping = rm.read_point_coordinates(path)
        except rm.ReadFailed as error:
            self.points_state.setText(f"Not read: {error}")
            self._say(f"The point-coordinate document was not read: {error}")
            self._refresh()
            return False
        self._use_mapping(mapping, path)
        return True

    def use_file_points(self, placement: spe.GeometryPlacement, length_mm: float, width_mm: float) -> str:
        """GUI-PREVIEW-R2: the measurement points of the modal file itself, placed on the plate as the user states it. The
        refusal, or "". Like a new document it clears every earlier statement."""
        if not self.standalone or self.registered is None or self._active not in QUIET_JOBS:
            return "no modal file is in use"
        try:
            mapping = spe.embedded_mapping(self.registered, placement, length_mm, width_mm)
        except rft.TuningRefused as error:
            return str(error)
        if self.mapping is not None and self.mapping.identity == mapping.identity:
            return ""
        self._drop_review(unfix=False)
        self._forget_points()
        self._use_mapping(mapping, mapping.source["path"])
        return ""

    def _use_mapping(self, mapping: spe.PointMapping, path) -> None:
        self.mapping = mapping
        self.mapping_fold.expand()  # MANUAL-USER-UX-01: what was read and what is to be stated about it is in view
        self._points_edited()
        self.points_field.setText(Path(path).name)
        self.points_field.setToolTip(str(path))
        self._table("points_identity", self.points_identity_box, ("Point-coordinate document", "Value"),
                    rm.mapping_identity_rows(mapping), 1)
        self.points_state.setText(f"Document read: {len(mapping.point_ids)} points. State below where it comes from and "
                                  "what it means; the program verifies none of it.")
        self._say("")
        self._refresh()

    # ---------------------------------------------------------------------------------------------- GUI-PREVIEW-R2

    def _compared_part(self) -> Optional[dict]:
        """The part of the shown standalone result that a comparison of its solutions belongs to."""
        if self.workflow == rm.WORKFLOW_ISOTROPIC:
            return self.iso_block
        return self.nu_block if self.nu_block is not None else self.block if rm.is_standalone(self.block) else None

    def comparison(self) -> Optional[dict]:
        """The solutions of the shown result side by side, when that was calculated for exactly this result."""
        part, found = self._comparison
        return found if part is not None and part is self._compared_part() else None

    def _comparison_to_save(self, part: Optional[dict]) -> Optional[dict]:
        """The comparison as it is exported, with the stated measurement ranges its mass and thickness effects use."""
        if part is None or self._comparison[0] is not part or self._comparison[1] is None:
            return None
        ranges, problems = rm.parse_ranges(self._range_texts(), None)
        return dict(self._comparison[1], input_ranges={} if problems else {
            name: list(ranges[name]) for name in ("mass", "thickness") if name in ranges})

    def _mapping_stated(self) -> bool:
        return self.mapping is not None and not spe.statement_problems(self.mapping_statement())

    def run_comparison(self) -> bool:
        """Every solution of the shown live result at its own values, in the background; with shapes when the positions of
        the measurement points are stated completely. Nothing is fitted and nothing is chosen."""
        part = self._compared_part()
        saved = (self.iso_saved_path if self.workflow == rm.WORKFLOW_ISOTROPIC else
                 self.nu_saved_path if self.nu_block is not None else self.saved_path)
        if part is None or saved is not None or self.registered is None or self._active is not None or not part["minima"]:
            return False
        statement = self.mapping_statement() if self.mapping is not None else None
        mapping = self.mapping if statement is not None and not spe.statement_problems(statement) else None
        self._compare_points = (self.mapping, statement)
        fixed = part is self.block
        tracking = self._run_tracking if fixed and spe.is_tracked(part) else None
        pset, result, request, review = self.registered, self.result if fixed else None, self.request, self._run_review
        return self._start("comparison", lambda cancel, solved: (part, rm.run_comparison(
            pset, part, result, mapping, statement if mapping is not None else None, request, review, tracking, cancel, solved)))

    def clear_points(self) -> bool:
        if not self.standalone or self._active not in QUIET_JOBS:
            return False
        self._drop_review(unfix=False)
        self._forget_points()
        self._refresh()
        return True

    def set_mapping(self, **values) -> None:
        """Enter the statements about the document (for tests and scripted use): evidence, carryover, frame, normal,
        session."""
        for key in ("evidence", "carryover"):
            if key in values:
                self.map_fields[key][1].setText(str(values[key]))
        for key in ("frame", "normal", "session"):
            if key in values:
                self.map_checks[key][0].setChecked(bool(values[key]))

    def mapping_statement(self) -> spe.MappingStatement:
        return spe.MappingStatement(self.map_fields["evidence"][1].text().strip(), self.map_checks["frame"][0].isChecked(),
                                    self.map_checks["normal"][0].isChecked(), self.map_checks["session"][0].isChecked(),
                                    self.map_fields["carryover"][1].text().strip())

    def _mapping_edited(self) -> None:
        """A statement about the document changed: a review made under other statements is dropped at once."""
        self._points_edited()
        if self.standalone and self.review is not None:
            self._drop_review(unfix=False)
        self._refresh()

    def _degree(self) -> Optional[int]:
        try:
            degree = int(self.degree.text())
        except ValueError:
            return None
        return degree if 4 <= degree <= 24 else None

    def _review_standalone(self, plate: rre.Plate) -> bool:
        """The shape review of a standalone plate, in the background. Every refusal is said: a missing document or
        statement leaves the frequency-only diagnostic as it was."""
        degree = self._degree()
        if degree is None:
            self._say("Not reviewed: the Ritz basis degree must be a whole number between 4 and 24.")
            return False
        pset, mapping, statement = self.registered, self.mapping, self.mapping_statement()
        try:
            spe.check_review(pset, mapping, statement if mapping is not None else None, plate)  # before any thread
        except rft.TuningRefused as refusal:
            self._say(f"Not reviewed: {refusal}")
            return False
        self._say("")
        self._drop_review(unfix=False)
        self._review_plate = plate
        self._review_key = spe.review_key(pset, mapping, statement, plate, degree)
        self.state.setText("Evaluating the Ritz shapes at the documented points...")
        return self._start("review", lambda _cancel, _s: rm.run_shape_review(pset, mapping, statement, plate, degree))

    def current_review(self, plate: Optional[rre.Plate]) -> Optional[dict]:
        """The standalone review, while it is the review of the present file, document, statements, plate and degree."""
        if not self.standalone or self.review is None or self.registered is None or plate is None:
            return None
        key = spe.review_key(self.registered, self.mapping, self.mapping_statement(), plate, self._degree())
        return self.review if key == self._review_key else None

    def _show_standalone_review(self, review: dict) -> None:
        self.review = review
        self.review_note.setText(rm.SHAPE_REVIEW_NOTE)
        tables = {"reg_frame": (("Item", "Value"), rm.frame_rows(review), 1),
                  "reg_mac": (rm.review_headers(review), rm.review_rows(review), 0),
                  "plate_shape_records": (rm.SHAPE_RECORD_HEADERS, rm.shape_record_rows(review), 7),
                  "plate_shape_ambiguous": (rm.SHAPE_AMBIGUOUS_HEADERS, rm.shape_ambiguous_rows(review), 3),
                  "plate_shape_groups": (rm.SHAPE_GROUP_HEADERS, rm.shape_group_rows(review), 1)}
        for key, (headers, rows, stretch) in tables.items():
            caption, box = self.review_boxes[key]
            caption.setVisible(bool(rows) or key in ("plate_shape_ambiguous", "plate_shape_groups"))
            self._table(key, box, headers, rows or (("none",) + ("",) * (len(headers) - 1),), stretch)
        self.review_mac_plot_data = self._picture(self.review_mac_plot, lambda w, h, s: rm.review_mac_plot(review, w, h, s),
                                                  100 + 30 * len(review["records"]))
        self.review_boxes["reg_frame"][0].setText(rm.SHAPE_FRAME_TITLE)
        self.review_boxes["reg_mac"][0].setText("Shape review: the full MAC matrix of the records against the Ritz modes "
                                                "(diagnostic, no pairing)")
        self.shape_limits.setText(rm.shape_limitations_text(review))
        self.shape_limits.setVisible(True)
        self.shape_export_button.setVisible(True)
        self.shape_export_note.setText("")
        self.shape_export_note.setVisible(False)
        for combo, items in ((self.shape_record, [(f"{record} ({hz:.2f} Hz)", record) for record, hz in review["records"]]),
                             (self.shape_rank, [(f"{rank} ({hz:.2f} Hz)", rank)
                                                for rank, hz in zip(review["ranks"], review["ritz_hz"])])):
            combo.blockSignals(True)
            combo.clear()
            for text, data in items:
                combo.addItem(text, data)
            combo.blockSignals(False)
        for widget in self._shape_view:
            widget.setVisible(True)
        self._shape_record_changed()
        self._show_review_correspondence()
        mapping = review["mapping"]
        self.state.setText(f"Shapes reviewed at the reference constants: {len(review['records'])} records against "
                           f"{len(review['ranks'])} Ritz modes on {review['dof_count']} measured DOFs; point mapping "
                           + ("CONDITIONAL (carried over from another session)." if mapping["conditional"] else
                              "declared, not verified."))

    def _shape_record_changed(self) -> None:
        """Another record is drawn: the Ritz mode beside it is the one the MAC table shows as most alike. The reader may
        choose any other; the choice is a view and is stored nowhere."""
        if self.review is None or not self.standalone:
            return
        record = self.shape_record.currentData()
        row = next((r for r in self.review.get("records_review", ()) if r["record"] == record), None)
        if row is not None:
            index = self.shape_rank.findData(row["best_rank"])
            if index >= 0 and index != self.shape_rank.currentIndex():
                self.shape_rank.setCurrentIndex(index)  # draws
                return
        self._show_shape_plot()

    def _show_shape_plot(self) -> None:
        if self.review is None or not self.standalone:
            return
        record, rank = self.shape_record.currentData(), self.shape_rank.currentData()
        if record is None or rank is None:
            return
        width = max(400, self.shape_plot.width() or 900)
        ratio = self.devicePixelRatioF()
        self.shape_plot_data = rm.shape_plot(self.review, record, rank, width, 400, ratio) or b""
        pixmap = QPixmap()
        if self.shape_plot_data and pixmap.loadFromData(self.shape_plot_data, "PNG"):
            pixmap.setDevicePixelRatio(ratio)
            self.shape_plot.setPixmap(pixmap)
            self.shape_plot.setFixedHeight(400)

    def export_shape_review(self, path: Optional[str] = None) -> bool:
        """The shown shape review as a JSON record and a readable text beside it. It is a diagnostic record of its own:
        no fit is needed for it and none is made."""
        if not self.standalone or self.review is None or self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_save_review("standalone_plate_shape_review.json")
        if not path:
            return False
        files = self._write_safely(path, rft.JSON_SUFFIX, True, self._say,
                                   lambda *target: rm.write_shape_review(self.review, *target))
        if files is None:
            return False
        written, text = files
        self.shape_export_note.setText(f"Shape review exported: {written} and {text.name}")
        self.shape_export_note.setVisible(True)
        return True

    def _show_review(self, review: dict) -> None:
        if review.get("schema") == spe.SHAPE_SCHEMA:
            self._show_standalone_review(review)
            return
        self.review_boxes["reg_frame"][0].setText("How the Ritz rectangle is tied to the registered frame")
        self.review_boxes["reg_mac"][0].setText("Shape review: MAC of the records against the Ritz modes")
        self.review = review
        self.review_note.setText(rm.REVIEW_NOTE)
        tables = {"reg_frame": (("Item", "Value"), rm.frame_rows(review), 1),
                  "reg_mac": (rm.review_headers(review), rm.review_rows(review), 0)}
        for key, (headers, rows, stretch) in tables.items():
            caption, box = self.review_boxes[key]
            caption.setVisible(True)
            self._table(key, box, headers, rows, stretch)
        self._show_review_correspondence()
        self.state.setText(f"Shapes reviewed at the reference constants: {len(review['records'])} records against "
                           f"{len(review['ranks'])} Ritz modes on {review['dof_count']} measured DOFs.")

    def _show_review_correspondence(self) -> None:
        """The correspondence that section 2 states now, against the reviewed shapes. Nothing is assigned here."""
        self.review_table = None
        if self.review is None or self.registered is None:
            return
        try:
            observations = self.build_request().observations
            rft.validate_correspondence(observations)
            if self.standalone:
                table = spe.review_correspondence(self.review, self.registered, self.mapping, self.mapping_statement(),
                                                  self._review_plate, observations)
            else:
                table = rre.review_correspondence(self.review, self.registered, self._review_plate, observations)
        except (ValueError, KeyError) as error:
            for key in ("reg_correspondence", "reg_groups"):
                self._table(key, None, (), (), 0)
                self.review_boxes[key][0].setVisible(False)
            self.review_summary.setText(f"The correspondence of section 2 cannot be compared: {error}")
            self.review_summary.setVisible(True)
            return
        self.review_table = table
        caption, box = self.review_boxes["reg_correspondence"]
        caption.setVisible(True)
        self._table("reg_correspondence", box, rm.CORRESPONDENCE_HEADERS, rm.correspondence_table_rows(table), 8)
        caption, box = self.review_boxes["reg_groups"]
        rows = rm.group_rows(table)
        caption.setVisible(bool(rows))
        self._table("reg_groups", box, rm.GROUP_HEADERS, rows, 2)
        self.review_summary.setText(rm.correspondence_summary_text(table) + (
            " This compares your frequency-rank hypothesis with the reviewed shapes; it changes neither the hypothesis "
            "nor the fit, and no record is excluded by it." if self.standalone else ""))
        self.review_summary.setVisible(True)

    def _run_registered(self) -> bool:
        plate, problems = self._plate()
        if problems:
            self._say("Not started: " + " ".join(problems))
            self._mark_problems(problems)
            return False
        try:
            request = self.build_request()
            if not request.search_factor > 1.0:
                raise ValueError("The search range factor must exceed 1.")
            if not 4 <= request.degree <= 24:
                raise ValueError("The Ritz basis degree must be between 4 and 24.")
            ranges = {}
            tracking = None
            if self.standalone:
                review = self.current_review(plate)  # untracked: a diagnostic beside the result, never read by the fit
                ranges, range_problems = self._ranges()
                if range_problems:
                    raise ValueError("Ranges not usable: " + " ".join(range_problems))
                if self.tracked_chosen():  # PLATE-DIRECT-TRACKED-FIT-01: never a silent rank-only fit instead
                    if review is None:
                        self._say(rm.TRACK_NEEDS_REVIEW)
                        return False
                    tracking = (self.mapping, self.mapping_statement())
                    spe.tracked_request(self.registered, tracking[0], tracking[1], plate, request, review)
                else:
                    spe.check_request(self.registered, plate, request)  # every refusal, before anything starts
                if self.thickness.method == ts.COMPARE:
                    ts.check(plate, self.thickness.profile(plate.length_mm, plate.width_mm)[0], ts.FIXED_FORM)
            else:
                review = self.review if rre.review_is_current(self.review, self.registered, plate, request.degree) else None
                rre.tracked_request(self.registered, plate, request, review)  # every refusal, before anything starts
            if len(request.fit_rows()) <= len(rft.PARAMETERIZATIONS[request.parameterization]):
                raise ValueError(f"{len(request.fit_rows())} FIT frequencies cannot determine "
                                 f"{len(rft.PARAMETERIZATIONS[request.parameterization])} parameters; keep more in the fit.")
        except (ValueError, KeyError) as error:
            self._say(f"Not started: {error}")
            return False
        if not self.reg_fixed.isChecked() or self._fixed_signature != self._correspondence_signature():
            self._unfix()
            self._say("Not started: the record -> Ritz rank correspondence is not fixed. Review it and tick the fixing "
                      "statement; a fit never starts on a correspondence nobody fixed.")
            self._mark_problems((), fixed=False)
            return False
        text = (rm.standalone_confirmation_text(self.registered, plate, request, ranges, review, tracking is not None,
                                                self.review_table) + self._thickness_text(plate) if self.standalone else
                rm.confirmation_text(self.registered, plate, request, review is not None, self.review_table))
        if not self._ask_confirm("Run one research fit", text):
            self._say("")
            self.state.setText("Not started: the calculation was not confirmed.")
            return False
        self._say("")
        self._clear_result()
        self.request = request
        source, rset = self.registered_data, self.registered
        self._run_plate, self._run_review, self._run_tracking = plate, review, tracking
        self._note_profile(plate)
        if self.standalone and self.thickness.method == ts.COMPARE:
            uniform = plate
            return self._start_study(ts.FIXED_FORM, plate, request, lambda p, r, cancel, told: spe.run_estimation(
                rset, p, r, cancel, told, ranges if p == uniform else None), self.mapping if self._mapping_stated() else None,
                self.mapping_statement() if self._mapping_stated() else None, review, tracking)
        self.state.setText("Checking the source files and fitting...")
        if self.standalone:
            return self._start("registered_fit", lambda cancel, solved: rm.run_standalone(rset, plate, request, ranges,
                                                                                           cancel, solved, review, tracking))
        return self._start("registered_fit", lambda cancel, solved: rm.run_registered(source, rset, plate, request, review,
                                                                                       cancel, solved))

    def _show_registered(self, block: dict) -> None:
        """The registered route's statements, stiffnesses, constants, branches and correspondence of a result."""
        self.block = block
        self.registered_results.setVisible(True)
        self.registered_details.setVisible(True)
        verdict = block["presentation"]["verdict"]
        standalone = rm.is_standalone(block)
        self.presentation.setText(rm.presentation_text(block) + " | " + (block["label"] if standalone else rre.LABEL))
        tracked = spe.is_tracked(block) and standalone
        for widget in self._registered_titles:
            widget.setVisible(not standalone or tracked)  # a tracked standalone fit has branches and shape tables too
        self.branch_fold.setVisible(not standalone or tracked)
        self._set_tiles(self.plate_tiles, rm.plate_tiles(block))
        for widget in self._standalone_titles:
            widget.setVisible(standalone)
        self.mac_change_title.setVisible(tracked)
        self.result_frame_title.setText("How the measurement points were placed on the plate (declared, not verified)"
                                        if tracked else "How the Ritz rectangle was tied to the registered frame")
        self._table("plate_mac_change", self.registered_result_boxes["plate_mac_change"], rm.MAC_CHANGE_HEADERS,
                    rm.mac_change_rows(block) if tracked else (), 10)
        self._table("plate_minima", self.registered_result_boxes["plate_minima"], rm.competing_headers(block),
                    rm.competing_rows(block) if standalone else (), 0)
        self._table("plate_identities", self.registered_result_boxes["plate_identities"], rm.identity_headers(block),
                    rm.identity_rows(block) if standalone else (), 7)
        self.identity_statement.setText(rm.ambiguity_text(block) if standalone else "")
        self.presentation.setProperty("state", "chosen" if verdict == rre.SUPPORTED_ESTIMATE else "blocked")
        self.presentation.style().unpolish(self.presentation)
        self.presentation.style().polish(self.presentation)
        boxes = self.registered_result_boxes
        self._table("reg_statements", boxes["reg_statements"], ("Statement", "Verdict", "Basis"), rm.statement_rows(block), 2)
        self.error_line.setText(rm.error_line_text(rm.statement_rows(block)))
        self._table("reg_stiffness", boxes["reg_stiffness"], rm.STIFFNESS_HEADERS, rm.stiffness_rows(block), 2)
        self.stiffness_note.setText(block["stiffness"]["note"] + f" Surface mass {block['stiffness']['surface_mass_kg_m2']:.5g} "
                                    "kg/m² (computed from the declared mass and plan).")
        self._table("reg_constants", boxes["reg_constants"], rm.CONSTANT_HEADERS, rm.constant_rows(block), 2)
        self.constants_note.setText(rm.constants_note(block))
        self._table("reg_branch", boxes["reg_branch"], rm.BRANCH_HEADERS, rm.branch_rows(block), 8)
        self.branch_statement.setText(block["branch"].get("statement", ""))
        fitted, reference = block["correspondence"].get("fitted"), block["correspondence"].get("reference")
        self._table("reg_fitted", boxes["reg_fitted"], rm.CORRESPONDENCE_HEADERS,
                    rm.correspondence_table_rows(fitted) if fitted else (), 8)
        self._table("reg_fitted_groups", boxes["reg_fitted_groups"], rm.GROUP_HEADERS, rm.group_rows(fitted) if fitted else (), 2)
        self._table("reg_reference", boxes["reg_reference"], rm.CORRESPONDENCE_HEADERS,
                    rm.correspondence_table_rows(reference) if reference else (), 8)
        self._table("reg_result_frame", boxes["reg_result_frame"], ("Item", "Value"), rm.frame_rows(block), 1)
        self._show_uncertainty(self.uncertainty)  # and the summary with it

    # ---------------------------------------------------------------------------------------------- ABM-AUD-6

    def _range_texts(self) -> dict:
        return {key: field.text() for key, field in self.reg_ranges.items()}

    def _ranges(self) -> tuple:
        """({input: (low, high)}, problems) of the range fields against the entered plate."""
        plate, _problems = self._plate()
        texts = self._range_texts()
        if (self.standalone and self.thickness.method == ts.VARIABLE
                and any(texts[f"{end}_thickness"].strip() for end in ("low", "high"))):
            return {}, ["A thickness range belongs to the uniform plate. With the measured profile the influence of the points is "
                        "shown by the comparison of both methods; clear the range."]
        return rm.parse_ranges(texts, plate)

    def _ranges_changed(self) -> None:
        """A range was edited: an assessment made for other ranges is dropped at once; the fit itself is not touched."""
        if self.registered is None:
            return
        _ranges, problems = self._ranges()
        self.ranges_check.setText("Ranges not usable: " + " ".join(problems) if problems else "")
        self.ranges_check.setVisible(bool(problems))
        if self.uncertainty is not None and self.saved_path is None and self._active is None:
            self._show_uncertainty(None)
            self.state.setText("The ranges changed: the previous assessment was cleared. Assess again for these ranges.")
        if (self.standalone and rm.is_standalone(self.block) and self.result is not None and self.saved_path is None
                and self._active is None):
            # the moduli over the stated thickness follow by exact scaling: shown for the range on the page, no refit
            try:
                span = None if problems else spe.thickness_range_of(self._run_plate, _ranges)
            except rft.TuningRefused:
                span = None
            if span != self.block.get("thickness_range_mm"):
                self.block["thickness_range_mm"] = span
                spe.complete(self.block, self.result)
                boxes = self.registered_result_boxes
                self._table("reg_constants", boxes["reg_constants"], rm.CONSTANT_HEADERS, rm.constant_rows(self.block), 2)
                self.constants_note.setText(rm.constants_note(self.block))
                self._show_summary()
        self._refresh()

    def run_uncertainty(self) -> bool:
        """The sensitivity of the shown estimate to its inputs and its values over the stated ranges, in the background."""
        if (self.registered is None or self.block is None or self.result is None or self.saved_path is not None
                or self._active is not None or self.request is None):
            return False
        ranges, problems = self._ranges()
        if problems:
            self._say("Not assessed: " + " ".join(problems))
            return False
        self._say("")
        self._show_uncertainty(None)
        source, rset, plate, review = self.registered_data, self.registered, self._run_plate, self._run_review
        request, result = self.request, self.result
        self.state.setText("Assessing the inputs: the same fit is repeated with one input changed at a time...")
        if self.standalone:
            tracking = self._run_tracking if spe.is_tracked(self.block) else None
            if spe.is_tracked(self.block) and tracking is None:
                self._say("Not assessed: the tracked result has no live point mapping; nothing is refitted by rank instead.")
                return False
            block = self.block  # the result's own part: the service checks the tracking context against it
            return self._start("uncertainty", lambda cancel, solved: rm.run_standalone_uncertainty(
                rset, plate, request, result, ranges, cancel, solved, tracking, block))
        return self._start("uncertainty", lambda cancel, solved: rm.run_uncertainty(source, rset, plate, request, review,
                                                                                   result, ranges, cancel, solved))

    def _show_uncertainty(self, uncertainty: Optional[dict]) -> None:
        self.uncertainty = uncertainty
        boxes = self.registered_result_boxes
        if uncertainty:
            self.uncertainty_fold.expand()  # an assessment that was just made or reopened is shown, not hidden
            self._table("reg_unc_inputs", boxes["reg_unc_inputs"], rm.UNCERTAINTY_INPUT_HEADERS,
                        rm.uncertainty_input_rows(uncertainty), 2)
            self._table("reg_unc_sensitivity", boxes["reg_unc_sensitivity"], rm.SENSITIVITY_HEADERS,
                        rm.uncertainty_sensitivity_rows(uncertainty), 1)
            self._table("reg_unc_ranges", boxes["reg_unc_ranges"], rm.RANGE_HEADERS, rm.uncertainty_range_rows(uncertainty), 1)
        else:
            for key in ("reg_unc_inputs", "reg_unc_sensitivity", "reg_unc_ranges"):
                self._table(key, None, (), (), 0)
        competing = (uncertainty is None and rm.is_standalone(self.block)
                     and self.block["presentation"]["verdict"] in (spe.COMPETING, spe.COMPETING_TRACKED))
        self.uncertainty_note.setText(rm.STANDALONE_UNCERTAINTY_COMPETING if competing else rm.uncertainty_text(uncertainty))
        self._show_summary()

    def _show_summary(self) -> None:
        """The ten-point summary of the shown result, from what is on the page now: of a plate route in its own part, of the
        INP route (MAT-6) in the overview."""
        self._table("reg_summary", None, (), (), 0)  # the blocks shown before, if any
        if self.overview_frame is not None:
            self.overview_frame.hide()
            self.overview_frame.setParent(None)
            self.overview_frame.deleteLater()
            self.overview_frame = None
        self.summary_labels = []
        fe = self._fe_result()
        self.overview_fold.setVisible(fe)
        self.report_area.setVisible(fe)
        self._show_ways()
        self._show_report()
        if self.result is None or (self.block is None and not fe):
            return
        frame = QFrame()  # wrapped words, not a table: a table cell would cut every sentence
        frame.setObjectName("tuning_reg_summary")
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        rows = (rm.fe_summary_rows(self.result, self.stability, self._source_identity()) if fe else
                rm.summary_rows(self.result, self.block, self.stability, self.uncertainty))
        for index, (title, text) in enumerate(rows, start=1):
            head, body = _label(title, "sectionTitle"), _label(text)
            head.setObjectName(f"summaryTitle_{index}")
            body.setObjectName(f"summaryPoint_{index}")
            body.setTextFormat(Qt.TextFormat.PlainText)
            if fe:
                head.setStyleSheet("font-weight: 600;")
            layout.addWidget(head)
            layout.addWidget(body)
            self.summary_labels.append((head, body))
        if fe:
            self.overview_frame = frame
            self.overview_fold.inner.addWidget(frame)
        else:
            self._tables["reg_summary"] = frame
            self.registered_result_boxes["reg_summary"].addWidget(frame)

    def _fe_result(self) -> bool:
        """MAT-6: whether the shown result is a finished one of the INP route."""
        return self.block is None and self.result is not None and self.result.status != rft.CANCELLED and bool(self.result.bending)

    def _source_identity(self) -> dict:
        """The sources of the shown INP-route result: those of this session, or the names a saved result gives."""
        if self.saved_path is not None or self.sources is None:
            return self.saved_sources
        return {"inp": self.sources.inputs.inp_path, "inp_sha256": self.sources.inputs.inp_sha256,
                "dat": self.sources.dat_path or "", "unv": self.sources.unv_path, "unv_sha256": self.sources.unv_sha256,
                "modal_set": self.sources.set_title}

    def summary_points(self) -> list:
        """[(point, text)] of the summary as it is shown."""
        return [(head.text(), body.text()) for head, body in getattr(self, "summary_labels", [])]

    def summary_document(self) -> str:
        if self._fe_result():
            return rm.fe_summary_text(self.result, self.stability, self._source_identity(), self.saved_path or "")
        return rm.summary_text(self.result, self.block, self.stability, self.uncertainty,
                               Path(self.saved_path).name if self.saved_path else "")

    def export_summary(self, path: Optional[str] = None) -> bool:
        """The readable summary of the shown result as a text file. Also for a saved result: it is a rendering
        of the snapshot and says so; nothing is recalculated."""
        if (self.block is None and not self._fe_result()) or self.result is None or self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_save_summary(
            "research_tuning_report.txt" if self.block is None else "standalone_plate_summary.txt" if rm.is_standalone(self.block) else "registered_ritz_summary.txt")
        if not path:
            return False
        written = self._write_safely(path, rft.TEXT_SUFFIX, False, self._say,
                                     lambda *target: rft.write_text(self.summary_document(), *target))
        if written is None:
            return False
        self.export_note.setText(f"Summary exported: {written}")
        return True

    def _dialog_save_summary(self, start: str) -> str:
        path, _f = QFileDialog.getSaveFileName(self, "Export readable summary", start, rm.SUMMARY_FILTER, options=ASKED_LATER)
        return path

    # ---------------------------------------------------------------------------------------------- tables

    def _table(self, key: str, box, headers, rows, stretch: int, wrapped: bool = False) -> DiagnosticTable:
        old = self._tables.pop(key, None)
        if old is not None:
            old.hide()  # hidden for good first: a table taken out of the page must never stay behind as a window
            old.setParent(None)
            old.deleteLater()
        if not rows:
            return None
        table = (WrappedTable if wrapped else DiagnosticTable)(headers, rows, stretch, text_columns=tuple(range(len(headers))))
        table.setObjectName(f"tuning_{key}")
        self._tables[key] = table
        box.addWidget(table)
        return table

    def table_cells(self, key: str) -> list:
        table = self._tables[key]
        return [[table.item(r, c).text() for c in range(table.columnCount())] for r in range(table.rowCount())]

    def _show_file_notes(self) -> None:
        """Which set of the file is used, and which records are left out of the proposal."""
        titles, chosen = self.fitted_sets()
        self.set_choice.clear()
        self.set_choice.addItems(list(titles))
        self.set_choice.setCurrentIndex(chosen if titles else -1)
        self.set_choice.setVisible(len(titles) > 1)
        self.repeated_note.setText(self.repeated_text())
        self.repeated_note.setVisible(bool(self.repeated))

    def repeated_text(self) -> str:
        if not self.repeated:
            return ""
        pairs = ", ".join(f"{record} (like {other})" for record, other in self.repeated.items() if other is not None)
        unsure = ", ".join(str(record) for record, other in self.repeated.items() if other is None)
        return " ".join(text for text in (
            f"Nearly the same shape and frequency as an earlier record: {pairs}." if pairs else "",
            f"Not certain to be a mode, by the classification of the file: {unsure}." if unsure else "",
            "Left out until you choose a use for them.") if text)

    def _show_records(self) -> None:
        records = self.sources.records
        # ABM-PLATE-H-01: a record that may repeat another one is left out of the proposal until the user puts it back
        self.repeated = {record: other for record, other, _mac in (spe.repeated_records(self.registered) if self.standalone
                                                                   and self.registered is not None else ())}
        if self.standalone and self.registered is not None:  # kept as read; only the user can put such a record into a FIT
            self.repeated.update({record: None for record in self.registered.ambiguous if record not in self.repeated})
        self._show_file_notes()
        holdout = set(rm.default_holdout([item for item in records if item[0] not in self.repeated]))
        # ABM-AUD-1: a grid of named controls, not a table with cell widgets: Qt does not expose a table's cell widgets to
        # the accessibility interface, so the role of a record could not be read or set by assistive technology.
        table = QFrame()
        table.setObjectName("tuning_records")
        grid = QGridLayout(table)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(4)
        # WINDOWS-PREVIEW-02: the widths leave the page inside a 900 px window (the rank text wraps)
        for column, (text, share, width) in enumerate(zip(RECORD_HEADERS, (0, 0, 0, 1), (60, 90, 0, 110))):
            grid.addWidget(_label(text, "sectionTitle"), 0, column)
            grid.setColumnStretch(column, share)
            grid.setColumnMinimumWidth(column, width)  # the labels wrap and never ask for a width of their own
        self.role_combos, self.rank_items = {}, {}
        for row, (record, hz) in enumerate(records, start=1):
            grid.addWidget(_label(str(record)), row, 0)
            grid.addWidget(_label(f"{hz:.4f}"), row, 1)
            combo = _RoleChooser(record)
            combo.setCurrentIndex(ROLES.index(rft.EXCLUDED if record in self.repeated else rft.HOLDOUT if record in holdout
                                                else rft.FIT))
            combo.currentIndexChanged.connect(lambda _i: self._settings_changed())  # after the default is set
            grid.addWidget(combo, row, 2)
            self.role_combos[record] = combo
            rank = _label("")
            rank.setObjectName(f"tuningRank_{record}")
            grid.addWidget(rank, row, 3)
            self.rank_items[record] = rank
        old = self._tables.pop("records", None)
        if old is not None:
            old.hide()  # never a stray window
            old.setParent(None)
            old.deleteLater()
        self._tables["records"] = table
        self.records_box.addWidget(table)
        self._show_correspondence()

    def _show_correspondence(self) -> None:
        """ABM-AUD-1: the rank every record would be compared with now, and why that correspondence cannot be fitted,
        when it cannot. Read from the service's own rules; nothing is decided here."""
        if self.sources is None or not getattr(self, "rank_items", None):
            self.correspondence_note.setVisible(False)
            return
        texts, problem = rm.correspondence_preview(self.sources.records, self.roles(), self.declared.text())
        for record, item in self.rank_items.items():
            item.setText(texts.get(record, ""))
        self.correspondence_note.setText(f"This correspondence cannot be fitted: {problem}" if problem else "")
        self.correspondence_note.setVisible(bool(problem))

    def rank_texts(self) -> dict:
        return {record: item.text() for record, item in getattr(self, "rank_items", {}).items()}

    def _settings_changed(self) -> None:
        """A role, a declared rank or a setting was edited. The correspondence shown follows at once, and a live result
        of other settings is cleared: old numbers are never shown as the result of the settings on the page."""
        self._show_correspondence()
        if getattr(self, "iso_block", None) is not None:
            self._stale_isotropic()
        self._stale_nu()
        if self.registered is not None and self._active is None:  # ABM-AUD-5
            try:
                degree = int(self.degree.text())
            except ValueError:
                degree = None
            if self.review is not None and degree != self.review["degree"]:
                self._drop_review(unfix=not self.standalone)  # the review was made with another basis
            elif self._fixed_signature is not None and self._fixed_signature != self._correspondence_signature():
                self._unfix()  # the correspondence that was fixed is not the one shown now
            self._show_review_correspondence()
        if self._active is not None or self.result is None or self.saved_path is not None or self.request is None:
            return
        try:  # a fixed-nu12 result is never shown under the estimated-nu12 form
            same = not self.nu_form() and self.build_request() == self.request
        except (ValueError, KeyError):
            same = False
        if not same:
            self._clear_result()
            self.request = None
            self.state.setText(rm.STALE_TEXT)
            self._refresh()

    def roles(self) -> dict:
        return {record: combo.currentData() for record, combo in getattr(self, "role_combos", {}).items()}

    def set_role(self, record: int, role: str) -> None:
        self.role_combos[record].setCurrentIndex(ROLES.index(role))

    # ---------------------------------------------------------------------------------------------- files

    def _dialog_path(self, kind: str, start: str) -> str:
        pattern = {"inp": "Abaqus input (*.inp)", "odb": "Abaqus ODB (*.odb)", "result": rm.EXPORT_FILTER}.get(
            kind, "Experimental modal data (*.unv *.uff)")
        path, _f = QFileDialog.getOpenFileName(self, "Choose file", start, pattern)
        return path

    def _dialog_save(self, start: str) -> str:
        path, _f = QFileDialog.getSaveFileName(self, "Export proposal", start, rm.EXPORT_FILTER, options=ASKED_LATER)
        return path

    def _dialog_folder(self, start: str) -> str:
        return QFileDialog.getExistingDirectory(self, "Folder for the Abaqus candidate files", start)

    def confirm_dialog(self, title: str, text: str) -> ConfirmDialog:
        """MANUAL-USER-UX-01: the confirmation a calculation asks for: the question, its main inputs and its closing
        statement in view, the whole statement one press away, No as the default answer."""
        return ConfirmDialog(title, text, self)

    def _dialog_confirm(self, title: str, text: str) -> bool:
        dialog = self.confirm_dialog(title, text)
        try:
            return dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            dialog.deleteLater()

    def choose_file(self, kind: str, path: Optional[str] = None) -> bool:
        if self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_path(kind, str(Path(self.paths[kind]).parent) if self.paths[kind] else "")
        if not path:
            return False
        self._enter(rm.WORKFLOW_FE)
        if kind in ("inp", "unv") and self.paths[kind] and self.paths[kind] != str(path) and any(
                any(texts) for texts in self.specimen_texts().values()):  # MAT-5: they were stated for another plate or test
            self.clear_specimen(rm.SPECIMEN_CLEARED)
        self.paths[kind] = str(path)
        self.fields[kind].setText(Path(path).name)
        self.fields[kind].setToolTip(str(path))
        if self.registered is not None:  # ABM-AUD-5: one source at a time
            self.release_registered("Released: the INP route's files were chosen.")
        self.sources = None
        self._clear_result()
        if kind in ("inp", "unv"):  # ABM-SANDWICH-SP13-1: what was read for the trial belonged to the old files
            self._clear_sandwich()
        inp, unv, odb = self.paths["inp"], self.paths["unv"], self.paths["odb"] or None
        if kind == "inp":
            self._clear_compatibility()
            self._clear_solid()
            self._say("")
        if self._active == "solid_check" and kind == "inp":  # the solid check of the old INP is dropped
            self._token += 1
            self._active, self._cancel = None, None
        if self._active == "check" and (kind == "inp" or unv):  # the new job checks the model again
            self._token += 1
            self._active, self._cancel = None, None
        if inp and unv:
            self.state.setText("Reading the files...")
            self._start("read", lambda cancel, _s: rm.read_sources(inp, unv, cancel, odb))
        elif kind == "inp":
            self.state.setText("Checking the model...")
            self._start("check", lambda _cancel, _s: rm.check_model(inp))
        self._refresh()
        return True

    def open_result(self, path: Optional[str] = None) -> bool:
        """Show an exported result as it was saved. Only that file is read; nothing named in it is opened and nothing is
        recalculated. An invalid file is said and the page keeps what it showed."""
        if self._active not in QUIET_JOBS:
            return False
        path = path if path is not None else self._ask_path("result", str(Path(self.saved_path).parent) if self.saved_path else "")
        if not path:
            return False
        if rm.is_nu_export(path):  # MATERIAL-ESTIMATION-NU-GUI-01: an estimated-nu12 result
            return self.open_nu_result(path)
        if rm.is_thickness_study(path):
            return self.open_thickness_study(path)
        try:
            result, stability, block, saved_sources = rm.open_saved_fe(path)
            (profile, counts), basis = (rm.saved_extras(path, block), rm.saved_basis(path)) if rm.is_standalone(block) else ((None, None), {})
            comparison = rm.saved_comparison(rft.read_export(path), block, result) if rm.is_standalone(block) else None
        except rft.TuningRefused as error:
            self._say(f"Not opened: {error}")
            return False
        self._say("")
        if self.registered is not None:  # a saved result is not this session's registered set
            self.release_registered()
        if self._active in ("check", "solid_check"):  # a saved result replaces the pending model check
            self._token += 1
            self._active, self._cancel = None, None
        self._clear_result()
        self.request = None  # the saved run's request is not live: the stability check stays off
        index = self.parameterization.findData(result.request.get("parameterization"))
        if index >= 0:  # the setting shown matches the saved result
            self.parameterization.setCurrentIndex(index)
        self.block, self.saved_sources, self.saved_path = block, saved_sources, str(path)
        self._comparison = (block, comparison)
        self.uncertainty = (block or {}).get("uncertainty")
        self._enter(rm.WORKFLOW_ORTHOTROPIC if rm.is_standalone(block) else rm.WORKFLOW_FE)
        self._show_result(result)
        if stability:
            self._show_stability(stability)
        self.shown_profile, self.mode_counts, self.basis_checks = profile, counts, basis
        self._show_thickness()
        self._show_summary()  # with the stability part and the name of the saved file's snapshot
        self.saved_note.setText(rm.SAVED_NOTE.format(name=Path(path).name)
                                + (rm.STANDALONE_SAVED_NOTE if rm.is_standalone(block) else
                                   rm.REGISTERED_SAVED_NOTE if block is not None else rm.FE_SAVED_NOTE))
        self.saved_note.setVisible(True)
        self.state.setText(f"Saved result opened: {Path(path).name}. No calculation was run.")
        self._refresh()
        return True

    # ---------------------------------------------------------------------------------------------- jobs

    def _start(self, kind: str, work: Callable) -> bool:
        if self._active is not None:
            return False
        self._token += 1
        token, bridge = self._token, self._bridge
        cancel = threading.Event()
        self._active, self._cancel = kind, cancel

        def solved(count: int) -> None:
            try:
                bridge.solved.emit(token, count)
            except RuntimeError:
                pass

        def target() -> None:
            try:
                value = work(cancel, solved)
            except (rm.ReadFailed, rft.TuningRefused, ValueError) as error:
                value = error
            except Exception as error:  # noqa: BLE001  (a message, never a crash of the window)
                value = RuntimeError(f"{type(error).__name__}: {error}")
            try:
                bridge.done.emit(token, kind, value)
            except RuntimeError:
                pass

        self._thread = threading.Thread(target=target, name=f"new-gui-research-tuning-{kind}", daemon=True)
        self._thread.start()
        self._refresh()
        return True

    def _solved(self, token: int, count: int) -> None:
        if token == self._token and self._active in ("fit", "registered_fit"):
            self.state.setText(f"Fitting: {count} surrogate solves...")
        elif token == self._token and self._active == "uncertainty":
            self.state.setText(f"Assessing the inputs: {count} surrogate solves in the current refit...")
        elif token == self._token and self._active == "isotropic":
            self.state.setText(f"Profile over nu: {count} Ritz solves...")
            self._mirror_state()
        elif token == self._token and self._active == "specimen_ends":
            self.state.setText(f"Length and width scenarios: {count} surrogate solves...")
        elif token == self._token and self._active == "stability":
            self.state.setText(f"Stability check: {count} surrogate solves...")
        elif token == self._token and self._active == "nu_profile":
            self.state.setText(f"Profile over nu12 and G12 / E: {count} Ritz solves...")
        elif token == self._token and self._active in ("thickness_study", "mode_count", "comparison", "solution_check"):
            self.state.setText(f"{self.state.text().split('...')[0]}... {count} model solves")

    def _done(self, token: int, kind: str, value) -> None:
        if token != self._token:
            return
        self._active, self._cancel = None, None
        if kind in ("solid_check", "solid_run", "solid_whatif"):
            self._solid_done(kind, value)
            self._refresh()
            return
        if kind == "sandwich_read":
            self._sandwich_done(value)
            self._refresh()
            return
        if kind == "beam_read":  # CANTILEVER-BEAM-ESTIMATION-01
            if isinstance(value, Exception):
                self.beam_state.setText(f"Not read: {value}")
                self._beam_say(f"The beam's modal file was not read: {value}")
            else:
                self._use_beam(value)
            self._refresh()
            return
        if kind == "plate_read":  # PLATE-DIRECT-ESTIMATION-01
            if isinstance(value, Exception):
                self._leave_standalone(f"Not read: {value}")
                self._say(f"The standalone plate's modal file was not read: {value}")
                self.state.setText("Not completed.")
            else:
                self._use_standalone(value)
            self._refresh()
            return
        if isinstance(value, Exception):
            report = getattr(value, "compatibility", None)
            if report is not None:
                self._show_compatibility(report)
                self._say("Research Tuning cannot use this INP; the model check above says why.")
            else:
                self._say(str(value))
            self.state.setText("Not completed.")
            if report is not None and self.paths["inp"]:  # ABM-SOLID-5: perhaps a supported solid model
                inp = self.paths["inp"]
                self._start("solid_check", lambda _cancel, _s: rm.check_solid(inp))
        elif kind == "check":
            self._show_compatibility(value)
            self.state.setText("Model checked. Choose the PolyMAX modal set.")
        elif kind == "read":
            self.sources = value
            self._say("")
            if value.compatibility is not None:
                self._show_compatibility(value.compatibility)
            self._table("inputs", self.inputs_box, ("Initial assumed Abaqus value", "Value"), rm.input_rows(value), 1)
            self._show_records()
            if any(any(texts) for texts in self.specimen_texts().values()):
                self._specimen_changed()  # MAT-5: listed against the INP that was read
            self.state.setText(f"Read: {len(value.records)} curve-fitted records of {value.set_title}.")
        elif kind == "fit":
            self._show_result(value)
        elif kind == "comparison":  # GUI-PREVIEW-R2
            if value[1] is None:
                self.state.setText("Comparison of the solutions cancelled. The result is unchanged.")
            elif value[0] is not self._compared_part():  # the result it belongs to is gone
                self.state.setText(rm.STALE_TEXT)
            else:
                if self._compare_points != (self.mapping, self.mapping_statement() if self.mapping is not None else None):
                    value = (value[0], spe.without_shapes(value[1], "The stated positions of the measurement points changed during the "
                                                                    "comparison. Compare the shapes again."))
                self._comparison = value
                if self.thickness_study is not None:
                    self.thickness_study["comparisons"][self.shown_method] = value[1]
        elif kind == "thickness_study":  # ABM-PLATE-H-01
            self._study_done(value)
        elif kind == "solution_check":
            part, number, basis, rows, cancelled = value
            if cancelled:
                self.state.setText("Check cancelled. The result is unchanged.")
            elif part is self._compared_part():
                self.basis_checks = {**self.basis_checks, number: basis}
                if self.thickness_study is not None:
                    self.thickness_study["convergence"][self.shown_method] = self.basis_checks
                    if rows is not None:
                        self.thickness_study["influence"][number] = rows
                self.state.setText("Basis and thickness points checked for this solution.")
                self._show_thickness()
        elif kind == "mode_count":
            if value[1] is None:
                self.state.setText("Check cancelled. The result is unchanged.")
            elif value[0] is self._compared_part():
                self.mode_counts = value[1]
                self.state.setText("Estimated again from fewer records.")
                self._show_thickness()
        elif kind == "review":
            self._show_review(value)
        elif kind == "isotropic":  # ISOTROPIC-PLATE-ESTIMATION-01
            if value is None:
                self.state.setText("Isotropic estimation cancelled. No result.")
            elif self._entries_changed():
                self.state.setText(rm.STALE_TEXT)
            else:
                self._show_isotropic(value)
                self._take_profile()
                self.iso_state.setText("Isotropic estimation: " + value["nu_resolution"]["verdict"] + f"; {value['solves']} "
                                       "Ritz solves.")
                self.state.setText("Isotropic plate estimated; the result is on the Results tab.")
        elif kind == "nu_profile":  # MATERIAL-ESTIMATION-NU-GUI-01
            self._nu_done(value)
            self._take_profile()
        elif kind == "uncertainty":
            if value is None:
                self.state.setText("Assessment cancelled. No uncertainty result.")
            else:
                self._show_uncertainty(value)
                self.state.setText(f"Inputs assessed: {value['refits']} refits, one input changed at a time.")
        elif kind == "registered_fit":
            result, block = value
            if self.standalone and result.status != rft.CANCELLED and self._entries_changed():
                self.request = None
                self.state.setText(rm.STALE_TEXT)
                self._refresh()
                return
            self.block = block
            if block is not None and self.sources is not None:
                self._use_inputs(self._run_plate)
            self._show_result(result)
            self._take_profile()
        elif kind == "specimen_ends":  # MAT-6
            if value is None:
                self.state.setText("Length and width scenarios cancelled. The result is unchanged.")
            else:
                self.result = value
                self._show_spread(value)
                self._show_summary()
                self.export_note.setText("")  # what was exported before had no scenarios
                self.state.setText(f"Length and width scenarios done: {len(value.specimen_uncertainty['dimensions']['ends'])} fits.")
        elif kind == "stability":
            if value.get("status") == rft.CANCELLED:
                self.state.setText("Stability check cancelled. No stability result.")
            else:
                self._show_stability(value)
        self._refresh()

    def _take_profile(self) -> None:
        """A single result just arrived: the measurements it was calculated with. One of earlier measurements is not shown."""
        if self._run_profile is not None and self._run_thickness != self.thickness.signature():
            self._drop_thickness_result()
            return
        self.shown_profile = self._run_profile if self._compared_part() is not None else None
        self._show_thickness()

    def busy(self) -> bool:
        return self._active is not None or (self._thread is not None and self._thread.is_alive())

    # ---------------------------------------------------------------------------------------------- APP-READINESS-01-F1

    def _result_keys(self) -> tuple:
        """(name, identity) of each kind of result: ``None`` when none is shown, or when the one shown was opened from
        its own file. The identity is the objects an export writes, so a new calculation, or a stability or uncertainty
        part added to the shown result, is another result than the one exported."""
        result = self.result
        def compared(part):  # GUI-PREVIEW-R2: a comparison made after an export is not in that file
            return self._comparison[1] if part is not None and self._comparison[0] is part else None

        fit = (None if result is None or result.status == rft.CANCELLED or self.saved_path is not None
               else (result, self.block, self.uncertainty, self.stability, compared(self.block)))
        nu = (None if self.nu_block is None or self.nu_saved_path is not None else
              (self.nu_block, self.nu_source, compared(self.nu_block)))
        iso = None if self.iso_block is None or self.iso_saved_path is not None else (self.iso_block, compared(self.iso_block))
        study = self.thickness_study
        if study is not None:  # one file keeps both results; showing the other method is no new result
            if self.shown_method and not study.get("path"):
                self._sync_extras()
            parts = tuple(part for m in (ts.UNIFORM, ts.VARIABLE) for part in (
                *((study["extras"].get(m) or {}).get(k) for k in ("stability", "uncertainty", "mode_counts")), study["comparisons"].get(m),
                *(study["convergence"].get(m) or {}).values(), *((study["influence"] or {}).values() if m == ts.VARIABLE else ())))
            fit, nu, iso = ((None if key is None else (study, *parts)) for key in (fit, nu, iso))
        elif self.mode_counts is not None or self.basis_checks:
            fit, nu, iso = ((None if key is None else (*key, self.mode_counts, *self.basis_checks.values())) for key in (fit, nu, iso))
        beam = None if self.beam_block is None or self.beam_saved_path is not None else (self.beam_block,)
        sandwich = None if self.sandwich_result is None else (self.sandwich_result,)
        return ((UNSAVED_FIT, fit), (UNSAVED_NU, nu), (UNSAVED_ISOTROPIC, iso), (UNSAVED_BEAM, beam),
                (UNSAVED_SANDWICH, sandwich))

    def _keep(self, name: str) -> None:
        """After a successful export only: the result now shown of this kind is kept in a file."""
        self._kept[name] = dict(self._result_keys())[name]

    def unsaved_results(self) -> tuple:
        """The shown results that neither a successful export nor their own file keeps."""
        def same(kept, key) -> bool:
            return kept is not None and len(kept) == len(key) and all(a is b for a, b in zip(kept, key))

        return tuple(name for name, key in self._result_keys() if key is not None and not same(self._kept.get(name), key))

    def shutdown(self, timeout: float = 5.0) -> None:
        if self._cancel is not None:
            self._cancel.set()
        self._token += 1
        self._active = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout)

    def cancel(self) -> bool:
        if self._active not in CANCELLABLE or self._cancel is None:
            return False
        self._cancel.set()
        self.state.setText("Cancelling after the current surrogate solve...")
        self._mirror_state()
        self._show_fix_area()  # MANUAL-USER-UX-01
        return True

    # ---------------------------------------------------------------------------------------------- ABM-SOLID-5

    def run_solid(self) -> bool:
        """ONE supervised offline FE solve of the checked solid INP at its own values, after explicit confirmation."""
        summary = self.solid
        if summary is None or self._active not in (None,) or summary.preflight.get("decision") != "ALLOW":
            return False
        if not self._ask_confirm("Run one offline FE calculation", rm.solid_confirmation_text(summary)):
            self.solid_state.setText("Not started: the calculation was not confirmed.")
            return False
        self._clear_solid_result()
        request = sfr.ForwardRequest(summary.inp_path, summary.sha256)
        limits = self.solid_limits
        bridge = self._bridge
        token = self._token + 1  # the token _start gives this job; bound before the worker can report

        def emit(event) -> None:
            try:
                bridge.solid_event.emit(token, dict(event))
            except RuntimeError:
                pass

        self.solid_state.setText("Starting the supervised worker...")
        return self._start("solid_run", lambda cancel, _s: sfr.run(request, limits, cancel=cancel, progress=emit))

    def set_whatif(self, rows) -> None:
        """Fill the What-If fields: ``rows`` holds up to three (E1, E2, G12) entries; missing rows are left empty."""
        rows = list(rows)
        for index, cells in enumerate(self.whatif_fields):
            values = rows[index] if index < len(rows) else ("", "", "")
            for field, value in zip(cells, values):
                field.setText("" if value in (None, "") else (value if isinstance(value, str) else f"{value:g}"))

    def _whatif_texts(self) -> list:
        return [[field.text() for field in cells] for cells in self.whatif_fields]

    def _whatif_changed(self) -> None:
        if self.solid is None:
            self.whatif_points, self.whatif_problems = (), {}
            self.whatif_check.setText("")
            self._table("whatif_parameters", self.whatif_parameters_box, (), (), 0)
            self._refresh()
            return
        points, problems = rm.parse_whatif(rm.solid_material_constants(self.solid), self._whatif_texts())
        self.whatif_points, self.whatif_problems = points, problems
        if self.whatif_outcome is not None and (problems or tuple(points) != self._whatif_result_points):
            # the displayed result belongs to other inputs: never show it next to the edited ones
            self._clear_whatif_result()
            self.solid_state.setText("The What-If inputs changed: the previous What-If results were cleared. "
                                     "Calculate again to see results for these inputs.")
        if problems:
            self.whatif_check.setText("Not ready: " + " ".join(
                (f"Row {row}: " if row else "") + " ".join(messages) for row, messages in sorted(problems.items())))
        elif points:
            self.whatif_check.setText(f"{len(points)} point{'s' if len(points) != 1 else ''} ready: "
                                      f"{len(points)} FE solve{'s' if len(points) != 1 else ''} after confirmation.")
        else:
            self.whatif_check.setText("No What-If point entered.")
        shown = points if not problems else ()
        self._table("whatif_parameters", self.whatif_parameters_box, rm.whatif_parameter_headers(shown),
                    rm.whatif_parameter_rows(self.solid, shown) if shown else (), 1)
        self._refresh()

    def run_whatif(self) -> bool:
        """The confirmed What-If points, each solved once, in order, in ONE supervised worker."""
        summary = self.solid
        if summary is None or self._active is not None or summary.preflight.get("decision") != "ALLOW":
            return False
        self._whatif_changed()
        points = self.whatif_points
        if self.whatif_problems or not points:
            self.solid_state.setText("What-If not started: " + (self.whatif_check.text() or "no point entered."))
            return False
        if not self._ask_confirm(f"Run {len(points)} What-If FE calculation{'s' if len(points) != 1 else ''}",
                                 rm.whatif_confirmation_text(summary, points)):
            self.solid_state.setText("What-If not started: the calculation was not confirmed.")
            return False
        self._clear_whatif_result()
        self._whatif_result_points = tuple(points)
        request = sfr.ForwardRequest(summary.inp_path, summary.sha256, points=points)
        limits = self.solid_limits
        bridge = self._bridge
        token = self._token + 1  # the token _start gives this job; bound before the worker can report

        def emit(event) -> None:
            try:
                bridge.solid_event.emit(token, dict(event))
            except RuntimeError:
                pass

        self.solid_state.setText("Starting the supervised worker for the What-If points...")
        return self._start("solid_whatif", lambda cancel, _s: sfr.run(request, limits, cancel=cancel, progress=emit))

    def _clear_whatif_result(self) -> None:
        self.whatif_outcome = None
        self._whatif_result_points = ()
        self.whatif_status.setVisible(False)
        self.whatif_note.setVisible(False)
        for key in ("whatif_frequencies", "whatif_diagnostics"):
            self._table(key, None, (), (), 0)
            self.solid_boxes[key + "_caption"].setVisible(False)

    def _show_whatif_outcome(self, outcome: sfr.RunnerOutcome) -> None:
        self.whatif_outcome = outcome
        solved = sum(p.get("status") == sfr.POINT_SOLVED for p in outcome.points)
        self.whatif_status.setText(f"{outcome.status}: {solved} of {len(outcome.points)} points solved | "
                                   f"{sfr.WHATIF_LABEL}")
        self.whatif_status.setProperty("state", "chosen" if outcome.status == sfr.SOLVED else "blocked")
        self.whatif_status.style().unpolish(self.whatif_status)
        self.whatif_status.style().polish(self.whatif_status)
        self.whatif_status.setVisible(True)
        if solved:
            self.solid_boxes["whatif_frequencies_caption"].setVisible(True)
            self._table("whatif_frequencies", self.solid_boxes["whatif_frequencies"], rm.whatif_frequency_headers(outcome),
                        rm.whatif_frequency_rows(outcome), 0)
            self.whatif_note.setVisible(True)
        self.solid_boxes["whatif_diagnostics_caption"].setVisible(True)
        self._table("whatif_diagnostics", self.solid_boxes["whatif_diagnostics"], ("Item", "Value"),
                    rm.whatif_diagnostic_rows(outcome), 1)
        self.solid_state.setText(f"What-If {outcome.status}: {outcome.message}")

    def cancel_solid(self) -> bool:
        if self._active not in ("solid_run", "solid_whatif") or self._cancel is None:
            return False
        self._cancel.set()
        self.solid_state.setText("Stopping: the worker and all its processes are being terminated...")
        return True

    def _solid_event(self, token: int, event: dict) -> None:
        if token != self._token or self._active not in ("solid_run", "solid_whatif"):
            return
        stage = event.get("stage", "")
        detail = f" ({event['done']} / {event['total']})" if event.get("total") else ""
        memory = ""
        if event.get("peak_job_memory_bytes") is not None:
            memory = (f" | peak memory so far {event['peak_job_memory_bytes'] / 1024 ** 3:.2f} GiB, available "
                      f"{event.get('available_memory_bytes', 0) / 1024 ** 3:.2f} GiB")
        self.solid_state.setText(f"Running: {stage}{detail}{memory}")

    def _solid_done(self, kind: str, value) -> None:
        if kind == "solid_check":
            if isinstance(value, Exception):
                self.solid = None
                self.solid_card.setVisible(True)
                self.solid_state.setText(str(value))
                self.solid_run_button.setVisible(False)
                self.solid_cancel_button.setVisible(False)
                return
            self._show_solid(value)
            self._say("The Kirchhoff-Ritz tuning cannot use this INP. Its frequencies can be calculated in the solid "
                      "offline FE section below.")
            return
        if isinstance(value, Exception):
            self.solid_state.setText(f"Not completed: {value}")
            return
        if kind == "solid_whatif":
            self._show_whatif_outcome(value)
            return
        self._show_solid_outcome(value)

    def _clear_solid_result(self) -> None:
        self.solid_outcome = None
        self.solid_status.setVisible(False)
        self.solid_fe_note.setVisible(False)
        for key in ("solid_frequencies", "solid_diagnostics"):
            self._table(key, None, (), (), 0)
            self.solid_boxes[key + "_caption"].setVisible(False)

    def _clear_solid(self) -> None:
        self.solid = None
        self._clear_solid_result()
        self._clear_whatif_result()
        self.set_whatif(())  # the points belonged to the previous INP's material
        self._whatif_changed()
        for key in ("solid_identity", "solid_material", "solid_reference"):
            self._table(key, None, (), (), 0)
        self.solid_resources.setText("")
        self.solid_state.setText("")
        self.solid_card.setVisible(False)

    def _show_solid(self, summary: rm.SolidSummary) -> None:
        self.solid = summary
        self.solid_card.setVisible(True)
        self.solid_run_button.setVisible(True)
        self.solid_cancel_button.setVisible(True)
        self._table("solid_identity", self.solid_boxes["solid_identity"], ("Item", "Value"), rm.solid_identity_rows(summary), 1)
        self._table("solid_material", self.solid_boxes["solid_material"], ("Input", "Value"), rm.solid_material_rows(summary), 1)
        self._table("solid_reference", self.solid_boxes["solid_reference"], ("Item", "Value"),
                    rm.solid_reference_rows(summary), 1)
        self.solid_resources.setText(rm.solid_resource_text(summary))
        allowed = summary.preflight.get("decision") == "ALLOW"
        self.solid_state.setText("Ready. Nothing is calculated until you start and confirm it." if allowed
                                 else "The calculation is not allowed on this computer now; see the resources line.")
        for cells in self.whatif_fields:  # the original values as hints only; nothing is pre-filled
            for field, key in zip(cells, ("e1", "e2", "g12")):
                field.setPlaceholderText(f"INP {summary.material[key]:g}")
        self._whatif_changed()

    def _show_solid_outcome(self, outcome: sfr.RunnerOutcome) -> None:
        self.solid_outcome = outcome
        solved = outcome.status == sfr.SOLVED
        self.solid_status.setText(f"{outcome.status} | {sfr.RESULT_LABEL}" if solved else f"{outcome.status}: no frequencies")
        self.solid_status.setProperty("state", "chosen" if solved else "blocked")
        self.solid_status.style().unpolish(self.solid_status)
        self.solid_status.style().polish(self.solid_status)
        self.solid_status.setVisible(True)
        if solved:
            self.solid_boxes["solid_frequencies_caption"].setVisible(True)
            self._table("solid_frequencies", self.solid_boxes["solid_frequencies"], rm.SOLID_FREQUENCY_HEADERS,
                        rm.solid_frequency_rows(outcome.result, self.solid), 0)
            self.solid_fe_note.setVisible(True)
        self.solid_boxes["solid_diagnostics_caption"].setVisible(True)
        self._table("solid_diagnostics", self.solid_boxes["solid_diagnostics"], ("Item", "Value"),
                    rm.solid_diagnostic_rows(outcome), 1)
        self.solid_state.setText(f"{outcome.status}: {outcome.message}")

    # ---------------------------------------------------------------------------------------------- run

    # ---------------------------------------------------------------------------------------------- ABM-SANDWICH-SP13-1

    def choose_sandwich_archive(self, folder: Optional[str] = None) -> bool:
        """Name the folder that holds the validated shape packs of the +/-5 % states. Nothing is read until the sources
        are read; every pack is then verified by content against its pinned record."""
        if self._active not in QUIET_JOBS:
            return False
        folder = folder if folder is not None else self._ask_folder(self.sandwich_archive)
        if not folder:
            return False
        self.sandwich_archive = str(folder)
        self._clear_sandwich()
        self.sandwich_state.setText(f"Sensitivity archive folder: {folder}. Read the SP-13 sources.")
        self._refresh()
        return True

    def read_sandwich(self) -> bool:
        """Read the files chosen in section 1 for the SP-13 trial. A pending model check of the plate route is dropped."""
        inp, unv = self.paths["inp"], self.paths["unv"]
        if self._active not in QUIET_JOBS or not inp or not unv:
            return False
        if self._active is not None:  # the quiet check of the plate / solid route gives way
            self._token += 1
            self._active, self._cancel = None, None
        self._clear_sandwich()
        archive = self.sandwich_archive or None
        self.sandwich_state.setText("Reading the SP-13 sources...")
        return self._start("sandwich_read", lambda cancel, _s: rm.read_sandwich_sources(inp, unv, cancel, archive))

    def _sandwich_done(self, value) -> None:
        if isinstance(value, Exception):
            self.sandwich_state.setText(f"Not read: {value}")
            return
        self.sandwich = value
        self._table("sw_identity", self.sandwich_boxes["sw_identity"], ("Item", "Value"), rm.sandwich_identity_rows(value), 1)
        self._table("sw_fe", self.sandwich_boxes["sw_fe"], rm.SANDWICH_FE_HEADERS, rm.sandwich_fe_rows(value), 4)
        self._show_sandwich_records()
        blocked = rm.sandwich_blocked(value)
        self.sandwich_block.setText(blocked)
        self.sandwich_block.setVisible(bool(blocked))
        self.sandwich_body.setVisible(True)
        self.sandwich_state.setText(f"Read: {len(value.records)} curve-fitted records of {value.set_title}; "
                                    f"{len(value.fe_modes)} FE frequencies. Select the correspondence.")

    def _show_sandwich_records(self) -> None:
        table = QFrame()
        table.setObjectName("sandwich_records")
        grid = QGridLayout(table)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(4)
        for column, (text, share, width) in enumerate(zip(rm.SANDWICH_RECORD_HEADERS, (0, 0, 0, 1, 0, 0),
                                                          (90, 100, 280, 200, 120, 90))):
            grid.addWidget(_label(text, "sectionTitle"), 0, column)
            grid.setColumnStretch(column, share)
            grid.setColumnMinimumWidth(column, width)
        self.sandwich_role_combos, self.sandwich_record_items = {}, {}
        for row, (record, hz) in enumerate(self.sandwich.records, start=1):
            grid.addWidget(_label(str(record)), row, 0)
            grid.addWidget(_label(f"{hz:.4f}"), row, 1)
            combo = _RoleChooser(record, "sandwichRole")
            combo.currentIndexChanged.connect(lambda _i: self._sandwich_changed())
            grid.addWidget(combo, row, 2)
            self.sandwich_role_combos[record] = combo
            items = []
            for column, name in enumerate(("sandwichFe", "sandwichFeHz", "sandwichDifference"), start=3):
                item = _label("")
                item.setObjectName(f"{name}_{record}")
                grid.addWidget(item, row, column)
                items.append(item)
            self.sandwich_record_items[record] = items
        old = self._tables.pop("sw_records", None)
        if old is not None:
            old.hide()  # never a stray window
            old.setParent(None)
            old.deleteLater()
        self._tables["sw_records"] = table
        self.sandwich_records_box.addWidget(table)
        self._show_sandwich_correspondence()

    def _selected_sandwich_hypothesis(self):
        """(the selected correspondence or None, the problem of the declared list or "")."""
        stated, problem = rm.sandwich_hypotheses(self.sandwich, self.sandwich_declared.text())
        key = self.sandwich_hypothesis.value()
        return next((h for h in stated if h.key == key), None), problem

    def _show_sandwich_correspondence(self) -> None:
        if self.sandwich is None:
            return
        hypothesis, problem = self._selected_sandwich_hypothesis()
        texts = rm.sandwich_record_texts(self.sandwich, hypothesis)
        for record, items in getattr(self, "sandwich_record_items", {}).items():
            for item, text in zip(items, texts[record]):
                item.setText(text)
        self.sandwich_declared_note.setText(problem)
        self.sandwich_declared_note.setVisible(bool(problem))

    def _sandwich_changed(self) -> None:
        """The correspondence, the declared list or a role was edited: the table follows and a shown result, which
        belongs to other settings, is cleared."""
        if self.sandwich is None:
            return
        self._show_sandwich_correspondence()
        if self.sandwich_result is not None:
            self._clear_sandwich_result()
            self.sandwich_state.setText("The settings changed: the previous result was cleared.")
        self._refresh()

    def sandwich_roles(self) -> dict:
        return {record: combo.currentData() for record, combo in getattr(self, "sandwich_role_combos", {}).items()}

    def set_sandwich_role(self, record: int, role: str) -> None:
        self.sandwich_role_combos[record].setCurrentIndex(ROLES.index(role))

    def sandwich_record_cells(self) -> dict:
        return {record: [item.text() for item in items]
                for record, items in getattr(self, "sandwich_record_items", {}).items()}

    def run_sandwich(self) -> bool:
        """The bounded two-parameter trial under the selected correspondence. A linear calculation on the verified
        sensitivities: nothing is solved, started or written."""
        if self._active not in QUIET_JOBS or self.sandwich is None or not self.sandwich_hypothesis.value():
            return False
        self._clear_sandwich_result()
        try:
            result = rm.run_sandwich_trial(self.sandwich, self.sandwich_roles(), self.sandwich_declared.text(),
                                           self.sandwich_hypothesis.value())
        except ValueError as error:
            self.sandwich_message.setText(f"Not calculated: {error}")
            self.sandwich_message.setVisible(True)
            self._refresh()
            return False
        self.sandwich_result = result
        outcome = result.selected
        self.sandwich_status.setText(rm.sandwich_status_text(result))
        for key, headers, rows, stretch in (
                ("sw_candidate", rm.SANDWICH_CANDIDATE_HEADERS, rm.sandwich_candidate_rows(result), 4),
                ("sw_frequencies", rm.SANDWICH_FREQUENCY_HEADERS, rm.sandwich_frequency_rows(outcome), 8),
                ("sw_diagnostics", ("Item", "Value"), rm.sandwich_diagnostic_rows(result), 1)):
            self._table(key, self.sandwich_boxes[key], headers, rows, stretch)
            self.sandwich_boxes[key + "_caption"].setVisible(bool(rows))
        self.sandwich_warnings.setText("\n".join(outcome.warnings + stc.LIMITATIONS))
        self.sandwich_result_body.setVisible(True)
        self.sandwich_state.setText(f"Calculated: {outcome.status}.")
        self._refresh()
        return True

    def export_sandwich(self, folder: Optional[str] = None) -> bool:
        """A .txt and a .csv of the face-material trial values for a manual Abaqus entry. The core and the ties are not
        written; nothing is fitted or started."""
        if self._active not in QUIET_JOBS or rm.sandwich_export_unavailable(self.sandwich_result, self.sandwich):
            return False
        folder = folder if folder is not None else self._ask_folder(str(Path(self.sandwich.unv_path).parent))
        if not folder:
            return False
        try:
            written = rm.export_sandwich(self.sandwich_result, self.sandwich, folder, time.strftime("%Y%m%d_%H%M%S"))
        except (OSError, ValueError) as error:
            self.sandwich_export_note.setText(f"Not exported: {error}")
            return False
        self.sandwich_export_note.setText("Exported for Abaqus (exploratory, not validated, not a material property): "
                                          + ", ".join(path.name for path in written) + f" in {folder}")
        self._keep(UNSAVED_SANDWICH)
        return True

    def _clear_sandwich_result(self) -> None:
        self.sandwich_result = None
        for key in ("sw_candidate", "sw_frequencies", "sw_diagnostics"):
            self._table(key, None, (), (), 0)
        self.sandwich_status.setText("")
        self.sandwich_warnings.setText("")
        self.sandwich_export_note.setText("")
        self.sandwich_message.setText("")
        self.sandwich_message.setVisible(False)
        self.sandwich_result_body.setVisible(False)

    def _clear_sandwich(self) -> None:
        """The files of section 1 changed (or are read again): what was read for the trial no longer belongs to them."""
        self._clear_sandwich_result()
        self.sandwich = None
        for key in ("sw_identity", "sw_fe"):
            self._table(key, None, (), (), 0)
        old = self._tables.pop("sw_records", None)
        if old is not None:
            old.hide()
            old.setParent(None)
            old.deleteLater()
        self.sandwich_role_combos, self.sandwich_record_items = {}, {}
        self.sandwich_block.setVisible(False)
        self.sandwich_body.setVisible(False)
        self.sandwich_state.setText("Choose the SP-13 .inp and .unv in section 1, then read the sources.")

    def build_request(self) -> rft.TuningRequest:
        roles = self.roles()
        declared = rm.parse_declared(self.declared.text())
        observations = rft.observations_by_rank(
            self.sources.records, holdout=[r for r, role in roles.items() if role == rft.HOLDOUT],
            excluded=[r for r, role in roles.items() if role == rft.EXCLUDED], declared=declared)
        # MATERIAL-ESTIMATION-NU-GUI-01: the estimated-nu12 form takes only the observations of this request
        form = rft.TIED if self.nu_form() else self.parameterization.currentData()
        stated = {} if self.nu_form() or not self.standalone or self.workflow == rm.WORKFLOW_ISOTROPIC else {
            "initial": self.search_initial, "bounds": self.search_bounds}
        # MAT-5: the specimen inputs belong to the INP route; the plate routes have their own form
        specimen = rm.parse_specimen(self.specimen_texts()) if self.registered is None else ()
        return rft.TuningRequest(observations, form, rft.DECLARED if declared else rft.RANK_ORDER,
                                 float(self.search.text()), degree=int(self.degree.text()), specimen=specimen,
                                 **stated)

    def set_search(self, initial: tuple = (), bounds: tuple = ()) -> None:
        """ORTHOTROPIC-ESTIMATION-R2: state the start ((name, MPa), ...) and the ranges ((name, low, high), ...) of the
        search of a standalone plate; empty: both are taken from the data. The service checks them before a fit."""
        if (tuple(initial), tuple(bounds)) != (self.search_initial, self.search_bounds):
            self.search_initial, self.search_bounds = tuple(initial), tuple(bounds)
            self._settings_changed()

    def run(self) -> bool:
        if self.nu_form():  # MATERIAL-ESTIMATION-NU-GUI-01: its own service, never a fixed-nu12 fit in its place
            return self.run_nu()
        if self.sources is None or self._active is not None:
            return False
        self._enter(rm.WORKFLOW_ORTHOTROPIC if self.standalone else rm.WORKFLOW_FE)
        if self.registered is not None:
            return self._run_registered()
        try:
            request = self.build_request()
            if not request.search_factor > 1.0:
                raise ValueError("The search range factor must exceed 1.")
            if not 4 <= request.degree <= 24:
                raise ValueError("The Ritz basis degree must be between 4 and 24.")
            rft.validate_correspondence(request.observations)  # R1.F2: before anything starts or is cleared
        except (ValueError, KeyError) as error:
            self._say(f"Not started: {error}")
            return False
        self._say("")
        self._clear_result()
        self.request = request
        sources = self.sources
        self.state.setText("Fitting...")
        return self._start("fit", lambda cancel, solved: rm.complete_result(rft.run_tuning(
            sources.inputs, request, sources.fe_elastic, cancel, solved, sources.fe_classification)))

    def run_stability(self) -> bool:
        """REAL-FIT.R2: leave each FIT record out of the shown result's own request, in the background."""
        result, request, sources = self.result, self.request, self.sources
        if self._active is not None or self.saved_path is not None or result is None or request is None or sources is None or result.status == rft.CANCELLED:
            return False
        self._say("")
        self._clear_stability()
        self.state.setText("Stability check...")
        if self.registered is not None:  # ABM-AUD-5: the refits follow the same fixed branches as the fit
            try:
                if self.standalone and spe.is_tracked(self.block):
                    if self._run_tracking is None:
                        raise rft.TuningRefused("the tracked result has no live point mapping; nothing is refitted by "
                                                "rank instead.")
                    request = spe.tracked_request(self.registered, self._run_tracking[0], self._run_tracking[1],
                                                  self._run_plate, request, self._run_review)[0]
                elif self.standalone:  # the frequency-only fit: a review kept beside it takes no part
                    spe.check_request(self.registered, self._run_plate, request)
                else:
                    request = rre.tracked_request(self.registered, self._run_plate, request, self._run_review)
            except rft.TuningRefused as error:
                self._say(f"Not started: {error}")
                return False
        return self._start("stability", lambda cancel, solved: rm.specimen_stability(rfs.run_stability(
            rft.specimen_inputs(sources.inputs, request.specimen), request, result, cancel, solved), result))

    def _clear_stability(self) -> None:
        self.stability = None
        self.stability_statement.setText("")
        self.stability_statement.setVisible(False)
        self.influence_note.setVisible(False)
        for key, (caption, _box) in self.stability_boxes.items():
            self._table(key, None, (), (), 0)
            caption.setVisible(False)

    def _show_stability(self, stability: dict) -> None:
        self.stability = stability
        self.stability_statement.setText(stability["assessment"]["statement"] + " " + rft.RESULT_LABEL)
        self.stability_statement.setVisible(True)
        tables = {"stability_assessment": (("Question", "Verdict", "Basis"), rm.assessment_rows(stability), 2),
                  "stability_loo": (rm.stability_headers(stability), rm.stability_rows(stability), 0),
                  "stability_control": (rm.CONTROL_HEADERS, rm.control_rows(stability), 6),
                  "stability_influence": (rm.influence_headers(stability), rm.influence_rows(stability), 0),
                  "stability_fixed": (("Item", "Value"), rm.fixed_input_rows(stability), 1)}
        for key, (headers, rows, stretch) in tables.items():
            caption, box = self.stability_boxes[key]
            caption.setVisible(True)
            self._table(key, box, headers, rows, stretch, key in ("stability_assessment", "stability_fixed"))
        influence = stability["influence"]
        self.influence_note.setText(f"{influence['rank_note']}. {influence['share_note']}.")
        self.influence_note.setVisible(True)
        self._show_summary()  # ABM-AUD-6: the summary names the stability verdict
        self.state.setText(f"Stability check done: {stability['solves']} surrogate solves.")

    def _clear_compatibility(self) -> None:
        self.compat_verdict.setText("")
        self.compat_notes.setText("")
        for widget in (self.compat_title, self.compat_verdict, self.compat_notes):
            widget.setVisible(False)
        self._table("compatibility", None, (), (), 0)

    def _show_compatibility(self, report) -> None:
        """ABM-REAL-INPUT-1: what the INP is; for a model this page does not read, what was read and what stays available."""
        self.compat_title.setVisible(True)
        self.compat_verdict.setText(report.reason)
        self.compat_verdict.setObjectName("hint" if report.supported else "warnings")
        self.compat_verdict.style().unpolish(self.compat_verdict)
        self.compat_verdict.style().polish(self.compat_verdict)
        self.compat_verdict.setVisible(True)
        self._table("compatibility", self.compat_box, ("Read from the INP", "Value"),
                    () if report.supported else rm.compatibility_rows(report), 1)
        notes = rm.compatibility_notes(report)
        self.compat_notes.setText(notes)
        self.compat_notes.setVisible(bool(notes))

    def _say(self, text: str) -> None:
        self.message.setText(text)
        self.message.setVisible(bool(text))
        self.quick_message.setText(text)
        self.quick_message.setVisible(bool(text))

    def _clear_result(self) -> None:
        self.result = None
        self.plot_data = b""
        self.plot.clear()
        for key in ("estimates", "axes", "candidate", "fit_quality", "correspondence", "quantities", "frequencies",
                    "first_mode", "assumptions", "minima", "diagnostics", "sensitivity", "surrogate", "reg_statements",
                    "reg_stiffness", "reg_constants", "reg_branch", "reg_fitted", "reg_fitted_groups", "reg_reference",
                    "reg_result_frame"):
            self._table(key, None, (), (), 0)
        self.block = None
        self.uncertainty = None
        for key in ("reg_summary", "reg_unc_inputs", "reg_unc_sensitivity", "reg_unc_ranges", "plate_minima",
                    "plate_identities"):
            self._table(key, None, (), (), 0)
        self.uncertainty_note.setText(rm.UNCERTAINTY_NONE)
        self.registered_results.setVisible(False)
        self.registered_details.setVisible(False)
        for label in (self.status, self.quality, self.validity, self.reasons, self.accuracy, self.result_warnings,
                      self.error_line):
            label.setText("")
        self.result_warnings.setVisible(False)
        self.plot_reference.setVisible(False)
        self._clear_stability()
        self.results_card.setVisible(False)
        self.export_note.setText("")
        self.saved_path = None
        self.saved_note.setText("")
        self.saved_note.setVisible(False)
        self._table("rejected", None, (), (), 0)
        self._table("specimen", None, (), (), 0)
        self._show_spread(None)
        self._show_bending(None)
        self._show_summary()
        for widget in (self.rejected_title, self.rejected_note, self.specimen_title):
            widget.setVisible(False)
        self._clear_nu()  # MATERIAL-ESTIMATION-NU-GUI-01: one orthotropic result at a time
        self._clear_thickness()
        self._show_no_result()


    def _show_result(self, result: rft.TuningResult) -> None:
        self.result = result
        self.results_card.setVisible(True)
        block = self.block if result.status != rft.CANCELLED else None  # ABM-AUD-5: the registered route's own part
        registered = block is not None
        head = rm.headline(result)  # ABM-AUD-1: optimizer, spectral fit and physical validity are three statements
        if registered and block["presentation"]["verdict"] != rre.SUPPORTED_ESTIMATE:
            head["state"] = "blocked"  # never the success colour for an estimate that is diagnostic only
        self.status.setText(f"{head['optimizer']} | {rft.RESULT_LABEL}")
        self.quality.setText(head["fit"])
        self.validity.setText(head["validity"])
        for widget in (*self.inp_notes, self.estimate_title, self.candidate_title, self.candidate_none):
            widget.setVisible(not registered)
        self.inp_notes[1].setText(rm.SPECIMEN_KINDS if result.specimen else KINDS_TEXT)
        self._place_verdict(registered)
        self.result_warnings.setText("\n".join(result.warnings))
        self.result_warnings.setVisible(registered and bool(result.warnings))
        if registered:
            self._show_registered(block)
        else:
            self.registered_results.setVisible(False)
            self.registered_details.setVisible(False)
        for label, state in ((self.status, head["state"]), (self.quality, head["fit_state"]), (self.validity, "blocked")):
            label.setProperty("state", state)  # never the success colour for a HIGH MISFIT or a HOLDOUT disagreement
            label.style().unpolish(label)
            label.style().polish(label)
        self.reasons.setText("\n".join([rm.STATUS_TEXT.get(result.status, result.status)] + list(result.reasons) + list(result.warnings)))
        self.accuracy.setText(rm.accuracy_text(result))
        self._table("specimen", self.specimen_result_box, rm.SPECIMEN_HEADERS, rm.specimen_rows(result.specimen), 5, True)
        self.specimen_title.setVisible(bool(result.specimen))
        self._show_spread(result)
        self._show_bending(result)
        if not registered:
            self._show_summary()
        self.mirror_note.setVisible(result.status == rft.MIRROR)
        self.estimate_note.setVisible(head["high_misfit"] and bool(result.estimates) and not registered)
        # a registered result shows its own stiffness and constants, under its own presentation rule
        self._table("estimates", self.estimate_box, rm.estimate_headers(result), () if registered else rm.estimate_rows(result), 2, True)
        self._table("axes", self.axis_box, rm.AXIS_HEADERS, rm.axis_rows(result), 0, not registered)
        self._table("candidate", self.candidate_box, rm.candidate_headers(result),
                    () if registered else rm.candidate_rows(result), 0)
        self.candidate_none.setText(rm.candidate_note(result))
        self.candidate_none.setObjectName("warnings" if result.candidate_presentation == rft.DIAGNOSTIC_ONLY else "hint")
        self.candidate_none.style().unpolish(self.candidate_none)
        self.candidate_none.style().polish(self.candidate_none)
        self.candidate_none.setVisible(not registered)
        rejected = rm.rejected_candidate_rows(result, block)
        self._table("rejected", self.rejected_box, rm.REJECTED_CANDIDATE_HEADERS, rejected, 6)
        for widget in (self.rejected_title, self.rejected_note):
            widget.setVisible(bool(rejected))
        self._table("fit_quality", self.result_boxes["fit_quality"], ("Item", "Value"), rm.fit_quality_rows(result), 1, True)
        self._table("correspondence", self.result_boxes["correspondence"], ("Item", "Value"), rm.correspondence_rows(result), 1, True)
        self._table("quantities", self.result_boxes["quantities"], rm.QUANTITY_HEADERS, rm.quantity_rows(result), 2, True)
        self._table("first_mode", self.result_boxes["first_mode"], ("Check", "Value"), rm.first_mode_rows(result), 1, True)
        self._table("assumptions", self.result_boxes["assumptions"], ("Fixed input changed", "Moduli factor"),
                    rm.assumption_rows(result), 0)
        self._table("frequencies", self.result_boxes["frequencies"],
                    rm.REGISTERED_FREQUENCY_HEADERS if registered else rm.frequency_headers(result), rm.frequency_rows(result),
                    1 if registered else 0, not registered)
        self._table("minima", self.result_boxes["minima"], ("Minimum", "Fitted values (MPa)", "Cost"), rm.minima_rows(result), 1)
        self._table("diagnostics", self.result_boxes["diagnostics"], ("Item", "Value"), rm.diagnostic_rows(result), 1, True)
        self._table("sensitivity", self.result_boxes["sensitivity"], ("EXP record",) + tuple(result.parameter_names),
                    rm.sensitivity_rows(result), 0)
        if result.surrogate:
            self._table("surrogate", self.result_boxes["surrogate"], rm.SURROGATE_HEADERS, rm.surrogate_rows(result), 0)
        elif registered:
            self._table("surrogate", self.result_boxes["surrogate"], ("Surrogate check",), (("Not applicable: this route "
                        "compares the measured frequencies with the Ritz model only; no FE spectrum is used.",),), 0)
        else:
            self._table("surrogate", self.result_boxes["surrogate"], ("Surrogate check",), (("Not made: FE classification "
                        "unavailable. Choose an ODB whose modes are already extracted.",),), 0)
        self.state.setText(f"Optimizer {result.status}; spectral fit {rm.quality_of(result).get('verdict')}: "
                           f"{result.evaluations} surrogate solves.")
        self._show_no_result()
        self.show_tab(RESULTS_TAB)  # WORKSPACE-UX-02: a completed or opened result is shown
        self._draw_error_plot()


    def _draw_error_plot(self) -> None:
        """The frequency errors of the shown result: the fitted model alone, or beside the reference values when asked."""
        result = self.result
        self.plot_reference.setVisible(result is not None)
        if result is None:
            return
        # WORKSPACE-UX-02: on a tab that is not shown yet the drawing has no width of its own; it takes the page's
        width = max(400, self.plot.width() if self.shown(self.plot) and self.plot.isVisible() else
                    min(self.width(), 1200) - 60)
        ratio = self.devicePixelRatioF()
        self.plot_data = rm.error_plot(result, width, 380, ratio, "Ritz at reference values" if self.block is not None
                                       else rm.reference_name(result), reference=self.plot_reference.isChecked()) or b""
        pixmap = QPixmap()
        if self.plot_data and pixmap.loadFromData(self.plot_data, "PNG"):
            pixmap.setDevicePixelRatio(ratio)
            self.plot.setPixmap(pixmap)
            self.plot.setFixedHeight(380)

    def _place_verdict(self, registered: bool) -> None:
        """MANUAL-USER-UX-01: the statements of a plate result are a closed part under its overview; those of an INP
        result stay open at the top of the card, as before (that route has no other verdict)."""
        source, target = (self.verdict_top, self.verdict_bottom) if registered else (self.verdict_bottom, self.verdict_top)
        if source.indexOf(self.verdict_fold) >= 0:
            source.removeWidget(self.verdict_fold)
            target.addWidget(self.verdict_fold)
        self.verdict_fold.toggle.setVisible(registered)
        self.verdict_fold.expand(not registered)
        for widget in (self.statements_title, self.presentation_detail):
            widget.setVisible(registered)

    def _protected_files(self) -> tuple:
        """AUDIT-FIX-01: the files an export never replaces: every source of this page, the saved results open on it and,
        in the program window, the project on Analyze with its sources and registration documents."""
        files = [*self.paths.values(), self.plate_path, self.beam_path, self.saved_path, self.beam_saved_path,
                 self.iso_saved_path, self.nu_saved_path]
        for part in (self.mapping, self.registered):
            files += rft.named_sources(getattr(part, "source", None))
        if self.sources is not None:
            files += [self.sources.unv_path, self.sources.dat_path, getattr(self.sources.inputs, "inp_path", None)]
        files += [getattr(self.solid, "inp_path", None), getattr(self.sandwich, "unv_path", None)]
        files += rft.named_sources((self.registered_data or {}).get("registration"))
        analyze = getattr(self.window(), "analyze", None)  # the panel alone, as in tests, has none
        inputs = (self.registered_data or {}).get("inputs") or getattr(analyze, "inputs", None)
        if isinstance(inputs, am.Inputs):
            files += am._source_files(inputs)
        files.append(getattr(analyze, "project_path", None))
        files += rft.named_sources(getattr(getattr(analyze, "snapshot", None), "document", None))
        for name in ("registration_ref", "confirmation_ref"):
            reference = getattr(analyze, name, None)
            files += [getattr(reference, "confirmation_path", None), getattr(reference, "draft_path", None)]
            files += rft.named_sources(getattr(reference, "document", None))
        return tuple(str(item) for item in files if item)

    def _write_safely(self, path, suffix: str, pair: bool, say: Callable[[str], None], write: Callable):
        """AUDIT-FIX-01: ``write(path, protected, overwrite)`` once every destination is checked and the replacement of
        each file that exists, the .txt beside a JSON record included, is agreed to. None when nothing was written."""
        try:
            path = Path(path)
            if not path.suffix:  # a name typed without its ending
                path = path.with_name(path.name + suffix)
            protected = self._protected_files()
            existing = rft.existing_files(rft.pair_of(path) if pair else (path,), protected)
            if existing and not self._ask_confirm("Replace existing files", "Replace " + " and ".join(
                    item.name for item in existing) + "?\n\nThe earlier content is lost. Folder: " + str(existing[0].parent)):
                say("Not exported: the existing files were kept (" + ", ".join(item.name for item in existing) + ").")
                return None
            return write(path, protected, existing)
        except Exception as error:  # noqa: BLE001  (a message, never a silent failure of an export)
            say(f"Not exported: {error}" if isinstance(error, (OSError, rft.ExportRefused)) else
                f"Not exported: {type(error).__name__}: {error}")
            return None

    def export(self, path: Optional[str] = None) -> bool:
        if self.thickness_study is not None:
            return self.export_thickness(path)
        if self.result is None or self.sources is None or self.saved_path is not None or self.result.status == rft.CANCELLED:
            return False
        if self.block is not None and self.registered_data is not None:  # ABM-AUD-5
            changed = rm.sources_unchanged(self.registered_data)
            if changed:  # the result no longer belongs to the files on disk: it is not exported and not kept
                self.release_registered(f"Released: a source file changed after the calculation. {changed}")
                self._say("Not exported: a source file changed after the calculation; the result was cleared.")
                return False
        standalone = rm.is_standalone(self.block)
        if standalone and self.registered is not None:
            changed = rm.standalone_sources_changed(self.registered)
            if changed:  # the result no longer belongs to the file on disk: it is not exported and not kept
                self.release_registered(f"Released: {changed} after the calculation.")
                self._say("Not exported: the experimental file changed after the calculation; the result was cleared.")
                return False
        path = path if path is not None else self._ask_save(
            "standalone_plate_estimate.json" if standalone else
            "registered_ritz_estimate.json" if self.block is not None else "research_tuning_proposal.json")
        if not path:
            return False
        if self.block is not None:
            block = self.block if self.uncertainty is None else dict(self.block, uncertainty=self.uncertainty)
            written = self._write_safely(path, rft.JSON_SUFFIX, False, self._say, lambda *target: rft.write_export(
                {**rm.with_comparison((spe if standalone else rre).export_document(self.result, block, self.stability),
                                      self._comparison_to_save(self.block) if standalone else None),
                 **(self._thickness_extras() if standalone else {})}, *target))
            if written is None:
                return False
            self.export_note.setText(f"Exported: {written}")
            self._keep(UNSAVED_FIT)
            return True
        sources = self._source_identity()
        written = self._write_safely(path, rft.JSON_SUFFIX, False, self._say, lambda *target: rft.write_export(
            rft.export_document(self.result, self.sources.inputs, sources, self.stability), *target))
        if written is None:
            return False
        self.export_note.setText(f"Exported: {written}")
        self._keep(UNSAVED_FIT)
        return True

    def export_abaqus(self, folder: Optional[str] = None) -> bool:
        """ABM-RITZ-EXPORT-1: a .txt and a .csv of every numerical candidate of the shown INP-route result, for a
        manual Abaqus run. Both mirror minima are written; none is chosen. Nothing is fitted or started."""
        if self._active not in QUIET_JOBS or rm.abaqus_export_unavailable(
                self.result, self.sources, self.block is not None, self.saved_path is not None):
            return False
        folder = folder if folder is not None else self._ask_folder(str(Path(self.sources.unv_path).parent))
        if not folder:
            return False
        try:
            written = rm.export_abaqus(self.result, self.sources, folder, time.strftime("%Y%m%d_%H%M%S"))
        except (OSError, rft.TuningRefused) as error:
            self._say(f"Not exported: {error}")
            return False
        self.export_note.setText("Exported for Abaqus (not validated, not a material property): "
                                 + ", ".join(path.name for path in written) + f" in {folder}")
        return True

    def _refresh(self) -> None:
        running = self._active not in QUIET_JOBS  # a model check never holds the file choice
        solid_ok = self.solid is not None and self.solid.preflight.get("decision") == "ALLOW"
        solid_running = self._active in ("solid_run", "solid_whatif")
        self.solid_run_button.setEnabled(self._active is None and solid_ok)
        self.solid_cancel_button.setEnabled(solid_running)
        self.solid_progress.setVisible(solid_running)
        self.whatif_button.setEnabled(self._active is None and solid_ok and bool(self.whatif_points)
                                      and not self.whatif_problems)
        for cells in self.whatif_fields:
            for field in cells:
                field.setEnabled(not solid_running)
        for button in self.buttons.values():
            button.setEnabled(not running)
        for widget in (self.parameterization, self.declared, self.search, self.degree, self.nu_reference, self.nu_ratio,
                       self.nu_sd, *getattr(self, "role_combos", {}).values()):  # ABM-AUD-1: no changes under a running fit
            widget.setEnabled(not running)
        self._show_specimen_note()
        self.specimen_fold.body.setEnabled(not running and self.sources is not None and self.registered is None)
        self.run_button.setEnabled(not running and self.sources is not None)
        self.cancel_button.setEnabled(self._active in CANCELLABLE)
        self.nu_export_button.setEnabled(not running and self.nu_block is not None and self.nu_saved_path is None)
        self.iso_open_button.setEnabled(not running)
        self.iso_view_choice.setEnabled(not running)  # THIN-PLATE-QUICK-ESTIMATION-01
        self.quick_run_button.setEnabled(not running and self.standalone and self.registered is not None)
        self.quick_cancel_button.setEnabled(self._active == "isotropic")
        self.quick_progress.setVisible(running and not solid_running)
        for widget in (*self.quick_fields.values(), self.quick_nu, self.quick_degree, self.quick_confirm, self.quick_fixed,
                       *self.quick_role_combos.values()):
            widget.setEnabled(not running)
        for record, field in self.quick_rank_fields.items():  # an excluded record has no rank
            field.setEnabled(not running and self.quick_role_combos[record].currentData() != rft.EXCLUDED)
        self._mirror_state()
        self._show_fix_area()  # MANUAL-USER-UX-01
        if self.reg_fields:
            self.iso_run_button.setEnabled(not running and self.standalone and self.registered is not None)
            self.iso_export_button.setEnabled(not running and self.iso_block is not None and self.iso_saved_path is None)
        estimate = (self.block is not None and self.result is not None
                    and self.result.status in (rft.SUPPORTED, rft.MIRROR))
        self.uncertainty_button.setEnabled(not running and estimate and self.saved_path is None
                                           and self.registered is not None and self.request is not None)
        fe = self._fe_result()  # MAT-6: the readable report of an INP-route result as well
        self.summary_button.setEnabled(not running and self.result is not None and (self.block is not None or fe))
        self.summary_button.setVisible(self.block is not None or fe)
        self.use_registered_button.setEnabled(not running)
        self.plate_button.setEnabled(not running)
        self.beam_choose_button.setEnabled(not running)
        self.beam_open_button.setEnabled(not running)
        self.beam_run_button.setEnabled(not running and self.beam is not None)
        self.beam_export_button.setEnabled(not running and self.beam_block is not None and self.beam_saved_path is None)
        self.beam_fields["clamp_coordinate"].setEnabled(self.beam is not None)
        self.registered_form.setEnabled(not running)
        if self.reg_fields:
            self.review_button.setEnabled(not running and self.registered is not None)
            self.points_button.setEnabled(not running)
            self.points_clear_button.setEnabled(not running and self.mapping is not None)
            self.map_fields["carryover"][1].setEnabled(not self.map_checks["session"][0].isChecked())
            self.shape_export_button.setEnabled(not running and self.standalone and self.review is not None)
            self.track_check.setEnabled(not running and self.standalone and (self.review is not None
                                                                              or self.track_check.isChecked()))
        self.run_button.setText("Estimate nu12, E1 = E2 and G12..." if self.nu_form() else
                                "Run research fit..." if self.registered is not None else "Run tuning")
        live = self.result is not None and self.result.status != rft.CANCELLED and self.saved_path is None
        self.stability_button.setEnabled(not running and live)
        fits = rm.spread_fits(self.result) if live else 0  # MAT-6
        self.spread_button.setText(rm.SPREAD_BUTTON + (f" ({fits} fits)" if fits else ""))
        self.spread_button.setEnabled(not running and bool(fits))
        self.spread_button.setVisible(bool(fits))
        self.progress.setVisible(running and not solid_running)
        self.export_button.setEnabled(not running and live)
        part = self._compared_part()
        self.mode_count_button.setEnabled(self._live_part() is not None and not spe.is_tracked(part))
        self.solution_check_button.setEnabled(not self.check_problem())
        self.solution_check_button.setToolTip(self.check_problem())
        why = rm.abaqus_export_unavailable(self.result, self.sources, self.block is not None, self.saved_path is not None)
        count = len(rm.abaqus_candidates(self.result)) if not why else 0
        self.abaqus_button.setEnabled(not running and not why)
        self.abaqus_note.setText(why or ("Export for Abaqus: both axis assignments, minimum A and minimum B, are "
                                        "written separately; neither is selected." if count == 2 else
                                        "Export for Abaqus: the candidate is written with every digit, for a manual "
                                        "Abaqus run."))
        self.open_button.setEnabled(not running)
        chosen = bool(self.paths["inp"] and self.paths["unv"])  # ABM-SANDWICH-SP13-1
        self.sandwich_read_button.setEnabled(not running and chosen)
        self.sandwich_folder_button.setEnabled(not running)
        blocked = rm.sandwich_blocked(self.sandwich)
        self.sandwich_run_button.setEnabled(not running and not blocked and bool(self.sandwich_hypothesis.value()))
        self.sandwich_hypothesis.setEnabled(not running)
        self.sandwich_declared.setEnabled(not running)
        why = rm.sandwich_export_unavailable(self.sandwich_result, self.sandwich)
        self.sandwich_export_button.setEnabled(not running and not why)
        if why or not self.sandwich_export_note.text().startswith(("Exported", "Not exported")):
            self.sandwich_export_note.setText(why or "Export for Abaqus: the face material's *Elastic record with the "
                                              "trial E1 = E2 and G12; the core and the ties are not written.")
        self.changed.emit()


__all__ = ["ResearchTuningPanel"]
