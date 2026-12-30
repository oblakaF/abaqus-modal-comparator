"""The preview window: a compact sidebar, one page at a time, and the state of the calculation always in view."""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QMainWindow, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget)

from new_gui import research_tuning_model as rm
from new_gui.research_tuning_panel import ResearchTuningPanel
from new_gui.tuning_widgets import ConfirmDialog
from new_gui_preview import PREVIEW_NAME, style
from new_gui_preview import session as ss
from new_gui_preview.pages import FrequenciesPage, ResultsPage, SetupPage
from new_gui_preview.widgets import Fold, PlainTable, label, rename
from services import research_frequency_tuning as rft

EXISTING = "FE model and beam"
EXISTING_NOTE = ("These workflows still use the existing presentation. Registered comparisons from Analyze are in the full existing "
                 "program.")
OPEN_FILTER = "Saved estimation results (*.json)"


class CalculateDialog(QDialog):
    """What is about to be calculated: the mode assignment the user confirms, and the full statement of the page behind it."""

    def __init__(self, session, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("previewCalculateDialog")
        self.setWindowTitle("Confirm and calculate")
        self.setStyleSheet(style.STYLE + "QDialog { background: #ffffff; }")
        self.edit = False
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 16, 20, 14)
        box.setSpacing(10)
        box.addWidget(label("Is this mode assignment your hypothesis?", "verdictTitle"))
        box.addWidget(label("Each record is compared with the model mode of its rank. The program does not check that they are the "
                            "same mode.", "muted"))
        words, roles = {rft.FIT: "Estimate", rft.HOLDOUT: "Check", rft.EXCLUDED: "Ignore"}, session.engine.roles()
        self.table = PlainTable(("Record", "Experimental, Hz", "Use", "Model rank"), tuple(
            (str(r), f"{hz:.2f}", words[roles[r]], "—" if roles[r] == rft.EXCLUDED else session.ranks.get(r, ""))
            for r, hz in session.records), "previewConfirmTable")
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(self.table)
        area.setMinimumHeight(min(self.table.height() + 6, 330))
        box.addWidget(area, 1)
        box.addSpacing(4)
        title = next(t for value, t, _x in ss.MODES[session.workflow] if value == session.mode)
        box.addWidget(label(f"Calculation: {title}. " + next(x for value, _t, x in ss.MODES[session.workflow] if value == session.mode)))
        self.statement = Fold("All inputs and assumptions", "All inputs and assumptions of this calculation")
        full = QPlainTextEdit(text)
        full.setReadOnly(True)
        full.setMinimumHeight(170)
        self.statement.inner.addWidget(full)
        box.addWidget(self.statement)
        row = QHBoxLayout()
        change, cancel, start = QPushButton("Edit assignment"), QPushButton("Cancel"), QPushButton("Confirm and calculate")
        change.setObjectName("previewEditAssignment")
        cancel.setObjectName("previewDecline")
        start.setObjectName("calculate")
        change.clicked.connect(self._edit)
        cancel.clicked.connect(self.reject)
        start.clicked.connect(self.accept)
        start.setDefault(True)
        row.addWidget(change)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(start)
        box.addLayout(row)
        self.resize(560, 560)
        start.setFocus()

    def _edit(self) -> None:
        self.edit = True
        self.reject()


class PreviewWindow(QMainWindow):
    """``ask_confirm(title, text)`` is replaced in tests; so are ``ask_open`` and ``ask_close``."""

    def __init__(self, ask_confirm=None):
        super().__init__()
        self.setWindowTitle(PREVIEW_NAME)
        self.resize(1366, 768)
        self.setMinimumSize(860, 560)
        self.ask_open, self.ask_close = self._dialog_open, self._dialog_close
        self.existing = None  # the FE and beam page, built when it is first opened
        self.program = None  # the full existing program, when it was opened from here
        self._closing = False
        centre = QWidget()
        self.setCentralWidget(centre)
        row = QHBoxLayout(centre)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.session = ss.Session(centre, ask_confirm or self._confirm)
        row.addWidget(self._build_sidebar())
        self.areas = QStackedWidget()
        row.addWidget(self.areas, 1)
        body = QWidget()
        body.setObjectName("previewBody")
        body.setStyleSheet(style.STYLE)
        self.areas.addWidget(body)
        box = QVBoxLayout(body)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(self._build_header())
        self.stack = QStackedWidget()
        self.pages = {ss.SETUP: SetupPage(self.session), ss.FREQUENCIES: FrequenciesPage(self.session),
                      ss.RESULTS: ResultsPage(self.session, lambda: self.lead_to(ss.FREQUENCIES, "points"))}
        for page in self.pages.values():
            self.stack.addWidget(page)
        box.addWidget(self.stack, 1)
        box.addWidget(self._build_actions())
        self.clock = QTimer(self)
        self.clock.setInterval(250)
        self.clock.timeout.connect(self._show_state)
        self.session.changed.connect(self.refresh)
        self.session.finished.connect(lambda: self.show_page(ss.RESULTS))
        self.show_page(ss.SETUP)
        self.pages[ss.SETUP].load.setFocus()
        self.refresh()

    # ------------------------------------------------------------------------------------------ building

    def _build_sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("previewSidebar")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        side.setStyleSheet(style.STYLE)
        side.setFixedWidth(168)
        box = QVBoxLayout(side)
        box.setContentsMargins(10, 14, 10, 12)
        box.setSpacing(2)
        brand = QHBoxLayout()
        brand.setContentsMargins(8, 0, 0, 0)
        brand.setSpacing(6)
        brand.addWidget(label("Modal", "brand", False))
        self.tag = label("PREVIEW", "previewTag", False)
        self.tag.setToolTip("Experimental interface. The usual program is started with RUN_PROGRAM.cmd.")
        brand.addWidget(self.tag)
        brand.addStretch(1)
        box.addLayout(brand)
        self.navigation, self.nav = QButtonGroup(self), {}

        def entry(name: str, text: str) -> None:
            button = QPushButton(text)
            button.setObjectName(f"previewNav_{name.split()[0]}")
            button.setCheckable(True)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.clicked.connect(lambda: self.show_page(name))
            self.navigation.addButton(button)
            self.nav[name] = button
            box.addWidget(button)

        box.addWidget(label("MATERIAL ESTIMATION", "navGroup", False))
        for name in (ss.SETUP, ss.FREQUENCIES, ss.RESULTS):
            entry(name, name)
        box.addWidget(label("EXISTING VIEWS", "navGroup", False))
        entry(EXISTING, EXISTING)
        self.full = QPushButton("Full program…")
        self.full.setObjectName("previewFullProgram")
        self.full.setToolTip("Opens the existing program in its own window: Analyze, Compare, Materials and all other pages.")
        self.full.clicked.connect(lambda: self.open_program())
        box.addWidget(self.full)
        box.addStretch(1)
        return side

    def _build_header(self) -> QWidget:
        head = QWidget()
        head.setObjectName("previewHeader")
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(head)
        row.setContentsMargins(24, 9, 24, 9)
        row.setSpacing(8)
        self.title = label("", "pageName", False)
        self.subtitle = label("", "muted", False)
        row.addWidget(self.title)
        row.addSpacing(6)
        row.addWidget(self.subtitle, 1)
        self.open_button = QPushButton("Open result…")
        self.open_button.setObjectName("previewOpen")
        self.open_button.clicked.connect(lambda: self.open_result())
        self.export_button = QPushButton("Export")
        self.export_button.setObjectName("previewExport")
        menu = QMenu(self.export_button)
        self.export_result = menu.addAction("Result (.json)…", lambda: self.session.export())
        self.export_report = menu.addAction("Readable report (.txt)…", lambda: self.session.engine.export_summary())
        self.export_button.setMenu(menu)
        row.addWidget(self.open_button)
        row.addWidget(self.export_button)
        return head

    def _build_actions(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("previewActions")
        bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        box = QVBoxLayout(bar)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName("Progress")
        policy = self.progress.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.progress.setSizePolicy(policy)
        box.addWidget(self.progress)
        row = QHBoxLayout()
        row.setContentsMargins(24, 7, 24, 10)
        row.setSpacing(8)
        self.state = label("", "muted")
        self.state.setObjectName("muted")
        self.state.setAccessibleDescription("Calculation status")  # its name stays the text, so it is read out
        self.links = []  # one press leads to each of the first missing entries
        for k in range(3):
            link = QPushButton("")
            link.setObjectName("link")
            link.clicked.connect(lambda _on=False, n=k: self._follow(n))
            self.links.append(link)
        self.cancel = QPushButton("Cancel")
        self.cancel.setObjectName("previewCancel")
        self.cancel.clicked.connect(lambda: self.session.cancel())
        self.calculate = QPushButton("Calculate")
        self.calculate.setObjectName("calculate")
        self.calculate.clicked.connect(lambda: self.start())
        self.bar = row
        row.addWidget(self.state, 1)
        for link in self.links:
            row.addWidget(link)
        row.addStretch(1)
        row.addWidget(self.cancel)
        row.addWidget(self.calculate)
        box.addLayout(row)
        self._missing = []
        return bar

    def _follow(self, place: int) -> None:
        if place < len(self._missing):
            page, _text, key = self._missing[place]
            self.lead_to(page, key)

    def lead_to(self, page: str, key: str) -> None:
        """Show ``page`` with the entry ``key`` in view."""
        self.show_page(page)
        self.pages[page].focus_on(key)

    def start(self) -> bool:
        """Calculate: what is missing is shown first; the assignment is confirmed in the dialog of the calculation."""
        missing = self.session.missing()
        if missing:
            self.lead_to(missing[0][0], missing[0][2])
            return False
        return self.session.calculate()

    # ------------------------------------------------------------------------------------------ showing

    def show_page(self, name: str) -> None:
        self.nav[name].setChecked(True)
        if name == EXISTING:
            self._build_existing()
            self.areas.setCurrentIndex(1)
            return
        self.areas.setCurrentIndex(0)
        self.stack.setCurrentWidget(self.pages[name])
        self.title.setText(name)
        self.refresh()

    def page(self) -> str:
        if self.areas.currentIndex() == 1:
            return EXISTING
        return next(name for name, page in self.pages.items() if page is self.stack.currentWidget())

    def refresh(self) -> None:
        s = self.session
        for name, page in self.pages.items():
            if name == ss.RESULTS or page is self.stack.currentWidget():
                page.refresh()
        kind = "Orthotropic plate" if s.workflow == ss.ORTHOTROPIC else "Isotropic plate"
        self.subtitle.setText(" · ".join(t for t in (kind, s.file_name()) if t))
        self._show_state()

    def _show_state(self) -> None:
        s = self.session
        busy, has = s.busy(), s.has_result()
        missing = [] if busy else s.missing()
        self.calculate.setEnabled(not busy)
        self.cancel.setEnabled(s.engine.cancel_button.isEnabled())
        text, name, self._missing = "", "muted", []
        if busy:
            text = s.status() or s.engine.state.text()
        elif s.message():
            text, name = s.message(), "errorText"
        elif missing and not (has and s.is_saved()):
            text, self._missing = "Still needed:", missing
        elif s.exported():
            text = s.exported()
        elif has:
            text = "Saved result. Load a modal file for a new calculation." if s.is_saved() and not s.records else (
                "Saved result. " if s.is_saved() else "Calculated. ") + (
                "The result is on Results." if self.page() != ss.RESULTS else "Change an entry to calculate again.")
        elif s.engine.state.text().startswith(("Not started", "Estimation of nu12 cancelled", "Isotropic estimation cancelled",
                                               "Cancel")):
            text = "Cancelled or not confirmed: no result. Ready to calculate."
        else:
            text = "Ready to calculate." if s.confirmed() else "Ready. Calculate shows the mode assignment for your confirmation."
        rename(self.state, name)
        self.state.setText(text)
        self.state.setToolTip(text)
        for k, link in enumerate(self.links):
            link.setVisible(k < len(self._missing))
            if k < len(self._missing):
                more = len(self._missing) - len(self.links)
                link.setText(self._missing[k][1] + (f" (+{more} more)" if more > 0 and k == len(self.links) - 1 else ""))
                link.setAccessibleName(f"Go to: {self._missing[k][1]}")
        self.state.setWordWrap(not self._missing)
        self.bar.setStretch(0, 0 if self._missing else 100)
        self.progress.setVisible(busy)
        share = s.progress() if busy else None
        self.progress.setRange(0, 0 if share is None else 1000)
        if share is not None:
            self.progress.setValue(int(1000 * share))
        if busy and not self.clock.isActive():
            self.clock.start()
        elif not busy:
            self.clock.stop()
        self.open_button.setEnabled(not busy)
        self.export_button.setEnabled(not busy and has)
        self.export_result.setEnabled(not s.is_saved())
        self.export_report.setVisible(s.workflow == ss.ORTHOTROPIC and s.engine.nu_block is None)

    # ------------------------------------------------------------------------------------------ the existing views

    def _build_existing(self) -> None:
        if self.existing is not None:
            return
        self.existing = ResearchTuningPanel()
        self.existing.set_workflow(rm.WORKFLOW_FE)
        holder = QWidget()
        box = QVBoxLayout(holder)
        box.setContentsMargins(24, 14, 24, 14)
        box.setSpacing(10)
        note = label(EXISTING_NOTE, "hint")
        note.setObjectName("subtitle")
        box.addWidget(note)
        box.addWidget(self.existing)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(holder)
        self.areas.addWidget(area)

    def open_program(self):
        """The existing program in its own window; nothing is carried over from the preview."""
        from new_gui.production_window import ProductionWindow

        if self.program is None:
            self.program = ProductionWindow()
        self.program.show()
        self.program.raise_()
        return self.program

    # ------------------------------------------------------------------------------------------ actions

    def open_result(self, path: str = "") -> bool:
        path = path or self.ask_open()
        if not path or self.session.busy():
            return False
        said = self.session.open_saved(path)
        if said == "existing":  # an FE or beam result: shown by the page that made it
            self.show_page(EXISTING)
            return self.existing.open_result(path)
        if said:
            self.session.engine._say(said)
            self._show_state()
        return not said

    def _dialog_open(self) -> str:
        return QFileDialog.getOpenFileName(self, "Open a saved result", "", OPEN_FILTER)[0]

    def _confirm(self, title: str, text: str) -> bool:
        """The page asks before it starts a calculation; the assignment stands in the same dialog."""
        if not title.startswith("Run "):  # any other question of the page, for example before a file is replaced
            dialog = ConfirmDialog(title, text, self)
            try:
                return dialog.exec() == QDialog.DialogCode.Accepted
            finally:
                dialog.deleteLater()
        dialog = CalculateDialog(self.session, text, self)
        try:
            done = dialog.exec() == QDialog.DialogCode.Accepted
            if dialog.edit:
                QTimer.singleShot(0, lambda: self.lead_to(ss.FREQUENCIES, "confirm"))
            return done
        finally:
            dialog.deleteLater()

    # ------------------------------------------------------------------------------------------ closing

    def unsaved(self) -> tuple:
        found = self.session.engine.unsaved_results() + (self.existing.unsaved_results() if self.existing is not None else ())
        return tuple(text.split(" (")[0] for text in found)

    def _dialog_close(self, unsaved: tuple) -> bool:
        box = QMessageBox(QMessageBox.Icon.Warning, "Unsaved results", "Some results are not saved. Closing discards them.",
                          QMessageBox.StandardButton.NoButton, self)
        box.setInformativeText("\n".join(f"- {item}" for item in unsaved))
        keep = box.addButton("Keep working", QMessageBox.ButtonRole.RejectRole)
        discard = box.addButton("Close without saving", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.exec()
        return box.clickedButton() is discard

    def closeEvent(self, event) -> None:  # noqa: N802
        if not self._closing and self.unsaved() and not self.ask_close(self.unsaved()):
            event.ignore()
            return
        self._closing = True
        self.clock.stop()
        for panel in (self.session.engine, self.existing):
            if panel is not None:
                panel.shutdown()
        super().closeEvent(event)


__all__ = ["EXISTING", "PreviewWindow"]
