"""GUI-UX-R1: the Review page: the frequency table, its manual candidate choices, the shapes and the plots (PySide6).

The page shows ``AnalyzePanel``'s result; the summary, the shape views and the other tables are the panel's own widgets,
placed here. The table's columns are fixed. A row's click shows that row's shapes. Each pane scrolls by itself.

MODAL-AUTO-MATCH-01: with a Trial MAC result of the shown data (``attach_trial``), FE choice from offers Frequency only
(the default, as before) and each usable placement. Choosing a placement shows its exploratory correspondence in the
table at once, with its own table of MAC, status and the frequency-only candidate, and the shapes of the selected row
follow it. A new, cancelled or stale Trial MAC result, or another analysis, goes back to Frequency only.
"""

from __future__ import annotations

import html
import threading
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMenu, QMessageBox,
                               QPushButton,
                               QScrollArea, QSizePolicy, QSplitter, QSplitterHandle, QTableWidget, QTableWidgetItem, QTabWidget,
                               QVBoxLayout, QWidget)

from new_gui import analyze_model as am
from new_gui import review_model as rv
from new_gui.shape_panel import ImageActions, ImageView, ScrollSafeCombo, _label
from new_gui.workspace_state import EXPERIMENTAL, FE
from services import trial_modal_assignment as tma

TITLE = "Review"
EMPTY_TEXT = "No result yet. Choose the two files on the Analyze page and click Analyze, or open a saved result."
SWAP, KEEP, CANCEL = "swap", "keep", "cancel"
RESET_ROW, RESET_ALL, SWAP_TEXT = "Reset Row", "Reset All", "Swap"
ACTIONS = "Actions"
TAB_COMPARISON, TAB_PLOTS, TAB_FRF, TAB_TABLES = "Comparison", "Frequency plots", "FRF spectrum", "All tables"
TAB_SHAPES = TAB_COMPARISON  # WORKSPACE-UX-02: the shapes are on Comparison, beside the table
_MANUAL_TINT = QColor("#fff4d6")
_CONFLICT_TINT = QColor("#fde8e8")
_TRIAL_TINT = QColor("#e0f2f1")  # MODAL-AUTO-MATCH-01
TRIAL_UNMATCHED_SHOWN = ("Shown: EXP {exp} ({exp_hz} Hz) and no FE mode: the exploratory Trial MAC correspondence of "
                         "placement {placement} leaves this record unmatched.")
_FE_COLUMN = 3
COMPACT_COLUMNS = (1, 2, 3, 4, 5)  # ABM-UX3: EXP mode and frequency, selected FE mode and frequency, Δf
SHOW_COLUMNS, FEWER_COLUMNS = "Show all columns", "Show fewer columns"
SAVE_RESULT = "Save result"
EXPORT_REPORT = "Export report..."
EXPORT_HINT = ("Writes the frequency-only diagnostic report of this result as PDF and Excel into a folder you choose. "
               "Nothing is calculated again; the files are checked against what was read.")
# PREVIEW-01-COMPARISON-REPORT-FIX: a result with mode pairs gets the comparison report, never the frequency-only one
EXPORT_HINTS = {am.DIAGNOSTIC_REPORT: EXPORT_HINT,
                am.COMPARISON_REPORT: ("Writes the comparison report of this result (mode pairs, frequencies, signed "
                                       "errors, MAC, the registration it rests on and the verdict of every record) as "
                                       "Excel, PDF and a JSON record into a folder you choose. Nothing is calculated "
                                       "again; the files are checked against what was read.")}
EXPORT_FOLDER = {am.DIAGNOSTIC_REPORT: "Folder for the diagnostic report (PDF and Excel)",
                 am.COMPARISON_REPORT: "Folder for the comparison report (Excel, PDF and JSON)"}
EXPORT_UNAVAILABLE = "Export report is not available. "
EXPORT_RUNNING = "Writing the report..."
_SAVE_MESSAGES = ("Saving the project", "Project saved", "Project not saved")  # the panel's own save messages
PICTURE_IN_VIEW = 120  # pixels of a shape picture that count as "on screen" after a row click
VISUAL_ORDER = (0, 1, 2, 4, 5, 3, 6, 7)  # ABM-UX5: EXP mode, EXP Hz, FE Hz, Δf, then the FE mode choice; logical columns stay
SIDE_BY_SIDE_WIDTH = 760  # the two frequency plots stand side by side from this pane width, else one above the other
CELL_PADDING = 22
TITLE_LINES = (3, 4)  # APP-FINAL-POLISH-01: the lines a column title may take: a fixed column, a shared column
TITLE_ROOM = 14  # a title section's padding (6 px each side) and its border
TITLE_HEIGHT = 58  # the title row of three lines; a fourth line adds one line spacing
ROWS_IN_VIEW = 3  # frequency rows the table shows whole at any window size (the page scrolls rather than hide them)
# REVIEW-UX-1
FRAMES_NOTE = ("The EXPERIMENT and ABAQUS FE views are drawn in independent coordinate frames and are not aligned to each "
               "other. Visual similarity of the two pictures is not a validated modal correspondence.")
FE_CHOICE_WIDTH = (64, 104)  # the FE mode selector is as wide as a mode number needs, within these limits (pixels)
# MANUAL-USER-UX-01
SHARED_COLUMNS = (2, 4, 5, _FE_COLUMN)  # EXP Hz, FE Hz, Δf and the FE choice share the width (no one column takes it all)
HANDLE_WIDTH = 8  # the bar between two panes: a grip that can be seen and dragged, in no more height than before
HANDLE_TIP = "Drag to give more room to the table or to the shapes and plots"
REGISTRATION_HINT = ("Registration required: the program does not yet know where each FE node lies on the measured points; "
                     "set it up and confirm it on the MAC / Points page (Set up registration...) to get mode pairs and MAC.")
# WORKSPACE-UX-02: one status line, the next step in one short sentence, the full status card one press away
DETAILS_SHOW, DETAILS_HIDE = "Details", "Hide details"
DETAILS_TIP = "Show the full status card of this result: registration outcome, warnings and the files it rests on."
MAXIMIZE, RESTORE = "Maximize plots", "Restore layout"
MAXIMIZE_TIP = "Give the shapes and plots the whole page: the status and the table are hidden until Restore layout."
NAVIGATION = (("exp", -1, "‹ EXP", "Previous EXP record (only the drawing changes)"),
              ("exp", +1, "EXP ›", "Next EXP record (only the drawing changes)"),
              ("fe", -1, "‹ FE", "Previous FE mode (only the drawing changes)"),
              ("fe", +1, "FE ›", "Next FE mode (only the drawing changes)"),
              ("row", -1, "‹ Row", "Previous table row: its EXP record and its selected FE mode"),
              ("row", +1, "Row ›", "Next table row: its EXP record and its selected FE mode"))
INDEPENDENT_VIEW = ("Viewing EXP {exp} and FE {fe}, chosen with the arrows: a look at two shapes, not a candidate. No table "
                    "row and no FE choice changed.")
VIEW_SETTINGS = "View settings"
VIEW_SETTINGS_TIP = "Show the view, rotation and mirror choices of both shape pictures."
WIDE_COMPARISON = 860  # from this width the table stands beside the shapes, else above them


def _title_lines(title: str, metrics, width: int) -> int:
    """The lines a column title wraps into at ``width``."""
    count, line = 1, ""
    for word in title.split():
        trial = f"{line} {word}".strip()
        if metrics.horizontalAdvance(trial) <= width:
            line = trial
        else:
            count, line = count + 1, word
    return count


def _title_width(title: str, metrics, lines: int = 3) -> int:
    """The least width at which a column title wraps into at most ``lines`` lines (the header is three lines high)."""
    width = max(metrics.horizontalAdvance(word) for word in title.split())
    while _title_lines(title, metrics, width) > lines:
        width += 4
    return width


class _RowsTable(QTableWidget):
    """The frequency table is never made lower than its title row and ``ROWS_IN_VIEW`` of its rows."""

    def _height(self, rows: int) -> int:
        header = self.horizontalHeader()
        return (max(header.height(), header.sizeHint().height()) + rows * self.verticalHeader().defaultSectionSize()
                + 2 * self.frameWidth())

    def minimumSizeHint(self) -> QSize:
        return QSize(super().minimumSizeHint().width(), self._height(min(self.rowCount(), ROWS_IN_VIEW)))

    def full_height(self) -> int:
        """MANUAL-USER-UX-01: the height that shows every row; the pane gives no more than this to the table."""
        return self._height(self.rowCount()) + (self.horizontalScrollBar().sizeHint().height()
                                                if self.horizontalScrollBar().maximum() > 0 else 0)

    def sizeHint(self) -> QSize:
        return QSize(super().sizeHint().width(), self.full_height())


class _TablePane(QWidget):
    """ABM-REAL-UX-1: the pane of the frequency table is at least as high as its contents need at its own width.

    Its notes wrap into more lines in a narrow window. With one fixed least height they took the pane and left the table
    a strip with no row in it (a 1366 x 768 window at 150 % display scaling); now the pane's least height follows them."""

    capped = True  # WORKSPACE-UX-02: only when the table stands above the shapes; beside them it takes the pane's height

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        width = max(self.width(), hint.width())
        return QSize(hint.width(), max(hint.height(), self.layout().totalMinimumHeightForWidth(width)))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.cap()
            self.updateGeometry()  # the splitter asks for the least height again

    def cap(self) -> None:
        """MANUAL-USER-UX-01: the pane is never higher than its notes and every row of its table: what is left goes to
        the shapes and plots below, instead of an empty strip under the last row."""
        layout = self.layout()
        if layout is None:
            return
        table = getattr(self, "table", None)
        if not self.capped:  # WORKSPACE-UX-02: beside the shapes the pane is as high as they are; the table keeps its rows
            self.setMaximumHeight(16777215)
            if table is not None:
                table.setMaximumHeight(max(table.minimumSizeHint().height(), table.full_height()))
            return
        if table is not None:
            table.setMaximumHeight(16777215)
        width = max(self.width(), self.minimumSizeHint().width())
        self.setMaximumHeight(max(self.minimumSizeHint().height(), layout.totalHeightForWidth(width)))


class _OneLine(QLabel):
    """PREVIEW-01-REVIEW-PAIR-CLARITY-01-F1: a statement that takes the height of one line at any width. Its bold lead and
    its text never wrap and never widen the page. In a window too narrow for it the line ends in an ellipsis; the whole
    statement is always in the tooltip and in the accessible name."""

    def __init__(self):
        super().__init__()
        self.setObjectName("hint")
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setMinimumWidth(0)
        self.lead, self.rest, self.elided = "", "", False

    def say(self, lead: str, rest: str) -> None:
        self.lead, self.rest = lead, rest
        self.updateGeometry()
        self._fit()

    def full(self) -> str:
        return f"{self.lead} {self.rest}".strip()

    def _metrics(self) -> tuple:
        """(metrics of the bold lead, metrics of the text after it), of the font the style sheet gave the line."""
        self.ensurePolished()
        bold = QFont(self.font())
        bold.setBold(True)
        return QFontMetrics(bold), QFontMetrics(self.font())

    def _widths(self) -> tuple:
        bold, plain = self._metrics()
        return bold.horizontalAdvance(self.lead + " ") if self.lead else 0, plain.horizontalAdvance(self.rest)

    def sizeHint(self) -> QSize:
        return QSize(sum(self._widths()) + 4, self._metrics()[0].lineSpacing())

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self._metrics()[0].lineSpacing())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        full, room = self.full(), max(0, self.width() - 2)
        bold, plain = self._metrics()
        lead = self._widths()[0]
        if sum(self._widths()) <= room:
            shown = full
        elif self.lead and lead >= room:  # not even the lead fits
            shown = bold.elidedText(self.lead, Qt.TextElideMode.ElideRight, room)
        else:
            rest = plain.elidedText(self.rest, Qt.TextElideMode.ElideRight, room - lead)
            shown = f"{self.lead} {rest}".strip()
        self.elided = shown != full
        cut = min(len(self.lead), len(shown))
        self.setText(f"<b>{html.escape(shown[:cut])}</b>{html.escape(shown[cut:])}")


class _Grip(QSplitterHandle):
    """MANUAL-USER-UX-01: a pane divider that can be seen and found: a bar with a grip in the middle, darker under the
    mouse, with the resize cursor and a tooltip."""

    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setToolTip(HANDLE_TIP)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        hover = self.underMouse()
        rect = QRectF(self.rect()).adjusted(0, 3, 0, -3) if self.orientation() == Qt.Orientation.Vertical else \
            QRectF(self.rect()).adjusted(3, 0, -3, 0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#bcd0f7" if hover else "#e4e7eb"))
        painter.drawRoundedRect(rect, 3, 3)
        painter.setBrush(QColor("#2563eb" if hover else "#7b8794"))
        centre = rect.center()
        for step in (-12, -6, 0, 6, 12):
            if self.orientation() == Qt.Orientation.Vertical:
                painter.drawEllipse(centre.x() + step - 1.5, centre.y() - 1.5, 3, 3)
            else:
                painter.drawEllipse(centre.x() - 1.5, centre.y() + step - 1.5, 3, 3)

    def event(self, event) -> bool:
        if event.type() in (QEvent.Type.HoverEnter, QEvent.Type.HoverLeave):
            self.update()
        return super().event(event)


class _Panes(QSplitter):
    def createHandle(self):  # noqa: N802
        return _Grip(self.orientation(), self)


def _scrolled(content: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(content)
    return area


class ReviewPanel(QWidget):
    """``ask_duplicate(text)`` answers SWAP, KEEP or CANCEL; tests replace it, the program asks with a dialog."""

    report_done = Signal(object)  # (analysis the export was started for, message, failed): from the export's worker

    def __init__(self, analyze, ask_duplicate: Optional[Callable[[str], str]] = None,
                 ask_row: Optional[Callable[[tuple], Optional[int]]] = None):
        super().__init__()
        self.analyze = analyze
        self._ask_duplicate = ask_duplicate or self._dialog_duplicate
        self._ask_row = ask_row or self._menu_row  # ABM-UX5: overlapping dots are chosen by the person, never by the program
        self.charts: dict = {}  # kind -> review_model.Chart of what is shown, with where its rows are drawn
        self._drawn_width: dict = {}
        self._redraw = QTimer(self)
        self._redraw.setSingleShot(True)
        self._redraw.setInterval(120)
        self._redraw.timeout.connect(self._draw_plots)
        self.state: Optional[rv.ReviewState] = None
        self.statements: Optional[rv.RowStatements] = None  # what is said of the selected row
        self.current: Optional[int] = None
        self.combos: list = []
        self.swap_buttons: list = []
        self._building = False
        self.trial_card = None  # MODAL-AUTO-MATCH-01: the Trial MAC card whose result is offered here
        self._offered = (None, None)  # (review state, Trial MAC result) of the offer shown
        self._trial_problem = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        # WINDOWS-PREVIEW-03: without a result the page has its title and one sentence, at the top like the other pages
        self.empty_title = QLabel(TITLE)
        self.empty_title.setObjectName("pageTitle")
        self.empty_title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.empty_title)
        self.empty = _label(EMPTY_TEXT, "hint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self.empty)
        self.top = QWidget()  # ABM-UX3: the status in one sentence, always visible; its full wording one click away
        top = QVBoxLayout(self.top)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(4)
        self.status_sentence = _label("", "warnings")
        status_row = QHBoxLayout()  # ABM-UX4: the result is saved where it is read
        status_row.setSpacing(12)
        status_row.addWidget(self.status_sentence, 1)
        # WORKSPACE-UX-02: the status card (registration outcome, warnings, files) is one press away, not a pane
        self.details_toggle = QPushButton(DETAILS_SHOW)
        self.details_toggle.setObjectName("detailsToggle")
        self.details_toggle.setCheckable(True)
        self.details_toggle.setToolTip(DETAILS_TIP)
        self.details_toggle.toggled.connect(self._details_toggled)
        status_row.addWidget(self.details_toggle, 0, Qt.AlignmentFlag.AlignTop)
        self.save_button = QPushButton(SAVE_RESULT)
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(lambda: self.analyze.save_project())
        status_row.addWidget(self.save_button, 0, Qt.AlignmentFlag.AlignTop)
        top.addLayout(status_row)
        # MANUAL-USER-UX-01 / WORKSPACE-UX-02: what the status asks for next, in one short sentence under it
        self.registration_hint = _label("", "hint")
        self.registration_hint.setObjectName("reviewRegistrationHint")
        self.registration_hint.setVisible(False)
        top.addWidget(self.registration_hint)
        self.save_feedback = _label("", "hint")
        self.save_feedback.setVisible(False)
        top.addWidget(self.save_feedback)
        self.export_feedback = _label("", "hint")
        self.export_feedback.setVisible(False)
        top.addWidget(self.export_feedback)
        self.export_reason = _label("", "hint")  # why the report cannot be exported, in words on the page
        self.export_reason.setObjectName("reviewExportReason")
        self.export_reason.setVisible(False)
        top.addWidget(self.export_reason)
        self._exporting = False
        self.report_done.connect(self._report_done)
        self.saved_note = _label(rv.SAVED_PLOTS_TEXT, "warnings")
        top.addWidget(self.saved_note)
        self.header = QWidget()
        head = QVBoxLayout(self.header)
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(6)
        self.provisional_note = _label(rv.PROVISIONAL_EXPLANATION, "warnings")
        head.addWidget(self.provisional_note)
        head.addWidget(analyze.result_box)
        head.addStretch(1)
        self.header_area = _scrolled(self.header)
        self.header_area.setObjectName("reviewStatusDetails")
        self.header_area.setVisible(False)
        top.addWidget(self.header_area)
        layout.addWidget(self.top)
        self.splitter = _Panes(Qt.Orientation.Horizontal)  # WORKSPACE-UX-02: the table and the shapes, on Comparison
        self.splitter.setObjectName("reviewPanes")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(HANDLE_WIDTH)
        self.table_pane = self._build_table_pane()
        self.maximized = False
        layout.addWidget(self._build_views(), 1)
        analyze.result_shown.connect(self.rebuild)
        analyze.shapes_shown.connect(self._shapes_shown)
        analyze.analysis_ready.connect(self._ready)
        analyze.changed.connect(self._save_state)
        analyze.message_changed.connect(self._save_message)
        self.rebuild()
        self._save_state()

    def heightForWidth(self, width: int) -> int:
        """ABM-UX3: the page fills the window and its panes scroll by themselves, so a chosen row's shapes are on screen.

        The wrapped notes take their real height at this width; the panes take their minimum (the page scrolls only below
        it). Without this the page would grow to the panes' preferred heights and push the shapes below the window."""
        margins = self.layout().contentsMargins()
        inner = width - margins.left() - margins.right()
        heights = [max(widget.heightForWidth(inner), widget.minimumSizeHint().height()) if widget is not self.views
                   else widget.minimumSizeHint().height() for widget in (self.empty_title, self.empty, self.top, self.views)
                   if not widget.isHidden()]
        return margins.top() + margins.bottom() + sum(heights) + self.layout().spacing() * max(0, len(heights) - 1)

    # ---------------------------------------------------------------------------------------------- building

    def _build_table_pane(self) -> QWidget:
        pane = _TablePane()
        inner = QVBoxLayout(pane)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(6)
        self.table_title = _label(rv.UNVERIFIED_TITLE, "sectionTitle")
        inner.addWidget(self.table_title)
        inner.addWidget(_label(rv.LIMIT_TEXT, "hint"))
        # MODAL-AUTO-MATCH-01: what the FE choice of every row comes from; only shown when a Trial MAC result is offered,
        # so the page without one keeps its height
        self.trial_box = QWidget()
        self.trial_box.setObjectName("reviewTrialBox")
        box = QVBoxLayout(self.trial_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(4)
        source = QHBoxLayout()
        source.setSpacing(8)
        source.addWidget(QLabel(rv.TRIAL_SOURCE_CAPTION))
        self.trial_source = ScrollSafeCombo()
        self.trial_source.setObjectName("reviewTrialSource")
        self.trial_source.setToolTip(rv.TRIAL_SOURCE_TIP)
        self.trial_source.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.trial_source.activated.connect(lambda _index: self.use_placement(self.trial_source.currentData() or None))
        source.addWidget(self.trial_source, 1)
        box.addLayout(source)
        self.trial_summary = _label("", "hint")
        self.trial_summary.setObjectName("reviewTrialSummary")
        box.addWidget(self.trial_summary)
        self.trial_applied = _label("", "warnings")
        self.trial_applied.setObjectName("reviewTrialApplied")
        self.trial_applied.setVisible(False)
        box.addWidget(self.trial_applied)
        self.trial_box.setVisible(False)
        inner.addWidget(self.trial_box)
        self.table = _RowsTable(0, len(rv.HEADERS) + 1)
        self.table.setObjectName("reviewFrequencyTable")
        self.table.setMinimumWidth(240)  # its columns stretch to any width; its rows must not widen the page
        self._shared_width = 0  # APP-FINAL-POLISH-01: the width each shared column needs (_size_columns)
        self.table.horizontalHeader().setMinimumSectionSize(64)
        self.table.setHorizontalHeaderLabels(list(rv.HEADERS) + [ACTIONS])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)  # ABM-UX5: widths follow the contents (_size_columns)
        for column in SHARED_COLUMNS:  # MANUAL-USER-UX-01: the width is shared, the FE choice no longer takes it all
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(len(rv.HEADERS), QHeaderView.ResizeMode.ResizeToContents)  # no sideways scrolling
        header.setStretchLastSection(False)
        for visual, logical in enumerate(VISUAL_ORDER):
            header.moveSection(header.visualIndex(logical), visual)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
        header.setMinimumHeight(TITLE_HEIGHT)
        header.sectionResized.connect(self._title_height)
        self.table.itemSelectionChanged.connect(self._row_selected)
        inner.addWidget(self.table, 1)
        # PREVIEW-01-REVIEW-PAIR-CLARITY-01: of the selected record, the frequency candidate and the comparator's pair apart
        # F1: both on one line, so the page keeps the height it had; the full statements are the tooltips
        self.candidate_statement, self.pair_statement = _OneLine(), _OneLine()
        said = QHBoxLayout()
        said.setSpacing(14)
        for label, name in ((self.candidate_statement, "Frequency-based FE candidate of the selected record"),
                            (self.pair_statement, "Comparator-assigned FE pair of the selected record")):
            label.setAccessibleDescription(name)
            label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)  # too narrow: both give way
            said.addWidget(label)
        said.addStretch(1)
        inner.addLayout(said)
        row = QHBoxLayout()
        self.reset_row_button = QPushButton(RESET_ROW)
        self.reset_row_button.setObjectName("reviewResetRow")
        self.reset_row_button.clicked.connect(lambda: self.reset_row())
        self.reset_all_button = QPushButton(RESET_ALL)
        self.reset_all_button.setObjectName("reviewResetAll")
        self.reset_all_button.clicked.connect(lambda: self.reset_all())
        self.columns_toggle = QPushButton(SHOW_COLUMNS)
        self.columns_toggle.setObjectName("detailsToggle")
        self.columns_toggle.setCheckable(True)
        self.columns_toggle.setToolTip("Also show the row number, the automatic nearest FE mode and the Swap buttons.")
        self.columns_toggle.toggled.connect(self._columns_toggled)
        row.addWidget(self.columns_toggle)
        self.duplicate_label = _label("", "warnings")
        row.addWidget(self.duplicate_label, 1)
        for button in (self.reset_row_button, self.reset_all_button):
            row.addWidget(button)
        inner.addLayout(row)
        self._columns_toggled(False)
        self.colour_legend = _label("", "hint")  # ABM-UX5: what a tinted cell means, shown only when one is tinted
        inner.addWidget(self.colour_legend)
        self.hypothesis_label = _label("", "warnings")
        inner.addWidget(self.hypothesis_label)
        self.session_label = _label(rv.SESSION_ONLY_TEXT, "hint")
        inner.addWidget(self.session_label)
        self.trial_title = _label(rv.TRIAL_TITLE, "sectionTitle")
        inner.addWidget(self.trial_title)
        self.trial_table = _RowsTable(0, len(rv.TRIAL_HEADERS))
        self.trial_table.setObjectName("reviewTrialTable")
        self.trial_table.setHorizontalHeaderLabels(list(rv.TRIAL_HEADERS))
        self.trial_table.verticalHeader().setVisible(False)
        self.trial_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.trial_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.trial_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.trial_table.horizontalHeader().setStretchLastSection(True)
        for column, title in enumerate(rv.TRIAL_HEADERS):
            self.trial_table.horizontalHeaderItem(column).setToolTip(rv.TRIAL_HEADER_TIPS.get(title, title))
        self.trial_table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap)
        self.trial_table.horizontalHeader().setMinimumHeight(44)
        self.trial_table.setMinimumWidth(240)
        inner.addWidget(self.trial_table)
        for widget in (self.trial_title, self.trial_table):
            widget.setVisible(False)
        inner.addStretch(0)  # beside the shapes, the room under the notes stays empty instead of under the last row
        pane.table = self.table
        return pane

    def _build_views(self) -> QTabWidget:
        self.views = QTabWidget()
        self.views.setObjectName("reviewViews")
        self.views.setDocumentMode(True)
        # ABM-PLATE-EXPORT-1: the existing diagnostic report. In the corner of the tab row the button takes no height of
        # the page and does not narrow the status sentence above. WORKSPACE-UX-02: beside it, Maximize plots.
        corner = QWidget()
        corner.setObjectName("reviewCorner")
        corner_row = QHBoxLayout(corner)
        corner_row.setContentsMargins(0, 0, 0, 0)
        corner_row.setSpacing(6)
        self.maximize_button = QPushButton(MAXIMIZE)
        self.maximize_button.setObjectName("reviewMaximize")
        self.maximize_button.setCheckable(True)
        self.maximize_button.setToolTip(MAXIMIZE_TIP)
        self.maximize_button.toggled.connect(self.set_maximized)
        corner_row.addWidget(self.maximize_button)
        self.export_button = QPushButton(EXPORT_REPORT)
        self.export_button.setObjectName("reviewExportReport")
        self.export_button.clicked.connect(lambda: self.export_report())
        corner_row.addWidget(self.export_button)
        self.views.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        self.views.setMinimumHeight(140)  # ABM-REAL-UX-1: the table pane keeps its rows; the page still fits a 900 x 700 window
        shapes = QWidget()
        inner = QVBoxLayout(shapes)
        inner.setContentsMargins(0, 4, 0, 0)
        inner.setSpacing(6)
        self.selection_label = _label("", "sectionTitle")
        inner.addWidget(self.selection_label)
        self.frames_note = _label(FRAMES_NOTE, "hint")
        inner.addWidget(self.frames_note)
        inner.addWidget(self.analyze.shapes)
        inner.addStretch(1)
        self.shapes_area = _scrolled(shapes)
        self.shapes_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)  # two shapes side by side:
        self._kept_scroll: Optional[int] = None  # in a narrow window their right edge is reached, never cut off
        self._into_view_pending = False  # a row click waits for its pictures (see _row_selected)
        bar = self.shapes_area.verticalScrollBar()
        bar.rangeChanged.connect(self._restore_scroll)
        bar.actionTriggered.connect(self._scrolled_by_hand)  # the person scrolled
        # WORKSPACE-UX-02: Comparison: the frequency table beside (or above) the two shapes, a grip between them, and one
        # row of buttons that step through the EXP records, the FE modes or the table rows
        self.comparison = QWidget()
        self.comparison.setObjectName("reviewComparison")
        box = QVBoxLayout(self.comparison)
        box.setContentsMargins(0, 6, 0, 0)
        box.setSpacing(6)
        box.addWidget(self._build_navigation())
        self.splitter.addWidget(self.table_pane)
        self.splitter.addWidget(self.shapes_area)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        box.addWidget(self.splitter, 1)
        self.comparison.installEventFilter(self)
        self.views.addTab(self.comparison, TAB_COMPARISON)
        self._pictures_first()
        plots = QWidget()
        inner = QVBoxLayout(plots)
        inner.setContentsMargins(0, 8, 0, 0)
        inner.addWidget(_label(rv.PLOTS_EXPLANATION, "hint"))
        self.plot_note = _label("", "hint")
        self.plot_note.setVisible(False)
        inner.addWidget(self.plot_note)
        self.frequency_image, self.difference_image = ImageView(), ImageView()
        self.frequency_actions = ImageActions(self.frequency_image, "fe_vs_exp_frequency")
        self.difference_actions = ImageActions(self.difference_image, "signed_frequency_error")
        self.pictures = QGridLayout()  # side by side in a wide pane, one above the other in a narrow one
        self.pictures.setHorizontalSpacing(8)
        self.pictures.setVerticalSpacing(6)
        self._side_by_side: Optional[bool] = None
        inner.addLayout(self.pictures)
        inner.addStretch(1)
        self.plots_area = _scrolled(plots)
        self.plots_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)  # a drawn chart never narrows its pane
        self._arrange_plots(True)
        self.views.addTab(self.plots_area, TAB_PLOTS)
        for kind, image in (("frequency", self.frequency_image), ("difference", self.difference_image)):
            image.clicked.connect(lambda x, y, k=kind: self._chart_clicked(k, x, y))
            image.setCursor(Qt.CursorShape.PointingHandCursor)
            image.installEventFilter(self)
        frf = QWidget()
        inner = QVBoxLayout(frf)
        inner.setContentsMargins(0, 8, 0, 0)
        self.frf_note = _label("", "hint")
        inner.addWidget(self.frf_note)
        self.frf_image = ImageView()
        self.frf_image.clicked.connect(lambda x, y: self._chart_clicked("frf", x, y))
        self.frf_image.setCursor(Qt.CursorShape.PointingHandCursor)
        self.frf_image.installEventFilter(self)
        inner.addWidget(self.frf_image)
        self.frf_actions = ImageActions(self.frf_image, "frf_spectrum")
        inner.addWidget(self.frf_actions)
        inner.addStretch(1)
        frf_area = _scrolled(frf)
        frf_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.views.addTab(frf_area, TAB_FRF)
        self.views.addTab(self.analyze.tables_box, TAB_TABLES)  # the tables fill the pane and scroll by themselves
        self.views.currentChanged.connect(lambda _index: self._draw_plots())
        self._orient(True)
        self.plots_area.viewport().installEventFilter(self)
        self.shapes_area.viewport().installEventFilter(self)
        return self.views

    def _build_navigation(self) -> QWidget:
        """WORKSPACE-UX-02: Previous / Next of the EXP record, of the FE mode and of the table row, and the view settings.
        The EXP and FE arrows change only what is drawn; the row arrows select a row as a click does."""
        bar = QWidget()
        bar.setObjectName("reviewNavigation")
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.nav_buttons = {}
        for index, (kind, step, text, tip) in enumerate(NAVIGATION):
            if index and index % 2 == 0:
                row.addSpacing(10)
            button = QPushButton(text)
            button.setObjectName(f"reviewStep_{kind}_{'next' if step > 0 else 'previous'}")
            button.setToolTip(tip)
            button.setAccessibleName(tip)
            button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the keyboard stays in the table
            button.clicked.connect(lambda _checked=False, k=kind, d=step: self.step(k, d))
            row.addWidget(button)
            self.nav_buttons[(kind, step)] = button
        row.addSpacing(10)
        self.view_settings = QPushButton(VIEW_SETTINGS)
        self.view_settings.setObjectName("detailsToggle")
        self.view_settings.setCheckable(True)
        self.view_settings.setToolTip(VIEW_SETTINGS_TIP)
        self.view_settings.toggled.connect(self._view_settings_toggled)
        row.addWidget(self.view_settings)
        row.addStretch(1)
        self._view_settings_toggled(False)
        return bar

    def _pictures_first(self) -> None:
        """WORKSPACE-UX-02: in each shape view the picture and its Copy / Save buttons come right under the view's title,
        before its choices and notes, so that the two pictures stand side by side at the same height and both are in
        view. Only the order changes: every control and note stays in the view."""
        for panels in (self.analyze.shape_panels, self.analyze.saved_shapes):
            for panel in panels.values():
                layout = panel.layout()
                actions = getattr(panel, "image_actions", None)
                for offset, widget in enumerate((panel.image, actions)):
                    if widget is None or layout.indexOf(widget) < 0:
                        continue
                    layout.removeWidget(widget)
                    layout.insertWidget(min(2, layout.count()) + offset, widget)

    def _view_rows(self) -> list:
        """The widgets of the view, rotation and mirror choices of the live shape views (they stay where the views put
        them; here they are only shown or hidden)."""
        widgets = []
        for panel in self.analyze.shape_panels.values():
            combo = getattr(panel, "view_combo", None)
            if combo is None:
                continue
            layout = panel.layout()
            for index in range(layout.count()):
                item = layout.itemAt(index).layout()
                if item is not None and item.indexOf(combo) >= 0:
                    widgets += [item.itemAt(i).widget() for i in range(item.count()) if item.itemAt(i).widget() is not None]
            if getattr(panel, "projection", None) is not None:
                widgets.append(panel.projection)
        return widgets

    def _view_settings_toggled(self, shown: bool) -> None:
        for widget in self._view_rows():
            widget.setVisible(shown)

    def view_settings_shown(self) -> bool:
        return any(not widget.isHidden() for widget in self._view_rows())

    def _details_toggled(self, shown: bool) -> None:
        self.details_toggle.setText(DETAILS_HIDE if shown else DETAILS_SHOW)
        self.header_area.setVisible(shown)
        if shown:
            self._fit_details()

    def _fit_details(self) -> None:
        """The status card takes the height it needs, within 40 % of the page; it scrolls inside beyond that."""
        width = self.header_area.viewport().width() or self.width()
        wanted = self.header.layout().totalHeightForWidth(max(200, width)) + 4
        self.header_area.setMaximumHeight(max(80, min(wanted, int(0.4 * max(self.height(), 400)))))

    def set_maximized(self, on: bool) -> None:
        """WORKSPACE-UX-02: the shapes and plots take the whole page (status and table hidden), or the layout comes back."""
        self.maximized = bool(on)
        if self.maximize_button.isChecked() != self.maximized:
            self.maximize_button.setChecked(self.maximized)
            return
        self.maximize_button.setText(RESTORE if self.maximized else MAXIMIZE)
        has_result = self.state is not None
        self.top.setVisible(has_result and not self.maximized)
        self.table_pane.setVisible(not self.maximized)
        self._redraw.start()

    def _orient(self, wide: bool) -> None:
        """The table beside the shapes in a wide pane, above them in a narrow one; the grip is between them in both."""
        orientation = Qt.Orientation.Horizontal if wide else Qt.Orientation.Vertical
        if self.splitter.orientation() == orientation and getattr(self, "_oriented", False):
            return
        self._oriented = True
        self.splitter.setOrientation(orientation)
        self.table_pane.capped = not wide
        self._fit_titles()
        self.table_pane.cap()
        if wide:
            total = max(self.comparison.width(), 900)
            table = max(self.table_pane.minimumSizeHint().width(), min(460, int(total * 0.36)))
            self.splitter.setSizes([table, max(200, total - table)])
        else:
            total = max(self.comparison.height(), 400)
            self.splitter.setSizes([min(self.table_pane.maximumHeight(), int(total * 0.45)), total])

    def step(self, kind: str, step: int) -> bool:
        """Show the previous or next EXP record (``exp``), FE mode (``fe``) or table row (``row``). The EXP and FE
        steps change only the drawing: no table row, no FE choice and no candidate changes."""
        if self.state is None:
            return False
        if kind == "row":
            row = (self.current if self.current is not None else -1 if step > 0 else len(self.state)) + step
            if not 0 <= row < len(self.state):
                return False
            if self.views.currentWidget() is not self.comparison:
                self.views.setCurrentWidget(self.comparison)
            self.select_row(row)
            return True
        panels = self.analyze.saved_shapes if self.analyze.snapshot is not None else self.analyze.shape_panels
        panel = panels[EXPERIMENTAL if kind == "exp" else FE]
        combo = panel.item_combo
        index = combo.currentIndex() + step
        if panel.isHidden() or not 0 <= index < combo.count():
            return False
        combo.setCurrentIndex(index)
        if hasattr(panel, "show_shape"):
            panel.show_shape()
        if self.views.currentWidget() is not self.comparison:
            self.views.setCurrentWidget(self.comparison)
        exp, fe = panels[EXPERIMENTAL].item_combo.currentText(), panels[FE].item_combo.currentText()
        self.selection_label.setText(INDEPENDENT_VIEW.format(exp=exp or "-", fe=fe or "-"))
        self._nav_state()
        return True

    def _nav_state(self) -> None:
        """Each arrow is enabled only when it has somewhere to go."""
        if not hasattr(self, "nav_buttons"):
            return
        has = self.state is not None and len(self.state) > 0
        panels = self.analyze.saved_shapes if self.analyze.snapshot is not None else self.analyze.shape_panels
        for (kind, step), button in self.nav_buttons.items():
            if not has:
                button.setEnabled(False)
            elif kind == "row":
                current = -1 if self.current is None else self.current
                button.setEnabled(0 <= current + step < len(self.state) if self.current is not None else True)
            else:
                panel = panels[EXPERIMENTAL if kind == "exp" else FE]
                index = panel.item_combo.currentIndex() + step
                button.setEnabled(not panel.isHidden() and 0 <= index < panel.item_combo.count())

    def _arrange_plots(self, side_by_side: bool) -> None:
        if side_by_side == self._side_by_side:
            return
        self._side_by_side = side_by_side
        for widget in (self.frequency_image, self.difference_image, self.frequency_actions, self.difference_actions):
            self.pictures.removeWidget(widget)
        if side_by_side:
            places = ((self.frequency_image, 0, 0), (self.difference_image, 0, 1), (self.frequency_actions, 1, 0),
                      (self.difference_actions, 1, 1))
        else:
            places = ((self.frequency_image, 0, 0), (self.frequency_actions, 1, 0), (self.difference_image, 2, 0),
                      (self.difference_actions, 3, 0))
        for widget, row, column in places:
            self.pictures.addWidget(widget, row, column, Qt.AlignmentFlag.AlignTop)
        self.pictures.setColumnStretch(0, 1)
        self.pictures.setColumnStretch(1, 1 if side_by_side else 0)

    def eventFilter(self, watched, event) -> bool:
        """A changed width redraws the shown charts at their new size (the height a picture takes is not a change)."""
        if event.type() == QEvent.Type.Resize:
            if watched is self.comparison:
                self._orient(watched.width() >= WIDE_COMPARISON)
            elif watched is self.plots_area.viewport():
                self._arrange_plots(watched.width() >= SIDE_BY_SIDE_WIDTH)
            elif watched is self.shapes_area.viewport():
                # REVIEW-UX-1: two views side by side can be wider than the pane (it then scrolls sideways); the two
                # sentences above them wrap inside the pane and are read whole without that scrolling
                for label in (self.selection_label, self.frames_note):
                    label.setMaximumWidth(max(200, watched.width()))
            elif watched in (self.frequency_image, self.difference_image, self.frf_image):
                kind = {self.frequency_image: "frequency", self.difference_image: "difference", self.frf_image: "frf"}[watched]
                drawn = self._drawn_width.get(kind)
                if drawn is not None and abs(drawn - watched.width()) > 6:
                    self._redraw.start()
        return super().eventFilter(watched, event)

    # ---------------------------------------------------------------------------------------------- content

    def rebuild(self) -> None:
        """A new result, or none: the table and the plots start again from the automatic selection."""
        self.state = self.analyze.review_state
        has_result = self.state is not None
        self.current = None
        self._offer_trial()
        self.empty.setVisible(not has_result)
        self.empty_title.setVisible(not has_result)
        self.views.setVisible(has_result)
        self.top.setVisible(has_result and not self.maximized)
        self.save_feedback.setVisible(False)  # a new or opened result: an earlier save outcome is not about it
        self.export_feedback.setVisible(False)
        analysis = self.analyze.analysis if has_result else None
        self.status_sentence.setText(rv.status_sentence(analysis, analysis.statement == am.CONFIRMED_TEXT)
                                     if analysis is not None else "")
        self.status_sentence.setObjectName("hint" if analysis is not None and analysis.comparison is not None else "warnings")
        self.status_sentence.style().unpolish(self.status_sentence)
        self.status_sentence.style().polish(self.status_sentence)
        self.table_title.setText(rv.table_title(analysis))
        self.saved_note.setVisible(has_result and self.analyze.snapshot is not None)
        self.provisional_note.setVisible(has_result and self.state.provisional)
        hint = rv.next_step(analysis) if analysis is not None else ""
        self.registration_hint.setText(hint)
        self.registration_hint.setVisible(bool(hint))
        if self.details_toggle.isChecked():
            self._fit_details()
        self._fill_table()
        self._selected_changed()
        self._nav_state()

    def _fill_table(self) -> None:
        self._building = True
        self.table.clearContents()
        self.combos = []
        self.swap_buttons = []
        rows = self.state.rows() if self.state is not None else ()
        self.table.setRowCount(len(rows))
        for row in rows:
            for column, text in enumerate(row.cells()):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row.row, column, item)
            combo = ScrollSafeCombo()
            combo.setObjectName("reviewFeMode")
            for number, text in self.state.options:
                combo.addItem(number, number)
            combo.setToolTip("Select another elastic FE mode to inspect it. This is a hypothesis, not a validated identity.")
            combo.activated.connect(lambda _index, r=row.row, c=combo: self.select_mode(r, c.currentData()))
            # REVIEW-UX-1: the selector keeps the width of a mode number, centred in its column like the other cells
            combo.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            combo.setFixedWidth(max(FE_CHOICE_WIDTH[0], min(FE_CHOICE_WIDTH[1], combo.sizeHint().width())))
            cell = QWidget()
            cell.setObjectName("reviewFeModeCell")
            centred = QHBoxLayout(cell)
            centred.setContentsMargins(4, 0, 4, 0)
            centred.addWidget(combo, 0, Qt.AlignmentFlag.AlignCenter)
            self.table.setCellWidget(row.row, _FE_COLUMN, cell)
            self.combos.append(combo)
            if row.row + 1 < len(rows):
                swap = QPushButton(SWAP_TEXT)
                swap.setObjectName("reviewSwap")
                swap.setToolTip("Swap the selected FE modes of this row and the next row. A hypothesis, not a validated identity.")
                swap.clicked.connect(lambda _checked=False, r=row.row: self.swap_with_next(r))
                self.table.setCellWidget(row.row, len(rv.HEADERS), swap)
                self.swap_buttons.append(swap)
        self._size_columns(rows)
        self.table.updateGeometry()  # its least height follows the number of rows
        self.table_pane.cap()
        self._building = False
        self._show_rows()

    def _size_columns(self, rows) -> None:
        """Each fixed column as wide as its widest cell or the longest word of its title: the short EXP mode column stays
        narrow, and the FE mode choice takes the remaining width."""
        metrics = self.table.fontMetrics()
        # APP-FINAL-POLISH-01: a title is drawn bold while its column holds the selected row, so it is measured bold
        bold = QFont(self.table.horizontalHeader().font())
        bold.setBold(True)
        header_metrics = QFontMetrics(bold)
        self._shared_width = max([combo.minimumWidth() + 8 for combo in self.combos] + [FE_CHOICE_WIDTH[0]])
        for column in range(len(rv.HEADERS)):
            if column == _FE_COLUMN:
                continue
            texts = [row.cells()[column] for row in rows]
            # a shared column needs its longest title word only: its title may take a fourth line (_title_height)
            lines = TITLE_LINES[1] if column in SHARED_COLUMNS else TITLE_LINES[0]
            width = max([metrics.horizontalAdvance(text) for text in texts]
                        + [_title_width(rv.HEADERS[column], header_metrics, lines)])
            self.table.setColumnWidth(column, width + CELL_PADDING)
            if column in SHARED_COLUMNS:
                self._shared_width = max(self._shared_width, width + CELL_PADDING)
        self._title_metrics = header_metrics
        self._fit_titles()
        self._title_height()

    def _title_height(self, *_args) -> None:
        """APP-FINAL-POLISH-01: the title row is as high as its longest wrapped title at the widths it has now."""
        metrics = getattr(self, "_title_metrics", None)
        if metrics is None:
            return
        header = self.table.horizontalHeader()
        lines = max([_title_lines(title, metrics, header.sectionSize(column) - TITLE_ROOM)
                     for column, title in enumerate(rv.HEADERS) if not self.table.isColumnHidden(column)] + [3])
        height = TITLE_HEIGHT + max(0, min(lines, TITLE_LINES[1]) - TITLE_LINES[0]) * metrics.lineSpacing()
        if header.minimumHeight() != height:
            header.setMinimumHeight(height)
            self.table.updateGeometry()
            # once the title row has its new height, the pane is as high as it and every row: no strip below
            QTimer.singleShot(0, self.table_pane.cap)

    def _fit_titles(self) -> None:
        """APP-FINAL-POLISH-01: beside the shapes the table is never narrower than its column titles need (every title
        word whole). The shared columns are equally wide, so each gets the width of the widest of them; above the
        shapes the table has the whole width of the pane and keeps its small least width."""
        if self.splitter.orientation() != Qt.Orientation.Horizontal or not self._shared_width:
            self.table.setMinimumWidth(240)
            return
        header = self.table.horizontalHeader()
        shown = [column for column in range(self.table.columnCount()) if not self.table.isColumnHidden(column)]
        need = sum(self._shared_width if column in SHARED_COLUMNS else header.sectionSize(column) for column in shown)
        self.table.setMinimumWidth(max(240, need + 2 * self.table.frameWidth()
                                       + self.table.verticalScrollBar().sizeHint().width()))

    def _show_rows(self) -> None:
        """The cells of the current selection; a manual row is tinted and its origin is in the tooltip and the line below."""
        self._building = True
        conflict_rows = {r for rows in self.state.conflicts().values() for r in rows} if self.state is not None else set()
        for row in self.state.rows() if self.state is not None else ():
            for column, text in enumerate(row.cells()):
                item = self.table.item(row.row, column)
                item.setText(text)
                item.setToolTip(f"{row.record}: {row.origin}")
                item.setBackground(_MANUAL_TINT if row.manual else _TRIAL_TINT if row.trial else QColor("#ffffff"))
            if row.row + 1 in conflict_rows:
                conflict = self.table.item(row.row, _FE_COLUMN + 1)
                conflict.setBackground(_CONFLICT_TINT)
                conflict.setToolTip(f"FE mode {row.selected_mode} is also selected for another row: not one-to-one.")
            combo = self.combos[row.row]
            found = combo.findData(row.selected_mode)
            combo.setCurrentIndex(found)
            combo.setEnabled(bool(self.state.options))
        self._building = False
        state = self.state
        text = state.hypothesis_text() if state is not None else ""
        self.hypothesis_label.setText(text)
        self.hypothesis_label.setVisible(bool(text))
        warning = state.duplicate_warning() if state is not None else ""
        self.duplicate_label.setText(warning)
        self.duplicate_label.setVisible(bool(warning))
        legend = ([rv.CONFLICT_TEXT] if conflict_rows else []) + ([rv.MANUAL_TINT_TEXT] if state is not None and state.manual else [])
        legend += [rv.TRIAL_TINT_TEXT] if state is not None and state.trial is not None else []
        self.colour_legend.setText(" ".join(legend))
        self.colour_legend.setVisible(bool(legend))
        self.session_label.setVisible(bool(text))
        self.reset_all_button.setEnabled(bool(state and state.manual))
        self.table_pane.cap()  # MANUAL-USER-UX-01: its notes changed
        self._buttons()

    def _buttons(self) -> None:
        state, current = self.state, self.current
        self.reset_row_button.setEnabled(state is not None and current in state.manual)
        self._show_statements()

    def _show_statements(self) -> None:
        """The two statements of the selected row, from the shown or saved result; they follow every change of the row,
        of its FE choice and of the result. The lead of each is bold, so the two are told apart at a glance. They stand
        on one line under the table of a result that holds a comparison (F1: two wrapped paragraphs pushed the shapes
        out of a small window); the full statements, with the verdict as the comparison worded it, are the tooltips and
        the accessible names. Without a comparison the status sentence above already says that there are no mode pairs,
        and no line is added."""
        saved = self.analyze.snapshot is not None
        analysis = self.analyze.analysis
        said = rv.row_statements(analysis, self.state, self.current, saved)
        self.statements = said
        compared = self.state is not None and analysis is not None and analysis.comparison is not None
        texts = (rv.SELECT_A_ROW, "") if said is None else (said.candidate, said.pair)
        short = (rv.SELECT_A_ROW, "") if said is None else (said.candidate_short, said.pair_short)
        for label, text, line in zip((self.candidate_statement, self.pair_statement), texts, short):
            head, colon, rest = line.partition(":") if said is not None else ("", "", line)
            label.say(head + colon, rest.strip())
            label.setAccessibleName(text)
            verdict = said.detail if said is not None and label is self.pair_statement else ""
            label.setToolTip(text if not verdict or verdict in text else f"{text}\n{verdict}")
            label.setVisible(bool(text) and compared)

    def _selected_changed(self) -> None:
        self._draw_plots()

    def _ready(self) -> None:
        """A new result opens on Mode shapes, at the top. The row of what the panel has just drawn (the first pair, or else
        row 1) is marked without drawing it again."""
        self.views.setCurrentWidget(self.comparison)
        self._shapes_to_top()
        QTimer.singleShot(0, self._shapes_to_top)  # after the window has shown the page and moved the keyboard focus
        if self.state is None or not len(self.state):
            return
        view = self.analyze.analysis.comparison
        row = 0
        if view is not None and view.pair_rows:
            mode = view.pair_rows[0].cells[3]
            row = next((r.row for r in self.state.rows() if r.exp_mode == mode), 0)
        self._building = True
        self.table.selectRow(row)
        self._building = False
        self.current = row
        self._buttons()
        self._draw_plots()
        self._nav_state()

    # ---------------------------------------------------------------------------------------------- commands

    def _save_state(self) -> None:
        """Enabled exactly when the File menu's Save is: a shown result and nothing running."""
        self.save_button.setEnabled(self.analyze.can_save())
        problem = self.export_problem()
        self.export_button.setEnabled(not problem)
        hint = EXPORT_HINTS[am.report_kind(self.analyze.analysis)]
        self.export_button.setToolTip(hint if not problem else f"{hint}\n{problem}")
        # the reason is also said on the page: a disabled button does not show its tooltip to everyone
        stated = bool(problem) and not self._exporting and (self.analyze.analysis is not None
                                                            or self.analyze.snapshot is not None)
        self.export_reason.setText(EXPORT_UNAVAILABLE + problem if stated else "")
        self.export_reason.setVisible(stated)

    # ---------------------------------------------------------------------------------------------- the report

    def export_problem(self) -> str:
        """Why the report cannot be exported now; empty when it can."""
        if self._exporting:
            return "A report is being written."
        if not self.analyze.can_save():  # as Save result: a shown result and no step running
            return am.REPORT_NOT_READY
        return am.report_problem(self.analyze.inputs, self.analyze.analysis, self.analyze.snapshot is not None)

    def export_report(self, folder: Optional[str] = None) -> bool:
        """Write the report of the shown result into a folder (the comparison report with mode pairs, else the
        frequency-only diagnostic); False when nothing was started. The work runs in a worker thread, so the window
        stays responsive; the result of files changed since the read is refused there."""
        if self.export_problem():
            return False
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, EXPORT_FOLDER[am.report_kind(self.analyze.analysis)])
        if not folder:
            return False
        inputs, analysis = self.analyze.inputs, self.analyze.analysis
        self._exporting = True
        self._export_message(EXPORT_RUNNING, False)
        self._save_state()

        def work() -> None:
            try:
                written = am.export_report(inputs, analysis, folder)
                message, failed = "Report exported: " + "; ".join(str(path) for path in written), False
            except am.StepFailed as refusal:
                message, failed = str(refusal), True
            except Exception as error:  # noqa: BLE001  (a message, never a crash of the window)
                message, failed = f"Report not exported ({type(error).__name__}: {error}).", True
            try:
                self.report_done.emit((analysis, message, failed))
            except RuntimeError:  # the window was closed meanwhile
                pass

        self._export_thread = threading.Thread(target=work, name="new-gui-review-export", daemon=True)
        self._export_thread.start()
        return True

    def _report_done(self, done) -> None:
        analysis, message, failed = done
        self._exporting = False
        if analysis is not self.analyze.analysis:  # the result was replaced meanwhile: the report is of the earlier one
            message = f"For the earlier result: {message}"
        self._export_message(message, failed)
        self._save_state()

    def _export_message(self, text: str, failed: bool) -> None:
        self.export_feedback.setObjectName("error" if failed else "hint")
        self.export_feedback.style().unpolish(self.export_feedback)
        self.export_feedback.style().polish(self.export_feedback)
        self.export_feedback.setText(text)
        self.export_feedback.setVisible(True)

    def _save_message(self, text: str) -> None:
        """The panel's own save outcome, shown beside the button (the status bar shows it too); other messages are not."""
        if not text.startswith(_SAVE_MESSAGES):
            return
        failed = text.startswith("Project not saved")
        self.save_feedback.setObjectName("error" if failed else "hint")
        self.save_feedback.style().unpolish(self.save_feedback)
        self.save_feedback.style().polish(self.save_feedback)
        self.save_feedback.setText(text)
        self.save_feedback.setVisible(True)

    def _columns_toggled(self, shown: bool) -> None:
        """Compact by default; the other columns (row, automatic nearest FE mode, Swap) are one click away."""
        self.columns_toggle.setText(FEWER_COLUMNS if shown else SHOW_COLUMNS)
        for column in range(self.table.columnCount()):
            self.table.setColumnHidden(column, not shown and column not in COMPACT_COLUMNS)
        self._fit_titles()

    def _row_selected(self) -> None:
        if self._building:
            return
        rows = self.table.selectionModel().selectedRows()
        if rows:
            if self.views.currentWidget() is self.analyze.tables_box:
                self.views.setCurrentWidget(self.comparison)  # a chosen row shows its shapes; the plots mark it themselves
            self.show_row(rows[0].row())
            if self.views.currentWidget() is self.comparison:
                self._pictures_into_view()
                # WORKSPACE-UX-02: the pictures of the row get their height after this; with the table above them the
                # pane is low, so the check is made again once they have it (unless the person scrolls first)
                self._into_view_pending = True

    def show_row(self, row: int) -> bool:
        if self.state is None or not 0 <= row < len(self.state):
            return False
        self.current = row
        self._into_view_pending = False  # a programmatic redraw keeps the place
        self._buttons()
        self._keep_scroll()
        self._show_candidate(row)
        self._draw_plots()
        return True

    def _show_candidate(self, row: int) -> None:
        """The row's EXP record and its selected FE mode. A row the chosen placement leaves unmatched shows no FE mode:
        the FE view is emptied rather than left on another row's mode."""
        self.analyze.show_candidate(row)
        state = self.state
        if state is None or state.trial is None or row in state.manual:
            return
        shown = state.row(row)
        if shown.selected_mode:  # the caption names the correspondence, not a frequency candidate
            self._shapes_shown(rv.TRIAL_SHOWN.format(exp=shown.exp_mode, exp_hz=shown.exp_text, fe=shown.selected_mode,
                                                     fe_hz=shown.selected_text, placement=state.trial.placement))
            return
        if self.analyze.snapshot is None:
            self.analyze.shape_panels[FE].cancel()
        self._shapes_shown(TRIAL_UNMATCHED_SHOWN.format(exp=shown.exp_mode, exp_hz=shown.exp_text,
                                                        placement=state.trial.placement))

    # ---------------------------------------------------------------------------------------------- MODAL-AUTO-MATCH-01

    def attach_trial(self, card) -> None:
        """The Trial MAC card of the same window: its result, while it belongs to the data shown, is offered here."""
        self.trial_card = card
        card.result_changed.connect(self.trial_changed)
        self.trial_changed()

    def _trial_result(self):
        card = self.trial_card
        if card is None or self.state is None or self.analyze.snapshot is not None:
            return None
        run = card.current_result()
        if run is None or getattr(self.analyze.analysis, "set_index", None) != card._key[1]:
            return None
        return run

    def _offer_trial(self) -> None:
        """Offer the correspondences of the current Trial MAC result, once per result and review state; a new offer starts
        from Frequency only."""
        state, run = self.state, self._trial_result()
        if state is None:
            self._offered = (None, None)
            self._fill_trial_source()
            return
        if self._offered == (state, run):
            return
        self._offered = (state, run)
        assignments, self._trial_problem = None, ""
        if run is not None:
            try:
                assignments = tma.assign_trial(run)
            except tma.AssignmentUnavailable:
                self._trial_problem = rv.TRIAL_NO_USABLE
        state.offer_trial(assignments, self.trial_card.run_method if self.trial_card is not None else "")
        self._fill_trial_source()

    def _fill_trial_source(self) -> None:
        state = self.state
        offered = state.assignments if state is not None else None
        self.trial_source.blockSignals(True)
        self.trial_source.clear()
        self.trial_source.addItem(rv.FREQUENCY_ONLY, "")
        for name in offered.names if offered is not None else ():  # the trial's predefined order: nothing is ranked
            self.trial_source.addItem(f"Trial MAC placement {name}", name)
        found = self.trial_source.findData(state.trial.placement if state is not None and state.trial is not None else "")
        self.trial_source.setCurrentIndex(max(found, 0))
        self.trial_source.blockSignals(False)
        self.trial_source.setEnabled(offered is not None)
        self.trial_summary.setText(self._trial_problem or rv.trial_summary(state))
        self.trial_box.setVisible(offered is not None or bool(self._trial_problem))
        self._show_trial()

    def _show_trial(self) -> None:
        state = self.state
        chosen = state is not None and state.trial is not None
        self.trial_applied.setText(rv.TRIAL_APPLIED.format(name=state.trial.placement, method=state.trial_method or "Trial MAC")
                                   if chosen else "")
        self.trial_applied.setVisible(chosen)
        rows = rv.trial_rows(state)
        self.trial_table.clearContents()
        self.trial_table.setRowCount(len(rows))
        for index, cells in enumerate(rows):
            tip = rv.trial_row_tip(state, index)
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                item.setToolTip(tip)
                self.trial_table.setItem(index, column, item)
        self.trial_table.updateGeometry()
        for widget in (self.trial_title, self.trial_table):
            widget.setVisible(chosen)
        self.table_pane.cap()

    def trial_changed(self) -> None:
        """The Trial MAC result was replaced, removed or became stale: offered again, from Frequency only."""
        if self.state is None:
            return
        before = self.state.trial
        self._offer_trial()
        if before is not None and self.state.trial is None:
            self._changed(self.current)

    def use_placement(self, name: Optional[str]) -> bool:
        """Show the exploratory correspondence of one usable placement, or Frequency only (None). Returns whether the
        table changed. The selected row stays selected and its shapes follow the new choice."""
        if self.state is None or self._building:
            return False
        if not self.state.use_trial(name):
            self._fill_trial_source()
            return False
        self._fill_trial_source()
        row = self.current if self.current is not None else (0 if len(self.state) else None)
        self._changed(row)
        return True

    def select_row(self, row: int) -> None:
        """Select a table row as a click does (its shapes follow)."""
        self.table.selectRow(row)

    def select_mode(self, row: int, mode) -> bool:
        """A manual FE choice for one row. A mode already selected elsewhere needs a decision: swap, keep both or cancel."""
        if self.state is None or self._building or mode is None or mode == self.state.selected(row):
            return False
        try:
            self.state.assign(row, mode)
        except rv.DuplicateSelection as taken:
            answer = self._ask_duplicate(f"FE mode {mode} is already selected for row {taken.rows[0] + 1}.\n\nSwap the two "
                                         "rows, or keep both and show a diagnostic warning?")
            if answer == SWAP and self.state.selected(row) in self.state.fe_hz:
                self.state.swap(row, taken.rows[0])
            elif answer == KEEP:
                self.state.assign(row, mode, allow_duplicate=True)
            else:  # cancelled: the combo goes back to the row's selection
                self._show_rows()
                return False
        self._changed(row)
        return True

    def swap_with_next(self, row: Optional[int] = None) -> bool:
        row = self.current if row is None else row
        if self.state is None or row is None or row + 1 >= len(self.state) or not self.state.swap(row, row + 1):
            return False
        self._changed(row)
        return True

    def reset_row(self, row: Optional[int] = None) -> bool:
        row = self.current if row is None else row
        if self.state is None or row is None:
            return False
        self.state.reset(row)
        self._changed(row)
        return True

    def reset_all(self) -> bool:
        if self.state is None:
            return False
        self.state.reset()
        self._changed(self.current)
        return True

    def _changed(self, row: Optional[int]) -> None:
        self._show_rows()
        if row is not None:
            self.current = row
            self._building = True
            self.table.selectRow(row)
            self._building = False
            self._keep_scroll()
            self._show_candidate(row)
        self._buttons()
        self._draw_plots()

    def _chart_clicked(self, kind: str, x: float, y: float) -> Optional[int]:
        """A click on a chart selects the table row drawn there, as a click on that row does (its shapes follow). Several
        rows drawn on the same spot are offered to the person; none is chosen for them."""
        chart = self.charts.get(kind)
        if chart is None or self.state is None:
            return None
        rows = rv.rows_at(chart, x, y)
        if not rows:
            return None
        row = rows[0] if len(rows) == 1 else self._ask_row(rows)
        if row is None or not 0 <= row < len(self.state):
            return None
        self.select_row(row)
        return row

    def row_text(self, row: int) -> str:
        cells = self.state.row(row)
        return (f"Row {row + 1}: EXP {cells.exp_mode} ({cells.exp_text} Hz) with FE {cells.selected_mode} "
                f"({cells.selected_text} Hz)")

    def _menu_row(self, rows: tuple) -> Optional[int]:
        menu = QMenu(self)
        actions = {menu.addAction(self.row_text(row)): row for row in rows}
        chosen = menu.exec(QCursor.pos())
        return actions.get(chosen)

    def _dialog_duplicate(self, text: str) -> str:
        box = QMessageBox(self)
        box.setWindowTitle("FE mode already selected")
        box.setText(text)
        swap = box.addButton("Swap", QMessageBox.ButtonRole.AcceptRole)
        keep = box.addButton("Keep both", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return {swap: SWAP, keep: KEEP}.get(box.clickedButton(), CANCEL)

    # ---------------------------------------------------------------------------------------------- display

    def _keep_scroll(self) -> None:
        """A row's redraw briefly shortens the shapes while their pictures are replaced; the pane keeps its place."""
        self._kept_scroll = self.shapes_area.verticalScrollBar().value()

    def _pictures_into_view(self) -> None:
        """After a row click: when no shape picture is on screen, the pane scrolls to the pictures (above them are the view
        choices). A pane already showing a picture stays where the person left it."""
        self.shapes_area.widget().layout().activate()
        panels = self.analyze.saved_shapes if self.analyze.snapshot is not None else self.analyze.shape_panels
        images = [panel.image for panel in panels.values() if not panel.isHidden() and panel.image.height() > 0]
        if not images:  # no picture yet: see _restore_scroll
            return
        viewport = self.shapes_area.viewport()
        bar = self.shapes_area.verticalScrollBar()
        tops = [image.mapTo(self.shapes_area.widget(), image.rect().topLeft()).y() for image in images]
        shown = [min(top + image.height(), bar.value() + viewport.height()) - max(top, bar.value())
                 for top, image in zip(tops, images)]
        if max(shown) >= min(PICTURE_IN_VIEW, min(image.height() for image in images)):
            return
        target = max(0, min(tops) - 8)
        self._kept_scroll = target  # also over the brief shortening while the pictures are replaced
        bar.setValue(target)

    def _restore_scroll(self, _low: int, high: int) -> None:
        kept = self._kept_scroll
        if kept is not None and high >= kept:
            self._kept_scroll = None
            self.shapes_area.verticalScrollBar().setValue(kept)
        if self._into_view_pending and self.views.currentWidget() is self.comparison:
            panels = self.analyze.saved_shapes if self.analyze.snapshot is not None else self.analyze.shape_panels
            if any(panel.image.height() > 0 for panel in panels.values() if not panel.isHidden()):
                self._into_view_pending = False
                self._pictures_into_view()

    def _shapes_to_top(self) -> None:
        """Only for a new result: Analyze going disabled moves the focus into this pane, and Qt scrolls to the focused widget."""
        self._kept_scroll = None
        self._into_view_pending = False
        self.table.setFocus()
        self.shapes_area.verticalScrollBar().setValue(0)

    def _scrolled_by_hand(self, _action: int) -> None:
        self._kept_scroll = None
        self._into_view_pending = False  # the person's place is kept

    def _shapes_shown(self, text: str) -> None:
        self.selection_label.setText(text)
        self._nav_state()

    def _draw_plots(self) -> None:
        """Only the shown tab is drawn: a table click stays quick."""
        state = self.state
        if state is None:
            for image in (self.frequency_image, self.difference_image, self.frf_image):
                image.clear_image()
            self.charts.clear()
            self.plot_note.setVisible(False)
            self.frf_note.setText("")
            self.selection_label.setText("")
            return
        tab = self.views.tabText(self.views.currentIndex())
        if tab == TAB_PLOTS:
            self._arrange_plots(self.plots_area.viewport().width() >= SIDE_BY_SIDE_WIDTH)
            width = self._chart_width(self.frequency_image)
            ratio = self.frequency_image.devicePixelRatioF()
            frequency = rv.frequency_chart(state, self.current, width, min(540, round(width * 0.72)), ratio)
            points = rv._plotted(state)
            values = [abs(p[3]) for p in points]
            detail = bool(values) and max(values) > rv.DETAIL_LIMIT and min(values) <= rv.DETAIL_LIMIT
            difference = rv.difference_chart(state, self.current, width,
                                             min(560, round(width * (0.95 if detail else 0.72))), ratio)
            for kind, image, chart in (("frequency", self.frequency_image, frequency),
                                       ("difference", self.difference_image, difference)):
                self.charts[kind] = chart
                self._drawn_width[kind] = image.width()
                image.set_image(chart.png)
            self.plot_note.setText(frequency.note)
            self.plot_note.setVisible(bool(frequency.note))
        elif tab == TAB_FRF:
            self._draw_frf()

    def _chart_width(self, image) -> int:
        """The logical width the picture will take: its own, or before it is laid out, its share of the pane."""
        if image.width() > 50:
            return image.width()
        pane = self.views.width() - 24
        return max(280, pane // 2 if pane >= SIDE_BY_SIDE_WIDTH else pane)

    def _draw_frf(self) -> None:
        saved = self.analyze.snapshot is not None
        dataset = None if saved else self.analyze.chosen_dataset()
        series = None if saved else rv.frf_series(dataset)
        if series is None:
            self.frf_image.clear_image()
            self.charts.pop("frf", None)
            self.frf_note.setText(rv.frf_missing(dataset, saved))
            return
        records = [(f"EXP {row.exp_mode}", float(row.exp_text)) for row in self.state.rows()]
        self.frf_note.setText(rv.FRF_PEAK_NOTE if self.state.provisional else rv.FITTED_NOTE)
        width = self._chart_width(self.frf_image)
        height = min(560, round(width * (0.52 if series[2] is not None else 0.4)))
        chart = rv.frf_chart(series, records, self.current, self.state.provisional, width, height,
                             self.frf_image.devicePixelRatioF())
        self.charts["frf"] = chart
        self._drawn_width["frf"] = self.frf_image.width()
        self.frf_image.set_image(chart.png)


__all__ = ["CANCEL", "COMPACT_COLUMNS", "FE_CHOICE_WIDTH", "FRAMES_NOTE", "KEEP", "ReviewPanel", "SWAP", "VISUAL_ORDER"]
