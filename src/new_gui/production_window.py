"""UNIVERSAL-UI-2: the program's window, for any FE model and any experimental data.

GUI-UX-R1: four pages: Analyze, Review, MAC / Points and Materials, each with its own scrolling.

WORKSPACE-UX-02: the four pages are Analyze, Review, MAC / Points and Material Estimation (the former Research Tuning);
the former Materials page is Tools > Method Validation, with all it held.

It imports none of the earlier pages, so nothing of them can appear here. ``new_gui.window.MainWindow`` keeps them and
opens only with an explicit command-line option (``new_gui.__main__``).

RESEARCH-ACCESS-FIX-01: one explicit route to stored research records, Help > Research Results. It opens a
separate read-only dialog; its module is imported and its records are read only when the command is chosen. The dialog
is given nothing of the analysis and returns nothing to it.
"""

from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QApplication, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QTabBar, QVBoxLayout, QWidget)

from new_gui import APP_NAME
from new_gui import analyze_model as am
from new_gui.analyze_panel import (AnalyzePanel, CLOSE_PROJECT, OPEN_PROJECT, RUNNING, SAVE_PROJECT, SAVE_PROJECT_AS,
                                   SNAPSHOT_BADGE, SUBTITLE as ANALYZE_SUBTITLE)
from new_gui.mac_points_panel import MacPointsPanel
from new_gui.materials_status_panel import MaterialsStatusPanel, SUBTITLE as MATERIALS_SUBTITLE
from new_gui.materials_workspace import MaterialsWorkspace
from new_gui.research_tuning_panel import ResearchTuningPanel
from new_gui.review_panel import ReviewPanel
from services import analysis_project as ap
from new_gui.workspace_state import EXPERIMENTAL, FE

# WORKSPACE-UX-02: four pages in the list on the left; the synthetic method test is in Tools > Method Validation
PAGES = ("Analyze", "Review", "MAC / Points", "Material Estimation")
ANALYZE_PAGE, REVIEW_PAGE, MAC_PAGE, ESTIMATION_PAGE, METHOD_PAGE = 0, 1, 2, 3, 4
TUNING_PAGE, MATERIALS_PAGE = ESTIMATION_PAGE, METHOD_PAGE  # the names the earlier pages had
METHOD_TITLE = "Method Validation"
TOOLS_MENU, METHOD_ACTION = "&Tools", "Method Validation"
TUNING_SUBTITLE = "Compare modal data and explore structural stiffness."
MAC_SUBTITLE = "Mode pairs and MAC of the registered comparison. Nothing here is computed from a manual choice."
MATERIALS_PAGE_SUBTITLE = "Synthetic method test and a read-only view of ODB and UNV/UFF files. No material value is issued."
RESEARCH_ACTION = "Research Results..."
ABOUT = ("Choose an Abaqus .odb and an experimental .unv or .uff, then click Analyze. Mode pairs and MAC appear only "
         "with a verified physical registration; otherwise the result is a frequency comparison. No FE analysis is "
         "solved.")


class _WheelGuard(QObject):
    """Throughout the window and its dialogs, the wheel never changes a tab or a closed list: it goes on to the table or page
    beneath. An open list scrolls itself."""

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Wheel and (isinstance(watched, QTabBar) or (
                isinstance(watched, QComboBox) and not watched.view().isVisible())):
            event.ignore()  # Qt then offers the event to the parent widget
            return True
        return False


def _page(title: str, subtitle: str, content: QWidget, fill: bool = False) -> QScrollArea:
    """``fill``: the content takes the page's height and scrolls inside itself; only a very short window scrolls the page."""
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(12)
    heading = QLabel(title)
    heading.setObjectName("pageTitle")
    layout.addWidget(heading)
    note = QLabel(subtitle)
    note.setObjectName("subtitle")
    note.setWordWrap(True)
    layout.addWidget(note)
    layout.addWidget(content, 1 if fill else 0)
    if not fill:
        layout.addStretch(1)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(page)
    return area


class ProductionWindow(QMainWindow):
    """``analyze_options`` are ``AnalyzePanel``'s hooks (tests replace the dialogs and the Abaqus runner)."""

    def __init__(self, *, analyze_options: Optional[dict] = None):
        super().__init__()
        self.wheel_guard = _WheelGuard(self)
        QApplication.instance().installEventFilter(self.wheel_guard)
        self.setWindowTitle(APP_NAME)
        self.analyze = AnalyzePanel(**dict(analyze_options or {}), external_results=True)
        self.materials = MaterialsStatusPanel()
        self.review = ReviewPanel(self.analyze)
        self.mac_points = MacPointsPanel(self.analyze)
        self.materials_workspace = MaterialsWorkspace(self.analyze, self.materials)
        self.materials_workspace.tuning_wanted.connect(lambda: self.show_page(TUNING_PAGE))  # MANUAL-USER-UX-01
        self.research_tuning = ResearchTuningPanel(registered_source=self._registered_source)  # ABM-AUD-5
        self.research_dialog = None  # made on the first Help > Research Results; nothing of it is read before
        self.analyze.route_project = self._route_project
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.sidebar = self._build_sidebar()
        root.addWidget(self.sidebar)
        self.stack = QStackedWidget()
        self.stack.setObjectName("content")
        self.stack.addWidget(_page(PAGES[ANALYZE_PAGE], ANALYZE_SUBTITLE, self.analyze))
        review = QScrollArea()  # only a very short window scrolls the whole page; the panes scroll by themselves
        review.setWidgetResizable(True)
        self.review.setMinimumHeight(480)
        review.setWidget(self.review)
        self.stack.addWidget(review)
        self.stack.addWidget(_page(PAGES[MAC_PAGE], MAC_SUBTITLE, self.mac_points))
        self.stack.addWidget(_page(PAGES[ESTIMATION_PAGE], TUNING_SUBTITLE, self.research_tuning))
        self.stack.addWidget(_page(METHOD_TITLE, MATERIALS_PAGE_SUBTITLE, self.materials_workspace, fill=True))
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self._build_menu()
        self.analyze.changed.connect(self._project_changed)
        self.analyze.analysis_ready.connect(self._result_ready)
        self.analyze.analysis_blocked.connect(lambda: self.show_page(ANALYZE_PAGE))
        self.analyze.message_changed.connect(self.statusBar().showMessage)
        self._project_changed()
        self.setMinimumSize(560, 420)
        self._fit_to_screen()
        self.show_page(ANALYZE_PAGE)

    def _build_sidebar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("sidebar")
        # WORKSPACE-UX-02: a fixed width that holds "Material Estimation" whole in the program's font (a font without
        # Segoe UI, such as the offscreen one, does not widen the list and narrow the pages); the name is the tooltip
        bar.setFixedWidth(188)
        layout = QVBoxLayout(bar)
        layout.setContentsMargins(12, 16, 12, 12)
        layout.setSpacing(4)
        name = QLabel("Modal Comparator")
        name.setObjectName("appName")
        layout.addWidget(name)
        layout.addSpacing(16)
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        for index, text in enumerate(PAGES):
            button = QPushButton(text)
            button.setCheckable(True)
            button.setObjectName("nav" + "".join(c for c in text if c.isalnum()))
            button.setToolTip(text)
            button.setMinimumWidth(0)
            self.nav.addButton(button, index)
            layout.addWidget(button)
        self.nav.idClicked.connect(self.show_page)
        layout.addStretch(1)
        return bar

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu("&File")
        self.project_actions = {}
        for key, text, shortcut, slot in (
                ("open", OPEN_PROJECT, "Ctrl+O", lambda: self._project(self.analyze.open_project)),
                ("save", SAVE_PROJECT, "Ctrl+S", lambda: self.analyze.save_project()),  # the status bar shows the outcome
                ("save_as", SAVE_PROJECT_AS, "Ctrl+Shift+S",  # Windows has no standard key for Save As
                 lambda: self.analyze.save_project_as()),
                ("close", CLOSE_PROJECT, None, lambda: self._project(self.analyze.close_project))):
            action = QAction(text, self)
            if shortcut is not None:
                action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(slot)
            menu.addAction(action)
            self.project_actions[key] = action
        menu.addSeparator()
        for text, shortcut, slot in (("Choose FE file...", "Ctrl+1", lambda: self._choose(FE)),
                                     ("Choose experimental file...", "Ctrl+2", lambda: self._choose(EXPERIMENTAL))):
            action = QAction(text, self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(slot)
            menu.addAction(action)
        menu.addSeparator()
        close = QAction("Exit", self)
        close.setShortcut(QKeySequence.StandardKey.Quit)
        close.triggered.connect(self.close)
        menu.addAction(close)
        tools = self.menuBar().addMenu(TOOLS_MENU)  # WORKSPACE-UX-02: the synthetic method test, out of the main list
        self.method_action = QAction(METHOD_ACTION, self)
        self.method_action.setToolTip(MATERIALS_PAGE_SUBTITLE)
        self.method_action.triggered.connect(lambda: self.show_page(METHOD_PAGE))
        tools.addAction(self.method_action)
        about = QAction("About", self)
        about.triggered.connect(lambda: QMessageBox.about(self, APP_NAME, f"{APP_NAME}\n\n{ABOUT}"))
        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction(about)
        self.research_action = QAction(RESEARCH_ACTION, self)
        self.research_action.triggered.connect(lambda: self.show_research_dialog())
        help_menu.addAction(self.research_action)

    def show_research_dialog(self):
        """Stored research records in their own read-only window: imported and read here, on request, never at
        start-up. Nothing of the analysis is passed in; the pages and the open analysis stay as they are."""
        if self.research_dialog is None:
            from new_gui.research_results_panel import ResearchResultsDialog

            self.research_dialog = ResearchResultsDialog(self)
        self.research_dialog.show()
        self.research_dialog.raise_()
        self.research_dialog.activateWindow()
        return self.research_dialog

    def _fit_to_screen(self) -> None:
        screen = self.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            self.resize(1100, 760)
            return
        free = screen.availableGeometry()
        self.resize(max(self.minimumWidth(), min(1180, int(free.width() * 0.9))),
                    max(self.minimumHeight(), min(800, int(free.height() * 0.9))))

    def _project(self, command) -> None:
        self.show_page(ANALYZE_PAGE)
        command()

    def _route_project(self, path) -> bool:
        """A v2 file holds Materials results: that page opens it. Only the file's own manifest is read to know this."""
        if ap.project_schema(path) != ap.SCHEMA_V2:
            return False
        self.show_page(MATERIALS_PAGE)
        self.materials_workspace.study.open_results(str(path))
        return True

    def _result_ready(self) -> None:
        """From Analyze to the result; a comparison started on MAC / Points, or work on Materials, stays where it is."""
        if self.stack.currentIndex() == ANALYZE_PAGE:
            self.show_page(REVIEW_PAGE)
        self.mac_points.refresh_evidence()

    def _registered_source(self) -> dict:
        """ABM-AUD-5: the validated source and registration of the comparison shown on Analyze, for Research Tuning.
        A saved snapshot gives none: its registration and comparison are not carried into a new calculation."""
        panel = self.analyze
        if panel.snapshot is not None:
            return am.registered_source(None, None, ap.KIND_NONE)  # raises with the reason
        reference = panel.registration_ref
        return am.registered_source(panel.inputs, panel.analysis, panel.registration_kind(),
                                    None if reference is None else reference.document)

    def _project_changed(self) -> None:
        self.research_tuning.analysis_changed()  # a registered set lives only as long as its comparison is shown
        panel = self.analyze
        for key in ("save", "save_as"):
            self.project_actions[key].setEnabled(panel.can_save())
        self.project_actions["open"].setEnabled(panel.state != RUNNING)
        self.project_actions["close"].setEnabled(panel.state != RUNNING)
        name = f"{panel.project_path.name} - " if panel.project_path else ""
        saved = f"{SNAPSHOT_BADGE} - " if panel.snapshot is not None else ""
        self.setWindowTitle(f"{saved}{name}{APP_NAME}")

    def _choose(self, kind: str) -> None:
        self.show_page(ANALYZE_PAGE)
        self.analyze.choose_file(kind)

    def show_page(self, index: int) -> None:
        if index == MAC_PAGE:
            self.mac_points.refresh_evidence()  # the manual-choice count follows the Review page
        self.stack.setCurrentIndex(index)
        button = self.nav.button(index)
        if button is not None:
            button.setChecked(True)
        else:  # a page of the Tools menu: no page of the list is marked
            self.nav.setExclusive(False)
            for item in self.nav.buttons():
                item.setChecked(False)
            self.nav.setExclusive(True)

    def busy(self) -> bool:
        return self.analyze.busy() or self.mac_points.busy() or self.materials_workspace.busy()

    def wait_for_reads(self, timeout: float = 120.0) -> bool:
        """Process events until nothing runs (tests and checks); returns whether all ended."""
        end = time.monotonic() + timeout
        while self.busy() and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.02)
        QApplication.processEvents()
        return not self.busy()

    def closeEvent(self, event) -> None:
        self.analyze.shutdown()  # the running step, its owned Abaqus process and its drawings
        self.mac_points.shutdown()
        self.materials_workspace.shutdown()
        self.research_tuning.shutdown()
        if self.research_dialog is not None:
            self.research_dialog.close()
        QApplication.instance().removeEventFilter(self.wheel_guard)
        super().closeEvent(event)


__all__ = ["ANALYZE_PAGE", "ESTIMATION_PAGE", "MAC_PAGE", "MATERIALS_PAGE", "METHOD_PAGE", "PAGES", "ProductionWindow", "RESEARCH_ACTION", "REVIEW_PAGE", "TUNING_PAGE"]
