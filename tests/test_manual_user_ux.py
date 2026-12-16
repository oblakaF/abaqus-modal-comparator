"""MANUAL-USER-UX-01: the usability defects found by the owner with real files, fixed in the presentation only.

- Review: the frequency table pane is as high as its rows, the width is shared by the columns (the FE mode choice no
  longer takes most of it), the pane dividers are visible bars with a grip, and "Registration required" is explained in
  one sentence;
- MAC / Points: after a file of FRF peak records, a fitted file analysed in its place gives the same answer on the
  readiness card and on the Trial MAC card (the reported contradiction was not reproduced; this keeps it so);
- Materials: the page says what it does and where a measured modal file is estimated, and the geometry fields are short
  with their unit beside them;
- Research Tuning, orthotropic plate: the optional parts of the form are closed, the source of the values is required in
  words, a refusal is said beside the value it is about and the cursor goes there, and the confirmation of the
  correspondence is right under the table of records;
- the result of the three standalone workflows opens with its verdict, quantities, FIT / HOLDOUT errors, drawing and
  export; the statements, reasons and status codes are one press away and unchanged;
- the frequency error drawing of the plate names FIT and HOLDOUT in its legend (it used to list the residual values) and
  shows the fitted errors alone unless the reference is asked for;
- the confirmation of a calculation is compact, with the whole statement one press away and No as the default answer.

Synthetic inputs only; Qt offscreen; no Abaqus; no window appears and no input reaches the desktop."""

from __future__ import annotations

import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "tests"))

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QFont, QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QPlainTextEdit  # noqa: E402

import frf_unv_support as frf  # noqa: E402
import test_new_gui_trial_mac_qt as trial  # noqa: E402
import test_preview03_ui_polish as p3  # noqa: E402
import test_working_draft_r2_project as r2  # noqa: E402
from new_gui import analyze_model as am  # noqa: E402
from new_gui import materials_study_panel as msp  # noqa: E402
from new_gui import production_window as pw  # noqa: E402
from new_gui import research_tuning_model as rm  # noqa: E402
from new_gui import research_tuning_panel as rtp  # noqa: E402
from new_gui import review_panel as rp  # noqa: E402
from new_gui.tuning_widgets import ConfirmDialog, Fold, StatusLine, confirmation_summary  # noqa: E402
from new_gui.workspace_state import EXPERIMENTAL, FE  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402

SIZES = p3.SIZES
CATEGORIES = dict(zip(rre.INPUT_NAMES, (rre.MEASURED,) * 4 + (rre.DECLARED,)))


def _top(widget, page) -> int:
    return widget.mapTo(page, QPoint(0, 0)).y()


class ChartAndDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = p3._app()

    def result(self):
        rows = [{"record": 1, "role": rft.FIT, "exp_hz": 49.4, "ln_before": math.log(1.0997), "ln_after": math.log(0.9999)},
                {"record": 2, "role": rft.FIT, "exp_hz": 55.7, "ln_before": math.log(1.0934), "ln_after": math.log(1.0001)},
                {"record": 3, "role": rft.EXCLUDED, "exp_hz": 60.0, "ln_before": None, "ln_after": None},
                {"record": 4, "role": rft.HOLDOUT, "exp_hz": 216.1, "ln_before": math.log(1.0920), "ln_after": math.log(1.0003)}]
        return SimpleNamespace(rows=rows)

    def test_the_error_legend_names_fit_and_holdout_and_the_default_shows_the_fitted_errors(self):
        figure = rm.error_figure(self.result())
        axis = figure.axes[0]
        labels = [text.get_text() for text in axis.get_legend().get_texts()]
        self.assertEqual(labels, [rm.FIT_LABEL, rm.HOLDOUT_LABEL])  # not the residual values (the reported bug)
        for label in labels:
            self.assertFalse(label.replace(".", "").replace("-", "").strip().isdigit(), label)
        heights = sorted(round(bar.get_height(), 6) for bar in axis.patches)
        self.assertEqual(heights, sorted(round(100 * (math.exp(r["ln_after"]) - 1), 6) for r in self.result().rows
                                         if r["ln_after"] is not None))  # the fitted errors only, the same numbers
        self.assertNotIn("reference", axis.get_title())
        both = rm.error_figure(self.result(), before="Ritz at reference values", reference=True).axes[0]
        labels = [text.get_text() for text in both.get_legend().get_texts()]
        self.assertEqual(labels, ["Ritz at reference values (before the fit)", f"{rm.FIT_LABEL}, after the fit",
                                  f"{rm.HOLDOUT_LABEL}, after the fit"])
        self.assertEqual(len(both.patches), 6)  # three records, before and after
        self.assertTrue(rm.error_plot(self.result()).startswith(b"\x89PNG"))
        self.assertIsNone(rm.error_plot(SimpleNamespace(rows=[])))

    def test_a_confirmation_is_compact_keeps_every_word_one_press_away_and_defaults_to_no(self):
        lines = ["Run ONE bounded research fit of the Ritz model on frequencies only?", "",
                 "Modal file: plate.unv, SHA-256 1388db2b…, PolyMAX — 8 records",
                 "FE model: none. Registration: none. No mode shape is compared.", "",
                 "Fixed correspondence (UNVERIFIED frequency-rank hypothesis):"]
        lines += [f"  record {k} ({40.0 + k:.4f} Hz): {'HOLDOUT' if k > 6 else 'FIT'}, Ritz rank {k}" for k in range(1, 9)]
        lines += ["Lowest measured record 1: FIT.", "", "Fixed inputs: length 400 mm (MEASURED), width 250 mm (MEASURED).",
                  "Source of these values: synthetic sheet", "", "Model assumptions:"]
        lines += [f"  - assumption {k}" for k in range(12)]
        lines += ["", "Research only: the result is a frequency-only diagnostic hypothesis. It is not a verified estimate or "
                      "a material property."]
        text = "\n".join(lines)
        question, summary, closing = confirmation_summary(text)
        self.assertEqual(question, lines[0])
        self.assertIn("Records: 6 FIT, 2 HOLDOUT (each record with its rank and role is in the full statement).", summary)
        for line in summary:  # every other summary line is a line of the statement, as written
            self.assertTrue(line in lines or line.startswith("Records: "), line)
        self.assertTrue(closing.startswith("Research only"))
        dialog = ConfirmDialog("Run one research fit", text)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.objectName(), "tuningConfirm")
        self.assertFalse(dialog.details.isVisible())
        self.assertIsInstance(dialog.details, QPlainTextEdit)
        self.assertEqual(dialog.details.toPlainText(), text)  # the whole statement, word for word
        self.assertTrue(dialog.question.isVisible() and dialog.summary.isVisible() and dialog.closing.isVisible())
        self.assertLess(dialog.height(), 420)  # it no longer takes the screen
        self.assertTrue(dialog.no.isDefault() and not dialog.yes.isDefault())
        dialog.toggle.click()
        self.app.processEvents()
        self.assertTrue(dialog.details.isVisible())
        self.assertGreater(dialog.height(), 420)
        dialog.no.click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        again = ConfirmDialog("Run one research fit", text)
        self.addCleanup(again.deleteLater)
        again.yes.click()
        self.assertEqual(again.result(), QDialog.DialogCode.Accepted)

    def test_a_status_line_draws_the_verdict_and_keeps_the_reasons_and_codes_word_for_word(self):
        said = ("SHAPE-TRACKED DIAGNOSTIC HYPOTHESIS — the point mapping is not verified; not a material property. Reasons: "
                "The point mapping is declared by the user. | STANDALONE_PLATE_SHAPE_TRACKED — NOT_A_MATERIAL_PROPERTY")
        line, detail = StatusLine(), QLabel()
        line.detail_label = detail
        line.setText(said)
        self.assertEqual(line.text(), said)
        self.assertEqual(QLabel.text(line), "<b>SHAPE-TRACKED DIAGNOSTIC HYPOTHESIS</b> — the point mapping is not verified; "
                                            "not a material property.")
        self.assertEqual(detail.text(), "Reasons: The point mapping is declared by the user.\nStatus codes: "
                                        "STANDALONE_PLATE_SHAPE_TRACKED — NOT_A_MATERIAL_PROPERTY")
        headline, explanation, reasons, codes = StatusLine.parts(said)
        self.assertEqual(headline + explanation + " " + reasons + " | " + codes, said)


class ResultOverviewTests(p3._Tuning):
    def orthotropic(self, panel, run=True):
        return p3.TuningPageTests.orthotropic(self, panel) if run else None

    def test_the_orthotropic_result_opens_with_its_overview(self):
        window, panel = self.window()
        self.orthotropic(panel)
        page = window.stack.currentWidget().widget()
        block = panel.block
        for width, height in SIZES:
            window.resize(width, height)
            for _ in range(8):
                self.app.processEvents()
            self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0, width)
        window.resize(1366, 768)
        for _ in range(8):
            self.app.processEvents()
        overview = (panel.presentation, panel.plate_tiles, panel.error_line, panel.export_button, panel.summary_button,
                    panel.plot, panel.plot_reference, panel._tables["frequencies"])
        for widget in overview:
            self.assertTrue(widget.isVisible(), widget.objectName())
        self.assertNotIn(StatusLine.CODES, QLabel.text(panel.presentation))  # one concise verdict in view
        self.assertTrue(panel.presentation_detail.text().endswith(block["label"]))  # the codes, unchanged, one press away
        statements = rm.statement_rows(block)
        for row in statements[2:4]:
            self.assertIn(row[2], panel.error_line.text())  # FIT and HOLDOUT errors as the statements give them
        self.assertFalse(panel._tables["reg_statements"].isVisible())
        self.assertFalse(panel.verdict_fold.toggle.isChecked())
        # WORKSPACE-UX-02: the verdict part is on the Diagnostics tab, after the Results tab with the frequency table
        self.assertGreater(panel.tabs.page_of(panel.verdict_fold), panel.tabs.page_of(panel._tables["frequencies"]))
        self.assertLess(_top(panel.export_button, page), _top(panel.plot, page))
        panel.reveal(panel.verdict_fold)
        panel.verdict_fold.toggle.click()
        self.app.processEvents()
        for widget in (panel.status, panel.quality, panel.validity, panel.reasons, panel._tables["reg_statements"],
                       panel.presentation_detail):
            self.assertTrue(widget.isVisible(), widget.objectName())
        self.assertEqual(panel.table_cells("reg_statements"), [list(row) for row in statements])
        # the drawing: the fitted errors by default, the reference beside them on request
        panel.reveal(panel.plot)  # WORKSPACE-UX-02: back to the Results tab, where the drawing is
        for _ in range(8):
            self.app.processEvents()
        self.assertFalse(panel.plot_reference.isChecked())
        fitted = panel.plot_data
        panel.plot_reference.setChecked(True)
        self.assertNotEqual(panel.plot_data, fitted)
        self.assertTrue(panel.plot_data.startswith(b"\x89PNG"))
        panel.plot_reference.setChecked(False)
        self.assertEqual(panel.plot_data, fitted)

    def test_an_inp_result_keeps_its_three_statements_open_at_the_top(self):
        window, panel = self.window()
        panel._place_verdict(False)
        self.assertFalse(panel.verdict_fold.toggle.isVisible())
        self.assertTrue(panel.verdict_fold.toggle.isChecked())
        self.assertGreaterEqual(panel.verdict_top.indexOf(panel.verdict_fold), 0)
        panel._place_verdict(True)
        self.assertGreaterEqual(panel.verdict_bottom.indexOf(panel.verdict_fold), 0)
        self.assertFalse(panel.verdict_fold.toggle.isChecked())

    def test_the_beam_result_opens_with_its_overview_and_its_export(self):
        window, panel = self.window()
        self.beam(panel)
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        self.app.processEvents()
        page = window.stack.currentWidget().widget()
        for widget in (panel.beam_presentation, panel.beam_tiles, panel.beam_plots["frequency"],
                       panel._tables["beam_frequencies"], panel.beam_export_button):
            self.assertTrue(widget.isVisible(), widget.objectName())
        self.assertLess(panel.tabs.page_of(panel.beam_run_button), panel.tabs.page_of(panel.beam_export_button))
        self.assertGreater(_top(panel.beam_export_button, page), _top(panel._tables["beam_frequencies"], page))
        for key in ("beam_statements", "beam_quantities", "beam_sensitivity"):
            self.assertFalse(panel._tables[key].isVisible(), key)
        self.assertIn(StatusLine.CODES, panel.beam_detail_label.text())
        panel.reveal(panel.beam_verdict_fold)  # WORKSPACE-UX-02: on the Diagnostics tab
        panel.beam_verdict_fold.toggle.click()
        panel.beam_detail_fold.toggle.click()
        for key in ("beam_statements", "beam_quantities", "beam_sensitivity"):
            self.assertTrue(panel._tables[key].isVisible(), key)
        self.assertTrue(panel.beam_export_button.isEnabled())

    def test_the_isotropic_result_opens_with_its_overview_and_its_export(self):
        window, panel = self.window()
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        g = self.given["isotropic_plate"]
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        panel.set_quick(**{key: g["plate"][key] for key in ("length", "width", "thickness", "mass")})
        panel.set_quick(confirmed=True, fixed=True)
        self.assertTrue(panel.run_quick(), panel.message.text())
        self.wait(panel)
        page = window.stack.currentWidget().widget()
        for widget in (panel.iso_presentation, panel.iso_tiles, panel.iso_frequency_plot, panel._tables["iso_frequencies"],
                       panel.iso_export_button):
            self.assertTrue(widget.isVisible(), widget.objectName())
        self.assertLess(panel.tabs.page_of(panel.iso_export_button), panel.tabs.page_of(panel.iso_fold))
        for key in ("iso_statements", "iso_quantities"):
            self.assertFalse(panel._tables[key].isVisible(), key)
        self.assertIn(StatusLine.CODES, panel.iso_detail_label.text())
        self.assertIn(panel.iso_block["label"], panel.iso_detail_label.text())
        panel.reveal(panel.iso_verdict_fold)  # WORKSPACE-UX-02: on the Diagnostics tab
        panel.iso_verdict_fold.toggle.click()
        panel.iso_fold.toggle.click()
        for key in ("iso_statements", "iso_quantities"):
            self.assertTrue(panel._tables[key].isVisible(), key)


class OrthotropicFormTests(p3._Tuning):
    def entered(self, panel, **changed):
        panel.set_workflow(rm.WORKFLOW_ORTHOTROPIC)
        g = self.given["orthotropic_plate"]
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        values = dict(g["plate"], **changed)
        panel.set_plate(source="synthetic sheet", categories=CATEGORIES, **values)
        self.app.processEvents()
        return g

    def test_the_primary_inputs_are_in_view_and_the_optional_parts_are_closed(self):
        window, panel = self.window()
        self.entered(panel)
        page = window.stack.currentWidget().widget()
        for key in ("length", "width", "thickness", "mass", "nu12", "source"):
            self.assertTrue(panel.shown(panel.reg_fields[key]), key)
        for key, choice in panel.reg_categories.items():  # the provenance of each value is on its row
            field = panel.reg_fields[key]
            self.assertLess(abs(_top(choice, page) - _top(field, page)), 12, key)
            self.assertGreater(choice.mapTo(page, QPoint(0, 0)).x(), field.mapTo(page, QPoint(0, 0)).x())
        self.assertIn("required", panel.reg_fields["source"].placeholderText())
        for fold in (panel.reference_fold, panel.mapping_fold, panel.ranges_fold, panel.numeric_fold):
            self.assertTrue(panel.shown(fold.toggle), fold.toggle.text())
            self.assertFalse(fold.toggle.isChecked(), fold.toggle.text())
        self.assertFalse(any(panel.shown(widget) for widget in (panel.reg_fields["E1"], panel.points_button, panel.degree)))
        self.assertTrue(panel.shown(panel.review_button))  # the shape-supported route stays on offer
        self.assertTrue(panel.shown(panel.run_button))
        # the confirmation of the correspondence is right under the table of records and ranks
        records = panel._tables["records"]
        panel.reveal(records)  # WORKSPACE-UX-02: the records, the confirmation and Run are on the Frequencies tab
        for _ in range(8):
            self.app.processEvents()
        self.assertTrue(panel.shown(panel.reg_fixed))
        self.assertGreater(_top(panel.reg_fixed, page), _top(records, page) + records.height() - 2)
        self.assertLess(_top(panel.reg_fixed, page), _top(panel.parameterization, page))
        self.assertLess(_top(panel.reg_fixed, page), _top(panel.run_button, page))
        role = panel.role_combos[2]  # FIT / HOLDOUT / EXCLUDED stay editable
        role.setCurrentIndex(rtp.ROLES.index(rft.HOLDOUT))
        self.assertEqual(panel.roles()[2], rft.HOLDOUT)
        # an entered reference or a point document opens its part
        panel.set_plate(E1=36000, E2=17000, G12=11000)
        self.assertTrue(panel.reference_fold.toggle.isChecked())
        self.assertTrue(panel.choose_points_file(self.given["orthotropic_plate"]["points"]))
        self.assertTrue(panel.mapping_fold.toggle.isChecked())

    def test_a_refusal_is_said_beside_the_value_and_the_cursor_goes_there(self):
        window, panel = self.window()
        self.entered(panel)
        panel.reg_fields["source"].setText("")
        panel.reg_categories["mass"].clear()
        panel.reg_fixed.setChecked(True)
        self.assertFalse(panel.run())
        marks = panel.marked()
        self.assertEqual(set(marks), {"mass", "source"})
        self.assertIn("Measured or Declared", marks["mass"])
        self.assertIn("Required", marks["source"])
        self.assertIn("State where the dimensions", panel.message.text())  # the refusal itself, as before
        self.assertTrue(panel.reg_marks["source"].isVisible() and panel.reg_marks["mass"].isVisible())
        self.assertTrue(panel.reg_fields["source"].property("invalid"))  # drawn with the warning border
        self.assertTrue(panel.reg_categories["mass"].property("invalid"))
        self.assertFalse(panel.reg_fields["mass"].property("invalid"))  # its number is fine: only its category is asked
        self.assertIs(QApplication.focusWidget(), panel.reg_categories["mass"].buttons[0])  # the first in the form
        panel.reg_fields["source"].textEdited.emit("a sheet")  # what typing does
        self.assertNotIn("source", panel.marked())  # an edit takes its own mark away
        self.assertFalse(panel.reg_fields["source"].property("invalid"))
        panel.reg_fields["source"].setText("a sheet")
        panel.reg_categories["mass"].set_value(rre.MEASURED)
        self.assertEqual(panel.marked(), {})
        panel.reg_fixed.setChecked(False)
        self.assertFalse(panel.run())
        self.assertEqual(panel.marked(), {"fixed": rm.FIX_MARK})
        self.assertIn("not fixed", panel.message.text())
        panel.reg_fields["length"].setText("")
        panel.reg_fixed.setChecked(True)
        self.assertFalse(panel.run())
        self.assertIn("missing", panel.marked()["length"].lower())
        self.assertTrue(panel.reg_fields["length"].property("invalid"))
        self.assertIs(QApplication.focusWidget(), panel.reg_fields["length"])

    def test_the_marks_only_read_the_problems_of_the_existing_validation(self):
        texts = {"length": "", "width": "-1", "thickness": "2", "mass": "x", "nu12": "0.3", "source": ""}
        plate, problems = rm.parse_plate(texts, {}, {}, True)
        self.assertIsNone(plate)
        marks = rm.plate_marks(problems, texts, {})
        self.assertEqual(set(marks), {"length", "mass"})  # what parse_plate refused first; nothing is added
        self.assertEqual(rm.plate_marks((), texts, {}), {})


class ReviewAndMaterialsTests(r2._Project):
    def test_the_table_pane_fits_its_rows_and_the_dividers_can_be_found(self):
        window, panel = self.analysed()
        window.show_page(pw.REVIEW_PAGE)
        review = window.review
        for size in ((900, 680), (1366, 768), (1920, 1080)):
            window.resize(*size)
            for _ in range(8):
                self.app.processEvents()
            pane, table = review.table_pane, review.table
            self.assertLessEqual(table.height(), table.full_height() + 2, size)  # no empty strip under the last row
            self.assertLessEqual(pane.height(), pane.maximumHeight(), size)
            self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0, size)
            fe = table.columnWidth(rp._FE_COLUMN)
            visible = sum(table.columnWidth(c) for c in range(table.columnCount()) if not table.isColumnHidden(c))
            self.assertLess(fe, 0.4 * visible, size)  # the FE choice no longer takes most of the table
            for column in rp.SHARED_COLUMNS:
                self.assertLessEqual(abs(table.columnWidth(column) - fe), 2, (size, column))
        self.assertGreater(review.views.height(), review.table_pane.height())  # the shapes and plots get the room
        handle = review.splitter.handle(1)
        self.assertIsInstance(handle, rp._Grip)
        self.assertEqual(review.splitter.handleWidth(), rp.HANDLE_WIDTH)
        self.assertEqual(handle.toolTip(), rp.HANDLE_TIP)
        self.assertFalse(handle.grab().toImage().isNull())
        self.assertTrue(review.registration_hint.isVisible())
        window.resize(1366, 768)
        review.rebuild()  # the status pane takes the height of its card with a result
        for _ in range(8):
            self.app.processEvents()
        self.assertFalse(review.registration_hint.visibleRegion().isEmpty())  # on screen, not under a scroll
        self.assertEqual(panel.analysis.status, am.REGISTRATION_REQUIRED)
        self.assertEqual(review.registration_hint.text().count(". "), 0)  # one sentence
        self.assertIn("MAC / Points", review.registration_hint.text())

    def test_every_column_title_fits_whole_beside_the_shapes(self):
        """APP-FINAL-POLISH-01: the titles of a selected row's columns are bold; none is cut at any window size."""
        window, _panel = self.analysed()
        window.show_page(pw.REVIEW_PAGE)
        review = window.review
        header = review.table.horizontalHeader()
        bold = QFont(header.font())
        bold.setBold(True)
        metrics = QFontMetrics(bold)
        for size in ((900, 680), (1100, 700), (1366, 768), (1920, 1080)):
            window.resize(*size)
            for _ in range(8):
                self.app.processEvents()
            review.select_row(1)
            self.app.processEvents()
            for column, title in enumerate(rp.rv.HEADERS):
                if review.table.isColumnHidden(column):
                    continue
                room = header.sectionSize(column) - 14  # inside the section's padding (6 px each side) and border
                widest = max(metrics.horizontalAdvance(word) for word in title.split())
                self.assertGreaterEqual(room, widest, (size, title))  # no word is cut
                lines, line = 1, ""
                for word in title.split():
                    if metrics.horizontalAdvance(f"{line} {word}".strip()) <= room:
                        line = f"{line} {word}".strip()
                    else:
                        lines, line = lines + 1, word
                self.assertLessEqual(lines, 4, (size, title))
                self.assertGreaterEqual(header.height(), lines * metrics.lineSpacing() + 8, (size, title))  # no line hidden
            self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0, size)

    def test_the_materials_page_says_where_a_measured_file_is_estimated(self):
        window = self.window()
        window.show_page(pw.MATERIALS_PAGE)
        self.app.processEvents()
        workspace = window.materials_workspace
        study = workspace.study
        button = workspace.tuning_button
        self.assertTrue(button.isVisible())  # in the row of the tabs, in view as the page opens
        self.assertEqual(button.y() // 10, workspace.tabs.y() // 10)  # it takes no height of its own
        self.assertIn("Material Estimation", button.text())
        for words in ("does not estimate your material", "method test on synthetic data", "by sample type"):
            self.assertIn(words, button.toolTip())
        self.assertIn("SYNTHETIC", study.source_banner.text())  # the banner still says which data the tab uses
        window.resize(900, 680)
        self.app.processEvents()
        self.assertLessEqual(button.mapTo(window, QPoint(button.width(), 0)).x(), window.width())  # never past the edge
        button.click()
        self.assertEqual(window.stack.currentIndex(), pw.TUNING_PAGE)  # the button only opens the page
        window.show_page(pw.MATERIALS_PAGE)
        self.app.processEvents()
        page = window.stack.currentWidget()
        for field, unit in ((study.a_field, study.a_unit), (study.b_field, study.length_unit),
                            (study.mass_field, study.mass_unit)):
            self.assertLessEqual(field.width(), msp.GEOMETRY_FIELD_WIDTH)
            gap = unit.mapTo(page, QPoint(0, 0)).x() - (field.mapTo(page, QPoint(0, 0)).x() + field.width())
            self.assertLess(gap, 24, unit.objectName())  # the unit is right beside its value
        study.length_unit.setCurrentIndex(study.length_unit.findData("m"))
        self.assertEqual(study.a_unit.text(), "m")


class MacStateTests(trial._Flow):
    def analyse(self, panel, path):
        panel.choose_file(EXPERIMENTAL, str(path))
        self.wait(panel)
        self.assertTrue(panel.analyze())
        self.wait(panel)

    def test_the_readiness_and_the_trial_card_agree_when_the_file_changes(self):
        window = self.window()
        panel = window.analyze
        panel.choose_file(FE, str(self.odb))
        for path, fitted in ((frf.write_frf_only(self.inputs / "peaks.unv"), False),
                             (self.unv(self.nodes(), tuple(20.0 * (k + 1) + 0.5 for k in range(11)), name="fitted.unv"), True),
                             (frf.write_frf_only(self.inputs / "peaks again.unv"), False)):
            self.analyse(panel, path)
            window.show_page(pw.MAC_PAGE)
            self.app.processEvents()
            card = window.mac_points.trial
            answer = window.mac_points.readiness_answers()["Fitted EXP modes"]
            self.assertEqual(answer.startswith("Yes"), fitted, answer)
            self.assertEqual(card.run_button.isEnabled(), fitted, path.name)
            self.assertEqual(card.status.text() == trial.mp.TRIAL_NEEDS_FITTED, not fitted, card.status.text())
            if fitted:
                self.assertIn("11 fitted records", answer)


if __name__ == "__main__":
    unittest.main()
