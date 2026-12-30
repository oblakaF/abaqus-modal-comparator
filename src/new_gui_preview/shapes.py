"""Mode shapes: the statements a comparison needs, and one measured shape beside one shape of the plate model."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton, QWidget

from new_gui import research_tuning_model as rm
from new_gui.tuning_widgets import WrapCheck
from new_gui_preview.widgets import Combo, Picture, PlainTable, column, label
from services import standalone_plate_estimation as spe

NEEDS = ("Comparing shapes needs one document that gives every measurement point its position on the plate: a .json with "
         "point_ids and xy_mm, or a .csv with id, x, y (mm, origin at a plate corner, x along the length). It is optional: "
         "the estimate uses frequencies only.")
MISSING = ("No shape can be shown: the position of the measurement points on the plate is not known. Add the point document "
           "under Frequencies, Compare mode shapes.")
NOT_KEPT = "The saved result keeps the comparison numbers below, not the point drawings."
DIAGNOSTIC = ("Similarity (MAC) is shown for your judgement. It assigns nothing, excludes nothing and is not part of the "
              "estimate.")
HEADERS = ("Record", "Experimental, Hz", "Most alike model mode", "Similarity (MAC)", "Second most alike", "Note")


def similarity_rows(review: dict) -> tuple:
    return tuple((str(r["record"]), f"{r['hz']:.2f}", f"{r['best_rank']} ({r['best_hz']:.2f} Hz)", f"{r['best_mac']:.3f}",
                  "—" if r.get("second_rank") is None else f"{r['second_rank']} ({r['second_mac']:.3f})",
                  "close or ambiguous" if r["ambiguous"] else "—") for r in review["records_review"])


class ShapeView(QWidget):
    """A shape review as pictures and one table; without one, what is missing."""

    def __init__(self, name: str):
        super().__init__()
        holder, self.box = column(8)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(holder)
        self.review = None
        self.parts: list = []
        self.name = name
        self.record = self.rank = self.picture = None
        self.show_review(None)

    def show_review(self, review) -> None:
        for part in self.parts:
            part.hide()
            part.setParent(None)
            part.deleteLater()
        self.parts, self.review, self.record, self.rank, self.picture = [], review, None, None, None
        if not review:
            self._add(label(MISSING, "muted"))
            return
        if review.get("display"):
            row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            self.record = Combo([(r, f"Record {r}, {hz:.1f} Hz") for r, hz in review["records"]], self.name + "Record",
                                "Experimental record whose shape is shown")
            self.rank = Combo([(r, f"Model mode {r}, {hz:.1f} Hz") for r, hz in zip(review["ranks"], review["ritz_hz"])],
                              self.name + "Mode", "Plate model mode shown beside it")
            for text, item in (("Experiment", self.record), ("Plate model", self.rank)):
                line.addWidget(label(text, "muted", False))
                line.addWidget(item)
            line.addStretch(1)
            self._add(row)
            self.picture = Picture(self._draw, 330, self.name + "Picture", "This pair cannot be drawn.")
            self._add(self.picture)
            self.record.currentIndexChanged.connect(lambda _i: self._record_changed())
            self.rank.currentIndexChanged.connect(lambda _i: self.picture.refresh())
            self._record_changed()
        else:
            self._add(label(NOT_KEPT, "muted"))
        self._add(label(DIAGNOSTIC + " " + ("The point positions are carried over from another session and not verified."
                                            if review["mapping"]["conditional"] else
                                            "The point positions are declared by you and not verified."), "note"))
        self._add(PlainTable(HEADERS, similarity_rows(review), self.name + "Table"))

    def _add(self, widget: QWidget) -> None:
        self.parts.append(widget)
        self.box.addWidget(widget)

    def _draw(self, width: int, height: int, scale: float):
        return rm.shape_plot(self.review, self.record.currentData(), self.rank.currentData(), width, height, scale)

    def _record_changed(self) -> None:
        """The mode drawn beside a record is the most alike one until the reader takes another: a view, not a choice."""
        row = next((r for r in self.review["records_review"] if r["record"] == self.record.currentData()), None)
        if row is not None and self.rank.currentData() != row["best_rank"]:
            self.rank.choose(row["best_rank"])  # draws
        else:
            self.picture.refresh()


class ShapeForm(QWidget):
    """The point document, what the user states about it, and the comparison. All of it goes to the existing page."""

    def __init__(self, session):
        super().__init__()
        self.session = session
        holder, box = column(8)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(holder)
        self.needs = label(NEEDS, "muted")
        box.addWidget(self.needs)
        row = QHBoxLayout()
        self.choose = QPushButton("Choose point document…")
        self.choose.setObjectName("previewPoints")
        self.choose.clicked.connect(lambda: session.engine.choose_points_file())
        self.remove = QPushButton("Remove")
        self.remove.setObjectName("link")
        self.remove.clicked.connect(lambda: session.engine.clear_points())
        self.document = label("", "muted")
        row.addWidget(self.choose)
        row.addWidget(self.document, 1)
        row.addWidget(self.remove)
        box.addLayout(row)
        self.statements, inner = column(6)
        inner.addWidget(label("State what the positions rest on. The program verifies none of it.", "note"))
        self.evidence = QLineEdit()
        self.evidence.setObjectName("previewEvidence")
        self.evidence.setAccessibleName(rm.MAPPING_EVIDENCE)
        self.evidence.setPlaceholderText("where the coordinates come from, for example: scan grid drawing")
        self.carryover = QLineEdit()
        self.carryover.setObjectName("previewCarryover")
        self.carryover.setAccessibleName(rm.MAPPING_CARRYOVER)
        self.carryover.setPlaceholderText("another session: why the same points apply")
        inner.addWidget(self.evidence)
        self.checks = {}
        for key, text, hint in (("frame", rm.MAPPING_FRAME_CHECK, rm.MAPPING_FRAME_TEXT),
                                ("normal", rm.MAPPING_NORMAL_CHECK, ""), ("session", rm.MAPPING_SESSION_CHECK, rm.MAPPING_SESSION_TEXT)):
            check = WrapCheck(text)
            check.setObjectName(f"previewMap_{key}")
            check.setToolTip(hint)
            check.toggled.connect(lambda _on: self._stated())
            self.checks[key] = check
            inner.addWidget(check)
        inner.addWidget(self.carryover)
        for field in (self.evidence, self.carryover):
            field.textChanged.connect(lambda _t: self._stated())
        box.addWidget(self.statements)
        row = QHBoxLayout()
        self.compare = QPushButton("Compare shapes")
        self.compare.setObjectName("previewCompareShapes")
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
        self.view = ShapeView("previewReview")
        box.addWidget(self.view)

    def _stated(self) -> None:
        self.session.engine.set_mapping(evidence=self.evidence.text(), carryover=self.carryover.text(),
                                        **{key: check.isChecked() for key, check in self.checks.items()})

    def _compare(self) -> None:
        self.session.push()
        self._stated()
        self.session.engine.review_shapes()

    def refresh(self) -> None:
        engine, free = self.session.engine, not self.session.busy()
        mapping = engine.mapping
        if mapping is None and (self.evidence.text() or any(c.isChecked() for c in self.checks.values())):
            for widget in (self.evidence, self.carryover):  # the statements were about the document that is gone
                widget.blockSignals(True)
                widget.setText("")
                widget.blockSignals(False)
            for check in self.checks.values():
                check.blockSignals(True)
                check.setChecked(False)
                check.blockSignals(False)
        self.choose.setEnabled(free and bool(self.session.records))
        self.document.setText("" if mapping is None else f"{mapping.source.get('file', '')} · {len(mapping.point_ids)} points")
        self.remove.setVisible(mapping is not None)
        self.statements.setVisible(mapping is not None)
        self.carryover.setVisible(not self.checks["session"].isChecked())
        self.compare.setVisible(mapping is not None)
        self.compare.setEnabled(free)
        review = engine.review if engine.review is not None and engine.review.get("schema") == spe.SHAPE_SCHEMA else None
        self.save.setVisible(review is not None)
        tracks = self.session.workflow == rm.WORKFLOW_ORTHOTROPIC and self.session.mode != "with_nu"
        self.track.setVisible(review is not None and tracks)
        if engine.reg_fields:
            self.track.setChecked(engine.track_check.isChecked())
        self.view.setVisible(review is not None)
        if review is not self.view.review:
            self.view.show_review(review)
