"""The three pages of the preview: Setup, Frequencies, Results."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from new_gui.tuning_widgets import WrapCheck
from new_gui_preview import results as rs
from new_gui_preview import session as ss
from new_gui_preview.shapes import ShapeForm, ShapeView
from new_gui_preview.widgets import (ERRORS, FREQUENCIES, Combo, Fold, FrequencyChart, ModeOption, Picture, PlainTable, Segments,
                                     column, label, rename, restyle, rule)
from services import research_frequency_tuning as rft

NARROW = 640  # below this width the two columns of a page stand one under the other
WIDEST = 1120


class Page(QScrollArea):
    """A page that scrolls when the window is short; its content is never wider than a comfortable reading width."""

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer = QWidget()
        outer.setObjectName("previewPage")
        row = QHBoxLayout(outer)
        row.setContentsMargins(24, 18, 24, 18)
        self.content, self.box = column(12)
        self.content.setMaximumWidth(WIDEST)
        self.content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row.addWidget(self.content, 1)
        row.addStretch(0)
        self.setWidget(outer)
        self.splits: list = []

    def split(self, left: int, right: int, gap: int = 32) -> tuple:
        """Two columns that stand one under the other in a narrow window."""
        line = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        line.setSpacing(gap)
        first, a = column(8)
        second, b = column(8)
        line.addWidget(first, left, Qt.AlignmentFlag.AlignTop)
        line.addWidget(second, right, Qt.AlignmentFlag.AlignTop)
        self.splits.append((line, gap))
        self.box.addLayout(line)
        return a, b

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        narrow = self.viewport().width() - 48 < NARROW
        for line, gap in self.splits:
            line.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
            line.setSpacing(16 if narrow else gap)


def field(name: str, caption: str, width: int = 96, placeholder: str = "") -> QLineEdit:
    """Its reader listens to ``textChanged``: a value set by an assistive program counts like a typed one."""
    item = QLineEdit()
    item.setObjectName(name)
    item.setAccessibleName(caption)
    item.setPlaceholderText(placeholder)
    item.setFixedWidth(width)
    return item


# ==================================================================================================== Setup

class SetupPage(Page):
    def __init__(self, session):
        super().__init__(session)
        left, right = self.split(1, 1)
        left.addWidget(label("Specimen", "groupTitle"))
        self.type = Segments(((ss.ORTHOTROPIC, "Orthotropic plate"), (ss.ISOTROPIC, "Isotropic plate")), session.workflow,
                             "previewType", "Specimen type")
        self.type.changed.connect(session.set_workflow)
        left.addWidget(self.type)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(7)
        grid.setColumnMinimumWidth(0, 92)
        grid.setColumnStretch(3, 1)
        self.load = QPushButton("Load modal file…")
        self.load.setObjectName("previewLoad")
        self.load.clicked.connect(lambda: session.load())
        grid.addWidget(label("Modal data", "", False), 0, 0)
        grid.addWidget(self.load, 0, 1, 1, 2, Qt.AlignmentFlag.AlignLeft)
        self.file = label("", "muted")
        grid.addWidget(self.file, 0, 3)
        self.fields, self.kinds = {}, {}
        for line, (key, caption, unit) in enumerate((*ss.GEOMETRY, ("nu12", "ν12", "")), start=1):
            item = field(f"previewField_{key}", f"{caption}{', ' + unit if unit else ''}")
            item.textChanged.connect(lambda text, k=key: session.edit(k, text))
            name = label(caption, "", False)
            grid.addWidget(name, line, 0)
            grid.addWidget(item, line, 1)
            grid.addWidget(label(unit, "unit", False), line, 2)
            kind = label("", "note")
            grid.addWidget(kind, line, 3)
            self.fields[key], self.kinds[key] = item, kind
            if key == "nu12":
                self.nu_name = name
        self.origin = Combo(ss.ORIGINS, "previewOrigin", "Where the entered values come from")
        self.origin.currentIndexChanged.connect(lambda _i: self._origin())
        self.origin_text = QLineEdit()
        self.origin_text.setObjectName("previewOriginText")
        self.origin_text.setAccessibleName("Details of where the values come from")
        self.origin_text.setPlaceholderText("details: instrument, date, document (optional)")
        self.origin_text.textChanged.connect(lambda _t: self._origin())
        grid.addWidget(label("Values from", "", False), 6, 0)
        grid.addWidget(self.origin, 6, 1, 1, 3, Qt.AlignmentFlag.AlignLeft)
        grid.addWidget(self.origin_text, 7, 1, 1, 3)
        left.addLayout(grid)

        right.addWidget(label("Calculation", "groupTitle"))
        self.options = {}
        for workflow, modes in ss.MODES.items():
            for value, title, text in modes:
                option = ModeOption(value, title, text, f"previewMode_{value}")
                option.chosen.connect(session.set_mode)
                right.addWidget(option)
                self.options[value] = (workflow, option)
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(4)
        grid.setContentsMargins(0, 8, 0, 0)
        grid.setColumnStretch(2, 1)
        for place, text in enumerate(("Parameter", "In the calculation", "Your entry")):
            grid.addWidget(label(text, "columnHead", False), 0, place)
        self.treatment = []
        for line in range(1, 6):
            cells = tuple(label("", "", place == 2) for place in range(3))
            for place, cell in enumerate(cells):
                grid.addWidget(cell, line, place)
            self.treatment.append(cells)
        right.addLayout(grid)

        self.numeric = Fold("Numerical settings", "Numerical settings (optional)")
        inner = self.numeric.inner
        self.search_note = label("", "note")
        inner.addWidget(self.search_note)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(4, 1)
        self.search_heads = [label(text, "columnHead", False) for text in ("MPa", "Initial value", "Search from", "to")]
        for place, item in enumerate(self.search_heads):
            grid.addWidget(item, 0, place)
        self.search = {}
        for line, name in enumerate(("E1", "E2", "E", "G12"), start=1):
            caption = label("E1 = E2" if name == "E" else name, "", False)
            grid.addWidget(caption, line, 0)
            row = [caption]
            for place, (kind, words) in enumerate((("initial", "initial value"), ("low", "lowest value searched"),
                                                   ("high", "highest value searched")), start=1):
                item = field(f"previewSearch_{name}_{kind}", f"{name}: {words}, MPa", 96, "automatic")
                item.textChanged.connect(lambda text, at=(name, kind): self._search(at, text))
                grid.addWidget(item, line, place)
                row.append(item)
            self.search[name] = row
        inner.addLayout(grid)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(2, 1)
        self.numbers = {}
        for line, (key, caption, name) in enumerate((("factor", "Search factor for automatic ranges", "previewFactor"),
                                                     ("nu", "ν12 where the mode ranks are read", "previewNuPoint"),
                                                     ("ratio", "G12 / E where the mode ranks are read", "previewRatioPoint"),
                                                     ("sd", "Declared SD of ln f (optional)", "previewSd"),
                                                     ("degree", "Basis degree of the plate model (4 to 24)", "previewDegree"))):
            words, item = label(caption, "", False), field(name, caption)
            item.setText({"factor": session.factor, "degree": session.degree, **session.nu_point}[key])
            item.textChanged.connect(lambda text, k=key: self._number(k, text))
            grid.addWidget(words, line, 0)
            grid.addWidget(item, line, 1)
            self.numbers[key] = (words, item)
        inner.addLayout(grid)
        self.reference = Fold("Reference constants", "Reference constants (optional)")
        self.reference.inner.addWidget(label("Used only to compare mode shapes and to follow reviewed modes. They set neither "
                                             "the start nor the range of the estimate.", "note"))
        row = QHBoxLayout()
        for key in ("E1", "E2", "G12"):
            item = field(f"previewField_{key}", f"Reference {key}, MPa", 96, "optional")
            item.textChanged.connect(lambda text, k=key: session.edit(k, text))
            row.addWidget(label(key, "", False))
            row.addWidget(item)
            row.addSpacing(8)
            self.fields[key] = item
        row.addWidget(label("MPa", "unit", False))
        row.addStretch(1)
        self.reference.inner.addLayout(row)
        self.ranges = Fold("Measurement uncertainty and origin of single values", "Measurement uncertainty (optional)")
        self.ranges.inner.addWidget(label("Lowest and highest value each quantity may have. They are used for the uncertainty "
                                          "part of a result, not for the estimate.", "note"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(4, 1)
        for place, text in enumerate(("", "Lowest", "Highest", "This value is")):
            grid.addWidget(label(text, "columnHead", False), 0, place)
        self.range_fields, self.own_kinds = {}, {}
        for line, (key, caption, unit) in enumerate((*ss.GEOMETRY, ("nu12", "ν12", "")), start=1):
            grid.addWidget(label(f"{caption}{', ' + unit if unit else ''}", "", False), line, 0)
            for place, end in enumerate(("low", "high"), start=1):
                item = field(f"previewRange_{end}_{key}", f"{caption}: {'lowest' if end == 'low' else 'highest'} value")
                item.textChanged.connect(lambda text, k=f"{end}_{key}": session.engine.set_ranges(**{k: text}))
                grid.addWidget(item, line, place)
                self.range_fields[f"{end}_{key}"] = item
            kind = Combo((("", "as stated above"), (ss.MEASURED, "measured"), (ss.DECLARED, "declared")), f"previewKind_{key}",
                         f"{caption}: measured or declared")
            kind.currentIndexChanged.connect(lambda _i, k=key, c=kind: self._kind(k, c))
            grid.addWidget(kind, line, 3)
            self.own_kinds[key] = kind
        self.ranges.inner.addLayout(grid)
        self.box.addSpacing(6)
        folds, line = column(0)
        for fold in (self.numeric, self.reference, self.ranges):
            line.addWidget(fold)
        line.addWidget(rule())
        self.box.addWidget(folds)
        self.box.addStretch(1)

    def _origin(self) -> None:
        self.session.origin, self.session.origin_text = self.origin.currentData(), self.origin_text.text()
        self.session.push()

    def _kind(self, key: str, combo) -> None:
        self.session.own_categories[key] = combo.currentData()
        self.session.push()

    def _search(self, at: tuple, text: str) -> None:
        self.session.search[at] = text
        self.session.push()

    def _number(self, key: str, text: str) -> None:
        if key in ("factor", "degree"):
            setattr(self.session, key, text.strip())
        else:
            self.session.nu_point[key] = text.strip()
        self.session.push()

    def _treatments(self) -> tuple:
        """(parameter, what happens to it, what the entry is used for): nothing entered is passed over in silence."""
        s = self.session
        given = {key: s.texts[key].strip() for key in ("E1", "E2", "G12", "nu12")}

        def reference(*names) -> str:
            stated = [f"{n} {given[n]}" for n in names if given[n]]
            return ", ".join(stated) + " MPa: shape reference only" if stated else "—"

        nu = given["nu12"]
        if s.workflow == ss.ISOTROPIC:
            held = s.mode == ss.ISO_HELD
            return (("E", rs.ESTIMATED, reference("E1", "E2")),
                    ("ν", rs.FIXED if held else rs.ESTIMATED,
                     (nu or "enter ν") + ("" if held else ": names the modes only" if nu else " to name the modes")),
                    ("G", rs.CALCULATED, "from E and ν" + (f"; {given['G12']} MPa: shape reference only" if given["G12"] else "")))
        if s.mode == ss.WITH_NU:
            return (("E1 = E2", rs.ESTIMATED, reference("E1", "E2")), ("G12", rs.ESTIMATED, reference("G12")),
                    ("ν12", rs.ESTIMATED, f"{nu} is not used in this mode" if nu else "—"))
        first = (("E1 = E2", rs.ESTIMATED, reference("E1", "E2")),) if s.mode == ss.TIED else (
            ("E1", rs.ESTIMATED, reference("E1")), ("E2", rs.ESTIMATED, reference("E2")))
        return (*first, ("G12", rs.ESTIMATED, reference("G12")), ("ν12", rs.FIXED, nu or "enter a value"))

    def refresh(self) -> None:
        s = self.session
        free, iso, with_nu = not s.busy(), s.workflow == ss.ISOTROPIC, s.mode == ss.WITH_NU
        self.type.choose(s.workflow)
        for button in self.type.buttons.values():
            button.setEnabled(free)
        count = len(s.records)
        self.file.setText(f"{s.file_name()} · {count} modes" if count else "a .unv or .uff file with fitted modes")
        self.file.setToolTip(s.engine.plate_path)
        self.load.setText("Replace…" if count else "Load modal file…")
        self.load.setEnabled(free)
        marks, categories = s.marks(), s.categories()
        for key, item in self.fields.items():
            item.setEnabled(free and not (key == "nu12" and with_nu))
            wrong = bool(s.texts[key].strip()) and key in marks and "Measured or Declared" not in marks[key]
            if bool(item.property("problem")) != wrong:
                item.setProperty("problem", wrong)
                restyle(item)
            item.setToolTip(marks.get(key, "") if wrong else "")
        words = {ss.MEASURED: "measured", ss.DECLARED: "declared", "": ""}
        for key, item in self.kinds.items():
            text = words.get(categories.get(key, ""), "")
            if key == "nu12":
                held = not with_nu and s.mode != ss.ISO_NU
                text = "not used in this mode" if with_nu else ", ".join(t for t in (text, "fixed" if held else "names the modes") if t)
            item.setText(text)
        self.nu_name.setText("ν" if iso else "ν12")
        if any("reference" in text.lower() for _page, text in s.missing()):
            self.reference.expand()  # what is asked for must be in view
        for item in (self.origin, self.origin_text, *self.own_kinds.values(), *self.range_fields.values()):
            item.setEnabled(free)
        for value, (workflow, option) in self.options.items():
            option.setVisible(workflow == s.workflow)
            option.mark(value == s.mode)
            option.setEnabled(free)
        rows = self._treatments()
        for cells, row in zip(self.treatment, (*rows, *((("", "", ""),) * (5 - len(rows))))):
            for cell, text in zip(cells, row):
                cell.setText(text)
                cell.setVisible(bool(row[0]))
            rename(cells[1], "estimated" if row[1] == rs.ESTIMATED else "fixedValue")
            rename(cells[2], "muted")
        shown = ss.FITTED.get(s.mode, ()) if not iso else ()
        for name, widgets in self.search.items():
            for widget in widgets:
                widget.setVisible(name in shown)
                widget.setEnabled(free)
        for head in self.search_heads:
            head.setVisible(bool(shown))
        self.search_note.setText(
            "E1 and E2 get one common automatic range, so neither direction is preferred." if s.mode == ss.FREE else
            "Automatic values come from the measured frequencies." if s.mode == ss.TIED else
            "The whole numerical range of ν12 and G12 / E is searched; no initial value is needed. The mode ranks are read at "
            "the point below, which is not a material value." if with_nu else "No initial value or range is needed.")
        for key, (words_, item) in self.numbers.items():
            on = key == "degree" or (key == "factor" and bool(shown)) or (key in s.nu_point and with_nu)
            words_.setVisible(on)
            item.setVisible(on)
            item.setEnabled(free)
        self.ranges.setVisible(not iso and not with_nu)


# ==================================================================================================== Frequencies

USES = ((rft.FIT, "Estimate"), (rft.HOLDOUT, "Check"), (rft.EXCLUDED, "Ignore"))
CONFIRM = "I confirm this assignment as my hypothesis for the calculation"
EXPLAIN = (("Estimate", "used to calculate the parameters"), ("Check", "kept back; only predicted, to test the result"),
           ("Ignore", "not used"))


class FrequenciesPage(Page):
    def __init__(self, session):
        super().__init__(session)
        self.empty = label("Load the modal file on Setup. Its frequencies appear here.", "muted")
        self.box.addWidget(self.empty)
        left, right = self.split(3, 2, 14)
        self.table_box = left
        self.grid_widget = None
        self.uses, self.ranks = {}, {}
        self.problem = label("", "warningText")
        right.addWidget(label("Use of each record", "groupTitle"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        for line, (word, text) in enumerate(EXPLAIN):
            grid.addWidget(label(word, "", False), line, 0)
            grid.addWidget(label(text, "muted"), line, 1)
        right.addLayout(grid)
        right.addSpacing(6)
        right.addWidget(label("Model rank", "groupTitle"))
        self.rank_text = label("", "muted")
        right.addWidget(self.rank_text)
        self.counts = label("", "muted")
        right.addSpacing(6)
        right.addWidget(self.counts)
        right.addWidget(self.problem)
        self.confirm = WrapCheck(CONFIRM)
        self.confirm.setObjectName("previewConfirm")
        self.confirm.setStyleSheet("font-weight: 600;")
        self.confirm.clicked.connect(lambda on: session.confirm(on))
        right.addWidget(self.confirm)
        self.reset = QPushButton("Restore proposed assignment")
        self.reset.setObjectName("link")
        self.reset.clicked.connect(lambda: session.reset_assignment())
        right.addWidget(self.reset, 0, Qt.AlignmentFlag.AlignLeft)
        self.right = self.splits[0][0].itemAt(1).widget()
        self.box.addSpacing(6)
        self.shapes = Fold("Compare mode shapes (optional)", "Compare mode shapes")
        self.form = ShapeForm(session)
        self.shapes.inner.addWidget(self.form)
        self.box.addWidget(self.shapes)
        self.box.addStretch(1)
        self._shown = None

    def _build(self) -> None:
        if self.grid_widget is not None:
            self.grid_widget.hide()
            self.grid_widget.setParent(None)
            self.grid_widget.deleteLater()
        self.grid_widget, self.uses, self.ranks = QWidget(), {}, {}
        self.grid_widget.setObjectName("previewRecords")
        grid = QGridLayout(self.grid_widget)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(3)
        grid.setColumnStretch(4, 1)
        for place, text in enumerate(("Record", "Experimental frequency", "Use", "Model rank")):
            grid.addWidget(label(text, "columnHead", False), 0, place)
        grid.addWidget(rule(), 1, 0, 1, 5)
        for line, (record, hz) in enumerate(self.session.records, start=2):
            grid.addWidget(label(str(record), "", False), line, 0)
            grid.addWidget(label(f"{hz:.3f} Hz", "", False), line, 1)
            use = Segments(USES, rft.FIT, f"previewUse_{record}", f"Record {record}")
            use.changed.connect(lambda role, r=record: self.session.set_role(r, role))
            grid.addWidget(use, line, 2)
            rank = field(f"previewRank_{record}", f"Record {record}: model rank", 56)
            rank.textChanged.connect(lambda text, r=record: self.session.set_rank(r, text))
            grid.addWidget(rank, line, 3)
            self.uses[record], self.ranks[record] = use, rank
        self.table_box.addWidget(self.grid_widget)

    def refresh(self) -> None:
        s, records = self.session, self.session.records
        if self._shown != records:
            self._shown = records
            self._build()
        self.empty.setVisible(not records)
        for widget in (self.grid_widget, self.right, self.shapes):
            widget.setVisible(bool(records))
        if not records:
            return
        free, roles = not s.busy(), s.engine.roles()
        default = rft.default_ranks(records)
        for record, use in self.uses.items():
            role, rank = roles.get(record, rft.FIT), self.ranks[record]
            use.choose(role)
            use.setEnabled(free)
            text = s.ranks.get(record, "")
            if rank.text().strip() != text:
                rank.blockSignals(True)  # shown, not entered
                rank.setText(text)
                rank.blockSignals(False)
            rank.setEnabled(free and role != rft.EXCLUDED)
            rank.setToolTip(f"Order in the measured set: {default[record]}")
        counts = {word: sum(roles.get(r) == role for r, _hz in records) for role, word in USES}
        self.counts.setText(f"{counts['Estimate']} for the estimate, {counts['Check']} to check, {counts['Ignore']} ignored")
        self.rank_text.setText("Place of the mode in the plate model's frequency order. Proposed: the measured order. Change it "
                               "when a mode is missing or two are swapped."
                               + (" In this mode the order is read at the point set under Numerical settings."
                                  if s.mode == ss.WITH_NU else " In this mode the order is read at the entered ν."
                                  if s.mode == ss.ISO_NU else ""))
        problem = s.assignment_problem()
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        self.confirm.setChecked(s.confirmed())
        self.confirm.setEnabled(free and not problem)
        self.reset.setEnabled(free and (any(s.ranks.get(r) != str(d) for r, d in default.items())))
        self.form.refresh()


# ==================================================================================================== Results

class ResultsPage(Page):
    def __init__(self, session):
        super().__init__(session)
        self.empty = label("No result yet.", "muted")
        self.box.addWidget(self.empty)
        self.body = None
        self.view = None
        self.kind = FREQUENCIES
        self._key = None
        self.open_folds: set = set()
        self.folds: dict = {}
        self.box.addStretch(1)

    def key(self) -> tuple:
        e = self.session.engine
        return (self.session.workflow, e.result, e.block, e.stability, e.uncertainty, e.saved_path, e.nu_block, e.nu_saved_path,
                e.iso_block, e.iso_saved_path, e.review)

    def refresh(self) -> None:
        key = self.key()
        if self._key is None or len(key) != len(self._key) or any(a is not b and a != b if isinstance(a, (str, type(None))) else
                                                                  a is not b for a, b in zip(key, self._key)):
            self._key = key
            self._show(rs.view_of(self.session.engine))
        self.empty.setVisible(self.view is None)
        if self.view is None:
            self.empty.setText("Calculating…" if self.session.calculating() else "No result for the current entries. Press "
                               "Calculate, or open a saved result.")
        else:
            self._refresh_checks()

    def _show(self, view) -> None:
        self.view = view
        if self.body is not None:
            self.body.hide()
            self.body.setParent(None)
            self.body.deleteLater()
            self.body = None
        self.splits, self.folds, self.checks = [], {}, None
        if view is None:
            return
        self.body, box = column(14)
        self.box.insertWidget(1, self.body)
        banner = QFrame()
        banner.setObjectName("verdict")
        banner.setProperty("tone", view.tone)
        inner = QVBoxLayout(banner)
        inner.setContentsMargins(14, 10, 14, 10)
        inner.setSpacing(3)
        self.verdict = label(view.headline, "verdictTitle")
        inner.addWidget(self.verdict)
        self.reasons = [label(reason) for reason in view.reasons]
        for reason in self.reasons:
            inner.addWidget(reason)
        self.limitation = label(("Saved result, shown as exported; nothing was recalculated. " if view.saved else "")
                                + rs.LIMITATION, "note")
        inner.addWidget(self.limitation)
        box.addWidget(banner)

        line = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        line.setSpacing(32)
        self.parameters = PlainTable(("Parameter", "Value", "Status", "Range or uncertainty"), view.parameters, "previewParameters")
        line.addWidget(self.parameters, 3, Qt.AlignmentFlag.AlignTop)
        metrics = QWidget()
        grid = QGridLayout(metrics)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(0)
        used = {word: sum(r.use == word for r in view.rows) for word in ("Estimate", "Check")}
        self.metrics = {}
        for place, (word, caption, value) in enumerate((("Estimate", "Estimation error (RMS)", view.rms_estimate),
                                                        ("Check", "Prediction error (RMS)", view.rms_check))):
            number = label(rs.percent(value), "metric", False)
            grid.addWidget(label(caption, "columnHead", False), 0, place)
            grid.addWidget(number, 1, place)
            grid.addWidget(label(f"{used[word]} records" + ("" if word == "Estimate" else ", kept back"), "note", False), 2, place)
            self.metrics[word] = number
        line.addWidget(metrics, 0, Qt.AlignmentFlag.AlignTop)
        box.addLayout(line)
        self.splits.append((line, 32))

        head = QHBoxLayout()
        head.addWidget(label("Experiment and model", "groupTitle", False))
        head.addStretch(1)
        self.chart_kind = Segments(((FREQUENCIES, "Frequencies"), (ERRORS, "Relative error")), self.kind, "previewChart", "Chart")
        self.chart_kind.changed.connect(self.show_chart)
        head.addWidget(self.chart_kind)
        box.addLayout(head)
        self.chart = FrequencyChart()
        self.chart.show_rows(view.rows, self.kind)
        box.addWidget(self.chart)
        if view.solutions is not None:
            box.addWidget(label(view.solutions_title, "groupTitle"))
            self.solutions = PlainTable(view.solutions.headers, view.solutions.rows, "previewSolutions")
            box.addWidget(self.solutions)
            box.addWidget(label(view.solutions.note, "note"))
        folds, rows = column(0)
        for section in view.sections:
            fold = Fold(section.title, section.title)
            fold.opened.connect(lambda f=fold, sec=section: self._fill(f, sec))
            fold.toggle.toggled.connect(lambda on, k=section.key: (self.open_folds.add if on else self.open_folds.discard)(k))
            rows.addWidget(fold)
            self.folds[section.key] = fold
        rows.addWidget(rule())
        box.addWidget(folds)
        box.addWidget(label(view.calculation, "note"))
        for key in list(self.open_folds):
            if key in self.folds:
                self.folds[key].expand()
        self.resizeEvent_now()

    def resizeEvent_now(self) -> None:
        narrow = self.viewport().width() - 48 < NARROW
        for line, _gap in self.splits:
            line.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)

    def show_chart(self, kind: str) -> None:
        self.kind = kind
        self.chart.show_rows(self.view.rows, kind)

    def _fill(self, fold: Fold, section) -> None:
        """The content of a part is made when it is opened for the first time."""
        if fold.inner.count():
            return
        if section.key == "shapes":
            view = ShapeView("previewShape")
            view.show_review(self.view.review)
            fold.inner.addWidget(view)
            return
        if section.key == "uncertainty" and self.view.kind == "fixed" and not self.view.saved:
            fold.inner.addWidget(self._checks_row())
        if section.note:
            fold.inner.addWidget(label(section.note, "muted"))
        if section.picture is not None:
            fold.inner.addWidget(Picture(section.picture, 300, f"previewPicture_{section.key}"))
        for k, table in enumerate(section.tables):
            if table.caption:
                fold.inner.addWidget(label(table.caption, "groupTitle"))
            fold.inner.addWidget(PlainTable(table.headers, table.rows, f"previewTable_{section.key}_{k}",
                                            range(2, 7) if section.key == "frequencies" else ()))
            if table.note:
                fold.inner.addWidget(label(table.note, "note"))
        if section.key == "details":
            copy = QPushButton("Copy the frequency table")
            copy.setObjectName("link")
            copy.clicked.connect(lambda: QGuiApplication.clipboard().setText("\n".join("\t".join(row) for row in (
                rs.frequency_table(self.view.rows).headers, *rs.frequency_table(self.view.rows).rows))))
            fold.inner.addWidget(copy, 0, Qt.AlignmentFlag.AlignLeft)

    def _checks_row(self) -> QWidget:
        """The two further calculations of a fixed-nu12 result: the page's own actions."""
        holder, box = column(6)
        row = QHBoxLayout()
        inputs, stability = QPushButton("Assess input uncertainty"), QPushButton("Check stability")
        inputs.setObjectName("previewUncertainty")
        stability.setObjectName("previewStability")
        stability.setToolTip("Repeats the calculation with each estimation record left out once.")
        inputs.setToolTip("Repeats the calculation with one entered value changed at a time.")
        inputs.clicked.connect(lambda: self.session.engine.run_uncertainty())
        stability.clicked.connect(lambda: self.session.engine.run_stability())
        row.addWidget(inputs)
        row.addWidget(stability)
        row.addStretch(1)
        box.addLayout(row)
        why = label("", "note")
        box.addWidget(why)
        self.checks = (inputs, stability, why)
        self._refresh_checks()
        return holder

    def _refresh_checks(self) -> None:
        if getattr(self, "checks", None) is None:
            return
        inputs, stability, why = self.checks
        engine = self.session.engine
        inputs.setEnabled(engine.uncertainty_button.isEnabled())
        stability.setEnabled(engine.stability_button.isEnabled())
        why.setText("" if self.session.busy() or inputs.isEnabled() else
                    "Input uncertainty needs one single solution; this result has none.")
        why.setVisible(bool(why.text()))


__all__ = ["FrequenciesPage", "ResultsPage", "SetupPage"]
