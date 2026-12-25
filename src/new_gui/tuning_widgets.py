"""WINDOWS-PREVIEW-02: presentation widgets of the Research Tuning page. Layout only: nothing here computes, pairs or
chooses anything. An entry grid writes the same text the page's text entry holds, and that text stays what is read."""

from __future__ import annotations

import html
import re

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QPushButton, QSizePolicy, QStyle, QStyleOptionButton, QStylePainter,
                               QTabBar, QToolButton, QVBoxLayout, QWidget)

from new_gui.shape_panel import _label

SHOW, HIDE = "Show details", "Hide details"
NOT_SET = "—"
MODES = 12  # bending modes offered by the assignment grid (a higher one is written in the text entry)


class Button(QPushButton):
    """WINDOWS-PREVIEW-03-F1: a button whose caption never widens the page. With room it is the plain button; where the
    page is narrower than the caption (a narrow window, a wide font) the caption ends in an ellipsis and is whole in the
    tooltip. ``text()`` is always the whole caption."""

    LEAST = 96  # a button is never narrower than this, or than its caption if that is shorter

    def __init__(self, *args):
        super().__init__(*args)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, self.sizePolicy().verticalPolicy())
        self._own_tip = False

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        return QSize(min(hint.width(), self.LEAST), hint.height())

    def _missing(self) -> int:
        return super().sizeHint().width() - self.width()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        cut = self._missing() > 0
        if cut and (self._own_tip or not self.toolTip()):
            self.setToolTip(self.text())
            self._own_tip = True
        elif not cut and self._own_tip:
            self.setToolTip("")
            self._own_tip = False

    def shown_text(self) -> str:
        """The caption as it is drawn at the present width."""
        missing = self._missing()
        if missing <= 0:
            return self.text()
        metrics = self.fontMetrics()
        return metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight,
                                  max(0, metrics.horizontalAdvance(self.text()) - missing))

    def paintEvent(self, event) -> None:  # noqa: N802
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = self.shown_text()
        QStylePainter(self).drawControl(QStyle.ControlElement.CE_PushButton, option)


class WrapCheck(QCheckBox):
    """WINDOWS-PREVIEW-03-F1: a check box whose statement continues on the next line instead of widening the page. It
    is the check box it replaces in every other respect: the same text, state, signals and name; a press anywhere on
    the box or its words toggles it."""

    LEAST = 160  # the words wrap down to this width

    def __init__(self, text: str = ""):
        super().__init__(text)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _parts(self) -> tuple:
        """(option, indicator size, left edge of the words)"""
        option = QStyleOptionButton()
        self.initStyleOption(option)
        style = self.style()
        box = style.subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self).size()
        gap = style.pixelMetric(QStyle.PixelMetric.PM_CheckBoxLabelSpacing, option, self)
        return option, box, box.width() + max(gap, 6)

    FLAGS = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap)

    def _words(self, width: int, left: int) -> QRect:
        return self.fontMetrics().boundingRect(0, 0, max(1, width - left), 100000, self.FLAGS, self.text())

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        _option, box, left = self._parts()
        return max(box.height(), self._words(width, left).height()) + 4

    def sizeHint(self) -> QSize:  # noqa: N802
        _option, box, left = self._parts()
        words = self._words(100000, left)
        return QSize(left + words.width() + 4, max(box.height(), words.height()) + 4)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        hint = self.sizeHint()
        return QSize(min(hint.width(), self.LEAST), hint.height())

    def hitButton(self, pos) -> bool:  # noqa: N802
        return self.rect().contains(pos)

    def lines(self) -> int:
        """How many lines the statement takes at the present width."""
        _option, _box, left = self._parts()
        return max(1, round(self._words(self.width(), left).height() / max(1, self.fontMetrics().lineSpacing())))

    def paintEvent(self, event) -> None:  # noqa: N802
        option, box, left = self._parts()
        painter = QStylePainter(self)
        line = max(box.height(), self.fontMetrics().lineSpacing())
        option.rect = QRect(0, 2 + (line - box.height()) // 2, box.width(), box.height())
        painter.drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorCheckBox, option)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(QRect(left, 2, max(1, self.width() - left), max(1, self.height() - 2)), self.FLAGS, self.text())


class Details(QWidget):
    """An explanation behind a toggle, collapsed until the user asks. It answers ``text`` and ``setText`` like the label
    it replaces; the same words are the toggle's tooltip, so they are one hover away."""

    def __init__(self, text: str = "", show: str = SHOW, hide: str = HIDE):
        super().__init__()
        self._show, self._hide = show, hide
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.toggle = Button(show)  # a long caption never widens the page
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
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(4)
        self.rows: dict = {}
        self._quiet = False

    def set_records(self, records) -> None:
        _clear(self.grid)
        self.rows = {}
        _head(self.grid, (("Record", 40, 0), ("Frequency (Hz)", 90, 0), ("Bending mode", 90, 0), ("Role", 100, 0), ("", 1, 1)))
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
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(4)
        self.rows: dict = {}
        self._quiet = False

    def set_points(self, points) -> None:
        """``points``: ((point id, "file coordinate text"), ...)."""
        _clear(self.grid)
        self.rows = {}
        _head(self.grid, (("Point", 40, 0), ("File coordinate", 100, 0), ("Distance from clamp (mm)", 110, 0),
                          ("Direction", 60, 0), ("", 1, 1)))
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


class StatusLine(QLabel):
    """The status of a result in words. ``text()`` is the whole statement exactly as it was set (headline, explanation,
    "Reasons: ...", " | ", the machine-readable codes): nothing of it is dropped or reworded, and it is the accessible
    name of the line.

    MANUAL-USER-UX-01: the line draws the verdict only: the headline in bold and its explanation, which holds every
    limitation of the verdict. The reasons and the status codes are ``detail()``, shown word for word in the result's
    expandable "why this verdict" part (``detail_label``, when the page gives one)."""

    CODES = "Status codes: "
    REASONS = " Reasons: "

    def __init__(self, name: str = ""):
        super().__init__()
        if name:
            self.setObjectName(name)
        self._plain = ""
        self.detail_label: QLabel | None = None
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)  # long text never widens the page
        self.setMinimumWidth(0)

    def text(self) -> str:
        return self._plain

    def setText(self, text: str) -> None:  # noqa: N802
        self._plain = str(text)
        super().setText(self.drawn(self._plain))
        self.setAccessibleName(self._plain)
        if self.detail_label is not None:
            self.detail_label.setText(self.detail())

    @classmethod
    def parts(cls, text: str) -> tuple:
        """(headline, explanation, reasons, codes) of a statement; joined as written they give the statement again."""
        words, _bar, codes = text.partition(" | ")
        verdict, said, reasons = words.partition(cls.REASONS)
        headline, dash, explanation = verdict.partition(" — ")
        return headline, (dash + explanation) if dash else "", (cls.REASONS.strip() + " " + reasons) if said else "", codes

    @classmethod
    def drawn(cls, text: str) -> str:
        """The rich text of the verdict: the headline in bold and its explanation, in the words of ``text``."""
        headline, explanation, _reasons, _codes = cls.parts(text)
        return f"<b>{html.escape(headline)}</b>{html.escape(explanation)}"

    def detail(self) -> str:
        """The reasons and the codes of the statement shown, word for word ("" when it has neither)."""
        _headline, _explanation, reasons, codes = self.parts(self._plain)
        return "\n".join(part for part in (reasons, (self.CODES + codes) if codes else "") if part)


class Picture(QLabel):
    """WINDOWS-PREVIEW-03: a drawing that is never cut. A picture wider than the place it has (the window was made
    narrower after it was drawn) is shown smaller, whole and in proportion; the drawing itself is not made again."""

    def __init__(self, name: str = ""):
        super().__init__()
        if name:
            self.setObjectName(name)
        self._source: QPixmap | None = None
        self._height: int | None = None
        self._fitting = False
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumSize(1, 1)

    def setPixmap(self, pixmap) -> None:  # noqa: N802
        self._source = QPixmap(pixmap)
        self._fit()

    def clear(self) -> None:
        self._source = None
        super().clear()

    def setFixedHeight(self, height: int) -> None:  # noqa: N802
        self._height = int(height)
        self._fit()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()

    def shown_width(self) -> float:
        """The width the picture is shown at, in the units of the page (0 without a picture)."""
        pixmap = self.pixmap()
        return 0.0 if pixmap is None or pixmap.isNull() else pixmap.width() / pixmap.devicePixelRatio()

    def _fit(self) -> None:
        if self._fitting:
            return
        self._fitting = True
        try:
            source = self._source
            if source is None or source.isNull():
                if self._height is not None:
                    super().setFixedHeight(self._height)
                return
            ratio = source.devicePixelRatio()
            wide, high = source.width() / ratio, source.height() / ratio
            room = self.width()
            if room > 1 and wide > room + 1:
                shown = source.scaledToWidth(max(1, int(room * ratio)), Qt.TransformationMode.SmoothTransformation)
                shown.setDevicePixelRatio(ratio)
                height = shown.height() / ratio
            else:
                shown, height = source, (self._height if self._height is not None else high)
            super().setPixmap(shown)
            super().setFixedHeight(max(1, int(round(height))))
        finally:
            self._fitting = False


def level_tiles(tiles) -> None:
    """WINDOWS-PREVIEW-03: the tiles of one result are as high as the highest of them, so that their rows are even."""
    tiles = [tile for tile in tiles if tile is not None]
    if tiles:
        height = max(tile.sizeHint().height() for tile in tiles)
        for tile in tiles:
            tile.setFixedHeight(height)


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
        layout.addStretch(1)  # in a row of tiles made equally high the words stay at the top
        self.note.setVisible(bool(note))
        self.setFixedWidth(self.WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(f"{caption}: {value}" + (f" ({note})" if note else ""))


SUMMARY_PREFIXES = ("Modal file:", "Beam:", "Plate:", "Fixed inputs:", "Source of these values:", "FE model:", "INP:",
                    "Solver:", "Points:")  # the lines a confirmation summary shows, as the statement words them
RECORD_LINE = re.compile(r"^\s+record\s+\d+\s+\([^)]*\):\s+(FIT|HOLDOUT|EXCLUDED)\b")
SHOW_ALL, HIDE_ALL = "Show every input and assumption", "Hide the full statement"


def confirmation_summary(text: str) -> tuple:
    """MANUAL-USER-UX-01: (question, summary lines, closing statement) of a confirmation text. Every line shown is a line
    of ``text`` as written, except one count of the records by role; nothing is reworded. The whole text stays in the
    dialog's details."""
    lines = text.splitlines()
    question = next((line for line in lines if line.strip()), "")
    summary = [line for line in lines if line.startswith(SUMMARY_PREFIXES)]
    roles = [match.group(1) for match in (RECORD_LINE.match(line) for line in lines) if match]
    if roles:
        count = ", ".join(f"{roles.count(role)} {role}" for role in ("FIT", "HOLDOUT", "EXCLUDED") if role in roles)
        summary.append(f"Records: {count} (each record with its rank and role is in the full statement).")
    summary += [line for line in lines if line.startswith(("Lowest measured record", "Shapes:"))]
    paragraphs = [block.strip() for block in text.split("\n\n") if block.strip()]
    closing = paragraphs[-1] if len(paragraphs) > 1 else ""
    return question, tuple(summary), closing


class ConfirmDialog(QDialog):
    """MANUAL-USER-UX-01: a confirmation that fits the screen. The question, the main inputs and the closing statement
    are in view; the whole statement, word for word, is one press away and can be read before answering. No is the
    default answer: nothing starts unless the person presses Yes."""

    def __init__(self, title: str, text: str, parent=None):
        super().__init__(parent)
        self.setObjectName("tuningConfirm")
        self.setWindowTitle(title)
        self.text = text
        question, summary, closing = confirmation_summary(text)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)
        self.question = _label(question, "sectionTitle")
        self.question.setObjectName("tuningConfirmQuestion")
        layout.addWidget(self.question)
        self.summary = _label("\n".join(summary), "")
        self.summary.setObjectName("tuningConfirmSummary")
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.summary.setVisible(bool(summary))
        layout.addWidget(self.summary)
        self.closing = _label(closing, "warnings")
        self.closing.setObjectName("tuningConfirmClosing")
        self.closing.setVisible(bool(closing))
        layout.addWidget(self.closing)
        self.toggle = QPushButton(SHOW_ALL)
        self.toggle.setObjectName("detailsToggle")
        self.toggle.setCheckable(True)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignLeft)
        self.details = QPlainTextEdit(text)
        self.details.setObjectName("tuningConfirmText")
        self.details.setReadOnly(True)
        self.details.setVisible(False)
        layout.addWidget(self.details, 1)
        self.toggle.toggled.connect(self._toggled)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No)
        self.yes = self.buttons.button(QDialogButtonBox.StandardButton.Yes)
        self.no = self.buttons.button(QDialogButtonBox.StandardButton.No)
        self.yes.setAutoDefault(False)
        self.no.setDefault(True)
        self.no.setFocus()
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self._fit(False)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.yes.setDefault(False)  # the button box makes Yes the default as it is shown: No stays the default answer
        self.no.setDefault(True)
        self.no.setFocus()

    def _toggled(self, shown: bool) -> None:
        self.toggle.setText(HIDE_ALL if shown else SHOW_ALL)
        self.details.setVisible(shown)
        self._fit(shown)

    def _fit(self, full: bool) -> None:
        screen = self.screen()
        free = screen.availableGeometry() if screen is not None else None
        width = min(640, int(free.width() * 0.9)) if free is not None else 640
        self.setMinimumWidth(min(420, width))
        if full:
            height = min(620, int(free.height() * 0.85)) if free is not None else 620
        else:  # as high as the question, the summary and the buttons need at this width
            height = self.layout().totalHeightForWidth(width)
        self.resize(width, height)


class PageTabs(QWidget):
    """WORKSPACE-UX-02: a row of tabs over pages, of which only the chosen one is shown.

    Unlike a tab widget, the pages that are not chosen are hidden, so the page in view sets the height (a long page is
    not kept for a short one, and a page that scrolls scrolls only as far as its own end). Nothing on a page is cleared
    or changed by choosing another tab. It answers ``addTab``, ``count``, ``currentIndex``, ``setCurrentIndex``,
    ``setCurrentWidget``, ``currentWidget``, ``widget``, ``indexOf``, ``tabText`` and ``currentChanged``."""

    currentChanged = Signal(int)

    def __init__(self, name: str = ""):
        super().__init__()
        if name:
            self.setObjectName(name)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.bar = QTabBar()
        self.bar.setObjectName(f"{name}Bar" if name else "pageTabsBar")
        self.bar.setDocumentMode(True)
        self.bar.setExpanding(False)
        self.bar.setDrawBase(True)
        self.bar.setUsesScrollButtons(True)  # a narrow window: arrows, never a wider page
        self.bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.bar)
        self.pages: list = []
        self.bar.currentChanged.connect(self._chosen)

    def tabBar(self) -> QTabBar:
        return self.bar

    def addTab(self, page: QWidget, text: str) -> int:
        self.pages.append(page)
        self.layout().addWidget(page)
        page.setVisible(not self.pages[:-1])  # the first page is shown until another is chosen
        index = self.bar.addTab(text)
        self.bar.setTabToolTip(index, text)
        return index

    def _chosen(self, index: int) -> None:
        for number, page in enumerate(self.pages):
            page.setVisible(number == index)
        self.currentChanged.emit(index)

    def count(self) -> int:
        return len(self.pages)

    def currentIndex(self) -> int:
        return self.bar.currentIndex()

    def setCurrentIndex(self, index: int) -> None:
        if 0 <= index < len(self.pages):
            self.bar.setCurrentIndex(index)

    def currentWidget(self):
        index = self.currentIndex()
        return self.pages[index] if 0 <= index < len(self.pages) else None

    def setCurrentWidget(self, page: QWidget) -> None:
        self.setCurrentIndex(self.indexOf(page))

    def widget(self, index: int):
        return self.pages[index] if 0 <= index < len(self.pages) else None

    def indexOf(self, page: QWidget) -> int:
        return self.pages.index(page) if page in self.pages else -1

    def tabText(self, index: int) -> str:
        return self.bar.tabText(index)

    def page_of(self, widget: QWidget) -> int:
        """The index of the page that holds ``widget``, or -1."""
        for index, page in enumerate(self.pages):
            if page is widget or page.isAncestorOf(widget):
                return index
        return -1


class Linked(QFrame):
    """WORKSPACE-UX-02: a part of a form whose other parts stand on other tabs: showing or hiding it shows or hides them
    too (``linked``), so a form that was shown as one block still appears and disappears as one."""

    def __init__(self):
        super().__init__()
        self.linked: list = []

    def setVisible(self, visible: bool) -> None:  # noqa: N802
        super().setVisible(visible)
        for widget in getattr(self, "linked", ()):
            widget.setVisible(visible)

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802
        super().setEnabled(enabled)
        for widget in getattr(self, "linked", ()):
            widget.setEnabled(enabled)

    def isAncestorOf(self, child) -> bool:  # noqa: N802
        """The parts on other tabs belong to this one: a widget in any of them is in the form."""
        return super().isAncestorOf(child) or any(part is child or part.isAncestorOf(child) for part in self.linked)

    def findChildren(self, *args, **kwargs) -> list:  # noqa: N802
        found = list(super().findChildren(*args, **kwargs))
        for part in self.linked:
            found.extend(part.findChildren(*args, **kwargs))
        return found


__all__ = ["AssignmentGrid", "Button", "ConfirmDialog", "Details", "Fold", "Linked", "PageTabs", "Picture", "PointGrid",
           "StatusLine", "Tile", "WrapCheck",
           "confirmation_summary", "level_tiles"]
