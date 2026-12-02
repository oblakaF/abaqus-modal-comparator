"""PLATE-FREQUENCY-01: E. Frequency First — the frequency-first research study of one plate (PySide6; RESEARCH_ONLY).

    1. Plate            length, width, thickness, mass or density, the four edges, the material model, Poisson ratio
    2. Frequencies      the records of the experimental file read in the Workspace (the existing importer), or
                        SYNTHETIC observations of declared constants; the user states which reference mode each
                        record is and whether it is FIT or HOLDOUT — nothing is proposed from a frequency
    3. Constants        initial values, bounds and σ
    4. Result           measured, initial and predicted frequencies, residuals, sensitivities, rank, the candidate

The logic is ``services.plate_frequency_study``; this panel only edits and shows. A measured record set is diagnosed
and never fitted (the physical fit is blocked); the estimate runs on synthetic observations. No material value.
"""

from __future__ import annotations

from typing import Callable, Optional

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from new_gui.diagnostic_panel import DiagnosticTable
from services import generic_plate_workbench as wb
from services import plate_frequency_study as pf

TITLE = "E. Frequency First — elastic constants of a plate from its natural frequencies"
TAB = "E. Frequency First"
INTRO = ("A research study of one rectangular plate of any size: its geometry and mass, its measured natural "
         "frequencies and an analytical thin-plate reference give a bounded estimate of its elastic constants. You "
         "state which reference mode each record is; the program never names a mode from a frequency. Research "
         "only: a result is a numerical candidate, never a material property.")
PLATE_FIELDS = (("length_mm", "Length L (mm)"), ("width_mm", "Width W (mm)"), ("thickness_mm", "Thickness (mm)"),
                ("mass_g", "Mass (g)"), ("density_kg_m3", "Density (kg/m³), optional"), ("poisson", "Poisson ratio"))
PLATE_NOTE = ("The Poisson ratio and the density are fixed inputs, never fitted. With a density the mass is only "
              "compared; without one the density is the mass over the volume. Edges: F free, S simply supported, "
              "C clamped. A support that is none of these has no reference here.")
MODEL_LABELS = {pf.ISOTROPIC: "Isotropic (E)", pf.ORTHOTROPIC: "Balanced orthotropic (E1 = E2, G12)"}
PARAMETER_LABELS = {"E": "E (MPa)", "E_in_plane": "E1 = E2 (MPa)", "G12": "G12 (MPa)"}
SOURCE_NONE = "No records. Use the experimental file read in the Workspace, or make synthetic observations."
SYNTHETIC_NOTE = ("Synthetic observations are frequencies of the reference itself at constants you declare: they show "
                  "the whole workflow and what it can recover. They are not a physical experiment.")
DECLARE_NOTE = ("Declare the reference mode of each record you use (1 = the first elastic mode; the shapes of the "
                "reference modes are drawn after the diagnostics) and its role. A record you leave UNASSIGNED is "
                "kept and listed; no record is dropped by the program.")
BOUNDS_NOTE = "Empty bounds are the initial value ÷ 5 and × 5 (a search range, not a prior)."
DECLARED_FIT = "Mark declared as FIT"
DECLARED_FIT_NOTE = ("Gives the role FIT to every record whose reference mode you typed and whose role is still "
                     "UNASSIGNED. It declares no mode; change a role to HOLDOUT in its own list.")
DIAGNOSE, ESTIMATE, EXPORT = "Run diagnostics", "Estimate constants", "Export report..."
NOT_RUN = "NOT RUN"
STALE = "The inputs changed: run the diagnostics again."
ROLE_COLUMN = (pf.UNASSIGNED, pf.FIT, pf.HOLDOUT)
SHAPE_COLUMNS = 5


def _label(text: str = "", name: str = "") -> QLabel:
    label = QLabel(text)
    if name:
        label.setObjectName(name)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setMinimumWidth(0)
    return label


def _card(title: str) -> tuple:
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(8)
    layout.addWidget(_label(title, "cardTitle"))
    return card, layout


def _edit(name: str, placeholder: str = "") -> QLineEdit:
    edit = QLineEdit()
    edit.setObjectName(name)
    edit.setPlaceholderText(placeholder)
    edit.setMinimumWidth(60)
    return edit


def _combo(values, name: str) -> QComboBox:
    combo = QComboBox()
    combo.setObjectName(name)
    for value, text in values:
        combo.addItem(text, value)
    combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(6)
    return combo


def _number(text: str) -> Optional[float]:
    """A number typed by the user (a decimal comma is read as a point), or None when empty; ValueError otherwise."""
    text = text.strip().replace(",", ".")
    return float(text) if text else None


def shape_image(grid: np.ndarray, width: int = 96) -> QImage:
    """One reference mode shape as a small picture: blue and red are the two signs, white the nodal lines."""
    w = np.clip(np.asarray(grid, dtype=float), -1.0, 1.0)[::-1]  # y upwards
    rgb = np.empty(w.shape + (3,), dtype=np.uint8)
    fade = (255.0 * (1.0 - np.abs(w))).astype(np.uint8)
    rgb[..., 0] = np.where(w > 0, 255, fade)
    rgb[..., 1] = fade
    rgb[..., 2] = np.where(w < 0, 255, fade)
    rgb = np.ascontiguousarray(rgb)
    image = QImage(rgb.data, rgb.shape[1], rgb.shape[0], 3 * rgb.shape[1], QImage.Format.Format_RGB888).copy()
    return image


class PlateFrequencyPanel(QWidget):
    """The page's content. Everything is computed at once in the calling thread (a solve takes milliseconds)."""

    changed = Signal()

    def __init__(self, ask_folder: Optional[Callable[[], str]] = None):
        super().__init__()
        self._ask_folder = ask_folder or self._dialog_folder
        self.workspace = (None, None)  # the experimental preview read in the Workspace and the chosen set
        self.records: list = []
        self.made: Optional[dict] = None  # how the synthetic records were made
        self.source_text = SOURCE_NONE
        self.diagnostics: Optional[dict] = None
        self.result: Optional[dict] = None
        self.message_text = ""
        self.export_text = ""
        self.mode_edits: dict = {}
        self.role_combos: dict = {}
        self.tables: dict = {}
        self.shape_labels: list = []
        self._shapes: list = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        card, inner = _card(TITLE)
        self.badge = QLabel(NOT_RUN)
        self.badge.setObjectName("badge")
        inner.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignLeft)
        inner.addWidget(_label(INTRO, "hint"))
        inner.addWidget(_label(wb.SCIENTIFIC_STATUS, "warnings"))
        layout.addWidget(card)

        card, inner = _card("1. Plate")
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        self.fields: dict = {}
        for index, (key, text) in enumerate(PLATE_FIELDS):
            grid.addWidget(_label(text), 2 * (index // 3), index % 3)
            self.fields[key] = _edit(f"frequencyPlate_{key}")
            self.fields[key].textChanged.connect(self._edited)
            grid.addWidget(self.fields[key], 2 * (index // 3) + 1, index % 3)
        inner.addLayout(grid)
        row = QGridLayout()
        row.setHorizontalSpacing(10)
        self.edges = []
        for index, name in enumerate(pf.EDGE_NAMES):
            row.addWidget(_label(f"Edge {name}"), 2 * (index // 2), index % 2)
            combo = _combo([(k, f"{k} — {v}") for k, v in pf.EDGE_TEXT.items()], f"frequencyEdge{index}")
            combo.currentIndexChanged.connect(self._edited)
            self.edges.append(combo)
            row.addWidget(combo, 2 * (index // 2) + 1, index % 2)
        inner.addLayout(row)
        self.model = _combo([(k, MODEL_LABELS[k]) for k in pf.MODELS], "frequencyModel")
        self.model.currentIndexChanged.connect(self._model_changed)
        inner.addWidget(_label("Material model"))
        inner.addWidget(self.model)
        inner.addWidget(_label(PLATE_NOTE, "hint"))
        layout.addWidget(card)

        card, inner = _card("2. Measured frequencies and their declaration")
        self.source = _label(SOURCE_NONE, "hint")
        inner.addWidget(self.source)
        self.workspace_button = QPushButton("Use the Workspace records")
        self.workspace_button.setObjectName("frequencyUseWorkspace")
        self.workspace_button.clicked.connect(lambda: self.use_workspace())
        inner.addWidget(self.workspace_button, 0, Qt.AlignmentFlag.AlignLeft)
        inner.addWidget(_label("Synthetic observations (a demonstration, not an experiment)", "sectionTitle"))
        inner.addWidget(_label(SYNTHETIC_NOTE, "hint"))
        self.truth_grid = QGridLayout()
        self.truth_grid.setHorizontalSpacing(10)
        self.truth: dict = {name: _edit(f"frequencyTruth_{name}") for name in PARAMETER_LABELS}
        self.truth_labels = {name: _label(f"Declared {PARAMETER_LABELS[name]}") for name in PARAMETER_LABELS}
        for column, name in enumerate(PARAMETER_LABELS):
            self.truth_grid.addWidget(self.truth_labels[name], 0, column)
            self.truth_grid.addWidget(self.truth[name], 1, column)
        self.synthetic_count = _edit("frequencySyntheticCount", "8")
        self.synthetic_noise = _edit("frequencySyntheticNoise", "0")
        self.truth_grid.addWidget(_label("Modes"), 0, 3)
        self.truth_grid.addWidget(self.synthetic_count, 1, 3)
        self.truth_grid.addWidget(_label("Noise sd (ln f)"), 0, 4)
        self.truth_grid.addWidget(self.synthetic_noise, 1, 4)
        inner.addLayout(self.truth_grid)
        self.synthetic_button = QPushButton("Make synthetic observations")
        self.synthetic_button.setObjectName("frequencyMakeSynthetic")
        self.synthetic_button.clicked.connect(lambda: self.make_synthetic())
        inner.addWidget(self.synthetic_button, 0, Qt.AlignmentFlag.AlignLeft)
        inner.addWidget(_label(DECLARE_NOTE, "hint"))
        self.declared_fit_button = QPushButton(DECLARED_FIT)
        self.declared_fit_button.setObjectName("frequencyDeclaredFit")
        self.declared_fit_button.setToolTip(DECLARED_FIT_NOTE)
        self.declared_fit_button.clicked.connect(lambda: self.declared_to_fit())
        inner.addWidget(self.declared_fit_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.records_box = QWidget()
        self.records_grid = QGridLayout(self.records_box)
        self.records_grid.setContentsMargins(0, 0, 0, 0)
        self.records_grid.setHorizontalSpacing(10)
        inner.addWidget(self.records_box)
        layout.addWidget(card)

        card, inner = _card("3. Initial constants, bounds and σ")
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        self.start, self.lower, self.upper, self.start_labels = {}, {}, {}, {}
        for column, text in enumerate(("Constant", "Initial value", "Lower bound", "Upper bound")):
            grid.addWidget(_label(text, "sectionTitle"), 0, column)
        for index, name in enumerate(PARAMETER_LABELS, start=1):
            self.start_labels[name] = _label(PARAMETER_LABELS[name])
            grid.addWidget(self.start_labels[name], index, 0)
            for column, (store, tag) in enumerate(((self.start, "Start"), (self.lower, "Lower"),
                                                   (self.upper, "Upper")), start=1):
                store[name] = _edit(f"frequency{tag}_{name}")
                store[name].textChanged.connect(self._edited)
                grid.addWidget(store[name], index, column)
        inner.addLayout(grid)
        line = QHBoxLayout()
        sigma_label = QLabel("σ of ln f")
        line.addWidget(sigma_label, 0)
        self.sigma = _edit("frequencySigma")
        self.sigma.setText(f"{pf.SIGMA_DEFAULT:g}")
        self.sigma.textChanged.connect(self._edited)
        line.addWidget(self.sigma, 0)
        line.addWidget(_label(pf.SIGMA_PROVENANCE + ". " + BOUNDS_NOTE, "hint"), 1)
        inner.addLayout(line)
        buttons = QVBoxLayout()
        self.diagnose_button = QPushButton(DIAGNOSE)
        self.diagnose_button.setObjectName("frequencyDiagnose")
        self.diagnose_button.clicked.connect(lambda: self.run_diagnostics())
        self.estimate_button = QPushButton(ESTIMATE)
        self.estimate_button.setObjectName("primary")
        self.estimate_button.clicked.connect(lambda: self.run_estimate())
        self.export_button = QPushButton(EXPORT)
        self.export_button.setObjectName("frequencyExport")
        self.export_button.clicked.connect(lambda: self.export())
        for button in (self.diagnose_button, self.estimate_button, self.export_button):
            buttons.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
        inner.addLayout(buttons)
        self.message = _label("", "warnings")
        inner.addWidget(self.message)
        self.export_status = _label("", "hint")
        inner.addWidget(self.export_status)
        layout.addWidget(card)

        self.result_card, self.result_layout = _card("4. Result")
        layout.addWidget(self.result_card)
        self._model_changed()

    # ------------------------------------------------------------------------------------------ inputs

    def _dialog_folder(self) -> str:
        from services.report_directory import default_report_directory

        return QFileDialog.getExistingDirectory(self, "Choose the folder for the report",
                                                str(default_report_directory()))

    def set_inputs(self, fe_preview, fe_identity, experimental_preview, experimental_identity, set_index) -> None:
        """The files read in the Workspace (only the experimental one is used here). Records taken from a file that
        is no longer the one read are removed."""
        same = experimental_preview is self.workspace[0] and set_index == self.workspace[1]
        self.workspace = (experimental_preview, set_index)
        if not same and self.records and self.made is None:
            self._set_records([], None, "The experimental file or the modal set of the Workspace changed: the "
                                        "records were removed. " + SOURCE_NONE)
        self._refresh()

    def workspace_records(self) -> Optional[list]:
        try:
            return pf.records_from_preview(*self.workspace)
        except pf.StudyRefused:
            return None

    def use_workspace(self) -> bool:
        records = self.workspace_records()
        if records is None:
            self._say("Read an experimental file on the Workspace page and choose its modal set on the Analysis page.")
            return False
        chosen = self.workspace[0].sets[self.workspace[1]]
        fitted = sum(1 for r in records if r.fitted)
        self._set_records(records, None, f"MEASURED records of the Workspace file: {chosen.title}; {fitted} of "
                                         f"{len(records)} are curve-fitted modes. They are diagnosed; the estimate "
                                         "of a measured set is blocked.")
        return True

    def model_name(self) -> str:
        return self.model.currentData()

    def set_plate(self, **values) -> None:
        """Fill the plate form (tests and the demonstration): the PLATE_FIELDS keys, ``boundary`` and ``model``."""
        for key, value in values.items():
            if key == "boundary":
                for combo, letter in zip(self.edges, value):
                    combo.setCurrentIndex(combo.findData(letter))
            elif key == "model":
                self.model.setCurrentIndex(self.model.findData(value))
            else:
                self.fields[key].setText("" if value is None else f"{value:g}")
        self._edited()

    def set_constants(self, start: dict, lower: Optional[dict] = None, upper: Optional[dict] = None,
                      sigma: Optional[float] = None, truth: Optional[dict] = None) -> None:
        for store, values in ((self.start, start), (self.lower, lower), (self.upper, upper), (self.truth, truth)):
            for name, value in (values or {}).items():
                store[name].setText(f"{value:g}")
        if sigma is not None:
            self.sigma.setText(f"{sigma:g}")
        self._edited()

    def set_assignment(self, record: int, mode: Optional[int], role: str) -> None:
        self.mode_edits[record].setText("" if mode is None else str(mode))
        self.role_combos[record].setCurrentIndex(self.role_combos[record].findData(role))
        self._edited()

    def declared_to_fit(self) -> int:
        """FIT for the records whose mode the user typed and whose role is still UNASSIGNED; returns how many."""
        changed = 0
        for record in self.records:
            combo = self.role_combos[record.number]
            if record.fitted and self.mode_edits[record.number].text().strip() and combo.currentData() == pf.UNASSIGNED:
                combo.setCurrentIndex(combo.findData(pf.FIT))
                changed += 1
        return changed

    def plate(self) -> pf.Plate:
        """The plate as typed; a text that is not a number raises ValueError with the field's name."""
        values = {}
        for key, text in PLATE_FIELDS:
            try:
                values[key] = _number(self.fields[key].text())
            except ValueError:
                raise ValueError(f"{text}: {self.fields[key].text()!r} is not a number") from None
        return pf.Plate(boundary="".join(combo.currentData() for combo in self.edges), model=self.model_name(),
                        **values)

    def _constants(self, store: dict, what: str) -> dict:
        out = {}
        for name in pf.PARAMETERS[self.model_name()]:
            try:
                out[name] = _number(store[name].text())
            except ValueError:
                raise ValueError(f"{what} of {PARAMETER_LABELS[name]}: {store[name].text()!r} is not a number") from None
        return out

    def assignments(self) -> list:
        out = []
        for record in self.records:
            text = self.mode_edits[record.number].text().strip()
            role = self.role_combos[record.number].currentData()
            if not text and role == pf.UNASSIGNED:
                out.append(pf.Assignment(record.number))
                continue
            try:
                mode = int(text)
            except ValueError:
                mode = None  # refused by the service with its reason
            out.append(pf.Assignment(record.number, mode, role, "declared by the user on the page"))
        return out

    def _request(self) -> tuple:
        """(plate, start, bounds, assignments, sigma) as typed; ValueError names what is not a number."""
        plate = self.plate()
        start = self._constants(self.start, "initial value")
        missing = [PARAMETER_LABELS[n] for n, v in start.items() if v is None]
        if missing:
            raise ValueError("the initial value of " + ", ".join(missing) + " is missing (nothing is assumed)")
        lower, upper = self._constants(self.lower, "lower bound"), self._constants(self.upper, "upper bound")
        bounds = {n: (lower[n] if lower[n] is not None else start[n] / 5.0,
                      upper[n] if upper[n] is not None else start[n] * 5.0) for n in start}
        try:
            sigma = _number(self.sigma.text())
        except ValueError:
            raise ValueError(f"σ: {self.sigma.text()!r} is not a number") from None
        if sigma is None:
            raise ValueError("σ is missing")
        return plate, start, bounds, self.assignments(), sigma

    # ------------------------------------------------------------------------------------------ actions

    def make_synthetic(self) -> bool:
        try:
            plate = self.plate()
            truth = self._constants(self.truth, "declared value")
            if any(v is None for v in truth.values()):
                raise ValueError("declare the constants of the synthetic observations")
            count = int(self.synthetic_count.text().strip() or "8")
            noise = _number(self.synthetic_noise.text()) or 0.0
            records, made = pf.synthetic_records(plate, truth, count, noise_sd=noise)
        except (ValueError, pf.StudyRefused) as error:
            self._say(f"Synthetic observations were not made: {error}")
            return False
        self._set_records(records, made, f"{wb.SYNTHETIC_LABEL}: {len(records)} records of the reference at "
                          + ", ".join(f"{PARAMETER_LABELS[k]} = {v:g}" for k, v in truth.items())
                          + (f", noise {noise:g}" if noise else "") + ".")
        return True

    def run_diagnostics(self) -> bool:
        self.result = None
        self.export_text = ""
        try:
            plate, start, _bounds, assignments, sigma = self._request()
            self.diagnostics = pf.diagnose(plate, self.records, start, assignments, sigma)
            self._shapes = pf.reference_shapes(plate, start, len(self.diagnostics["reference"]["frequencies_hz"]))
            self.message_text = ""
        except (ValueError, pf.StudyRefused) as error:
            self.diagnostics = None
            self.message_text = "Diagnostics were not computed:\n" + "\n".join(
                f"• {r}" for r in getattr(error, "reasons", (str(error),)))
        self._refresh()
        return self.diagnostics is not None

    def run_estimate(self) -> bool:
        self.export_text = ""
        try:
            plate, start, bounds, assignments, sigma = self._request()
            self.result = pf.estimate(plate, self.records, start, bounds, assignments, sigma, made=self.made)
            self.diagnostics = pf.diagnose(plate, self.records, start, assignments, sigma)
            self._shapes = pf.reference_shapes(plate, start, len(self.diagnostics["reference"]["frequencies_hz"]))
            self.message_text = ""
        except (ValueError, pf.StudyRefused) as error:
            self.result = None
            self.message_text = "No estimate:\n" + "\n".join(f"• {r}" for r in getattr(error, "reasons", (str(error),)))
        self._refresh()
        return self.result is not None

    def export(self, folder: Optional[str] = None) -> bool:
        data = self.result or self.diagnostics
        if data is None:
            return False
        folder = folder if folder is not None else self._ask_folder()
        if not folder:
            return False
        try:
            written = pf.export_report(data, folder)
            self.export_text = "Report written:\n" + "\n".join(str(p) for p in written)
        except OSError as error:
            self.export_text = f"The report was not written ({error})."
        self._refresh()
        return True

    def busy(self) -> bool:
        return False

    def cancel(self) -> None:
        return None

    # ------------------------------------------------------------------------------------------ display

    def _say(self, text: str) -> None:
        self.message_text = text
        self._refresh()

    def _edited(self, *_args) -> None:
        """An edit removes the diagnostics and the result that were computed for the earlier inputs."""
        if self.diagnostics is not None or self.result is not None:
            self.diagnostics = self.result = None
            self.message_text = STALE
            self.export_text = ""
        self._refresh()

    def _model_changed(self, *_args) -> None:
        names = pf.PARAMETERS[self.model_name()]
        for name in PARAMETER_LABELS:
            shown = name in names
            for widget in (self.truth[name], self.truth_labels[name], self.start[name], self.lower[name],
                           self.upper[name], self.start_labels[name]):
                widget.setVisible(shown)
        if self.made is not None:  # synthetic observations belong to the model they were made with
            self._set_records([], None, "The material model changed: the synthetic observations were removed. "
                              + SOURCE_NONE)
        self._edited()

    def _set_records(self, records: list, made: Optional[dict], text: str) -> None:
        self.records, self.made, self.source_text = list(records), made, text
        self.diagnostics = self.result = None
        self.message_text = self.export_text = ""
        while self.records_grid.count():
            widget = self.records_grid.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.mode_edits, self.role_combos = {}, {}
        if self.records:
            for column, title in enumerate(("Record", "Measured (Hz)", "Reference mode", "Role", "Kind")):
                self.records_grid.addWidget(_label(title, "sectionTitle"), 0, column)
        for row, record in enumerate(self.records, start=1):
            self.records_grid.addWidget(_label(f"EXP{record.number}"), row, 0)
            self.records_grid.addWidget(_label(f"{record.hz:.4f}"), row, 1)
            edit = _edit(f"frequencyMode{record.number}", "not declared")
            edit.textChanged.connect(self._edited)
            combo = _combo([(r, r) for r in ROLE_COLUMN], f"frequencyRole{record.number}")
            combo.currentIndexChanged.connect(self._edited)
            usable = record.fitted
            edit.setEnabled(usable)
            combo.setEnabled(usable)
            self.mode_edits[record.number], self.role_combos[record.number] = edit, combo
            self.records_grid.addWidget(edit, row, 2)
            self.records_grid.addWidget(combo, row, 3)
            kind = record.label or ("curve-fitted record" if record.fitted else "not a fitted mode")
            self.records_grid.addWidget(_label(kind if usable else f"NOT A FITTED MODE — {kind}"), row, 4)
        self.records_grid.setColumnStretch(4, 1)
        self._refresh()

    def _clear_result(self) -> None:
        while self.result_layout.count() > 1:  # the card's title stays
            widget = self.result_layout.takeAt(1).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.tables, self.shape_labels = {}, []

    def _table(self, key, title, headers, rows, stretch, text_columns=()) -> None:
        self.result_layout.addWidget(_label(title, "sectionTitle"))
        if not rows:
            self.result_layout.addWidget(_label("None.", "hint"))
            return
        table = DiagnosticTable(headers, [[str(v) for v in row] for row in rows], stretch, (), text_columns)
        self.tables[key] = table
        self.result_layout.addWidget(table)

    def _show_shapes(self) -> None:
        self.result_layout.addWidget(_label("Reference mode shapes at the initial constants (x to the right, y "
                                            "upwards; red and blue are the two signs, white the nodal lines)",
                                            "sectionTitle"))
        box = QWidget()
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        plate = self.diagnostics["plate"]
        height = max(24, min(160, int(round(96 * plate["width_mm"] / plate["length_mm"]))))
        for index, (hz, shape) in enumerate(self._shapes):
            cell = QLabel()
            cell.setObjectName(f"frequencyShape{index + 1}")
            cell.setPixmap(QPixmap.fromImage(shape_image(shape)).scaled(
                96, height, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation))
            cell.setFrameShape(QFrame.Shape.Box)
            cell.setFixedSize(98, height + 2)
            caption = _label(f"FE{index + 1} · {hz:.2f} Hz")
            grid.addWidget(cell, 2 * (index // SHAPE_COLUMNS), index % SHAPE_COLUMNS)
            grid.addWidget(caption, 2 * (index // SHAPE_COLUMNS) + 1, index % SHAPE_COLUMNS)
            self.shape_labels.append(cell)
        grid.setColumnStretch(SHAPE_COLUMNS, 1)
        self.result_layout.addWidget(box)

    def _refresh(self) -> None:
        self.source.setText(self.source_text)
        self.workspace_button.setEnabled(self.workspace_records() is not None)
        self.message.setText(self.message_text)
        self.message.setVisible(bool(self.message_text))
        self.export_status.setText(self.export_text)
        self.export_status.setVisible(bool(self.export_text))
        data = self.result or self.diagnostics
        self.export_button.setEnabled(data is not None)
        self.estimate_button.setEnabled(bool(self.records))
        self.declared_fit_button.setEnabled(bool(self.records))
        if self.result is not None:
            self.badge.setText(f"{self.result['status']} — CANDIDATE")
            state = "chosen"
        elif self.diagnostics is not None:
            self.badge.setText("READY FOR AN ESTIMATE" if self.diagnostics["ready"] else "NO ESTIMATE POSSIBLE")
            state = "read" if self.diagnostics["ready"] else "blocked"
        else:
            self.badge.setText(NOT_RUN)
            state = "empty"
        self.badge.setProperty("state", state)
        self.badge.style().unpolish(self.badge)
        self.badge.style().polish(self.badge)
        self._clear_result()
        self.result_card.setVisible(data is not None)
        if data is not None:
            self._show(data)
        self.changed.emit()

    def _show(self, data: dict) -> None:
        add = self.result_layout.addWidget
        names = data["parameters"]
        if data.get("labels"):
            add(_label(" / ".join(data["labels"]), "warnings"))
        add(_label(f"{data['model']}. " + "; ".join(data["plate_notes"]) + ".", "hint"))
        if self.result is not None:
            rows = []
            for name, c in self.result["candidate"].items():
                recovery = (self.result.get("recovery") or {}).get(name)
                rows.append((PARAMETER_LABELS[name], f"{c['value_mpa']:.6g}", f"{c['value_mpa'] / 1000.0:.5g}",
                             f"× {c['ratio_to_initial']:.4f}",
                             f"{100.0 * c['sd_ln']:.3f}" if c["sd_ln"] is not None else "—",
                             (f"{recovery['truth_mpa']:.6g} ({recovery['error_percent']:+.4f} %)" if recovery
                              else "—"), "ON A BOUND — not an estimate" if c["at_bound"] else ""))
            self._table("candidate", "Numerical research candidate — NOT A MATERIAL PROPERTY",
                        ("Constant", "Candidate (MPa)", "(GPa)", "Of the initial value", "Conditional sd (%)",
                         "Synthetic truth (error)", "Note"), rows, 6, (0, 6))
            d, c = self.result["derived"], self.result["consistency"]
            add(_label(f"Derived bending stiffness: D11 = {d['D11_Nm']:.6g} N·m, D12 = {d['D12_Nm']:.6g} N·m, "
                       f"D66 = {d['D66_Nm']:.6g} N·m" + (f"; G = {d['G_mpa']:.6g} MPa" if "G_mpa" in d else "")
                       + f". {d['basis']}."))
            chi = c["reduced_chi_square"]
            add(_label(f"Residuals: {c['state']}; RMS of the FIT terms {c['rms_fit_percent']:.4f} %, largest "
                       f"{c['largest_residual_sigma']:.2f} σ" + (f", reduced χ² {chi:.3g}" if chi is not None else "")
                       + f". Bounded LM: {self.result['status']}, {self.result['evaluations']} solves of the reference, "
                       f"{len(self.result['rounds'])} round(s).",
                       "warnings" if c["state"].startswith("INCONSISTENT") else ""))
        if data.get("gate"):
            add(_label("No estimate is possible now:\n" + "\n".join(f"• {r}" for r in data["gate"]), "warnings"))
        rows = pf.term_rows(data)
        self._table("terms", "Declared frequencies: measured, initial, predicted, residual and sensitivity "
                    "s = ∂ ln f / ∂ ln p", rows[0], rows[1:], len(rows[0]) - 1, (0, 1, len(rows[0]) - 1))
        add(_label(f"Reference modes with no record declared: {data['missing_reference_modes'] or 'none'}. Records "
                   f"not assigned (kept, the user's choice): "
                   f"{', '.join(f'EXP{n}' for n in data['unassigned_records']) or 'none'}.", "hint"))
        ident = data.get("identifiability") or data.get("identifiability_initial")
        if ident:
            rows = [("Status", ident["status"]), ("Rank", f"{ident['rank']} of {len(names)}"),
                    ("Singular values", ", ".join(f"{v:.5g}" for v in ident["singular_values"])),
                    ("Condition number", "—" if ident["condition_number"] is None else f"{ident['condition_number']:.4g}")]
            rows += [(f"Conditional sd of ln {k}", f"{v:.5g}" + (" — above the 8 % fit limit" if
                      (ident["exceeds_sd_fit_limit"] or {}).get(k) else "")) for k, v in (ident["sd_ln"] or {}).items()]
            rows += [(f"cos({k})", f"{v:.4f}") for k, v in ident["pairwise_cosines"].items()]
            rows += [(f"Projection q of {k}", f"{v:.4f}") for k, v in ident["projections_q"].items()]
            self._table("identifiability", "Rank and identifiability of the FIT terms (" +
                        ("at the candidate" if data.get("identifiability") and self.result is not None
                         else "at the initial constants") + f"; {ident['note']})", ("Item", "Value"), rows, 1, (0, 1))
        sens = data.get("sensitivity") or data.get("sensitivity_initial")
        if sens and sens.get("check"):
            add(_label("Sensitivities: analytic eigenvalue derivatives of the reference; central-difference check "
                       f"{'consistent' if sens['check']['consistent'] else 'NOT consistent'} (worst relative "
                       f"difference {sens['check']['worst_relative_error']:.2e}).", "hint"))
        reference = data["reference"]
        difference = reference["difference_to_degree_minus_2_percent"]
        proximity = {row["exp"]: row for row in data["proximity"]}
        rows = [(f"EXP{r['number']}", f"{r['hz']:.4f}",
                 *((f"FE{proximity[r['number']]['nearest'][0]}", f"{proximity[r['number']]['nearest'][1]:.4f}",
                    f"{proximity[r['number']]['nearest'][2]:+.2f}") if proximity[r["number"]].get("nearest")
                   else ("—", "—", "—")), pf.PROXIMITY_ONLY) for r in data["records"]]
        self._table("proximity", "Every record and the nearest reference frequency at the initial constants — "
                    "frequency only, NOT a mode pair", ("Record", "Measured (Hz)", "Nearest reference",
                                                         "Reference (Hz)", "Difference (%)", "Status"), rows, 5, (0, 5))
        rows = [(f"FE{i}", f"{f:.4f}", "—" if difference is None else f"{difference[i - 1]:+.4f}")
                for i, f in enumerate(reference["frequencies_hz"], start=1)]
        self._table("reference", f"Reference frequencies at the initial constants ({reference['method']}, degree "
                    f"{reference['degree']}, {reference['rigid_body_modes']} rigid-body modes left out)",
                    ("Reference mode", "Frequency (Hz)", "Change from two fewer functions (%)"), rows, 2, (0,))
        groups = data["reference_close_groups"] + data["experimental_close_groups"]
        if groups:
            add(_label("Within 3 % of each other (a frequency cannot tell them apart): "
                       + "; ".join(" / ".join(g) for g in groups), "warnings"))
        self._show_shapes()
        if self.result is not None:
            add(_label("Limits:\n" + "\n".join(f"• {x}" for x in self.result["limits"]), "hint"))
        add(_label("Required for a physical material identification:\n"
                   + "\n".join(f"• {x}" for x in pf.PHYSICAL_REQUIREMENTS), "hint"))


__all__ = ["PlateFrequencyPanel", "TAB", "TITLE", "shape_image"]
