"""The three pages of the preview: Setup, Frequencies, Results."""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
                               QVBoxLayout, QWidget)

from new_gui.thickness_widgets import PREVIEW_NAMES, ThicknessEditor
from new_gui.tuning_widgets import WrapCheck
from new_gui_preview import results as rs
from new_gui_preview import session as ss
from new_gui_preview.shapes import PointsForm, SolutionShapes
from new_gui_preview.widgets import (ERRORS, FREQUENCIES, Combo, Fold, FrequencyChart, HeatMap, ModeOption, Picture, PlainTable,
                                     Segments, SpanChart, column, label, rename, restyle, rule)
from services import research_frequency_tuning as rft
from services import thickness_study as ts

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

    def lead_to(self, widget, fold=None) -> None:
        """Bring an entry into view and put the cursor there."""
        if fold is not None:
            fold.expand()
        QTimer.singleShot(0, lambda: (self.ensureWidgetVisible(widget, 40, 80), widget.setFocus(Qt.FocusReason.OtherFocusReason)))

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
        self.fitted_set = Combo((("", ""),), "previewFittedSet", "Curve-fitted set of the modal file")
        self.fitted_set.activated.connect(lambda index: session.engine.choose_plate_file(session.engine.plate_path, index))
        left.addLayout(grid)
        left.addWidget(self.fitted_set, 0, Qt.AlignmentFlag.AlignLeft)
        self._sets = ()
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(7)
        grid.setColumnMinimumWidth(0, 92)
        grid.setColumnStretch(3, 1)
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
                self.nu_kind = Combo(ss.NU_KINDS, "previewNuKind", "Poisson ratio: measured, or a research assumption")
                self.nu_kind.currentIndexChanged.connect(lambda _i: self._kind("nu12", self.nu_kind))
                grid.addWidget(self.nu_kind, line, 2, 1, 2, Qt.AlignmentFlag.AlignLeft)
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

        self.numeric = Fold("Advanced settings", "Advanced settings (optional)")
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
                                                     ("iso", "Reference ν where the mode ranks are read (numerical, not a result)",
                                                      "previewIsoReference"),
                                                     ("nu", "ν12 where the mode ranks are read", "previewNuPoint"),
                                                     ("ratio", "G12 / E where the mode ranks are read", "previewRatioPoint"),
                                                     ("sd", "Declared SD of ln f (optional)", "previewSd"),
                                                     ("degree", "Basis degree of the plate model (4 to 24)", "previewDegree"))):
            words, item = label(caption, "", False), field(name, caption)
            item.setText({"factor": session.factor, "degree": session.degree, "iso": session.iso_reference,
                          **session.nu_point}[key])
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
        self.ranges.inner.addWidget(label("Lowest and highest value each quantity may have, as you measured it. They show what "
                                          "mass and thickness do to every solution; the estimate does not use them.", "note"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(4, 1)
        for place, text in enumerate(("", "Lowest", "Highest", "This value is")):
            grid.addWidget(label(text, "columnHead", False), 0, place)
        self.range_fields, self.own_kinds = {}, {}
        self.range_rows = {}
        for line, (key, caption, unit) in enumerate((*ss.GEOMETRY, ("nu12", "ν12", "")), start=1):
            self.range_rows[key] = [label(f"{caption}{', ' + unit if unit else ''}", "", False)]
            grid.addWidget(self.range_rows[key][0], line, 0)
            for place, end in enumerate(("low", "high"), start=1):
                item = field(f"previewRange_{end}_{key}", f"{caption}: {'lowest' if end == 'low' else 'highest'} value")
                item.textChanged.connect(lambda text, k=f"{end}_{key}": session.set_range(k, text))
                grid.addWidget(item, line, place)
                self.range_rows[key].append(item)
                self.range_fields[f"{end}_{key}"] = item
            if key == "nu12":
                continue  # stated beside its value
            kind = Combo((("", "as stated above"), (ss.MEASURED, "measured"), (ss.DECLARED, "declared")), f"previewKind_{key}",
                         f"{caption}: measured or declared")
            kind.currentIndexChanged.connect(lambda _i, k=key, c=kind: self._kind(k, c))
            grid.addWidget(kind, line, 3)
            self.own_kinds[key] = kind
        self.ranges.inner.addLayout(grid)
        self.box.addSpacing(6)
        folds, line = column(0)
        self.thickness = Fold("Thickness distribution", "Thickness distribution (optional)")
        self.editor = ThicknessEditor(session.engine, PREVIEW_NAMES, "previewThickness")
        self.thickness.inner.addWidget(self.editor)
        for fold in (self.thickness, self.numeric, self.reference, self.ranges):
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
        if key in ("factor", "degree", "iso"):
            setattr(self.session, "iso_reference" if key == "iso" else key, text.strip())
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
                    ("ν", rs.FIXED if held else rs.ESTIMATED, (nu or "enter a value") if held else "—"),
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
        titles, place = s.engine.fitted_sets()
        if titles != self._sets:
            self._sets = titles
            self.fitted_set.clear()
            self.fitted_set.addItems(list(titles))
        if titles:
            self.fitted_set.setCurrentIndex(place)
        self.fitted_set.setVisible(len(titles) > 1)
        self.fitted_set.setEnabled(free)
        marks, categories = s.marks(), s.categories()
        for key, item in self.fields.items():
            item.setEnabled(free and not (key == "nu12" and with_nu))
            wrong = bool(s.texts[key].strip()) and key in marks and "Measured or Declared" not in marks[key]
            if bool(item.property("problem")) != wrong:
                item.setProperty("problem", wrong)
                restyle(item)
            item.setToolTip(marks.get(key, "") if wrong else "")
        words, held = {ss.MEASURED: "measured", ss.DECLARED: "declared", "": ""}, s.nu_held()
        for key, item in self.kinds.items():
            item.setText("" if key == "nu12" else words.get(categories.get(key, ""), ""))
        self.nu_name.setText("Fixed ν" if iso else "Fixed ν12")
        for widget in (self.nu_name, self.fields["nu12"], self.nu_kind):  # where it is estimated there is nothing to enter
            widget.setVisible(held)
        self.nu_kind.setEnabled(free)
        self.nu_kind.setProperty("problem", bool(s.texts["nu12"].strip()) and not self.nu_kind.currentData())
        restyle(self.nu_kind)
        if any("reference" in text.lower() for _page, text, _key in s.missing()):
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
            on = (key == "degree" or (key == "factor" and bool(shown)) or (key in s.nu_point and with_nu)
                  or (key == "iso" and s.mode == ss.ISO_NU))
            words_.setVisible(on)
            item.setVisible(on)
            item.setEnabled(free)
        for key, widgets in self.range_rows.items():
            for widget in widgets:  # the other inputs are assessed by repeated fits of the fixed-ν12 forms only
                widget.setVisible(key in ("thickness", "mass") or (not iso and not with_nu))
            if key in self.own_kinds:
                self.own_kinds[key].setVisible(True)

    def focus_on(self, key: str) -> None:
        if key == "load":
            self.lead_to(self.load)
        elif key == "thickness_points":
            self.lead_to(self.editor.method, self.thickness)
        elif key == "search":
            shown = ss.FITTED.get(self.session.mode, ("G12",))
            self.lead_to(self.search[shown[0]][1], self.numeric)
        else:
            fold = self.reference if key in ("E1", "E2", "G12") else None
            self.lead_to({"origin": self.origin, "source": self.origin, "origin_text": self.origin_text, "nu_kind": self.nu_kind}.get(
                key) or self.fields.get(key, self.fields["length"]), fold)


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
        self.repeated = label("", "warningText")
        right.addWidget(self.repeated)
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
        self.shapes = Fold("Measurement points for mode shapes (optional)", "Measurement points for mode shapes")
        self.form = PointsForm(session)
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
                               + (" In this mode the order is read at the reference point under Advanced settings."
                                  if s.mode in (ss.WITH_NU, ss.ISO_NU) else ""))
        self.repeated.setText((s.engine.repeated_text() + " If one is the same mode, the ranks after it are one too high: correct them.")
                              if s.engine.repeated else "")
        self.repeated.setVisible(bool(s.engine.repeated))
        problem = s.assignment_problem()
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        self.confirm.setChecked(s.confirmed())
        self.confirm.setEnabled(free and not problem)
        self.reset.setEnabled(free and (any(s.ranks.get(r) != str(d) for r, d in default.items())))
        self.form.refresh()

    def focus_on(self, key: str) -> None:
        if key == "points":
            self.lead_to(self.form.source.buttons[self.form.source.value()], self.shapes)
        elif self.ranks:
            bare = next((r for r in self.ranks if not self.session.ranks.get(r, "")), next(iter(self.ranks)))
            self.lead_to(self.ranks[bare] if key == "ranks" else self.confirm)


# ==================================================================================================== Results

SWITCH_NOTE = "Switching changes the display only. No solution is selected or accepted."


class ResultsPage(Page):
    """One solution at a time: its parameters, errors, frequencies and shapes. Everything else is folded away."""

    def __init__(self, session, place_points=None):
        super().__init__(session)
        self.place_points = place_points or (lambda: None)
        self.empty = label("No result yet.", "muted")
        self.box.addWidget(self.empty)
        self.body = None
        self.view = self.shapes = self.switch = None
        self.chosen, self.record = None, None  # the solution and the record on display
        self.pair = {ts.UNIFORM: 1, ts.VARIABLE: 1}  # of a thickness comparison: the displayed solution of each method
        self._stay = 0
        self.kind = FREQUENCIES
        self._key = self._result = None
        self.open_folds: set = set()
        self.folds: dict = {}
        self.box.addStretch(1)

    def key(self) -> tuple:
        e = self.session.engine
        return (self.session.workflow, e.result, e.block, e.stability, e.uncertainty, e.saved_path, e.nu_block, e.nu_saved_path,
                e.iso_block, e.iso_saved_path, e.review, e.comparison(), str(self.session.input_ranges()),
                str(self.session.points_ready()), str(self.session.busy()), e.thickness_study, e.shown_method, e.mode_counts, e.basis_checks)

    def refresh(self) -> None:
        key = self.key()
        if self._key is None or any(a is not b and a != b if isinstance(a, (str, type(None))) else
                                    a is not b for a, b in zip(key, self._key)):
            result = (key[0], key[1], key[2], key[6], key[8])
            if self._result is None or any(a is not b and a != b if isinstance(a, str) else a is not b
                                           for a, b in zip(result, self._result)):
                # another result: its first solution is shown, from its conclusion on; the other thickness method of the same
                # comparison keeps its own solution and the place of the page
                method, place, self._stay = self.session.engine.shown_method, self._stay, 0
                if not place:
                    self.pair = {ts.UNIFORM: 1, ts.VARIABLE: 1}
                self.chosen, self.record = (self.pair[method] if place and method else None), None
                QTimer.singleShot(0, lambda: self.verticalScrollBar().setValue(max(place - 1, 0)))
            self._key, self._result = key, result
            self._show(self._view())
        self.empty.setVisible(self.view is None)
        if self.view is None:
            self.empty.setText("Calculating…" if self.session.calculating() else "No result for the current entries. Press "
                               "Calculate, or open a saved result.")
        else:
            self._refresh_checks()

    def _view(self):
        return rs.view_of(self.session.engine, self.session.input_ranges(), self.chosen,
                          (self.pair[ts.UNIFORM], self.pair[ts.VARIABLE]))

    def show_method(self, method: str) -> None:
        """Display the result of the other thickness method; both stay as they were calculated."""
        if self.view is not None and method != self.view.method:
            self._stay = self.verticalScrollBar().value() + 1
            if not self.session.engine.show_method(method):
                self._stay = 0

    def show_solution(self, number: int) -> None:
        """Display another solution; the reader stays at the same place of the page."""
        if self.view is None or number == self.view.current.number:
            return
        self.chosen, place = number, self.verticalScrollBar().value()
        if self.shapes is not None and self.shapes.record is not None:
            self.record = self.shapes.record.currentData()
        if self.view.method:
            self.pair[self.view.method] = number
        self.session.engine.show_solution(number)  # the further checks belong to the displayed solution
        self._show(self._view())
        QTimer.singleShot(0, lambda: self.verticalScrollBar().setValue(place))
        if self.switch is not None and str(number) in self.switch.buttons:
            self.switch.buttons[str(number)].setFocus()

    def _show(self, view) -> None:
        if self.shapes is not None and self.shapes.record is not None and self.chosen is not None:
            self.record = self.shapes.record.currentData()
        self.view = view
        if self.body is not None:
            self.body.hide()
            self.body.setParent(None)
            self.body.deleteLater()
            self.body = None
        self.splits, self.folds, self.checks, self.shapes, self.switch = [], {}, None, None, None
        self.count_button = self.basis_button = None
        if view is None:
            return
        self.body, box = column(14)
        self.box.insertWidget(1, self.body)
        box.addWidget(self._banner(view))
        if view.method:
            box.addWidget(self._methods(view))
        if len(view.solutions) > 1:
            box.addWidget(self._switcher(view))

        line = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        line.setSpacing(32)
        self.parameters = PlainTable(("Parameter", "Value", "Status", "Range or uncertainty"), view.parameters, "previewParameters")
        line.addWidget(self.parameters, 3, Qt.AlignmentFlag.AlignTop)
        line.addWidget(self._errors(view), 0, Qt.AlignmentFlag.AlignTop)
        box.addLayout(line)
        self.splits.append((line, 32))
        box.addWidget(self._state_line(view))

        head = QHBoxLayout()
        head.addWidget(label("Experiment and model", "groupTitle", False))
        head.addStretch(1)
        self.chart_kind = Segments(((FREQUENCIES, "Frequencies"), (ERRORS, "Relative error")), self.kind, "previewChart", "Chart")
        self.chart_kind.changed.connect(self.show_chart)
        head.addWidget(self.chart_kind)
        box.addLayout(head)
        self.chart = FrequencyChart()
        self.chart.show_rows(view.rows, self.kind)
        self.chart.setVisible(bool(view.rows))
        box.addWidget(self.chart)
        if not view.rows:
            box.addWidget(label(rs.NOT_COMPARED, "muted"))
        box.addWidget(label("Mode shapes", "groupTitle"))
        self.shapes = SolutionShapes()
        session = self.session
        ready = session.points_ready()
        self.shapes.show_view(view, self.record, ready and not view.saved and not session.busy(),
                              "" if ready else session.geometry_problem(), not view.saved)
        self.shapes.asked.connect(lambda: self.place_points())
        self.shapes.compare.connect(lambda: session.compare())
        box.addWidget(self.shapes)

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

    def _banner(self, view) -> QFrame:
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
        return banner

    def _methods(self, view) -> QWidget:
        """Uniform or measured thickness: which of the two results is on display."""
        study = self.session.engine.thickness_study
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(label("Thickness", "groupTitle", False))
        self.method = Segments(((ts.UNIFORM, "Uniform (U)"), (ts.VARIABLE, "Measured (V)")), view.method, "previewThicknessShown",
                               "Result shown")
        self.method.changed.connect(self.show_method)
        self.method.buttons[ts.VARIABLE].setEnabled(ts.VARIABLE in study["results"] and not self.session.busy())
        row.addWidget(self.method)
        row.addWidget(label("Comparison incomplete. " + study["incomplete"] if study["incomplete"] else
                            "Both were estimated from the same records. Neither is selected.",
                            "warningText" if study["incomplete"] else "note"), 1)
        return holder

    def _state_line(self, view) -> QWidget:
        """The state of the result in five short entries."""
        holder = QWidget()
        holder.setObjectName("previewStatus")
        grid = QGridLayout(holder)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(0)
        for place, (name, state) in enumerate(view.status):
            grid.addWidget(label(name, "columnHead", False), 0, place, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(label(state, "muted"), 1, place, Qt.AlignmentFlag.AlignTop)
            grid.setColumnStretch(place, 1)
        return holder

    def _switcher(self, view) -> QWidget:
        """The solutions within the diagnostic level; another one only while it is on display."""
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        shown = list(view.primary) + ([] if view.current in view.primary else [view.current])
        row.addWidget(label("Solution", "groupTitle", False))
        self.switch = Segments([(str(s.number), s.letter) for s in shown], str(view.current.number), "previewSolution", "Show solution")
        self.switch.changed.connect(lambda number: self.show_solution(int(number)))
        row.addWidget(self.switch)
        rest = len(view.solutions) - len(view.primary)
        self.switch_note = label(
            ("" if view.current.within else f"Solution {view.current.letter} is above the {rs.rft.MISFIT_RMS:.0%} diagnostic level. ")
            + SWITCH_NOTE + (f" {rs._count(rest, 'further solution')} under Advanced diagnostics." if rest else ""),
            "note" if view.current.within else "warningText")
        row.addWidget(self.switch_note, 1)
        return holder

    def _errors(self, view) -> QWidget:
        metrics = QWidget()
        grid = QGridLayout(metrics)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(0)
        used = {word: sum(r.use == word for r in view.solutions[0].rows) for word in ("Estimate", "Check")}
        self.metrics = {}
        for place, (word, caption, value) in enumerate((("Estimate", "Estimation error (RMS)", view.rms_estimate),
                                                        ("Check", "Prediction error (RMS)", view.rms_check))):
            number = label(rs.percent(value), "metric", False)
            grid.addWidget(label(caption, "columnHead", False), 0, place)
            grid.addWidget(number, 1, place)
            grid.addWidget(label(f"{used[word]} records" + ("" if word == "Estimate" else ", kept back"), "note", False), 2, place)
            self.metrics[word] = number
        return metrics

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
        if section.key == "uncertainty" and self.view.kind == "fixed" and not self.view.saved:
            fold.inner.addWidget(self._checks_row())
        if section.key == "advanced":
            self._fill_others(fold)
        if section.heat:
            heat = section.heat
            fold.inner.addWidget(HeatMap(heat["rows"], heat["columns"], heat["values"], name="previewSensitivityMap", form="{:+.2f}",
                                         title="Sensitivity of the model frequencies", top=heat["top"], widest=130,
                                         tip=lambda r, c, h=heat: f"{h['rows'][r]}, {h['columns'][c]}: "
                                         + ("not defined" if h["values"][r][c] is None else f"{h['values'][r][c]:+.4f}")))
        if section.spans:
            fold.inner.addWidget(SpanChart(section.spans, "previewSpans"))
        if section.note:
            fold.inner.addWidget(label(section.note, "muted"))
        if section.picture is not None:
            fold.inner.addWidget(Picture(section.picture, 300, f"previewPicture_{section.key}"))
        if section.key == "counts" and not self.view.saved:
            fold.inner.addWidget(self._count_button(), 0, Qt.AlignmentFlag.AlignLeft)
        if section.key == "basis" and not self.view.saved:
            fold.inner.addWidget(self._basis_button(), 0, Qt.AlignmentFlag.AlignLeft)
        if section.shape_records:
            self._fill_shapes(fold, section)
        holder = fold
        if section.heat and section.tables:  # the picture says it; the numbers are one press away
            holder = Fold(section.tables[0].caption, f"{section.title}: exact numbers")
            fold.inner.addWidget(holder)
        for k, table in enumerate(section.tables):
            if table.caption and holder is fold:
                holder.inner.addWidget(label(table.caption, "groupTitle"))
            holder.inner.addWidget(PlainTable(table.headers, table.rows, f"previewTable_{section.key}_{k}",
                                              range(2, 7) if section.key == "frequencies" else ()))
            if table.note:
                holder.inner.addWidget(label(table.note, "note"))
        if section.key == "frequencies" and section.tables:
            copy = QPushButton("Copy the frequency table")
            copy.setObjectName("link")
            copy.clicked.connect(lambda: QGuiApplication.clipboard().setText("\n".join("\t".join(row) for row in (
                rs.frequency_table(self.view.rows).headers, *rs.frequency_table(self.view.rows).rows))))
            fold.inner.addWidget(copy, 0, Qt.AlignmentFlag.AlignLeft)

    def _count_button(self) -> QPushButton:
        button = QPushButton("Estimate again from fewer records")
        button.setObjectName("previewModeCount")
        button.clicked.connect(lambda: self.session.engine.run_mode_count(self.view.current.number))
        button.setEnabled(self.session.engine.mode_count_button.isEnabled())
        self.count_button = button
        return button

    def _basis_button(self) -> QPushButton:
        button = QPushButton("Check this solution")
        button.setObjectName("previewSolutionCheck")
        button.clicked.connect(lambda: self.session.engine.run_solution_check(self.view.current.number))
        self.basis_button = button
        self._refresh_basis()
        return button

    def _refresh_basis(self) -> None:
        if getattr(self, "basis_button", None) is not None and self.view is not None:
            why = self.session.engine.check_problem(self.view.current.number)
            self.basis_button.setEnabled(not why)
            self.basis_button.setToolTip(why)

    def _fill_shapes(self, fold: Fold, section) -> None:
        """Experiment, U and V of one record in one colour scale."""
        row = QHBoxLayout()
        record = Combo(tuple((str(r), f"Record {r}") for r in section.shape_records), "previewThicknessRecord", "Record of the shapes")
        row.addWidget(label("Mode shapes", "groupTitle", False))
        row.addWidget(record)
        row.addStretch(1)
        fold.inner.addLayout(row)
        picture = Picture(section.shape_draw(section.shape_records[0]), 250, "previewThicknessShapes",
                          "No shapes: no model mode is assigned to this record.")

        def draw(_index: int) -> None:
            picture.draw = section.shape_draw(int(record.currentData()))
            picture.setFixedHeight(250)
            picture.refresh()

        record.currentIndexChanged.connect(draw)
        fold.inner.addWidget(picture)

    def _fill_others(self, fold: Fold) -> None:
        """The way to every solution above the diagnostic level."""
        others = [s for s in self.view.solutions if s not in self.view.primary]
        if not others:
            return
        row = QHBoxLayout()
        row.addWidget(label("Show a solution above the level:", "muted", False))
        for s in others[:12]:
            button = QPushButton(s.letter)
            button.setObjectName(f"previewOther_{s.number}")
            button.setAccessibleName(f"Show solution {s.letter}, above the diagnostic level")
            button.clicked.connect(lambda _on, n=s.number: self.show_solution(n))
            row.addWidget(button)
        row.addStretch(1)
        fold.inner.addLayout(row)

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
        if getattr(self, "count_button", None) is not None:
            self.count_button.setEnabled(self.session.engine.mode_count_button.isEnabled())
        self._refresh_basis()
        if getattr(self, "checks", None) is None:
            return
        inputs, stability, why = self.checks
        engine = self.session.engine
        inputs.setEnabled(engine.uncertainty_button.isEnabled())
        stability.setEnabled(engine.stability_button.isEnabled())
        why.setText("" if self.session.busy() or inputs.isEnabled() else
                    "Repeated fits need one single solution; this result has several. The exact effect of "
                    "mass and thickness on every solution is shown above.")
        why.setVisible(bool(why.text()))


__all__ = ["FrequenciesPage", "ResultsPage", "SetupPage"]
