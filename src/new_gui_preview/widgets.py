"""Small controls of the preview: a segmented choice, a fold, a plain table, a mode option and the frequency chart."""

from __future__ import annotations

import math
import re

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton,
                               QRadioButton, QSizePolicy, QTableWidget, QTableWidgetItem, QToolButton, QToolTip, QVBoxLayout,
                               QWidget)

from new_gui_preview import style


def label(text: str = "", name: str = "", wrap: bool = True) -> QLabel:
    item = QLabel(text)
    item.setTextFormat(Qt.TextFormat.PlainText)
    item.setWordWrap(wrap)
    if name:
        item.setObjectName(name)
    return item


def rename(widget: QWidget, name: str) -> None:
    """Another style name, applied at once."""
    if widget.objectName() != name:
        widget.setObjectName(name)
        restyle(widget)


def restyle(widget: QWidget) -> None:
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def rule() -> QFrame:
    line = QFrame()
    line.setObjectName("rule")
    return line


def column(spacing: int = 8, margins=(0, 0, 0, 0)) -> tuple:
    """(widget, its vertical layout)."""
    holder = QWidget()
    box = QVBoxLayout(holder)
    box.setContentsMargins(*margins)
    box.setSpacing(spacing)
    return holder, box


class Combo(QComboBox):
    """A choice the mouse wheel never changes while the page is scrolled."""

    def __init__(self, options=(), name: str = "", caption: str = ""):
        super().__init__()
        for value, text in options:
            self.addItem(text, value)
        if name:
            self.setObjectName(name)
        self.setAccessibleName(caption)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(style.MUTED if self.isEnabled() else style.FAINT), 1.5))
        x, y = self.width() - 14.0, self.height() / 2.0
        painter.drawPolyline([QPointF(x - 4, y - 2), QPointF(x, y + 2), QPointF(x + 4, y - 2)])

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()

    def choose(self, value) -> None:
        index = self.findData(value)
        if index >= 0:
            self.setCurrentIndex(index)


class Segments(QFrame):
    """A few choices in one row, one of them chosen."""

    changed = Signal(str)

    def __init__(self, options, chosen: str, name: str, caption: str = ""):
        super().__init__()
        self.setObjectName("segments")
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        row = QHBoxLayout(self)
        row.setContentsMargins(2, 2, 2, 2)
        row.setSpacing(0)
        self.group, self.buttons = QButtonGroup(self), {}
        for value, text in options:
            button = QPushButton(text)
            button.setProperty("segment", True)
            button.setCheckable(True)
            button.setObjectName(f"{name}_{value}")
            button.setAccessibleName(f"{caption}: {text}" if caption else text)
            button.setChecked(value == chosen)
            bold = QFont(self.font())
            bold.setPointSizeF(10.0)
            bold.setBold(True)
            button.setMinimumWidth(QFontMetrics(bold).horizontalAdvance(text) + 26)  # the chosen one is drawn bold
            button.clicked.connect(lambda _on, v=value: self.changed.emit(v))
            self.group.addButton(button)
            self.buttons[value] = button
            row.addWidget(button)

    def value(self) -> str:
        return next(value for value, button in self.buttons.items() if button.isChecked())

    def choose(self, value: str, tell: bool = False) -> None:
        self.buttons[value].setChecked(True)
        if tell:
            self.changed.emit(value)


class Fold(QWidget):
    """A part that opens with a press; ``opened`` is told every time it does."""

    opened = Signal()

    def __init__(self, title: str, name: str = "", expanded: bool = False):
        super().__init__()
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(0)
        box.addWidget(rule())
        self.toggle = QToolButton()
        self.toggle.setObjectName("fold")
        self.toggle.setText("  " + title)
        self.toggle.setAccessibleName(name or title)
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        box.addWidget(self.toggle)
        self.body, self.inner = column(10, (18, 2, 0, 14))
        box.addWidget(self.body)
        self.toggle.toggled.connect(self._toggled)
        self.toggle.setChecked(expanded)
        self._toggled(expanded)

    def _toggled(self, on: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.body.setVisible(on)
        if on:
            self.opened.emit()

    def expand(self, on: bool = True) -> None:
        self.toggle.setChecked(on)


class ModeOption(QFrame):
    """One way to calculate: its name and what it estimates and holds."""

    chosen = Signal(str)

    def __init__(self, value: str, title: str, text: str, name: str):
        super().__init__()
        self.value = value
        self.setObjectName("modeOption")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        box = QVBoxLayout(self)
        box.setContentsMargins(12, 8, 12, 8)
        box.setSpacing(1)
        self.radio = QRadioButton(title)
        self.radio.setObjectName(name)
        self.radio.setAccessibleName(f"Calculation mode: {title}. {text}")
        self.radio.setAutoExclusive(False)
        self.radio.setStyleSheet("font-weight: 600;")
        self.radio.clicked.connect(lambda _on: self.chosen.emit(self.value))
        self.text = label(text, "note")
        self.text.setIndent(22)
        box.addWidget(self.radio)
        box.addWidget(self.text)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.isEnabled():
            self.chosen.emit(self.value)
        super().mousePressEvent(event)

    def mark(self, on: bool) -> None:
        self.radio.setChecked(on)
        if self.property("chosen") != on:
            self.setProperty("chosen", on)
            restyle(self)


HARD, SOFT = "\u00a0", "\u200b"  # a space that keeps a value with its unit; a place where a long code may be broken


def breakable(text) -> str:
    return re.sub(r"(?<=\d) (?=(?:GPa|MPa|Hz|N m|N·m|kg)\b)", HARD, str(text)).replace("_", "_" + SOFT)


class PlainTable(QTableWidget):
    """Rows separated by thin lines, as high as its rows; a cell shows its whole text on hover and wraps when long."""

    def __init__(self, headers, rows, name: str = "", numeric=()):
        super().__init__(len(rows), len(headers))
        if name:
            self.setObjectName(name)
        self.numeric = set(numeric)
        self.setHorizontalHeaderLabels([str(h) for h in headers])
        self.verticalHeader().hide()
        self.setShowGrid(False)
        self.setWordWrap(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.horizontalHeader().setHighlightSections(False)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                                                    | Qt.AlignmentFlag(Qt.TextFlag.TextWordWrap.value))
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                item = QTableWidgetItem(breakable(text))
                item.setToolTip(str(text))
                item.setTextAlignment((Qt.AlignmentFlag.AlignRight if c in self.numeric else Qt.AlignmentFlag.AlignLeft)
                                      | Qt.AlignmentFlag.AlignVCenter)
                self.setItem(r, c, item)
        for c in self.numeric:
            self.horizontalHeaderItem(c).setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag(Qt.TextFlag.TextWordWrap.value))
        self.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.fit()

    def wheelEvent(self, event) -> None:  # noqa: N802
        event.ignore()  # the page scrolls; a wide table has its own bar

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fit()

    def fit(self) -> None:
        """Widths by the words of each column, shared to the width there is; the height of every row, and of the table."""
        count, free = self.columnCount(), max(self.viewport().width(), 200)
        metrics = QFontMetrics(self.font())
        wish, least = [], []
        for c in range(count):
            head = str(self.horizontalHeaderItem(c).text())
            texts = [head] + [self.item(r, c).text() for r in range(self.rowCount())]
            wish.append(max(metrics.horizontalAdvance(t) for t in texts) + 22)
            words = [w for t in texts for w in re.split(f"[ {SOFT}]", t)]
            least.append(min(max(metrics.horizontalAdvance(w) for w in words) + 22, 180))
        if sum(wish) <= free:
            extra = (free - sum(wish)) // max(count, 1) if count > 2 else 0
            widths = [w + min(extra, 60) for w in wish]
        else:
            room = max(free - sum(least), 0)
            more = [w - n for w, n in zip(wish, least)]
            total = sum(more) or 1
            widths = [n + int(room * m / total) for n, m in zip(least, more)]
        for c, width in enumerate(widths):
            self.setColumnWidth(c, width)

        def lines(text: str, column: int) -> int:
            return metrics.boundingRect(QRect(0, 0, max(widths[column] - 24, 20), 10000), Qt.TextFlag.TextWordWrap.value,
                                        text).height()

        for r in range(self.rowCount()):
            self.setRowHeight(r, max(lines(self.item(r, c).text(), c) for c in range(count)) + 11)
        head = max(lines(self.horizontalHeaderItem(c).text(), c) for c in range(count)) + 11
        self.horizontalHeader().setFixedHeight(head)
        height = head + sum(self.rowHeight(r) for r in range(self.rowCount())) + 2
        if sum(widths) > self.viewport().width() + 1:
            height += self.horizontalScrollBar().sizeHint().height()
        if self.height() != height or self.minimumHeight() != height:
            self.setFixedHeight(height)

    def cells(self) -> list:
        return [[self.item(r, c).text().replace(HARD, " ").replace(SOFT, "") for c in range(self.columnCount())] for r in range(self.rowCount())]


class Picture(QLabel):
    """A drawing made for the width it is shown at; ``draw(width, height, scale)`` gives PNG bytes or None."""

    def __init__(self, draw, height: int, name: str = "", missing: str = ""):
        super().__init__()
        self.draw, self.wanted, self.missing, self._width = draw, height, missing, 0
        self.setObjectName(name)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(100)
        self.setFixedHeight(height)

    def render_now(self) -> None:
        width = min(max(self.width(), 320), 1100)
        if width == self._width or not self.isVisible():
            return
        self._width = width
        scale = self.devicePixelRatioF()
        data, pixmap = self.draw(width, self.wanted, scale), QPixmap()
        if data and pixmap.loadFromData(data, "PNG"):
            pixmap.setDevicePixelRatio(scale)
            self.setPixmap(pixmap)
        else:
            self.setText(self.missing)
            self.setFixedHeight(24 if self.missing else 0)

    def refresh(self) -> None:
        self._width = 0
        self.render_now()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.render_now()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.render_now()


FREQUENCIES, ERRORS = "frequencies", "errors"


def nice_step(span: float, count: int) -> float:
    raw = span / max(count, 1)
    if not raw > 0.0:
        return 1.0
    power = 10.0 ** math.floor(math.log10(raw))
    return next(m * power for m in (1.0, 2.0, 2.5, 5.0, 10.0) if m * power >= raw * 0.999)


class FrequencyChart(QWidget):
    """Measured against calculated frequency of every record, or the relative difference. A record reserved for checking
    is drawn hollow; the exact numbers are in the tooltip and in the table of the page."""

    def __init__(self):
        super().__init__()
        self.setObjectName("frequencyChart")
        self.setMinimumHeight(290)
        self.setMouseTracking(True)
        self.rows, self.kind, self.places, self.over = (), FREQUENCIES, [], -1

    def show_rows(self, rows, kind: str) -> None:
        self.rows, self.kind, self.over = tuple(r for r in rows if r.model_hz is not None), kind, -1
        self.setAccessibleName("Experimental and model frequencies" if kind == FREQUENCIES else "Relative frequency differences")
        self.setAccessibleDescription("; ".join(f"record {r.record}: {r.hz:.2f} Hz measured, {r.model_hz:.2f} Hz model, "
                                                f"{100 * r.error:+.2f} %" for r in self.rows))
        self.update()

    def _range(self) -> tuple:
        if self.kind == FREQUENCIES:
            top = max((max(r.hz, r.model_hz) for r in self.rows), default=1.0)
            step = nice_step(top, 5)
            return 0.0, math.ceil(top * 1.02 / step) * step, step
        top = max(max((abs(100.0 * r.error) for r in self.rows), default=0.0), 0.05) * 1.15
        step = nice_step(2 * top, 6)
        end = math.ceil(top / step) * step
        return -end, end, step

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        ink, muted, line = QColor(style.INK), QColor(style.MUTED), QColor(style.LINE)
        accent, grey = QColor(style.ACCENT), QColor("#9aa4b2")
        self._legend(painter, metrics, grey, accent, muted)
        if not self.rows:
            return
        low, high, step = self._range()
        digits = max(0, -math.floor(math.log10(step))) if step < 1 else 0
        if step in (2.5, 0.25, 0.025):
            digits += 1
        ticks = [low + k * step for k in range(int(round((high - low) / step)) + 1)]
        left = max(metrics.horizontalAdvance(f"{t:+.{digits}f}" if self.kind == ERRORS else f"{t:.{digits}f}") for t in ticks) + 12
        area = QRectF(left, 34, self.width() - left - 8, self.height() - 34 - 40)

        def y(value: float) -> float:
            return area.bottom() - (value - low) / (high - low) * area.height()

        for tick in ticks:
            painter.setPen(QPen(QColor("#aab3bf") if abs(tick) < step * 1e-6 else line, 1.0))
            painter.drawLine(QPointF(area.left(), y(tick)), QPointF(area.right(), y(tick)))
            painter.setPen(muted)
            text = "0" if abs(tick) < step * 1e-6 else f"{tick:+.{digits}f}" if self.kind == ERRORS else f"{tick:.{digits}f}"
            painter.drawText(QRectF(0, y(tick) - 9, left - 6, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text)
        slot, self.places = area.width() / len(self.rows), []
        bar = min(slot * 0.32, 22.0)
        for k, row in enumerate(self.rows):
            middle, check = area.left() + (k + 0.5) * slot, row.use == "Check"
            if k == self.over:
                painter.fillRect(QRectF(middle - slot / 2, area.top(), slot, area.height()), QColor(37, 99, 235, 14))
            if self.kind == FREQUENCIES:
                self._bar(painter, QRectF(middle - bar - 1, y(row.hz), bar, area.bottom() - y(row.hz)), grey, False)
                self._bar(painter, QRectF(middle + 1, y(row.model_hz), bar, area.bottom() - y(row.model_hz)), accent, check)
            else:
                value = 100.0 * row.error
                self._bar(painter, QRectF(QPointF(middle - bar * 0.7, y(max(value, 0.0))),
                                          QPointF(middle + bar * 0.7, y(min(value, 0.0)))), accent, check)
                if slot >= 46:
                    painter.setPen(ink)
                    painter.drawText(QRectF(middle - slot / 2, y(value) - 18 if value >= 0 else y(value) + 2, slot, 16),
                                     Qt.AlignmentFlag.AlignCenter, f"{value:+.2f}")
            painter.setPen(muted)
            painter.drawText(QRectF(middle - slot / 2, area.bottom() + 4, slot, 16), Qt.AlignmentFlag.AlignCenter, str(row.record))
            self.places.append(QRectF(middle - slot / 2, area.top(), slot, area.height() + 22))
        painter.setPen(muted)
        painter.drawText(QRectF(area.left(), area.bottom() + 20, area.width(), 18), Qt.AlignmentFlag.AlignCenter, "Record")

    def _bar(self, painter, rect: QRectF, colour: QColor, hollow: bool) -> None:
        if rect.height() < 1.0:
            rect = QRectF(rect.left(), rect.top() - 0.5, rect.width(), 1.0)
        painter.setPen(QPen(colour, 1.4) if hollow else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(style.SURFACE) if hollow else colour)
        painter.drawRect(rect.adjusted(0.7, 0.7, -0.7, 0) if hollow else rect)

    def _legend(self, painter, metrics, grey, accent, muted) -> None:
        x = 8.0
        items = ([(grey, False, "Experiment, Hz")] if self.kind == FREQUENCIES else []) + [
            (accent, False, "Model, estimation records" if self.kind == FREQUENCIES else "Model minus experiment, %: estimation records")]
        if any(r.use == "Check" for r in self.rows):
            items.append((accent, True, "reserved for checking"))
        for colour, hollow, text in items:
            self._bar(painter, QRectF(x, 9, 11, 11), colour, hollow)
            painter.setPen(muted)
            painter.drawText(QPointF(x + 16, 19), text)
            x += 16 + metrics.horizontalAdvance(text) + 20

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        over = next((k for k, place in enumerate(self.places) if place.contains(event.position())), -1)
        if over != self.over:
            self.over = over
            self.update()
        if over >= 0:
            r = self.rows[over]
            QToolTip.showText(event.globalPosition().toPoint(), f"Record {r.record} · {r.use}\nExperiment {r.hz:.3f} Hz\nModel "
                              f"{r.model_hz:.3f} Hz\nDifference {r.error_hz:+.3f} Hz ({100 * r.error:+.3f} %)", self)
        else:
            QToolTip.hideText()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.over = -1
        self.update()
        super().leaveEvent(event)


def shade(share: float, colour: str = style.ACCENT) -> QColor:
    """White at 0, ``colour`` at 1, one hue between."""
    share, end = min(max(share, 0.0), 1.0), QColor(colour)
    return QColor(*(round(255 + share * (c - 255)) for c in (end.red(), end.green(), end.blue())))


class HeatMap(QWidget):
    """A table of numbers as coloured cells: ``rows`` and ``columns`` are the headings, ``values[row][column]`` numbers or
    None. Outlined cells are pointed out (``marks``), the chosen one is drawn stronger; a press tells its place."""

    pressed = Signal(int, int)

    def __init__(self, rows, columns, values, *, name: str, title: str, form: str = "{:.2f}", top: float = 1.0, marks=(),
                 tip=None, widest: int = 76):
        super().__init__()
        self.setObjectName(name)
        self.rows, self.columns, self.values = tuple(rows), tuple(columns), values
        self.form, self.top, self.marks, self.tip, self.widest = form, top or 1.0, set(marks), tip, widest
        self.chosen = None
        self.setMouseTracking(True)
        self.small = QFont(self.font())
        self.small.setPointSizeF(8.5)
        metrics = QFontMetrics(self.small)
        self.head = metrics.height() * max((str(c).count("\n") + 1 for c in self.columns), default=1) + 8
        self.line = metrics.height() + 7
        self.left = max((metrics.horizontalAdvance(str(r)) for r in self.rows), default=0) + 12
        self.setFixedHeight(self.head + self.line * len(self.rows) + 2)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName(title)
        self.setAccessibleDescription("; ".join(f"{str(r)}: " + ", ".join(
            f"{str(c).splitlines()[0]} {'none' if v is None else form.format(v)}" for c, v in zip(self.columns, line))
            for r, line in zip(self.rows, values)))

    def choose(self, place) -> None:
        self.chosen = place
        self.update()

    def cell(self, row: int, column: int) -> QRectF:
        width = min((self.width() - self.left - 2) / max(len(self.columns), 1), self.widest)
        return QRectF(self.left + column * width, self.head + row * self.line, width, self.line)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self.small)
        metrics, muted = QFontMetrics(self.small), QColor(style.MUTED)
        painter.setPen(muted)
        for c, text in enumerate(self.columns):
            place = self.cell(0, c)
            painter.drawText(QRectF(place.left(), 0, place.width(), self.head - 4),
                             Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, str(text))
        for r, text in enumerate(self.rows):
            painter.setPen(muted)
            painter.drawText(QRectF(0, self.head + r * self.line, self.left - 8, self.line),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, str(text))
            for c, value in enumerate(self.values[r]):
                box = self.cell(r, c).adjusted(1, 1, -1, -1)
                if value is None:
                    painter.setPen(QColor(style.FAINT))
                    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, "—")
                    continue
                share = abs(value) / self.top
                painter.fillRect(box, shade(share, style.ACCENT if value >= 0 else "#c2703d"))
                words = self.form.format(value)
                if metrics.horizontalAdvance(words) <= box.width() - 2:
                    painter.setPen(QColor("#ffffff" if share > 0.6 else style.FAINT if share < 0.05 else style.INK))
                    painter.drawText(box, Qt.AlignmentFlag.AlignCenter, words)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for places, pen in ((self.marks, QPen(QColor(style.INK), 1.2)), ({self.chosen} - {None}, QPen(QColor("#d99a1c"), 2.4))):
            painter.setPen(pen)
            for r, c in places:
                if r < len(self.rows) and c < len(self.columns):
                    painter.drawRect(self.cell(r, c).adjusted(1, 1, -1, -1))

    def place_at(self, point) -> tuple:
        for r in range(len(self.rows)):
            for c in range(len(self.columns)):
                if self.cell(r, c).contains(point):
                    return r, c
        return None

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        place = self.place_at(event.position())
        if place is not None and self.tip is not None:
            QToolTip.showText(event.globalPosition().toPoint(), self.tip(*place), self)
        else:
            QToolTip.hideText()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        place = self.place_at(event.position())
        if place is not None:
            self.pressed.emit(*place)


class SpanChart(QWidget):
    """For every quantity its own small axis, on it the value of every solution and the span one input opens around it."""

    COLOURS = (style.ACCENT, "#b45309", "#0f766e", "#7c3aed")

    def __init__(self, strips, name: str):
        """``strips``: ((quantity, ((solution, value, ((input, low, high), ...)), ...), text of a number), ...)."""
        super().__init__()
        self.setObjectName(name)
        self.strips = tuple(strips)
        self.lines = [(q, s, v, i, lo, hi, text) for q, rows, text in self.strips for s, v, spans in rows for i, lo, hi in spans]
        self.names = list(dict.fromkeys(line[1] for line in self.lines))
        self.setFixedHeight(18 * len(self.lines) + 16 * len(self.strips) + 6)
        self.setAccessibleName("Values when one measured input is changed over its stated range")
        self.setAccessibleDescription("; ".join(f"{q}, solution {s}, {i}: {text(lo)} to {text(hi)}"
                                                for q, s, _v, i, lo, hi, text in self.lines))

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        painter.setFont(font)
        ink, muted = QColor(style.INK), QColor(style.MUTED)
        left, right, y = 190.0, max(self.width() - 170.0, 260.0), 4.0
        middle = Qt.AlignmentFlag.AlignVCenter
        for quantity, rows, text in self.strips:
            ends = [v for _s, value, spans in rows for v in (value, *(e for _i, lo, hi in spans for e in (lo, hi)))]
            low, high = min(ends), max(ends)
            room = (high - low) or abs(high) or 1.0
            first = True

            def x(value: float) -> float:
                return left + (value - low) / room * (right - left)

            for solution, value, spans in rows:
                colour = QColor(self.COLOURS[self.names.index(solution) % len(self.COLOURS)])
                for name, lo, hi in spans:
                    if first:
                        painter.setPen(ink)
                        painter.drawText(QRectF(0, y, 60, 18), middle, quantity)
                        first = False
                    painter.setPen(muted)
                    painter.drawText(QRectF(60, y, left - 70, 18), middle, f"{solution} · {name}")
                    painter.setPen(QPen(QColor(style.LINE), 1.0))
                    painter.drawLine(QPointF(left, y + 9), QPointF(right, y + 9))
                    painter.setPen(QPen(colour, 3.0 if name == "thickness" else 1.6))
                    painter.drawLine(QPointF(x(lo), y + 9), QPointF(max(x(hi), x(lo) + 1), y + 9))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(colour)
                    painter.drawEllipse(QPointF(x(value), y + 9), 3.4, 3.4)
                    painter.setPen(muted)
                    painter.drawText(QRectF(right + 10, y, 160, 18), middle, f"{text(lo)} to {text(hi)}")
                    y += 18
            y += 16


class GridMap(QWidget):
    """The measurement points as the file or document gives them, with the plate as it is stated to lie there."""

    def __init__(self, name: str):
        super().__init__()
        self.setObjectName(name)
        self.setFixedHeight(300)
        self.setMouseTracking(True)
        self.points, self.ids, self.outline, self.outside, self.places = (), (), None, (), []
        self.across, self.up = "x", "y"

    def show_points(self, points, ids, outline=None, outside=(), axes=("scan x, mm", "scan y, mm"), text: str = "") -> None:
        """``points`` [(x, y)] and ``outline`` (origin corner, end of the length, opposite corner, end of the width) in mm."""
        self.points, self.ids = [(float(a), float(b)) for a, b in points], tuple(ids)
        self.outline = None if outline is None else [(float(a), float(b)) for a, b in outline]
        self.outside, (self.across, self.up) = set(outside), axes
        self.setAccessibleName(f"Measurement grid: {len(self.points)} points. {text}")
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        painter.setFont(font)
        self.places = []
        if not self.points:
            return
        every = self.points + (self.outline or [])
        x0, x1 = min(p[0] for p in every), max(p[0] for p in every)
        y0, y1 = min(p[1] for p in every), max(p[1] for p in every)
        area = QRectF(54, 12, self.width() - 66, self.height() - 52)
        scale = min(area.width() / ((x1 - x0) or 1.0), area.height() / ((y1 - y0) or 1.0))
        shift = area.left() + 0.5 * (area.width() - scale * (x1 - x0))

        def at(point) -> QPointF:
            return QPointF(shift + scale * (point[0] - x0), area.bottom() - scale * (point[1] - y0))

        muted, accent = QColor(style.MUTED), QColor(style.ACCENT)
        if self.outline:
            corners = [at(p) for p in self.outline]
            painter.setPen(QPen(QColor("#9aa4b2"), 1.4))
            painter.setBrush(QColor(37, 99, 235, 12))
            painter.drawPolygon(corners)
        painter.setPen(Qt.PenStyle.NoPen)
        for k, point in enumerate(self.points):
            painter.setBrush(QColor("#d97706") if k in self.outside else QColor("#5f6b7a"))
            place = at(point)
            painter.drawEllipse(place, 2.2, 2.2)
            self.places.append(place)
        if self.outline:
            for end, word in ((corners[1], "length"), (corners[3], "width")):
                painter.setPen(QPen(accent, 2.0))
                tip = corners[0] + (end - corners[0]) * 0.34
                painter.drawLine(corners[0], tip)
                along = (end - corners[0]) / (math.hypot((end - corners[0]).x(), (end - corners[0]).y()) or 1.0)
                side = QPointF(-along.y(), along.x())
                painter.drawLine(tip, tip - along * 7 + side * 4)
                painter.drawLine(tip, tip - along * 7 - side * 4)
                painter.fillRect(QRectF(tip.x() + 5, tip.y() - 9, painter.fontMetrics().horizontalAdvance(word) + 6, 17),
                                 QColor(255, 255, 255, 215))
                painter.drawText(QPointF(tip.x() + 8, tip.y() + 4), word)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(accent)
            painter.drawEllipse(corners[0], 5.0, 5.0)
        painter.setPen(muted)
        bottom = QRectF(area.left(), area.bottom() + 8, area.width(), 18)
        painter.drawText(bottom, Qt.AlignmentFlag.AlignCenter, f"{self.across}: {x0:.0f} to {x1:.0f}     {self.up}: "
                                                               f"{y0:.0f} to {y1:.0f}")
        painter.drawText(QRectF(0, area.top(), 50, 16), Qt.AlignmentFlag.AlignRight, "↑ " + self.up.split(",")[0].split()[-1])
        painter.drawText(QRectF(area.right() - 60, area.bottom() + 8, 60, 18), Qt.AlignmentFlag.AlignRight,
                         self.across.split(",")[0].split()[-1] + " →")

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        here = event.position()
        near = min(range(len(self.places)), key=lambda k: (self.places[k] - here).manhattanLength(), default=None)
        if near is not None and (self.places[near] - here).manhattanLength() < 9:
            QToolTip.showText(event.globalPosition().toPoint(), f"Point {self.ids[near]}: {self.points[near][0]:.1f}, "
                              f"{self.points[near][1]:.1f} mm", self)
        else:
            QToolTip.hideText()
