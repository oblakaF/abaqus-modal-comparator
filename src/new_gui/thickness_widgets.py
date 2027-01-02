"""ABM-PLATE-H-01: the thickness editor used by both windows. It shows the entries of ``panel.thickness`` and hands every change to
the page (``panel.thickness_edited``); what can be used is decided by the service."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from new_gui import thickness_model as tm
from new_gui.shape_panel import ScrollSafeCombo, _label
from new_gui.tuning_widgets import Picture
from services import thickness_distribution as td
from services import thickness_study as ts

PAGE_NAMES = {"title": "sectionTitle", "note": "hint", "warning": "warnings"}
PREVIEW_NAMES = {"title": "groupTitle", "note": "note", "warning": "warningText"}


def grid_of_facts(rows) -> QWidget:
    """Name and value pairs in two columns."""
    holder = QWidget()
    grid = QGridLayout(holder)
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(14)
    grid.setVerticalSpacing(2)
    grid.setColumnStretch(1, 1)
    for line, (name, value) in enumerate(rows):
        caption = QLabel(name)
        caption.setObjectName("muted")
        grid.addWidget(caption, line, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(_label(value), line, 1)
    return holder


class DrawnPicture(Picture):
    """A drawing made for the width it is shown at."""

    def __init__(self, name: str, height: int):
        super().__init__(name)
        self.draw: Optional[Callable] = None
        self.tall, self.drawn, self.data = height, None, b""

    def show_drawing(self, draw: Optional[Callable]) -> None:
        self.draw, self.drawn = draw, None
        self._render()

    def _render(self) -> None:
        width = max(self.width(), 560)
        if self.drawn == width:
            return
        self.drawn = width
        ratio = self.devicePixelRatioF()
        self.data = (self.draw(width, self.tall, ratio) if self.draw is not None else None) or b""
        pixmap = QPixmap()
        if self.data and pixmap.loadFromData(self.data, "PNG"):
            pixmap.setDevicePixelRatio(ratio)
            self.setPixmap(pixmap)
            self.setFixedHeight(self.tall)
            self.setVisible(True)
        else:
            self.clear()
            self.setVisible(False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self.draw is not None:
            QTimer.singleShot(0, self._render)


class ThicknessEditor(QWidget):
    def __init__(self, panel, names=PAGE_NAMES, prefix: str = "thickness", ask_open: Optional[Callable[[], str]] = None):
        super().__init__()
        self.panel, self.names, self.prefix = panel, names, prefix
        self.ask_open = ask_open or self._dialog_open
        self._filling = False
        self._shown = self._drawn = None
        self._imported = ""  # what the last import said
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        row = QHBoxLayout()
        row.addWidget(QLabel("Thickness in the model"))
        self.method = self._combo("Method", tm.METHODS, "Thickness used by the plate model")
        row.addWidget(self.method)
        row.addStretch(1)
        box.addLayout(row)
        self.method_note = _label("", names["note"])
        box.addWidget(self.method_note)
        self.saved = QPushButton("Use the thickness measurements of the shown result")
        self.saved.setObjectName(f"{prefix}UseSaved")
        self.saved.clicked.connect(lambda: (panel.use_saved_thickness(), self.refresh()))
        box.addWidget(self.saved, 0, Qt.AlignmentFlag.AlignLeft)
        self.measured = QWidget()
        box.addWidget(self.measured)
        box = QVBoxLayout(self.measured)
        box.setContentsMargins(0, 4, 0, 0)
        box.setSpacing(8)
        box.addWidget(_label("Measured points", names["title"]))
        box.addWidget(_label("x runs along the length from the origin corner, y along the width. The material axes stay along the plate "
                             "edges however the table lies.", names["note"]))
        row = QHBoxLayout()
        row.setSpacing(6)
        self.buttons = {}
        for key, text, tip, action in (
                ("Import", "Import CSV…", "Columns with units in the header: point_id, x_mm, y_mm, thickness_mm; optional edge, "
                                         "distance_mm, from_corner, repeat_id, sigma_mm, note", self.import_file),
                ("Paste", "Paste table", "A table with the same header, copied from a spreadsheet", self.paste),
                ("Template", "Perimeter template", "Empty rows for five points on each side; no value is filled in", self.template),
                ("Add", "Add row", "", self.add_row), ("Remove", "Delete rows", "Delete the selected rows", self.remove_rows),
                ("Clear", "Clear", "Delete every row", self.clear_rows)):
            button = QPushButton(text)
            button.setObjectName(f"{prefix}{key}")
            button.setToolTip(tip)
            button.clicked.connect(lambda _on=False, act=action: act())
            row.addWidget(button)
            self.buttons[key] = button
        row.addStretch(1)
        box.addLayout(row)
        self.table = QTableWidget(0, len(tm.COLUMNS))
        self.table.setObjectName(f"{prefix}Table")
        self.table.setAccessibleName("Measured thickness points")
        self.table.setHorizontalHeaderLabels([text for _key, text in tm.COLUMNS])
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setFixedHeight(190)
        self.table.cellChanged.connect(self._cell_changed)
        box.addWidget(self.table)
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(3, 1)
        self.basis = self._combo("Basis", tm.BASES, "Form of the thickness profile")
        self.corner = self._combo("Corner", tm.CORNERS, "Plate corner at the origin of the table")
        self.swapped = QCheckBox("x of the table runs along the width")
        self.swapped.setObjectName(f"{prefix}Swapped")
        self.confirmed = QCheckBox("I checked this position on the map")
        self.confirmed.setObjectName(f"{prefix}Confirmed")
        self.swapped.toggled.connect(lambda on: self._set("swapped", on))
        self.confirmed.toggled.connect(lambda on: self._set("confirmed", on))
        self.fields = {}
        for line, (caption, widgets) in enumerate((("Profile", (self.basis,)), ("Table origin at", (self.corner, self.swapped)),
                                                   ("", (self.confirmed,)))):
            grid.addWidget(QLabel(caption), line, 0)
            for place, widget in enumerate(widgets, start=1):
                grid.addWidget(widget, line, place)
        for line, (key, caption, hint) in enumerate((("source", "Measured with", "instrument, date (optional)"),
                                                     ("viewed_from", "Table written from", "which side of the plate faced you (optional)"),
                                                     ("weights_reason", "Weight by SD because", "leave empty to count all places alike")),
                                                    start=3):
            field = QLineEdit()
            field.setObjectName(f"{prefix}_{key}")
            field.setAccessibleName(caption)
            field.setPlaceholderText(hint)
            field.textChanged.connect(lambda text, k=key: self._set(k, text))
            grid.addWidget(QLabel(caption), line, 0)
            grid.addWidget(field, line, 1, 1, 3)
            self.fields[key] = field
        box.addLayout(grid)
        self.check = _label("", names["warning"])
        self.check.setObjectName(names["warning"])
        box.addWidget(self.check)
        self.recheck = QPushButton("The coordinates are right for this size")
        self.recheck.setObjectName(f"{prefix}Recheck")
        self.recheck.clicked.connect(self._recheck)
        box.addWidget(self.recheck, 0, Qt.AlignmentFlag.AlignLeft)
        self.equation = _label("", names["note"])
        box.addWidget(self.equation)
        self.picture = DrawnPicture(f"{prefix}Map", 300)
        box.addWidget(self.picture)
        self.facts_box = QHBoxLayout()
        self.facts_box.setSpacing(28)
        box.addLayout(self.facts_box)
        self.facts: list = []
        panel.changed.connect(self.refresh)
        self.refresh()

    def _combo(self, key: str, options, caption: str) -> QComboBox:
        combo = ScrollSafeCombo()
        combo.setObjectName(f"{self.prefix}{key}")
        combo.setAccessibleName(caption)
        for value, text in options:
            combo.addItem(text, value)
        combo.currentIndexChanged.connect(lambda _i, k=key.lower(), c=combo: self._set(k, c.currentData()))
        return combo

    # ------------------------------------------------------------------------------------------ entries

    def _set(self, key: str, value) -> None:
        entry = self.panel.thickness
        if self._filling or getattr(entry, key) == value:
            return
        setattr(entry, key, value)
        if key in ("corner", "swapped"):  # the statement was made about another position
            entry.confirmed = False
        self._tell()

    def _tell(self) -> None:
        self.panel.thickness_edited()
        self.refresh()

    def _cell_changed(self, line: int, column: int) -> None:
        if self._filling:
            return
        rows = self.panel.thickness.rows
        rows[line] = {**rows[line], tm.COLUMNS[column][0]: self.table.item(line, column).text()}
        rows[line].pop("row", None)
        self._imported = ""
        self._place_now()
        self._tell()

    def _place_now(self) -> None:
        size = self.panel.plate_size()
        self.panel.thickness.placed_for = size if None not in size else None

    def take_rows(self, rows, said: str = "") -> None:
        self.panel.thickness.rows = [dict(row) for row in rows]
        self._imported = said
        self._place_now()
        self._shown = None
        self._tell()

    def take_text(self, text: str) -> bool:
        """A CSV text or a pasted table; nothing is taken from one that is not clear."""
        rows, problems = td.read_table(text)
        length, width = self.panel.plate_size()
        if not problems and any(str(row.get("distance_mm", "")).strip() for row in rows):
            if None in (length, width):
                problems = ["Distances along a side need the length and the width of the plate: enter them first."]
            else:
                points, problems = td.points_of(rows, length, width)
                rows = [{**row, "x_mm": repr(p.x_mm), "y_mm": repr(p.y_mm), "distance_mm": "", "from_corner": ""}
                        for row, p in zip(rows, points)] if not problems else []
        if problems:
            self._imported = "Not imported. " + " ".join(problems[:6]) + (f" (+{len(problems) - 6} more)" if len(problems) > 6 else "")
            self.refresh()
            return False
        self.take_rows(rows)
        return True

    def import_file(self, path: Optional[str] = None) -> bool:
        path = path or self.ask_open()
        if not path:
            return False
        try:
            text = Path(path).read_text(encoding="utf-8-sig")
        except (OSError, UnicodeDecodeError) as error:
            self._imported = f"Not imported: the file cannot be read as UTF-8 text ({error})."
            self.refresh()
            return False
        return self.take_text(text)

    def _dialog_open(self) -> str:
        return QFileDialog.getOpenFileName(self, "Import thickness measurements", "", "Table (*.csv *.txt);;All files (*.*)")[0]

    def paste(self) -> bool:
        return self.take_text(QGuiApplication.clipboard().text())

    def template(self) -> None:
        self.take_rows([*[r for r in self.panel.thickness.rows if any(str(v).strip() for v in r.values())], *td.perimeter_template()])

    def add_row(self) -> None:
        self.take_rows([*self.panel.thickness.rows, {}])

    def remove_rows(self) -> None:
        gone = {index.row() for index in self.table.selectedIndexes()}
        self.take_rows([row for k, row in enumerate(self.panel.thickness.rows) if k not in gone])

    def clear_rows(self) -> None:
        self.take_rows([])

    def _recheck(self) -> None:
        self._place_now()
        self._tell()

    # ------------------------------------------------------------------------------------------ what is shown

    def refresh(self) -> None:
        entry, free = self.panel.thickness, not self.panel.busy_with_result()
        self._filling = True
        try:
            for combo, value in ((self.method, entry.method), (self.basis, entry.basis), (self.corner, entry.corner)):
                combo.setCurrentIndex(max(combo.findData(value), 0))
            self.swapped.setChecked(entry.swapped)
            self.confirmed.setChecked(entry.confirmed)
            for key, field in self.fields.items():
                if field.text() != getattr(entry, key):
                    field.setText(getattr(entry, key))
            content = [tuple(str(row.get(key, "") or "") for key, _text in tm.COLUMNS) for row in entry.rows]
            if content != self._shown:
                self._shown = content
                self.table.setRowCount(len(content))
                for line, cells in enumerate(content):
                    for column, text in enumerate(cells):
                        item = self.table.item(line, column)
                        if item is None:
                            self.table.setItem(line, column, QTableWidgetItem(text))
                        elif item.text() != text:
                            item.setText(text)
        finally:
            self._filling = False
        self.method_note.setText(tm.METHOD_TEXT[entry.method])
        self.measured.setVisible(entry.method != ts.UNIFORM or bool(entry.rows))
        self.confirmed.setVisible(entry.corner != "00" or entry.swapped)
        shown = self.panel.result_profile()
        self.saved.setVisible(shown is not None and entry.profile(shown.length_mm, shown.width_mm)[0] != shown)
        for widget in (self.method, self.measured, self.saved):
            widget.setEnabled(free)
        if self.measured.isHidden():
            return
        size = self.panel.plate_size()
        thickness = self.panel.plate_thickness()
        key = (entry.signature(), entry.placed_for, size, thickness, self._imported)
        if key == self._drawn:
            return
        self._drawn = key
        profile, problems = entry.profile(*size)
        self.recheck.setVisible(problems == [tm.DIMENSIONS_CHANGED])
        facts = td.evaluate(profile, thickness) if profile is not None else None
        said = ([self._imported] if self._imported else []) + (facts["problems"] if facts else problems)
        notes = facts["notes"] if facts else []
        shown = said[:5] + ([f"(+{len(said) - 5} more)"] if len(said) > 5 else []) + notes
        self.check.setText("\n".join(shown))
        self.check.setVisible(bool(shown))
        fitted = facts is not None and facts["fit"] is not None and facts["fit"]["terms"] is not None
        self.equation.setText(tm.terms_text(facts["fit"]["terms"]) if fitted else "")
        self.equation.setVisible(fitted)
        self.picture.show_drawing((lambda w, h, s, p=profile, f=facts: tm.profile_picture(p, f, w, h, s)) if fitted else None)
        for old in self.facts:
            old.hide()
            old.setParent(None)
            old.deleteLater()
        self.facts = []
        if facts is not None and facts["statistics"] is not None:
            physical = None
            if facts["terms"] is not None and self.panel.plate_mass() is not None:
                physical = td.physical_of(*size, self.panel.plate_mass(), facts["terms"])
            for rows in (tm.statistics_rows(facts["statistics"]), tm.fit_rows(facts, physical)):
                part = grid_of_facts(rows)
                self.facts_box.addWidget(part, 1, Qt.AlignmentFlag.AlignTop)
                self.facts.append(part)


__all__ = ["DrawnPicture", "PAGE_NAMES", "PREVIEW_NAMES", "ThicknessEditor", "grid_of_facts"]
