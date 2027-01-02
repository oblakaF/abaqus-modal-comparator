"""UNIVERSAL-UI-2: the program's window, for any FE model and any experimental data.

GUI-UX-R1: four pages: Analyze, Review, MAC / Points and Materials, each with its own scrolling.

WORKSPACE-UX-02: the four pages are Analyze, Review, MAC / Points and Material Estimation (the former Research Tuning);
the former Materials page is Tools > Method Validation, with all it held.

It imports none of the earlier pages, so nothing of them can appear here. ``new_gui.window.MainWindow`` keeps them and
opens only with an explicit command-line option (``new_gui.__main__``).

RESEARCH-ACCESS-FIX-01: one explicit route to stored research records, Help > Research Results. It opens a
separate read-only dialog; its module is imported and its records are read only when the command is chosen. The dialog
is given nothing of the analysis and returns nothing to it.

APP-READINESS-01-F1: closing the program from the window system (its close button, Alt+F4, the taskbar, an
accessibility tool) or by File > Exit first asks, in a dialog that does not block the event loop, when a shown result is
neither saved nor exported. Keep working changes nothing and stops nothing; Close without saving closes as before.
``QWidget.close()`` called by the program itself (tests, an embedding host) is not asked about.

APP-READINESS-01-F2: File > Close Project and the Close Project button ask the same way, naming only the unsaved results
the closed project takes with it: the analysis, its Trial MAC result and an estimate of the registered set taken from it.
Keep working leaves everything shown; without such a result the project closes at once, as before.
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
from new_gui.research_tuning_panel import ResearchTuningPanel, UNSAVED_FIT, UNSAVED_NU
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
CLOSE_TITLE = "Unsaved results"
CLOSE_TEXT = "Some results are not saved. Closing the program discards them."
CLOSE_DETAIL = "\n".join(("Not saved or exported:", "{items}", "", "Keep working to save or export them first."))
KEEP_WORKING, CLOSE_WITHOUT_SAVING = "Keep working", "Close without saving"
# APP-READINESS-01-F2: Close Project asks the same way about the results it discards
PROJECT_CLOSE_TEXT = "Some results are not saved. Closing the project discards them."
CLOSE_PROJECT_WITHOUT_SAVING = "Close project without saving"
TIED_TO_COMPARISON = (UNSAVED_FIT, UNSAVED_NU)  # released with the registered set taken from the comparison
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


class _CloseGuard(QObject):
    """APP-READINESS-01-F1: on the window's native window, where every close arrives: of the window system (Qt's own
    UI Automation close included, which is not a spontaneous event) and of ``ProductionWindow.close()``, which is told
    apart by its flag."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Close and self.window.must_ask_close():
            event.ignore()
            self.window.ask_close()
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
        self.review.attach_trial(self.mac_points.trial)  # MODAL-AUTO-MATCH-01: the Trial MAC correspondence on Review
        self.materials_workspace = MaterialsWorkspace(self.analyze, self.materials)
        self.materials_workspace.tuning_wanted.connect(lambda: self.show_page(TUNING_PAGE))  # MANUAL-USER-UX-01
        self.research_tuning = ResearchTuningPanel(registered_source=self._registered_source)  # ABM-AUD-5
        self.research_dialog = None  # made on the first Help > Research Results; nothing of it is read before
        self.close_box: Optional[QMessageBox] = None  # APP-READINESS-01-F1: shown while the close is being asked about
        self.project_box: Optional[QMessageBox] = None  # APP-READINESS-01-F2: the question of Close Project
        self._close_allowed = False
        self._program_close = False  # set during ProductionWindow.close(): the program's own close is never asked about
        self.close_guard = _CloseGuard(self)
        self._guarded = None  # the native window the guard is installed on
        self.analyze.route_project = self._route_project
        self.analyze.close_project_guard = self.request_close_project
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
                ("close", CLOSE_PROJECT, None, lambda: self.request_close_project())):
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
        close.triggered.connect(self.request_close)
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

    def unsaved_results(self) -> tuple:
        """APP-READINESS-01-F1: the shown results that no successful save or export keeps, in page order."""
        return (self.analyze.unsaved_results() + self.mac_points.unsaved_results()
                + self.research_tuning.unsaved_results())

    def must_ask_close(self) -> bool:
        return not self._close_allowed and not self._program_close and bool(self.unsaved_results())

    def close(self) -> bool:
        """The program's own close (tests, an embedding host, Close without saving): closes without a question. The
        window system and Qt's UI Automation close the native window directly and do not come here."""
        self._program_close = True
        try:
            return super().close()
        finally:
            self._program_close = False

    def request_close(self) -> bool:
        """File > Exit: asks first when a result is not saved. Returns whether the window closed now."""
        if self.must_ask_close():
            self.ask_close()
            return False
        return self.close()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        handle = self.windowHandle()
        if handle is not None and handle is not self._guarded:
            handle.installEventFilter(self.close_guard)
            self._guarded = handle

    def ask_close(self) -> QMessageBox:
        """The question, shown without blocking: running steps go on while it is open, and nothing changes until it is
        answered. Keep working is the default and the Esc answer."""
        if self.close_box is not None:
            self.close_box.raise_()
            self.close_box.activateWindow()
            return self.close_box
        box = QMessageBox(QMessageBox.Icon.Warning, CLOSE_TITLE, CLOSE_TEXT, QMessageBox.StandardButton.NoButton, self)
        box.setObjectName("unsavedResultsBox")
        box.setInformativeText(CLOSE_DETAIL.format(items="\n".join(f"- {item}" for item in self.unsaved_results())))
        keep = box.addButton(KEEP_WORKING, QMessageBox.ButtonRole.RejectRole)
        discard = box.addButton(CLOSE_WITHOUT_SAVING, QMessageBox.ButtonRole.DestructiveRole)
        keep.setObjectName("keepWorking")
        discard.setObjectName("closeWithoutSaving")
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.setWindowModality(Qt.WindowModality.WindowModal)
        box.finished.connect(lambda _result: self._close_answered(box.clickedButton() is discard))
        self.close_box = box
        box.open()
        return box

    def project_close_losses(self) -> tuple:
        """APP-READINESS-01-F2: the unsaved results that Close Project discards. It empties Analyze, so the analysis,
        the Trial MAC result of it and an estimate of the registered set taken from it go; an estimate of other files
        stays and is not named."""
        if self.analyze.state == RUNNING:
            return ()  # Close Project does nothing while a step runs
        lost = self.analyze.unsaved_results() + self.mac_points.unsaved_results()
        tuning = self.research_tuning
        if tuning.registered is not None and not tuning.standalone:
            lost += tuple(item for item in tuning.unsaved_results() if item in TIED_TO_COMPARISON)
        return lost

    def request_close_project(self) -> bool:
        """File > Close Project and the snapshot card's button: asks first when an unsaved result would be lost.
        Returns whether the project closed now."""
        self.show_page(ANALYZE_PAGE)
        lost = self.project_close_losses()
        if not lost:
            return self.analyze.close_project()
        self.ask_close_project(lost)
        return False

    def ask_close_project(self, lost: tuple) -> QMessageBox:
        """The same question as for closing the program, without blocking; Keep working leaves everything as it is."""
        if self.project_box is not None:
            self.project_box.raise_()
            self.project_box.activateWindow()
            return self.project_box
        box = QMessageBox(QMessageBox.Icon.Warning, CLOSE_TITLE, PROJECT_CLOSE_TEXT, QMessageBox.StandardButton.NoButton,
                          self)
        box.setObjectName("unsavedProjectBox")
        box.setInformativeText(CLOSE_DETAIL.format(items="\n".join(f"- {item}" for item in lost)))
        keep = box.addButton(KEEP_WORKING, QMessageBox.ButtonRole.RejectRole)
        discard = box.addButton(CLOSE_PROJECT_WITHOUT_SAVING, QMessageBox.ButtonRole.DestructiveRole)
        keep.setObjectName("keepWorking")
        discard.setObjectName("closeProjectWithoutSaving")
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.setWindowModality(Qt.WindowModality.WindowModal)
        box.finished.connect(lambda _result: self._project_close_answered(box.clickedButton() is discard))
        self.project_box = box
        box.open()
        return box

    def _project_close_answered(self, discard: bool) -> None:
        box, self.project_box = self.project_box, None
        if box is not None:
            box.deleteLater()
        if discard:
            self.analyze.close_project()

    def _close_answered(self, discard: bool) -> None:
        box, self.close_box = self.close_box, None
        if box is not None:
            box.deleteLater()
        if discard:
            self._close_allowed = True
            self.close()

    def closeEvent(self, event) -> None:
        if self.close_box is not None:  # closed by the program while the question was open
            self.close_box.done(0)
        if self.project_box is not None:
            self.project_box.done(0)  # answered as Keep working: the project is not closed on the way out
        self.analyze.shutdown()  # the running step, its owned Abaqus process and its drawings
        self.mac_points.shutdown()
        self.materials_workspace.shutdown()
        self.research_tuning.shutdown()
        if self.research_dialog is not None:
            self.research_dialog.close()
        QApplication.instance().removeEventFilter(self.wheel_guard)
        super().closeEvent(event)


__all__ = ["ANALYZE_PAGE", "ESTIMATION_PAGE", "MAC_PAGE", "MATERIALS_PAGE", "METHOD_PAGE", "PAGES", "ProductionWindow", "RESEARCH_ACTION", "REVIEW_PAGE", "TUNING_PAGE"]
