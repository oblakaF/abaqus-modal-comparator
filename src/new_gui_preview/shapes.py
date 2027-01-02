"""Mode shapes: where the measurement points lie on the plate, and a measured shape beside a calculated one."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QPushButton, QWidget

from new_gui import research_tuning_model as rm
from new_gui.tuning_widgets import WrapCheck
from new_gui_preview import session as ss
from new_gui_preview.drawings import shape_pair, view_text
from new_gui_preview.widgets import Combo, GridMap, HeatMap, Picture, PlainTable, Segments, column, label
from services import research_frequency_tuning as rft
from services import standalone_plate_estimation as spe

NEEDS = ("To compare mode shapes, the program must know where the measurement points lie on the plate. This is optional: the "
         "estimate uses frequencies only.")
DOCUMENT = ("A .json with point_ids and xy_mm, or a .csv with id, x, y (mm, origin at a plate corner, x along the length).")
NOT_KEPT = "The saved result keeps the comparison numbers below, not the point drawings."
DIAGNOSTIC = ("Similarity (MAC) is shown for your judgement. It assigns nothing, excludes nothing and is not part of the "
              "estimate.")
HEADERS = ("Record", "Experimental, Hz", "Most alike model mode", "Similarity (MAC)", "Second most alike", "Note")
CHECKS = {"origin": "The blue dot is the plate corner used as origin (x = 0, y = 0)",
          "axes": "The arrows show the plate's length and width directions",
          "face": "The scan shows the plate from the measured side",
          "dof": "The measured displacement is normal to the plate"}


def mac_text(value, digits: int = 3) -> str:
    """An undefined similarity (a shape of zeros) is not a zero."""
    return "—" if value is None else f"{value:.{digits}f}"


def similarity_rows(review: dict) -> tuple:
    return tuple((str(r["record"]), f"{r['hz']:.2f}", f"{r['best_rank']} ({r['best_hz']:.2f} Hz)", mac_text(r["best_mac"]),
                  "—" if r.get("second_rank") is None else f"{r['second_rank']} ({mac_text(r['second_mac'])})",
                  "close or ambiguous" if r["ambiguous"] else "—") for r in review["records_review"])


def positions_text(mapping: dict) -> str:
    return ("The point positions are carried over from another session and not verified." if mapping["conditional"] else
            "The point positions are declared by you and not verified.")


class ReferenceView(QWidget):
    """A shape review at reference constants as one table: made before a calculation, or kept by an earlier result."""

    def __init__(self, name: str):
        super().__init__()
        holder, self.box = column(6)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(holder)
        self.review, self.parts, self.name = None, [], name

    def show_review(self, review) -> None:
        for part in self.parts:
            part.hide()
            part.setParent(None)
            part.deleteLater()
        self.parts, self.review = [], review
        if not review:
            return
        r = review["reference"]
        for part in (label(f"At the reference constants E1 {r['E1']:g}, E2 {r['E2']:g}, G12 {r['G12']:g} MPa, which are entered, "
                           "not estimated. " + DIAGNOSTIC + " " + positions_text(review["mapping"]), "note"),
                     PlainTable(HEADERS, similarity_rows(review), self.name + "Table")):
            self.parts.append(part)
            self.box.addWidget(part)


class SolutionShapes(QWidget):
    """The measured shape of a record beside the shape of a model mode of ONE solution, at its own fitted values, and the
    similarity of every record with every mode of that solution."""

    asked = Signal()  # show the page where the points are placed
    compare = Signal()

    def __init__(self):
        super().__init__()
        self.holder, self.box = column(8)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.holder)
        self.view = self.record = self.rank = self.picture = self.map = self.caption = self.by_solution = None
        self.item = None

    def show_view(self, view, record=None, can_compare=False, problem: str = "", live: bool = True) -> None:
        """``record``: the one shown before, kept when another solution is displayed."""
        self.view = view
        comparison = view.comparison
        self.item = next((s for s in comparison["solutions"] if s["number"] == view.current.number), None) if comparison else None
        if self.item is None or self.item["shapes"] is None:
            self._without(can_compare, problem, live)
            return
        shapes = self.item["shapes"]
        row = QWidget()
        line = QHBoxLayout(row)
        line.setContentsMargins(0, 0, 0, 0)
        self.record = Combo([(r, f"Record {r}, {hz:.1f} Hz") for r, hz in shapes["records"]], "previewShapeRecord",
                            "Experimental record whose shape is shown")
        self.rank = Combo([(r, f"Mode {r}, {hz:.1f} Hz") for r, hz in zip(shapes["ranks"], shapes["ritz_hz"])], "previewShapeMode",
                          "Model mode of the displayed solution shown beside it")
        for text, item in (("Experiment", self.record), (f"Solution {view.current.letter}", self.rank)):
            line.addWidget(label(text, "muted", False))
            line.addWidget(item)
            line.addSpacing(10)
        line.addStretch(1)
        self.box.addWidget(row)
        self.caption = label("")
        self.box.addWidget(self.caption)
        self.doubt = label("", "note")
        self.box.addWidget(self.doubt)
        self.picture = Picture(self._draw, 310, "previewShapePicture", "This pair cannot be drawn.")
        self.box.addWidget(self.picture)
        if comparison.get("display"):
            self.box.addWidget(label(view_text(comparison), "note"))
        self.box.addWidget(label(f"Similarity (MAC) of every record with every mode of solution {view.current.letter}", "groupTitle"))
        self.assigned = {r["record"]: r["rank"] for r in self.item["rows"]}
        marks = [(k, self.assigned[r] - 1) for k, (r, _hz) in enumerate(shapes["records"])
                 if self.assigned.get(r) and self.assigned[r] <= len(shapes["ranks"])]
        self.map = HeatMap([f"{r} · {hz:.1f} Hz" for r, hz in shapes["records"]],
                           [f"{r}\n{hz:.{1 if hz < 1000 else 0}f}" for r, hz in zip(shapes["ranks"], shapes["ritz_hz"])], shapes["mac"],
                           name="previewMacMap", title=f"Similarity of the records with the modes of solution {view.current.letter}",
                           marks=marks, tip=self._tip)
        self.map.pressed.connect(self._pressed)
        self.box.addWidget(self.map)
        self.box.addWidget(label("Rows: experimental records. Columns: model modes with their frequency in Hz. Outlined: your "
                                 "assignment. " + DIAGNOSTIC + " " + positions_text(shapes["mapping"]), "note"))
        self._compared_table()
        self.record.currentIndexChanged.connect(lambda _i: self._record_changed())
        self.rank.currentIndexChanged.connect(lambda _i: self._pair_changed())
        if record is not None:
            self.record.blockSignals(True)
            self.record.choose(record)
            self.record.blockSignals(False)
        self._record_changed()

    def _without(self, can_compare: bool, problem: str, live: bool) -> None:
        """No shape can be shown: exactly what is missing, and the way to it."""
        review, saved = self.view.review, self.view.comparison
        said = problem or (saved or {}).get("shapes_problem") or "The position of the measurement points on the plate is not stated."
        self.box.addWidget(label("This saved result holds no mode shapes." if not live else "Mode shapes are not compared yet."
                                 + ("" if can_compare else " " + said), "muted"))
        if live:
            row = QHBoxLayout()
            button = QPushButton("Compare mode shapes" if can_compare else "Place the measurement points…")
            button.setObjectName("previewCompareSolutions" if can_compare else "previewPlacePoints")
            button.clicked.connect(self.compare.emit if can_compare else self.asked.emit)
            row.addWidget(button)
            row.addStretch(1)
            self.box.addLayout(row)
        if review:
            table = ReferenceView("previewReference")
            table.show_review(review)
            self.box.addWidget(table)

    def _compared_table(self) -> None:
        """The similarity of every record with its assigned mode, solution by solution."""
        shown = [(s, next(i for i in self.view.comparison["solutions"] if i["number"] == s.number)) for s in self.view.primary]
        if self.view.current not in self.view.primary:
            shown.append((self.view.current, self.item))
        if len(shown) < 2 or any(item["shapes"] is None for _s, item in shown):
            return
        rows = []
        for k, (record, hz) in enumerate(self.item["shapes"]["records"]):
            cells = [str(record), f"{hz:.2f}"]
            for _s, item in shown:
                rank = next(r["rank"] for r in item["rows"] if r["record"] == record)
                mac = item["shapes"]["mac"][k]
                best = max(range(len(mac)), key=lambda at: -1.0 if mac[at] is None else mac[at]) + 1
                cells.append("—" if rank is None or rank > len(mac) or mac[rank - 1] is None else f"{mac[rank - 1]:.3f}"
                             + ("" if best == rank else f" (most alike: mode {best}, {mac[best - 1]:.3f})"))
            rows.append(tuple(cells))
        self.box.addWidget(label("Similarity with the assigned mode, solution by solution", "groupTitle"))
        self.by_solution = PlainTable(("Record", "Experimental, Hz", *(f"Solution {s.letter}" for s, _i in shown)), tuple(rows),
                                      "previewBySolution")
        self.box.addWidget(self.by_solution)
        self.box.addWidget(label("For comparison only. A higher similarity does not select a solution or a material direction.", "note"))

    # ------------------------------------------------------------------------------------------ the shown pair

    def _place(self) -> tuple:
        shapes = self.item["shapes"]
        return ([r for r, _hz in shapes["records"]].index(self.record.currentData()), shapes["ranks"].index(self.rank.currentData()))

    def _tip(self, row: int, col: int) -> str:
        shapes = self.item["shapes"]
        (record, hz), rank, model = shapes["records"][row], shapes["ranks"][col], shapes["ritz_hz"][col]
        return (f"Record {record}, {hz:.2f} Hz\nMode {rank}, {model:.2f} Hz ({100 * (model / hz - 1):+.2f} %)\nMAC "
                f"{mac_text(shapes['mac'][row][col], 4)}")

    def _pressed(self, row: int, col: int) -> None:
        shapes = self.item["shapes"]
        self.record.blockSignals(True)
        self.record.choose(shapes["records"][row][0])
        self.record.blockSignals(False)
        self.rank.blockSignals(True)
        self.rank.choose(shapes["ranks"][col])
        self.rank.blockSignals(False)
        self._pair_changed()

    def _record_changed(self) -> None:
        """The mode shown beside a record is the one it is assigned to; for a record without one, the most alike."""
        shapes, record = self.item["shapes"], self.record.currentData()
        row = next(r for r in shapes["records_review"] if r["record"] == record)
        rank = self.assigned.get(record)
        self.rank.blockSignals(True)
        self.rank.choose(rank if rank in shapes["ranks"] else row["best_rank"])
        self.rank.blockSignals(False)
        self._pair_changed()

    def _pair_changed(self) -> None:
        shapes, (row, col) = self.item["shapes"], self._place()
        (record, hz), model, rank = shapes["records"][row], shapes["ritz_hz"][col], shapes["ranks"][col]
        how = "your assignment" if self.assigned.get(record) == rank else "not the assigned mode"
        self.caption.setText(f"Experiment {hz:.2f} Hz · Solution {self.view.current.letter}, mode {rank}: {model:.2f} Hz ({how}) · "
                             f"Difference {model - hz:+.2f} Hz ({100 * (model / hz - 1):+.2f} %) · MAC "
                             f"{mac_text(shapes['mac'][row][col])} on {shapes['dof_count']} points")
        review = shapes["records_review"][row]
        said = []
        if review["ambiguous"]:
            said.append("Ambiguous: " + "; ".join(review["reasons"]) + ".")
        group = next((g for g in shapes["groups"] if rank in g["ranks"]), None)
        inside = next((g[3] for g in group["records"] if g[0] == record), None) if group else None
        if group:
            said.append("Modes " + ", ".join(map(str, group["ranks"])) + " are close in frequency and may mix"
                        + (f"; share of this record inside the group {inside:.3f}" if inside is not None else "") + ".")
        if review["real_share"] < 0.9:
            said.append(f"The measured shape is complex; the drawing holds {review['real_share']:.0%} of it, the MAC uses all.")
        self.doubt.setText(" ".join(said))
        self.doubt.setVisible(bool(said))
        self.map.choose((row, col))
        self.picture.refresh()

    def _draw(self, width: int, height: int, scale: float):
        shapes, (row, col) = self.item["shapes"], self._place()
        record, hz = shapes["records"][row]
        return shape_pair(self.view.comparison, self.item["number"], record, shapes["ranks"][col],
                          (f"Experiment, record {record}, {hz:.2f} Hz",
                           f"Solution {self.view.current.letter}, mode {shapes['ranks'][col]}, {shapes['ritz_hz'][col]:.2f} Hz"),
                          width, height, scale)


class PointsForm(QWidget):
    """Where the measurement points lie on the plate: taken from the modal file and placed by the user, or a document."""

    def __init__(self, session):
        super().__init__()
        self.session = session
        holder, box = column(8)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(holder)
        box.addWidget(label(NEEDS, "muted"))
        self.source = Segments((("file", "Points of the modal file"), ("document", "Point document")), "file", "previewPointSource",
                               "Where the point positions come from")
        self.source.changed.connect(lambda _v: self._source_changed())
        self.touched = False  # the user chose a source: it is not switched for him again
        box.addWidget(self.source)
        self.found = label("", "")
        box.addWidget(self.found)

        # ---- the points of the file
        self.of_file = QWidget()
        line = QHBoxLayout(self.of_file)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(24)
        left, form = column(7)
        right, drawing = column(4)
        line.addWidget(left, 5, Qt.AlignmentFlag.AlignTop)
        line.addWidget(right, 6, Qt.AlignmentFlag.AlignTop)
        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(3, 1)
        self.unit = Combo(ss.UNITS, "previewPointUnit", "Length unit of the points in the file")
        self.corner = Combo((("", "Choose…"), ("centred", "Grid centred on the plate (assumed)"), ("entered", "Origin corner entered")),
                            "previewPointCorner", "Where the plate lies in the scan")
        self.turn = Combo((("", "Choose…"), ("ccw", "Counterclockwise from the length"), ("cw", "Clockwise from the length")),
                          "previewPointTurn", "Side of the width direction in the scan")
        self.numbers = {}
        for key, caption, unit in (("x", "Origin corner, scan x", "mm"), ("y", "Origin corner, scan y", "mm"),
                                   ("angle", "Length direction to scan x", "degrees")):
            item = QLineEdit()
            item.setObjectName(f"previewPoint_{key}")
            item.setAccessibleName(f"{caption}, {unit}")
            item.setFixedWidth(84)
            item.textChanged.connect(lambda text, k=key: session.set_place(k, text.strip()))
            self.numbers[key] = item
        self.captions = {}
        for row, (key, caption, item, unit) in enumerate((
                ("unit", "Unit", self.unit, ""), ("angle", "Length direction", self.numbers["angle"], "° to scan x"),
                ("turn", "Width direction", self.turn, ""), ("corner", "Position", self.corner, ""),
                ("x", "Corner x", self.numbers["x"], "mm"), ("y", "Corner y", self.numbers["y"], "mm"))):
            self.captions[key] = (label(caption, "", False), label(unit, "unit", False))
            grid.addWidget(self.captions[key][0], row, 0)
            grid.addWidget(item, row, 1, 1, 1 if unit else 3, Qt.AlignmentFlag.AlignLeft)
            if unit:
                grid.addWidget(self.captions[key][1], row, 2)
        for key, combo in (("unit", self.unit), ("corner", self.corner), ("turn", self.turn)):
            combo.currentIndexChanged.connect(lambda _i, k=key, c=combo: session.set_place(k, c.currentData()))
        form.addLayout(grid)
        self.basis = QLineEdit()
        self.basis.setObjectName("previewPointBasis")
        self.basis.setAccessibleName("What the placement rests on")
        self.basis.setPlaceholderText("rests on, for example: photo of the setup, measured margins")
        self.basis.textChanged.connect(lambda text: session.set_place("evidence", text))
        form.addWidget(self.basis)
        self.confirm = {}
        for key, text in CHECKS.items():
            check = WrapCheck(text)
            check.setObjectName(f"previewPointCheck_{key}")
            check.clicked.connect(lambda on, k=key: session.set_point_check(k, on))
            self.confirm[key] = check
            form.addWidget(check)
        self.map = GridMap("previewGrid")
        drawing.addWidget(self.map)
        self.grid_text = label("", "note")
        drawing.addWidget(self.grid_text)
        box.addWidget(self.of_file)

        # ---- a document
        self.of_document, inner = column(6)
        inner.addWidget(label(DOCUMENT, "note"))
        row = QHBoxLayout()
        self.choose = QPushButton("Choose point document…")
        self.choose.setObjectName("previewPoints")
        self.choose.clicked.connect(lambda: self._choose())
        self.document = label("", "muted")
        self.remove = QPushButton("Remove")
        self.remove.setObjectName("link")
        self.remove.clicked.connect(lambda: session.engine.clear_points())
        row.addWidget(self.choose)
        row.addWidget(self.document, 1)
        row.addWidget(self.remove)
        inner.addLayout(row)
        self.statements, stated = column(6)
        stated.addWidget(label("State what the positions rest on. The program verifies none of it.", "note"))
        self.evidence, self.carryover = QLineEdit(), QLineEdit()
        for item, name, caption, words in (
                (self.evidence, "previewEvidence", rm.MAPPING_EVIDENCE, "where the coordinates come from, for example: scan grid drawing"),
                (self.carryover, "previewCarryover", rm.MAPPING_CARRYOVER, "another session: why the same points apply")):
            item.setObjectName(name)
            item.setAccessibleName(caption)
            item.setPlaceholderText(words)
        stated.addWidget(self.evidence)
        self.checks = {}
        for key, text, hint in (("frame", rm.MAPPING_FRAME_CHECK, rm.MAPPING_FRAME_TEXT),
                                ("normal", rm.MAPPING_NORMAL_CHECK, ""), ("session", rm.MAPPING_SESSION_CHECK, rm.MAPPING_SESSION_TEXT)):
            check = WrapCheck(text)
            check.setObjectName(f"previewMap_{key}")
            check.setToolTip(hint)
            check.toggled.connect(lambda _on: self._stated())
            self.checks[key] = check
            stated.addWidget(check)
        stated.addWidget(self.carryover)
        for item in (self.evidence, self.carryover):
            item.textChanged.connect(lambda _t: self._stated())
        inner.addWidget(self.statements)
        box.addWidget(self.of_document)

        self.state = label("", "")
        box.addWidget(self.state)
        row = QHBoxLayout()
        self.compare = QPushButton("Compare at the reference constants")
        self.compare.setObjectName("previewCompareShapes")
        self.compare.setToolTip("Needs the reference constants on Setup. After a calculation every solution is compared at its own values.")
        self.compare.clicked.connect(lambda: self._compare())
        self.save = QPushButton("Export comparison…")
        self.save.setObjectName("previewExportShapes")
        self.save.clicked.connect(lambda: session.engine.export_shape_review())
        row.addWidget(self.compare)
        row.addWidget(self.save)
        row.addStretch(1)
        box.addLayout(row)
        self.track = WrapCheck("Follow these reviewed modes during the calculation")
        self.track.setObjectName("previewTrack")
        self.track.setToolTip(rm.TRACK_TEXT)
        self.track.clicked.connect(lambda on: session.engine.track_check.setChecked(on))
        box.addWidget(self.track)
        self.view = ReferenceView("previewReview")
        box.addWidget(self.view)

    # ------------------------------------------------------------------------------------------ entering

    def _source_changed(self) -> None:
        self.touched = True
        engine = self.session.engine
        if engine.mapping is not None:  # the positions of one source are never mixed with those of another
            engine.clear_points()
        for key in ss.POINT_CHECKS:
            self.session.point_checks[key] = False
        self.session.push()

    def _choose(self) -> None:
        if self.session.engine.choose_points_file():
            self._stated()

    def _stated(self) -> None:
        if self.session.uses_file_points():
            return
        self.session.engine.set_mapping(evidence=self.evidence.text(), carryover=self.carryover.text(),
                                        **{key: check.isChecked() for key, check in self.checks.items()})

    def _compare(self) -> None:
        self.session.push()
        self.session.engine.review_shapes()

    # ------------------------------------------------------------------------------------------ showing

    def _follow(self, widget, value) -> None:
        """Show what the session holds without entering it again."""
        widget.blockSignals(True)
        if isinstance(widget, Combo):
            widget.setCurrentIndex(max(widget.findData(value), 0))
        elif isinstance(widget, QLineEdit):
            if widget.text().strip() != value.strip():
                widget.setText(value)
        else:
            widget.setChecked(value)
        widget.blockSignals(False)

    def refresh(self) -> None:
        s, engine, free = self.session, self.session.engine, not self.session.busy()
        geometry, mapping, own = s.geometry(), engine.mapping, s.uses_file_points()
        document = mapping is not None and not own
        if document or (geometry is None and not self.touched):
            self.source.choose("document")
        elif own or (geometry is not None and not self.touched):
            self.source.choose("file")
        from_file = self.source.value() == "file"
        for button in self.source.buttons.values():
            button.setEnabled(free)
        self.of_file.setVisible(from_file and geometry is not None)
        self.of_document.setVisible(not from_file)
        if geometry is None:
            self.found.setText("The modal file gives no usable point positions. " + s.geometry_problem())
        else:
            self.found.setText(f"The modal file holds the positions of its {len(geometry.point_ids)} measurement points, in the "
                               "frame of the scan. Where the plate lies in that frame is not in the file: state it here.")
        self.found.setVisible(from_file or geometry is None)
        if from_file and geometry is not None:
            self._refresh_file(geometry, free)
        self._refresh_document(mapping if document else None, free)
        ready = s.points_ready()
        words = ""
        if from_file and geometry is not None:
            missing = s.points_missing()
            words = s.points_refusal or ("Still needed: " + "; ".join(missing) + "." if missing else
                                         "The points are placed. The shapes of every solution are compared on Results.")
        elif document and ready:
            words = "The points are placed. The shapes of every solution are compared on Results."
        self.state.setText(words)
        self.state.setVisible(bool(words))
        review = engine.review if engine.review is not None and engine.review.get("schema") == spe.SHAPE_SCHEMA else None
        constants = s.workflow == ss.ISOTROPIC or all(s.texts[key].strip() for key in ("E1", "E2", "G12"))
        self.compare.setVisible(ready and constants and s.workflow == ss.ORTHOTROPIC)
        self.compare.setEnabled(free)
        self.save.setVisible(review is not None)
        self.track.setVisible(review is not None and s.workflow == ss.ORTHOTROPIC and s.mode != ss.WITH_NU)
        if engine.reg_fields:
            self.track.setChecked(engine.track_check.isChecked())
        self.view.setVisible(review is not None)
        if review is not self.view.review:
            self.view.show_review(review)

    def _refresh_file(self, geometry, free: bool) -> None:
        s = self.session
        for key, widget in (("unit", self.unit), ("corner", self.corner), ("turn", self.turn), ("evidence", self.basis),
                            *self.numbers.items()):
            self._follow(widget, s.place[key])
            widget.setEnabled(free)
        for key in ("x", "y"):
            for widget in (*self.captions[key], self.numbers[key]):
                widget.setVisible(s.place["corner"] == "entered")
        placement, _missing = s.placement()
        unit = float(s.place["unit"] or 0.0)
        size = [ss.number(s.texts[key]) for key in ("length", "width")]
        outline, outside, facts = None, (), []
        if placement is not None:
            xy = spe.placed_points(geometry, placement, *size)
            outline = spe.plate_outline(placement, geometry, *size)
            outside = [k for k, (x, y) in enumerate(xy) if not (-1e-5 * size[0] <= x <= size[0] * (1 + 1e-5)
                                                                and -1e-5 * size[1] <= y <= size[1] * (1 + 1e-5))]
            facts.append(f"{len(outside)} points lie outside the plate: this placement cannot be used." if outside else
                         "Margins to the plate edges: " + ", ".join(f"{v:.1f}" for v in (
                             xy[:, 0].min(), size[0] - xy[:, 0].max(), xy[:, 1].min(), size[1] - xy[:, 1].max()))
                         + " mm (x = 0, x = length, y = 0, y = width).")
        self.map.show_points(geometry.xyz[:, :2] * (unit or 1.0), geometry.point_ids, outline, outside,
                             ("scan x, mm", "scan y, mm") if unit else ("scan x, file units", "scan y, file units"),
                             " ".join(facts))
        facts.append(f"The sides of the point grid run at {geometry.grid_angle_deg:g}° and {geometry.grid_angle_deg + 90:g}° to "
                     f"scan x (a property of the grid). Unit: {geometry.unit_text}.")
        self.grid_text.setText(" ".join(facts))
        for key, check in self.confirm.items():
            check.setChecked(s.point_checks[key])
            check.setEnabled(free and (key == "dof" or placement is not None and not outside))

    def _refresh_document(self, mapping, free: bool) -> None:
        if mapping is None and (self.evidence.text() or any(c.isChecked() for c in self.checks.values())):
            for widget in (self.evidence, self.carryover):  # the statements were about the document that is gone
                self._follow(widget, "")
            for check in self.checks.values():
                self._follow(check, False)
        self.choose.setEnabled(free and bool(self.session.records))
        self.document.setText("" if mapping is None else f"{mapping.source.get('file', '')} · {len(mapping.point_ids)} points")
        self.remove.setVisible(mapping is not None)
        self.statements.setVisible(mapping is not None)
        self.carryover.setVisible(not self.checks["session"].isChecked())


__all__ = ["PointsForm", "ReferenceView", "SolutionShapes"]
