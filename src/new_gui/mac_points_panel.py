"""GUI-UX-R1: the MAC / Points page (PySide6): the comparator's result, what it rests on, and why it may be missing.

The pairs and the MAC table are ``AnalyzePanel``'s, as are the registration commands. The page adds the evidence levels, the
point correspondence, the coverage, the pictures of a chosen pair and the line profiles, from services and the result only.

MAC-MAPPING-06: the exploratory trial offers three mapping methods; a chosen INP is read and checked in a worker, which
Cancel stops, and whose outcome is kept only for the latest request, the data shown and the method chosen.
"""

from __future__ import annotations

from dataclasses import replace
import html
from pathlib import Path
import threading
from typing import Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
                               QWidget)

from new_gui import comparison_model as cm
from new_gui import mac_points_model as mp
from new_gui.diagnostic_panel import DiagnosticTable
from new_gui.shape_panel import ImageActions, ImageView, _combo, _label

TAB_POINTS, TAB_PROVENANCE, TAB_PROFILE = "Registered points", "Mapping diagnostics", "Line profile"
# PREVIEW-01-MAC-TRIAL-SEPARATION-01: beside a comparison with mode pairs the exploratory card is closed until it is opened
TRIAL_SEPARATE = ("Exploratory only, closed by default. Trial MAC is independent of the registered comparison above: it uses "
                  "and changes none of its pairs, MAC values or verdicts, and it does not establish a physical registration.")
TRIAL_SHOW, TRIAL_HIDE = "Show exploratory Trial MAC", "Hide exploratory Trial MAC"
TRIAL_TOGGLE_TIP = TRIAL_SEPARATE + " Opening the section starts no calculation."
_NOT_SEEN = object()
DETAILS_TITLE = "Evidence levels"
TRIAL_UNSAVED = "Trial MAC result, {method} (Export on MAC / Points)"  # APP-READINESS-01-F1
# MODAL-AUTO-MATCH-01-F1: a result kept after its mapping method or INP was changed is no longer the current one
TRIAL_MAPPING_CHANGED = ("The result shown was computed with {method}; the mapping method or INP has been changed since. "
                         "It is kept for export, but it is not current: Review is back to Frequency only until "
                         "Trial MAC is run again.")


class _BoundedTable(DiagnosticTable):
    height_cap = 320

    def __init__(self, headers, rows, stretch, **kwargs):
        super().__init__(headers, rows, stretch, **kwargs)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)


def _card():
    frame = QFrame()
    frame.setObjectName("card")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(8)
    return frame, layout


class _Bridge(QObject):
    done = Signal(object)


class TrialMacCard(QFrame):
    """ABM-PLATE-POINT-MAC-GUI-1: the exploratory trial of ``services.trial_point_mac`` on the data read in this session.

    It reads ``analyze.inputs`` and ``analyze.analysis`` and writes to neither; what it shows lives only in this card.
    MODAL-AUTO-MATCH-01: ``result_changed`` tells the Review page that the shown result was replaced or removed."""

    result_changed = Signal()

    def __init__(self, analyze):
        super().__init__()
        self.setObjectName("card")
        self.analyze = analyze
        self.run_result = None
        self.run_method = ""  # APP-READINESS-01-F1: the method of the shown result, as the list named it
        self._export_run = self._exported_run = None  # the result being exported, and the last one exported
        self.token = 0
        self._key = None  # the inputs, set and rigid-body modes the shown or running trial belongs to
        self._cancel: Optional[threading.Event] = None
        self._threads: list = []
        self._bridge = _Bridge(self)
        self._bridge.done.connect(self._done)
        self.export_token = 0
        self._exporting: Optional[threading.Event] = None
        self._export_bridge = _Bridge(self)
        self._export_bridge.done.connect(self._exported)
        self.ask_export_path = self._export_dialog_path
        self.ask_inp_path = self._inp_dialog_path
        self.inp_choice: Optional[mp.InpChoice] = None  # MAC-MAPPING-03: the INP chosen for element interpolation
        self._inp_key = None  # the data it was checked against
        self.run_inp: Optional[mp.InpChoice] = None  # the INP of the element-interpolation result shown
        self._run_mapping = None  # MODAL-AUTO-MATCH-01-F1: the method and INP the shown or running trial was started with
        self.mapping_changed = False  # the method or INP was changed after that: the shown result is not current
        self.inp_token = 0  # MAC-MAPPING-06: the INP is read and checked in a worker; only the latest request counts
        self._checking: Optional[threading.Event] = None
        self._inp_bridge = _Bridge(self)
        self._inp_bridge.done.connect(self._inp_checked)
        self._inp_notice = ""  # why no INP is chosen now, when it is not simply that none was chosen
        self._check_key = None  # the data the running check belongs to
        self.mapping_table = self.matrix_table = self.info_table = self.point_table = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)
        layout.addWidget(_label(mp.TRIAL_TITLE, "sectionTitle"))
        self._seen = _NOT_SEEN  # the analysis the open or closed state belongs to
        self.separate = _label(TRIAL_SEPARATE, "hint")
        layout.addWidget(self.separate)
        self.toggle = QPushButton(TRIAL_SHOW)
        self.toggle.setObjectName("trialMacToggle")
        self.toggle.setCheckable(True)
        self.toggle.setToolTip(TRIAL_TOGGLE_TIP)
        self.toggle.toggled.connect(lambda _checked: self._buttons())  # shows or hides only: it starts nothing
        row = QHBoxLayout()
        row.addWidget(self.toggle)
        row.addStretch(1)
        layout.addLayout(row)
        self.body = QWidget()
        outer, layout = layout, QVBoxLayout(self.body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        outer.addWidget(self.body)
        layout.addWidget(self._badge())
        layout.addWidget(_label(mp.TRIAL_NOTE, "hint"))
        methods = QGridLayout()
        methods.setColumnStretch(1, 1)
        self.method_combo = _combo("trialMacMethod")
        for value, text in mp.METHODS:
            self.method_combo.addItem(text, value)
        self.method_combo.currentIndexChanged.connect(lambda _index: self._method_changed())
        methods.addWidget(QLabel(mp.METHOD_CAPTION), 0, 0)
        methods.addWidget(self.method_combo, 0, 1)
        layout.addLayout(methods)
        self.inp_box = QWidget()
        self.inp_box.setObjectName("trialMacInpBox")
        box = QVBoxLayout(self.inp_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(6)
        self.inp_note = _label(mp.INP_NOTE, "hint")
        box.addWidget(self.inp_note)
        self.solid_limitation = _label(mp.C3D8I_NOTE, "warnings")  # MAC-MAPPING-06: solid method only
        self.solid_limitation.setObjectName("trialMacC3d8iLimitation")
        box.addWidget(self.solid_limitation)
        row = QHBoxLayout()
        self.inp_button = QPushButton(mp.INP_CHOOSE)
        self.inp_button.setObjectName("trialMacChooseInp")
        self.inp_button.clicked.connect(lambda: self.choose_inp())
        row.addWidget(self.inp_button)
        row.addStretch(1)
        box.addLayout(row)
        self.inp_label = _label("", "hint")
        box.addWidget(self.inp_label)
        self.inp_limitation = _label(mp.INP_LIMITATION, "warnings")
        box.addWidget(self.inp_limitation)
        row = QHBoxLayout()  # the statement wraps beside its box: a check box's own text would widen the page at 900 px
        self.inp_ack = QCheckBox(mp.INP_ACKNOWLEDGE_BOX)
        self.inp_ack.setObjectName("trialMacInpAck")
        self.inp_ack.setAccessibleName(mp.INP_ACKNOWLEDGE)
        self.inp_ack.setToolTip(mp.INP_ACKNOWLEDGE)
        self.inp_ack.toggled.connect(lambda _checked: self._buttons())
        row.addWidget(self.inp_ack, 0, Qt.AlignmentFlag.AlignTop)
        self.inp_ack_text = _label(mp.INP_ACKNOWLEDGE, "hint")
        row.addWidget(self.inp_ack_text, 1)
        box.addLayout(row)
        self.inp_status = _label("", "warnings")
        box.addWidget(self.inp_status)
        layout.addWidget(self.inp_box)
        row = QHBoxLayout()
        self.run_button, self.cancel_button = QPushButton(mp.TRIAL_RUN), QPushButton(mp.TRIAL_CANCEL)
        self.run_button.setObjectName("trialMacRun")
        self.cancel_button.setObjectName("trialMacCancel")
        self.run_button.clicked.connect(self.run)
        self.cancel_button.clicked.connect(self.cancel)
        row.addWidget(self.run_button)
        row.addWidget(self.cancel_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.status = _label("", "warnings")
        layout.addWidget(self.status)
        self.export_button = QPushButton(mp.TRIAL_EXPORT)
        self.export_button.setObjectName("trialMacExport")
        self.export_button.clicked.connect(lambda: self.export())
        row = QHBoxLayout()  # a row of its own: three buttons side by side would widen the page at 900 px
        row.addWidget(self.export_button)
        row.addStretch(1)
        layout.addLayout(row)
        self.export_status = _label("", "hint")
        self.export_status.setObjectName("trialMacExportStatus")
        layout.addWidget(self.export_status)
        self.results = QWidget()
        inner = QVBoxLayout(self.results)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(8)
        self.summary = _label("", "hint")
        inner.addWidget(self.summary)
        inner.addWidget(_label(mp.TRIAL_MAPPING_INFO_TITLE, "sectionTitle"))
        self.info_box = QVBoxLayout()
        inner.addLayout(self.info_box)
        inner.addWidget(_label(mp.TRIAL_MAPPING_TITLE, "sectionTitle"))
        inner.addWidget(self._badge())
        self.mapping_box = QVBoxLayout()
        inner.addLayout(self.mapping_box)
        inner.addWidget(_label(mp.TRIAL_FAMILY_TITLE, "sectionTitle"))
        inner.addWidget(self._badge())
        inner.addWidget(_label(mp.TRIAL_FAMILY_NOTE, "hint"))
        self.family_text = _label("", "hint")
        inner.addWidget(self.family_text)
        self.family_image = ImageView()
        inner.addWidget(self.family_image)
        self.family_actions = ImageActions(self.family_image, "trial_mac_families")
        inner.addWidget(self.family_actions)
        inner.addWidget(_label(mp.TRIAL_ONE_TITLE, "sectionTitle"))
        inner.addWidget(self._badge())
        self.trial_combo, self.exp_combo, self.fe_combo = _combo("trialMacPlacement"), _combo("trialMacExp"), _combo("trialMacFe")
        choices = QGridLayout()  # one under another: three in a row would widen the page
        choices.setColumnStretch(1, 1)
        for line, (caption, combo) in enumerate((("Placement", self.trial_combo), ("EXP mode", self.exp_combo),
                                                 ("FE mode", self.fe_combo))):
            choices.addWidget(QLabel(caption), line, 0)
            choices.addWidget(combo, line, 1)
        inner.addLayout(choices)
        self.matrix_box = QVBoxLayout()
        inner.addLayout(self.matrix_box)
        self.points_title = _label(mp.TRIAL_POINTS_TITLE, "sectionTitle")
        inner.addWidget(self.points_title)
        self.point_box = QVBoxLayout()
        inner.addLayout(self.point_box)
        inner.addWidget(_label(mp.TRIAL_SHAPE_NOTE, "hint"))
        self.shape_image = ImageView()
        inner.addWidget(self.shape_image)
        self.shape_actions = ImageActions(self.shape_image, "trial_mac_shapes")
        inner.addWidget(self.shape_actions)
        layout.addWidget(self.results)
        self.trial_combo.currentIndexChanged.connect(self._trial_changed)
        self.exp_combo.currentIndexChanged.connect(self.draw_shape)
        self.fe_combo.currentIndexChanged.connect(self.draw_shape)
        self.sync()

    @staticmethod
    def _badge() -> QLabel:
        badge = _label(mp.TRIAL_LABEL, "badge")  # wraps in a narrow window; never widens the page
        badge.setProperty("state", "blocked")
        return badge

    def problem(self) -> str:
        return mp.trial_problem(self.analyze.analysis, self.analyze.inputs, self.analyze.snapshot is not None)

    # ---------------------------------------------------------------------------------- MAC-MAPPING-03: mapping method

    def method(self) -> str:
        return self.method_combo.currentData() or mp.METHOD_NEAREST

    def element_chosen(self) -> bool:
        """An INP-based method: shell element or solid plate surface interpolation."""
        return self.method() in mp.METHOD_KIND

    def inp_kind(self) -> str:
        return mp.METHOD_KIND.get(self.method(), "")

    def checking(self) -> bool:
        return self._checking is not None

    def mapping_problem(self) -> str:
        """Why the chosen method cannot run now, or ''. The nearest node needs nothing more."""
        if not self.element_chosen():
            return ""
        if self.checking():
            return mp.INP_CHECKING
        choice = self.inp_choice
        if choice is None:
            return self._inp_notice or (mp.INP_NEEDED_SOLID if self.inp_kind() == mp.KIND_SOLID else mp.INP_NEEDED)
        if choice.kind != self.inp_kind():
            return mp.INP_OTHER_METHOD
        if choice.problem:
            return choice.problem
        if not self._same_data(self._inp_key):
            return mp.INP_OTHER_DATA
        if not self.inp_ack.isChecked():
            return mp.INP_NEEDS_ACK
        return ""

    def _same_data(self, key) -> bool:
        now = self._current_key()
        return key is not None and now is not None and key[0] is now[0] and key[1:] == now[1:]

    def _inp_dialog_path(self) -> str:
        path, _filter = QFileDialog.getOpenFileName(self, mp.INP_CHOOSE, "", mp.INP_FILTER)
        return path

    def choose_inp(self) -> bool:
        """Start reading and checking an INP the person names, in a worker; nothing runs. True when the check started.
        The previous choice is dropped at once, and a new choice is never acknowledged in advance."""
        if (self._cancel is not None or self._exporting is not None or self.checking()
                or not self.inp_button.isEnabled() or not self.element_chosen()):
            return False
        path = self.ask_inp_path()
        key = self._current_key()
        if not path or key is None or not self.element_chosen():
            return False
        self._drop_inp()
        self.inp_token += 1
        token, cancel, bridge, kind = self.inp_token, threading.Event(), self._inp_bridge, self.inp_kind()
        inputs, analysis = self.analyze.inputs, self.analyze.analysis
        self._checking, self._check_key = cancel, key

        def work() -> None:
            outcome = mp.run_inp_check(path, inputs, analysis, kind, token, key, cancel)
            try:
                bridge.done.emit(outcome)
            except RuntimeError:
                pass

        worker = threading.Thread(target=work, name="new-gui-trial-mac-inp", daemon=True)
        self._threads = [thread for thread in self._threads if thread.is_alive()] + [worker]
        self._buttons()
        worker.start()
        return True

    def _inp_checked(self, outcome: mp.InpCheck) -> None:
        """A check is kept only when it answers the latest request, for the data and the method shown now."""
        if outcome.token != self.inp_token:  # cancelled, replaced, or for data or a method no longer shown
            return
        self._checking = None
        choice = outcome.choice
        if outcome.cancelled or choice is None:
            self._inp_notice = mp.INP_CHECK_CANCELLED
        elif not self._same_data(outcome.key) or choice.kind != self.inp_kind():
            self._inp_notice = mp.INP_OTHER_DATA
        else:
            self.inp_choice, self._inp_key = choice, outcome.key
            self.inp_ack.setChecked(False)
            self.inp_label.setText(mp.inp_text(choice))
            self._mapping_touched()
        self._buttons()

    def _stop_check(self) -> None:
        if self._checking is not None:
            self._checking.set()
        self._checking = None
        self.inp_token += 1

    def _drop_inp(self) -> None:
        self.inp_choice, self._inp_key, self._inp_notice = None, None, ""
        self.inp_ack.blockSignals(True)
        self.inp_ack.setChecked(False)
        self.inp_ack.blockSignals(False)
        self.inp_label.setText("")
        self._mapping_touched()

    def _mapping(self) -> tuple:
        """The mapping method chosen now and, for an INP-based method, the identity of the INP chosen now."""
        choice = self.inp_choice if self.element_chosen() else None
        inp = None if choice is None else (choice.path, choice.sha256, choice.kind)
        return self.method(), inp

    def _mapping_touched(self) -> None:
        """MODAL-AUTO-MATCH-01-F1: once the method or INP differs from the one the shown result was computed with, the
        result stays shown and exportable but is no longer offered as current; only a new run makes one current again."""
        if self.run_result is None or self.mapping_changed or self._run_mapping is None:
            return
        if self._mapping() == self._run_mapping:
            return
        self.mapping_changed = True
        self.status.setText(TRIAL_MAPPING_CHANGED.format(method=self.run_method or "another method"))
        self.result_changed.emit()

    def _method_changed(self) -> None:
        """An INP is read and checked for one method: another method needs its own choice. Nothing falls back."""
        self._stop_check()
        self._inp_notice = ""
        if self.inp_choice is not None and self.inp_choice.kind != self.inp_kind():
            self._drop_inp()
        self._mapping_touched()
        self._buttons()

    def _current_key(self):
        analysis, inputs = self.analyze.analysis, self.analyze.inputs
        if analysis is None or inputs is None or self.analyze.snapshot is not None:
            return None
        return inputs, analysis.set_index, tuple(analysis.rigid_modes)

    def _same(self, key) -> bool:
        return key is not None and self._key is not None and key[0] is self._key[0] and key[1:] == self._key[1:]

    def registered(self) -> bool:
        """A comparison with mode pairs is shown: the card must not read as that comparison's status."""
        view = getattr(self.analyze.analysis, "comparison", None)
        return view is not None and bool(view.pair_rows)

    def is_open(self) -> bool:
        return not self.registered() or self.toggle.isChecked()

    def sync(self) -> None:
        """After any change of the result shown: values of other data, or of no data read here, are removed."""
        stale = self._key is not None and not self._same(self._current_key())
        if stale:
            self._stop()
            self._clear()
        if self.checking() and not self._same_data(self._check_key):
            self._stop_check()  # MAC-MAPPING-06: a check of data no longer shown is never kept
        if self.inp_choice is not None and not self._same_data(self._inp_key):
            self._drop_inp()  # checked against data no longer shown: chosen and acknowledged again, or not used
        if self.analyze.analysis is not self._seen:  # another result: closed again, unless a trial of these data still runs
            self._seen = self.analyze.analysis
            self.toggle.blockSignals(True)
            self.toggle.setChecked(self._cancel is not None)
            self.toggle.blockSignals(False)
        problem = self.problem()
        if problem or stale or self._key is None:
            self.status.setText(problem or (mp.TRIAL_STALE if stale else ""))
        self._buttons()

    def _buttons(self) -> None:
        running, checking = self._cancel is not None, self.checking()
        self.run_button.setEnabled(not running and not checking and not self.problem() and not self.mapping_problem())
        self.cancel_button.setEnabled(running or checking)
        exporting = self._exporting is not None
        self.run_button.setEnabled(self.run_button.isEnabled() and not exporting)
        idle = not running and not exporting and not checking
        self.method_combo.setEnabled(idle)
        self.inp_box.setVisible(self.element_chosen())
        solid = self.inp_kind() == mp.KIND_SOLID
        self.inp_note.setText(mp.SOLID_NOTE if solid else mp.INP_NOTE)
        self.solid_limitation.setVisible(solid)
        self.inp_button.setEnabled(idle and self._current_key() is not None)
        self.inp_ack.setEnabled(idle and self.inp_choice is not None and self.inp_choice.usable
                                and self._same_data(self._inp_key))
        self.inp_status.setText(self.mapping_problem() if self.element_chosen() else "")
        self.inp_status.setVisible(bool(self.inp_status.text()))
        self.inp_label.setVisible(bool(self.inp_label.text()))
        self.export_button.setEnabled(self.run_result is not None and idle and self._same(self._current_key()))
        registered = self.registered()
        self.separate.setVisible(registered)
        self.toggle.setVisible(registered)
        self.toggle.setText(TRIAL_HIDE if self.toggle.isChecked() else TRIAL_SHOW)
        self.toggle.setAccessibleName(self.toggle.text())
        self.toggle.setEnabled(idle)  # Cancel stays in view while a trial runs or an INP is checked
        self.body.setVisible(self.is_open())
        self.results.setVisible(self.run_result is not None)
        self.status.setVisible(bool(self.status.text()))
        self.export_status.setVisible(bool(self.export_status.text()))

    def _stop_export(self) -> None:
        if self._exporting is not None:
            self._exporting.set()
        self._exporting = None
        self.export_token += 1

    def _clear(self) -> None:
        self._stop_export()
        self.export_status.setText("")
        self.run_result, self._key, self.run_inp = None, None, None
        self._run_mapping, self.mapping_changed = None, False
        for combo in (self.trial_combo, self.exp_combo, self.fe_combo):
            combo.blockSignals(True)
            combo.clear()
            combo.blockSignals(False)
        for name in ("mapping_table", "matrix_table", "info_table", "point_table"):
            table = getattr(self, name)
            if table is not None:
                table.setParent(None)
                table.deleteLater()
            setattr(self, name, None)
        self.family_image.clear_image()
        self.shape_image.clear_image()
        self.result_changed.emit()  # MODAL-AUTO-MATCH-01: a correspondence formed from the removed result goes with it

    def run(self) -> bool:
        if (self._cancel is not None or self._exporting is not None or self.checking() or self.problem()
                or self.mapping_problem()):
            return False
        inp = replace(self.inp_choice, acknowledged=True) if self.element_chosen() else None
        self._clear()
        self._key = self._current_key()
        self.run_method = self.method_combo.currentText()
        self._run_mapping = self._mapping()
        self.token += 1
        token, cancel, bridge = self.token, threading.Event(), self._bridge
        inputs, analysis = self.analyze.inputs, self.analyze.analysis
        self._cancel = cancel

        def work() -> None:
            if inp is None:
                outcome = mp.run_trial(inputs, analysis, token, cancel)
            else:
                outcome = mp.run_trial(inputs, analysis, token, cancel, inp=inp)
            try:
                bridge.done.emit(outcome)
            except RuntimeError:
                pass

        worker = threading.Thread(target=work, name="new-gui-trial-mac", daemon=True)
        self._threads = [thread for thread in self._threads if thread.is_alive()] + [worker]
        self.status.setText(mp.TRIAL_RUNNING)
        self._buttons()
        worker.start()
        return True

    def cancel(self) -> None:
        if self.checking():  # MAC-MAPPING-06: nothing of a cancelled INP check is kept
            self._stop_check()
            self._inp_notice = mp.INP_CHECK_CANCELLED
            self._buttons()
            return
        if self._cancel is None:
            return
        self._stop()
        self._clear()
        self.status.setText(mp.TRIAL_CANCELLED)
        self._buttons()

    def _stop(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        self._cancel = None
        self.token += 1

    def _done(self, outcome: mp.TrialOutcome) -> None:
        if outcome.token != self.token:  # cancelled, or for data no longer shown
            return
        self._cancel = None
        if outcome.cancelled or outcome.error or not self._same(self._current_key()):
            if outcome.error == mp.INP_CHANGED:
                self._drop_inp()  # the content checked is gone: chosen, checked and acknowledged again
            self._clear()
            self.status.setText(mp.TRIAL_CANCELLED if outcome.cancelled else outcome.error or mp.TRIAL_STALE)
            self._buttons()
            return
        self._show(outcome)

    def _export_dialog_path(self) -> str:
        path, _filter = QFileDialog.getSaveFileName(self, mp.TRIAL_EXPORT, mp.TRIAL_EXPORT_NAME, mp.TRIAL_EXPORT_FILTER,
                                                    options=QFileDialog.Option.DontConfirmOverwrite)  # never replaced
        return path

    def export(self) -> bool:
        """TRIAL-MAC-EXPORT-1: the values shown, of the data shown, to one new ZIP file; nothing here is recomputed."""
        if not self.export_button.isEnabled():
            return False
        path = self.ask_export_path()
        if not path or self.run_result is None or not self._same(self._current_key()):
            return False
        target = Path(path)
        target = target if target.suffix else target.with_name(target.name + ".zip")
        self.export_token += 1
        token, cancel, bridge = self.export_token, threading.Event(), self._export_bridge
        inputs, analysis, run, inp = self.analyze.inputs, self.analyze.analysis, self.run_result, self.run_inp
        self._exporting = cancel
        self._export_run = run

        def work() -> None:
            if inp is None:
                outcome = mp.export_trial(inputs, analysis, run, target, token, cancel)
            else:
                outcome = mp.export_trial(inputs, analysis, run, target, token, cancel, inp=inp)
            try:
                bridge.done.emit(outcome)
            except RuntimeError:
                pass

        worker = threading.Thread(target=work, name="new-gui-trial-mac-export", daemon=True)
        self._threads = [thread for thread in self._threads if thread.is_alive()] + [worker]
        self.export_status.setText(mp.TRIAL_EXPORTING)
        self._buttons()
        worker.start()
        return True

    def _exported(self, outcome: mp.TrialExport) -> None:
        if outcome.token != self.export_token:  # the values it belonged to are no longer shown
            return
        self._exporting = None
        if outcome.stale:  # a source changed after it was read: these values are of no current file
            if outcome.error == mp.INP_CHANGED:
                self._drop_inp()
            self._stop()
            self._clear()
            self.status.setText(outcome.error)
        elif outcome.cancelled:
            self.export_status.setText("")
        else:
            self.export_status.setText(mp.TRIAL_NOT_EXPORTED.format(outcome.error) if outcome.error
                                       else mp.TRIAL_EXPORTED.format(outcome.path))
            if not outcome.error:  # APP-READINESS-01-F1: only a written file keeps the result
                self._exported_run = self._export_run
        self._buttons()

    def unsaved_results(self) -> tuple:
        """APP-READINESS-01-F1: the shown trial, unless it is the one last exported."""
        if self.run_result is None or self.run_result is self._exported_run:
            return ()
        return (TRIAL_UNSAVED.format(method=self.run_method or "trial"),)

    def _show(self, outcome: mp.TrialOutcome) -> None:
        run = self.run_result = outcome.run
        self.run_inp = outcome.inp
        self.status.setText("")
        self.summary.setText(mp.trial_summary(run))
        self.info_table = DiagnosticTable(mp.TRIAL_MAPPING_INFO_HEADERS, mp.trial_mapping_info_rows(run, outcome.inp), 1,
                                        text_columns=(0, 1))
        self.info_table.setObjectName("trialMacMappingInfo")
        self.info_box.addWidget(self.info_table)
        self.mapping_table = _BoundedTable(mp.TRIAL_MAPPING_HEADERS, mp.trial_mapping_rows(run), 10, text_columns=(0, 1))
        self.mapping_table.setObjectName("trialMacMapping")
        self.mapping_box.addWidget(self.mapping_table)
        self.family_text.setText(mp.trial_family_text(run))
        self.family_image.set_image(outcome.family_image)
        for combo, items in ((self.trial_combo, [t.name if t.usable else f"{t.name} (rejected)" for t in run.trials]),
                             (self.exp_combo, [f"EXP {n} ({f:.2f} Hz)" for n, f in zip(run.experimental_numbers,
                                                                                      run.experimental_frequencies)]),
                             (self.fe_combo, [f"FE {n} ({f:.2f} Hz)" for n, f in zip(run.fe_numbers, run.fe_frequencies)])):
            combo.blockSignals(True)
            for index, text in enumerate(items):
                combo.addItem(text, index)
            combo.blockSignals(False)
        self._buttons()
        self._trial_changed()
        self.result_changed.emit()

    def current_result(self):
        """MODAL-AUTO-MATCH-01: the shown result while it still belongs to the data shown on Analyze, else None."""
        if (self.run_result is None or self._cancel is not None or self.mapping_changed
                or not self._same(self._current_key())):
            return None  # MODAL-AUTO-MATCH-01-F1: nor after its mapping method or INP was changed
        return self.run_result

    def chosen_trial(self):
        index = self.trial_combo.currentData()
        return None if self.run_result is None or index is None else self.run_result.trials[index]

    def _trial_changed(self, _index=0) -> None:
        if self.matrix_table is not None:
            self.matrix_table.setParent(None)
            self.matrix_table.deleteLater()
            self.matrix_table = None
        if self.point_table is not None:
            self.point_table.setParent(None)
            self.point_table.deleteLater()
            self.point_table = None
        trial = self.chosen_trial()
        if trial is not None and trial.usable:
            self.matrix_table = _BoundedTable(mp.trial_matrix_headers(self.run_result),
                                              mp.trial_matrix_rows(self.run_result, trial), len(self.run_result.fe_numbers))
            self.matrix_table.setObjectName("trialMacMatrix")
            self.matrix_box.addWidget(self.matrix_table)
        rows = mp.trial_point_rows(self.run_result, trial) if self.run_result is not None else ()
        self.points_title.setVisible(bool(rows))
        if rows:  # MAC-MAPPING-03: element interpolation only; a point is never shown as an FE node
            self.points_title.setText(mp.trial_points_title(self.run_result))
            headers = mp.trial_point_headers(self.run_result)
            support = headers.index("Support nodes and weights")
            names = (1, 4, 5) if headers is mp.TRIAL_SOLID_POINT_HEADERS else (1, 4)  # element (and Abaqus face)
            self.point_table = _BoundedTable(headers, rows, support, text_columns=names + (support, support + 1))
            self.point_table.setObjectName("trialMacPoints")
            self.point_box.addWidget(self.point_table)
        self.draw_shape()

    def draw_shape(self, _index=0) -> bool:
        trial, i, j = self.chosen_trial(), self.exp_combo.currentData(), self.fe_combo.currentData()
        if trial is None or not trial.usable or i is None or j is None:
            self.shape_image.clear_image()
            return False
        return self.shape_image.set_image(mp.trial_shape_plot(self.run_result, trial, i, j))

    def busy(self) -> bool:
        return any(thread.is_alive() for thread in self._threads)

    def shutdown(self) -> None:
        self._stop()
        self._stop_export()
        self._stop_check()


class MacPointsPanel(QWidget):
    def __init__(self, analyze):
        super().__init__()
        self.analyze = analyze
        self.pair_token = 0
        self._cancel: Optional[threading.Event] = None
        self._threads: list = []
        self._bridge = _Bridge(self)
        self._bridge.done.connect(self._pair_drawn)
        self.point_table: Optional[DiagnosticTable] = None
        self.coverage_table: Optional[DiagnosticTable] = None
        self.lines: tuple = ()
        self.result = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        card, inner = _card()  # ABM-UX5: what MAC needs and what this result has, first and in plain words
        inner.addWidget(_label(mp.READINESS_TITLE, "sectionTitle"))
        self.readiness = QVBoxLayout()
        self.readiness.setSpacing(4)
        inner.addLayout(self.readiness)
        self.readiness_labels: list = []
        self.readiness_rows: tuple = ()
        inner.addWidget(_label(mp.MAC_PLAIN, "hint"))
        layout.addWidget(card)
        card, inner = _card()
        self.details_card = card  # WINDOWS-PREVIEW-03: shown with a result; without one the card above says all there is
        inner.addWidget(_label(DETAILS_TITLE, "sectionTitle"))
        self.badge = QLabel(mp.UNAVAILABLE_BADGE)
        self.badge.setObjectName("badge")
        self.badge.setProperty("state", "blocked")
        inner.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignLeft)
        self.reason = _label("", "warnings")
        inner.addWidget(self.reason)
        self.evidence_box = QWidget()
        self.evidence_layout = QVBoxLayout(self.evidence_box)
        self.evidence_layout.setContentsMargins(0, 0, 0, 0)
        inner.addWidget(self.evidence_box)
        self.evidence_table: Optional[DiagnosticTable] = None
        layout.addWidget(card)
        card, inner = _card()
        inner.addWidget(_label(mp.MEASURED_TITLE, "sectionTitle"))
        inner.addWidget(_label(mp.MEASURED_NOTE, "hint"))
        self.measured_status = _label("", "hint")
        inner.addWidget(self.measured_status)
        self.measured_box = QHBoxLayout()
        self.measured_box.setSpacing(12)
        picture = QVBoxLayout()
        self.measured_image = ImageView()
        picture.addWidget(self.measured_image)
        self.measured_actions = ImageActions(self.measured_image, "measured_points")
        picture.addWidget(self.measured_actions)
        picture.addStretch(1)
        self.measured_box.addLayout(picture, 1)
        self.measured_table_box = QVBoxLayout()
        self.measured_box.addLayout(self.measured_table_box, 1)
        inner.addLayout(self.measured_box)
        self.measured_table: Optional[DiagnosticTable] = None
        self.measured_card = card
        layout.addWidget(card)
        layout.addWidget(analyze.registration_box)
        layout.addWidget(analyze.comparison_box)
        self.pair_card, inner = _card()
        inner.addWidget(_label("Selected pair on its registered points", "sectionTitle"))
        self.pair_status = _label(mp.PAIR_TEXT, "hint")
        inner.addWidget(self.pair_status)
        images = QGridLayout()
        images.setHorizontalSpacing(8)
        self.pair_images = tuple(ImageView() for _ in cm.PAIR_CAPTIONS)
        self.pair_actions = tuple(ImageActions(image, f"pair_{name}") for image, (name, _caption) in zip(self.pair_images, cm.PAIR_CAPTIONS))
        for column, (image, actions) in enumerate(zip(self.pair_images, self.pair_actions)):
            images.addWidget(image, 0, column)
            images.addWidget(actions, 1, column)
            images.setColumnStretch(column, 1)
        inner.addLayout(images)
        layout.addWidget(self.pair_card)
        self.trial = TrialMacCard(analyze)  # research only: apart from everything above
        layout.addWidget(self.trial)
        layout.addStretch(1)
        analyze.result_shown.connect(self.rebuild)
        analyze.pair_chosen.connect(self.show_pair_images)
        self.rebuild()

    # ---------------------------------------------------------------------------------------------- content

    def rebuild(self) -> None:
        self._stop()
        analysis, panel = self.analyze.analysis, self.analyze
        self.result = analysis.comparison_result if analysis is not None else None
        for image in self.pair_images:
            image.clear_image()
        self._rebuild_readiness()
        reason = mp.unavailable_reason(analysis, panel.snapshot is not None)
        self.reason.setText(reason)
        self.reason.setVisible(bool(reason))
        self.badge.setVisible(bool(reason))
        self.details_card.setVisible(analysis is not None)
        for box in (panel.registration_box, panel.comparison_box):  # an empty part takes no room on the page
            box.setVisible(box.layout().count() > 0)
        self._rebuild_evidence()
        self._rebuild_measured()
        self.trial.sync()
        view = analysis.comparison if analysis is not None else None
        self.pair_card.setVisible(view is not None and bool(view.pair_rows))
        self.pair_status.setText(mp.NEEDS_SOURCE if panel.snapshot is not None else mp.PAIR_TEXT)
        self.point_table = self.coverage_table = None
        if view is not None and panel.comparison_tabs is not None:
            self._add_points_tab(view)
            self._add_provenance_tab(view)
            self._add_profile_tab()
            panel.fit_comparison_tabs()  # WINDOWS-PREVIEW-03: the tabs added here count too

    def readiness_answers(self) -> dict:
        return dict(self.readiness_rows)

    def _rebuild_readiness(self) -> None:
        for label in self.readiness_labels:
            label.setParent(None)
            label.deleteLater()
        self.readiness_labels = []
        analysis = self.analyze.analysis
        mode = self.analyze.measured_mode() if analysis is not None else None
        self.readiness_rows = mp.readiness_rows(analysis, self.analyze.snapshot is not None, mode,
                                                self.analyze.registration_kind())
        for question, answer in self.readiness_rows:
            label = _label("", "hint" if answer.startswith("Yes") else "warnings")
            label.setTextFormat(Qt.TextFormat.RichText)
            label.setText(f"<b>{html.escape(question)}:</b> {html.escape(answer)}")
            self.readiness.addWidget(label)
            self.readiness_labels.append(label)

    def refresh_evidence(self) -> None:
        """The manual-choice count follows the Review page; nothing else on this page depends on it."""
        self._rebuild_evidence()

    def _rebuild_evidence(self) -> None:
        while self.evidence_layout.count():
            widget = self.evidence_layout.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.evidence_table = None
        analysis = self.analyze.analysis
        if analysis is None:
            return
        rows = mp.evidence_levels(analysis, self.analyze.review_state, self.analyze.registration_kind())
        self.evidence_table = DiagnosticTable(mp.EVIDENCE_HEADERS, rows, 2, text_columns=(0, 1))
        self.evidence_table.setObjectName("macEvidence")
        self.evidence_layout.addWidget(self.evidence_table)

    def _rebuild_measured(self) -> None:
        """The measurement geometry, whatever the state of the registration."""
        if self.measured_table is not None:
            self.measured_table.setParent(None)
            self.measured_table.deleteLater()
            self.measured_table = None
        self.measured_image.clear_image()
        analysis = self.analyze.analysis
        self.measured_card.setVisible(analysis is not None)
        if analysis is None:
            return
        mode = self.analyze.measured_mode()
        if mode is None:
            self.measured_status.setText(mp.MEASURED_NEEDS_SOURCE if self.analyze.snapshot is not None else mp.NO_DETAIL)
            return
        self.measured_status.setText(mp.measured_summary(mode))
        self.measured_image.set_image(mp.layout_plot(mode))
        self.measured_table = _BoundedTable(mp.MEASURED_HEADERS, mp.measured_rows(mode), 4)
        self.measured_table.setObjectName("macMeasuredPoints")
        self.measured_table_box.addWidget(self.measured_table)

    def _tab(self, title: str) -> QVBoxLayout:
        page = self.analyze.comparison_tab_page()
        inner = QVBoxLayout(page)
        inner.setContentsMargins(0, 8, 0, 0)
        inner.setSpacing(8)
        self.analyze.comparison_tabs.addTab(page, title)
        return inner

    def _add_points_tab(self, view) -> None:
        inner = self._tab(TAB_POINTS)
        inner.addWidget(_label(mp.POINT_NOTE, "hint"))
        inner.addWidget(_label("Measured DOFs and coverage per pair", "sectionTitle"))
        self.coverage_table = _BoundedTable(mp.COVERAGE_HEADERS, mp.coverage_rows(view), 4)
        inner.addWidget(self.coverage_table)
        inner.addWidget(_label("FE-to-experimental point correspondence", "sectionTitle"))
        rows = mp.point_rows(self.result) if self.result is not None else ()
        if rows:
            self.point_table = _BoundedTable(mp.POINT_HEADERS, rows, 6)
            self.point_table.setObjectName("macPoints")
            inner.addWidget(self.point_table)
        else:
            inner.addWidget(_label(mp.NEEDS_SOURCE if self.analyze.snapshot is not None else mp.NO_DETAIL, "hint"))
        inner.addStretch(1)

    def _add_provenance_tab(self, view) -> None:
        inner = self._tab(TAB_PROVENANCE)
        rows = tuple((caption, str(value)) for caption, value in view.provenance if caption in mp.MAPPING_FACTS) + tuple(
            (f"Gate: {name}", value) for name, value in view.gates)
        inner.addWidget(_BoundedTable(mp.PROVENANCE_HEADERS, rows, 1, text_columns=(0,)))
        inner.addStretch(1)

    def _add_profile_tab(self) -> None:
        inner = self._tab(TAB_PROFILE)
        self.profile_note = _label(mp.PROFILE_NOTE, "hint")
        inner.addWidget(self.profile_note)
        pairs = self.result.pairs if self.result is not None else ()
        self.pair_combo, self.line_combo, self.axis_combo = _combo("profilePair"), _combo("profileLine"), _combo("profileAxis")
        row = QHBoxLayout()
        for caption, combo in (("Pair", self.pair_combo), ("Line", self.line_combo), ("Component", self.axis_combo)):
            row.addWidget(QLabel(caption))
            row.addWidget(combo, 1)
        inner.addLayout(row)
        self.profile_status = _label("", "hint")
        inner.addWidget(self.profile_status)
        self.profile_image = ImageView()
        inner.addWidget(self.profile_image)
        self.profile_actions = ImageActions(self.profile_image, "line_profile")
        inner.addWidget(self.profile_actions)
        inner.addStretch(1)
        for index, pair in enumerate(pairs):
            self.pair_combo.addItem(f"FE {pair.abaqus_mode} / EXP {pair.experimental_mode}", index)
        for axis, name in enumerate(mp.AXES):
            self.axis_combo.addItem(name, axis)
        self.pair_combo.currentIndexChanged.connect(self._pair_changed)
        self.line_combo.currentIndexChanged.connect(self.draw_profile)
        self.axis_combo.currentIndexChanged.connect(self.draw_profile)
        self.axis_combo.setCurrentIndex(2)
        self._pair_changed()

    def _pair_changed(self) -> None:
        index = self.pair_combo.currentData()
        pair = self.result.pairs[index] if self.result is not None and index is not None else None
        self.lines = mp.profile_lines(pair) if pair is not None else ()
        self.line_combo.blockSignals(True)
        self.line_combo.clear()
        for number, line in enumerate(self.lines):
            self.line_combo.addItem(line.label, number)
        self.line_combo.blockSignals(False)
        self.draw_profile()

    def draw_profile(self, _index=0) -> bool:
        number = self.line_combo.currentData()
        if number is None:
            self.profile_image.clear_image()
            self.profile_status.setText(mp.NEEDS_SOURCE if self.analyze.snapshot is not None else mp.NO_LINE)
            return False
        image = mp.profile_plot(self.result.pairs[self.pair_combo.currentData()], self.lines[number],
                                self.axis_combo.currentData())
        if image is None:
            self.profile_image.clear_image()
            self.profile_status.setText(mp.NOT_MEASURED)
            return False
        self.profile_status.setText("")
        return self.profile_image.set_image(image)

    # ---------------------------------------------------------------------------------------------- the pair's pictures

    def show_pair_images(self, row: int) -> bool:
        """The services' pictures of one pair, on the registered points; a saved result holds none."""
        self._stop()
        for image in self.pair_images:
            image.clear_image()
        view = self.analyze.analysis.comparison if self.analyze.analysis is not None else None
        if self.result is None or view is None or not 0 <= row < len(view.pair_rows):
            return False
        index = view.pair_rows[row].index
        self.pair_token += 1
        token, cancel, result, bridge = self.pair_token, threading.Event(), self.result, self._bridge
        self._cancel = cancel

        def work() -> None:
            outcome = cm.run_pair_images(result, index, token, cancel)
            try:
                bridge.done.emit(outcome)
            except RuntimeError:
                pass

        worker = threading.Thread(target=work, name="new-gui-pair-images", daemon=True)
        self._threads = [thread for thread in self._threads if thread.is_alive()] + [worker]
        worker.start()
        return True

    def _pair_drawn(self, outcome: cm.PairImages) -> None:
        if outcome.token != self.pair_token or outcome.cancelled:
            return
        if outcome.error:
            self.pair_status.setText(outcome.error)
            return
        for image, (caption, data) in zip(self.pair_images, outcome.images):
            image.set_image(data)
            image.setToolTip(caption)

    def _stop(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
        self._cancel = None
        self.pair_token += 1

    def busy(self) -> bool:
        return any(thread.is_alive() for thread in self._threads) or self.trial.busy()

    def unsaved_results(self) -> tuple:
        return self.trial.unsaved_results()

    def shutdown(self) -> None:
        self._stop()
        self.trial.shutdown()


__all__ = ["MacPointsPanel", "TrialMacCard"]
