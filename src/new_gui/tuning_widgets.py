"""WINDOWS-PREVIEW-02: presentation widgets of the Research Tuning page. Layout only: nothing here computes, pairs or
chooses anything. An entry grid writes the same text the page's text entry holds, and that text stays what is read."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics
from PySide6.QtWidgets import (QComboBox, QFrame, QGridLayout, QLabel, QLineEdit, QPushButton, QSizePolicy, QToolButton,
                               QVBoxLayout, QWidget)

from new_gui.shape_panel import _label

SHOW, HIDE = "Show details", "Hide details"
NOT_SET = "—"
MODES = 12  # bending modes offered by the assignment grid (a higher one is written in the text entry)


class Details(QWidget):
    """An explanation behind a toggle, collapsed until the user asks. It answers ``text`` and ``setText`` like the label
    it replaces; the same words are the toggle's tooltip, so they are one hover away."""

    def __init__(self, text: str = "", show: str = SHOW, hide: str = HIDE):
        super().__init__()
        self._show, self._hide = show, hide
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.toggle = QPushButton(show)
        self.toggle.setObjectName("detailsToggle")
        self.toggle.setCheckable(True)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.toggle.toggled.connect(self._toggled)
        layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.body = _label("", "hint")
        self.body.setVisible(False)
        layout.addWidget(self.body)
        self.setText(text)

    def _toggled(self, shown: bool) -> None:
        self.toggle.setText(self._hide if shown else self._show)
        self.body.setVisible(shown)

    def text(self) -> str:
        return self.body.text()

    def setText(self, text: str) -> None:
        self.body.setText(text)
        self.toggle.setToolTip(text)
        self.toggle.setVisible(bool(text))

    def expand(self, shown: bool = True) -> None:
        self.toggle.setChecked(shown)


class Fold(QWidget):
    """A titled part that opens and closes with its own button (Space or a click). Closed, its content stays alive."""

    def __init__(self, title: str, expanded: bool = False, name: str = ""):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.toggle = QToolButton()
        self.toggle.setObjectName("sectionToggle")
        self.toggle.setText(title)
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)  # a long title never widens the page
        self.toggle.setMinimumWidth(1)
        self.toggle.setAccessibleName(name or title)
        layout.addWidget(self.toggle)
        self.body = QWidget()
        self.inner = QVBoxLayout(self.body)
        self.inner.setContentsMargins(18, 0, 0, 6)
        self.inner.setSpacing(8)
        layout.addWidget(self.body)
        self.toggle.toggled.connect(self._toggled)
        self.toggle.setChecked(expanded)
        self._toggled(expanded)

    def _toggled(self, opened: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
        self.body.setVisible(opened)

    def expand(self, opened: bool = True) -> None:
        self.toggle.setChecked(opened)


class _Combo(QComboBox):
    """A drop-down that the mouse wheel does not change while the page is scrolled over it."""

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()


def _head(grid: QGridLayout, headers) -> None:
    for column, (text, width, share) in enumerate(headers):
        caption = _label(text, "gridHead")
        grid.addWidget(caption, 0, column)
        grid.setColumnMinimumWidth(column, width)
        grid.setColumnStretch(column, share)


def _clear(grid: QGridLayout) -> None:
    while grid.count():
        widget = grid.takeAt(0).widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


class AssignmentGrid(QFrame):
    """The beam's records, one row each: its bending mode and its role, both left unset until the user sets them. It
    writes the assignments text (record:mode:role) and reads it back; it assigns nothing itself."""

    edited = Signal(str)
    ROLES = ("FIT", "HOLDOUT", "EXCLUDED")

    def __init__(self):
        super().__init__()
        self.setObjectName("entryGrid")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(10, 8, 10, 8)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(4)
        self.rows: dict = {}
        self._quiet = False

    def set_records(self, records) -> None:
        _clear(self.grid)
        self.rows = {}
        _head(self.grid, (("Record", 60, 0), ("Frequency (Hz)", 110, 0), ("Bending mode", 110, 0), ("Role", 130, 0), ("", 1, 1)))
        for line, (record, hz) in enumerate(records, start=1):
            self.grid.addWidget(QLabel(str(record)), line, 0)
            self.grid.addWidget(QLabel(f"{hz:.4f}"), line, 1)
            mode, role = _Combo(), _Combo()
            mode.setObjectName(f"beamAssignMode_{record}")
            mode.setAccessibleName(f"Record {record}: bending mode")
            mode.addItem(NOT_SET, None)
            for number in range(1, MODES + 1):
                mode.addItem(str(number), number)
            role.setObjectName(f"beamAssignRole_{record}")
            role.setAccessibleName(f"Record {record}: role")
            role.addItem(NOT_SET, "")
            for name in self.ROLES:
                role.addItem(name, name)
            role.setToolTip("FIT: used for the estimate. HOLDOUT: predicted only. EXCLUDED: not used.")
            for combo in (mode, role):
                combo.currentIndexChanged.connect(lambda _i: self._changed())
            self.grid.addWidget(mode, line, 2)
            self.grid.addWidget(role, line, 3)
            self.rows[int(record)] = (mode, role)

    def text(self) -> str:
        parts = []
        for record, (mode, role) in self.rows.items():
            name, number = role.currentData(), mode.currentData()
            if name == "EXCLUDED":
                parts.append(f"{record}:EXCLUDED")
            elif name:
                parts.append(f"{record}:{number if number else '?'}:{name}")
            elif number:
                parts.append(f"{record}:{number}:?")
        return ", ".join(parts)

    def set_text(self, text: str) -> None:
        """Show what the text says, as far as a row can show it. The text itself is not changed."""
        found = {}
        for part in str(text).replace(";", ",").split(","):
            pieces = [piece.strip() for piece in part.split(":")]
            if pieces and pieces[0].isdigit():
                found[int(pieces[0])] = pieces[1:]
        self._quiet = True
        for record, (mode, role) in self.rows.items():
            pieces = found.get(record, [])
            name = pieces[-1].upper() if pieces else ""
            number = int(pieces[0]) if len(pieces) == 2 and pieces[0].isdigit() else None
            mode.setCurrentIndex(max(0, mode.findData(number)) if number else 0)
            role.setCurrentIndex(max(0, role.findData(name)) if name in self.ROLES else 0)
            mode.setEnabled(name != "EXCLUDED")
        self._quiet = False

    def _changed(self) -> None:
        if self._quiet:
            return
        for mode, role in self.rows.values():
            mode.setEnabled(role.currentData() != "EXCLUDED")
        self.edited.emit(self.text())


class PointGrid(QFrame):
    """The measured points, one row each: the distance from the clamp and the direction of the hit, both left empty until
    the user gives them. It writes the positions and directions texts and reads them back."""

    edited = Signal(str, str)

    def __init__(self):
        super().__init__()
        self.setObjectName("entryGrid")
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(10, 8, 10, 8)
        self.grid.setHorizontalSpacing(14)
        self.grid.setVerticalSpacing(4)
        self.rows: dict = {}
        self._quiet = False

    def set_points(self, points) -> None:
        """``points``: ((point id, "file coordinate text"), ...)."""
        _clear(self.grid)
        self.rows = {}
        _head(self.grid, (("Point", 60, 0), ("File coordinate", 130, 0), ("Distance from clamp (mm)", 150, 0),
                          ("Direction", 80, 0), ("", 1, 1)))
        for line, (point, where) in enumerate(points, start=1):
            self.grid.addWidget(QLabel(str(point)), line, 0)
            self.grid.addWidget(QLabel(where), line, 1)
            distance, sign = QLineEdit(), _Combo()
            distance.setObjectName(f"beamPointDistance_{point}")
            distance.setAccessibleName(f"Point {point}: distance from the clamp in mm")
            distance.setPlaceholderText("not given")
            distance.setMaximumWidth(150)
            distance.textEdited.connect(lambda _t: self._changed())
            sign.setObjectName(f"beamPointDirection_{point}")
            sign.setAccessibleName(f"Point {point}: direction")
            for caption, value in ((NOT_SET, ""), ("+", "+"), ("−", "-")):
                sign.addItem(caption, value)
            sign.currentIndexChanged.connect(lambda _i: self._changed())
            self.grid.addWidget(distance, line, 2)
            self.grid.addWidget(sign, line, 3)
            self.rows[str(point)] = (distance, sign)

    def texts(self) -> tuple:
        positions = ", ".join(f"{point}:{field.text().strip()}" for point, (field, _s) in self.rows.items()
                              if field.text().strip())
        signs = ", ".join(f"{point}:{sign.currentData()}" for point, (_f, sign) in self.rows.items() if sign.currentData())
        return positions, signs

    def set_texts(self, positions: str, signs: str) -> None:
        def pairs(text: str) -> dict:
            out = {}
            for part in str(text).replace(";", ",").split(","):
                pieces = [piece.strip() for piece in part.split(":")]
                if len(pieces) == 2 and pieces[0]:
                    out[pieces[0]] = pieces[1]
            return out

        where, how = pairs(positions), pairs(signs)
        self._quiet = True
        for point, (field, sign) in self.rows.items():
            if field.text().strip() != where.get(point, ""):
                field.setText(where.get(point, ""))
            value = how.get(point, "")
            sign.setCurrentIndex(max(0, sign.findData("-" if value.startswith("-") else "+" if value else "")))
        self._quiet = False

    def _changed(self) -> None:
        if not self._quiet:
            self.edited.emit(*self.texts())


class Tile(QFrame):
    """One number of a result: what it is, its value with the unit, and its category. A category that is not a plain
    estimate is shown in the warning colour, on the tile itself."""

    WIDTH = 200  # three tiles side by side in a 900 px window

    def __init__(self, caption: str, value: str, note: str = "", state: str = ""):
        super().__init__()
        self.setObjectName("tile")
        self.setProperty("state", state)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(2)
        self.caption, self.value, self.note = QLabel(caption), QLabel(value), QLabel(note)
        self.value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inside = self.WIDTH - 26
        # every line of a tile is shown in full: the text wraps inside a fixed width, and its height is measured with
        # the font the theme gives it (a category is never cut short)
        for label, name, points, weight in ((self.caption, "tileCaption", 9, QFont.Weight.Normal),
                                            (self.value, "tileValue", 12, QFont.Weight.DemiBold),
                                            (self.note, "tileNote", 8, QFont.Weight.Normal)):
            label.setObjectName(name)
            label.setWordWrap(True)
            font = QFont(label.font())
            font.setPointSize(points)
            font.setWeight(weight)
            height = QFontMetrics(font).boundingRect(0, 0, inside, 10000, int(Qt.TextFlag.TextWordWrap), label.text()).height()
            label.setFixedSize(inside, height + 4)
            layout.addWidget(label)
        self.note.setVisible(bool(note))
        self.setFixedWidth(self.WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(f"{caption}: {value}" + (f" ({note})" if note else ""))


__all__ = ["AssignmentGrid", "Details", "Fold", "PointGrid", "Tile"]
