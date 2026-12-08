"""WORKSPACE-UX-02: the workspace layout of Review, the four pages, Tools > Method Validation and the four tabs of
Material Estimation, presentation only.

- Review: one status line with its details behind a toggle, the next step said for a file of FRF peak records and for
  fitted records without a registration, the tabs Comparison / Frequency plots / FRF spectrum / All tables, the table
  beside the two shape pictures (above them in a narrow window) with a draggable divider, Maximize plots, and Previous /
  Next of the EXP record, the FE mode and the table row: the row arrows select a row as a click does; the EXP and FE
  arrows change only the drawing (no row, no FE choice, no candidate);
- the four pages Analyze, Review, MAC / Points and Material Estimation; Materials is Tools > Method Validation;
- Material Estimation: Setup / Frequencies / Results / Diagnostics for each sample type, the Results tab opens after a
  calculation, nothing entered or estimated is lost by changing tabs, and an edit still clears a result;
- provenance: where the entered values come from is the user's own choice and words; nothing is chosen for the user.

No solver, estimation, mapping, correspondence rule, threshold or gate is changed. Synthetic inputs only; Qt offscreen;
no Abaqus; no window appears and no input reaches the desktop."""

from __future__ import annotations

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
sys.path.insert(0, str(REPO / "tests"))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QPushButton  # noqa: E402

import test_preview03_ui_polish as p3  # noqa: E402
import test_working_draft_r2_project as r2  # noqa: E402
from new_gui import production_window as pw  # noqa: E402
from new_gui import research_tuning_model as rm  # noqa: E402
from new_gui import research_tuning_panel as rtp  # noqa: E402
from new_gui import review_model as rv  # noqa: E402
from new_gui import review_panel as rp  # noqa: E402
from new_gui.workspace_state import EXPERIMENTAL, FE  # noqa: E402
from services import beam_analytical_estimation as bae  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402

SIZES = ((900, 680), (1366, 768), (1920, 1080), (3840, 2160))
CATEGORIES = dict(zip(rre.INPUT_NAMES, (rre.MEASURED,) * 4 + (rre.DECLARED,)))


def _settle(app, rounds=8):
    for _ in range(rounds):
        app.processEvents()


class ReviewTests(r2._Project):
    def review(self, size=(1366, 768)):
        window, panel = self.analysed()
        window.resize(*size)
        window.show_page(pw.REVIEW_PAGE)
        _settle(self.app)
        return window, panel, window.review

    def assignments(self, review):
        return [review.state.selected(row) for row in range(len(review.state))]

    def combos(self, panel):
        return tuple(panel.shape_panels[side].item_combo.currentIndex() for side in (EXPERIMENTAL, FE))

    def test_the_tabs_and_the_status_line_with_its_details(self):
        window, panel, review = self.review()
        self.assertEqual([review.views.tabText(i) for i in range(review.views.count())],
                         ["Comparison", "Frequency plots", "FRF spectrum", "All tables"])
        self.assertIs(review.views.widget(0), review.comparison)
        self.assertTrue(review.comparison.isAncestorOf(review.table) and review.comparison.isAncestorOf(review.shapes_area))
        self.assertTrue(review.status_sentence.isVisible())
        self.assertFalse(review.header_area.isVisible())  # the status card is one press away
        self.assertEqual(review.details_toggle.text(), rp.DETAILS_SHOW)
        review.details_toggle.setChecked(True)
        _settle(self.app)
        self.assertTrue(review.header_area.isVisible() and panel.result_box.isVisible())
        self.assertEqual(review.details_toggle.text(), rp.DETAILS_HIDE)
        self.assertLessEqual(review.header_area.maximumHeight(), max(80, int(0.4 * max(review.height(), 400))))
        review.details_toggle.setChecked(False)
        self.assertFalse(review.header_area.isVisible())

    def test_the_next_step_is_said_for_frf_peaks_and_for_fitted_records_without_registration(self):
        window, panel, review = self.review()
        self.assertEqual(review.registration_hint.text(), rv.next_step(panel.analysis))
        self.assertEqual(review.registration_hint.text(), rv.NEXT_REGISTRATION)
        self.assertIn("MAC / Points", review.registration_hint.text())
        self.assertTrue(review.registration_hint.isVisible())
        frf = SimpleNamespace(status=rv.STATUS_FRF_PEAKS)
        with mock.patch.object(rv, "status_sentence", return_value=rv.STATUS_FRF_PEAKS):
            self.assertEqual(rv.next_step(frf), rv.NEXT_FITTED)
        with mock.patch.object(rv, "status_sentence", return_value=rv.STATUS_FAILED):
            self.assertEqual(rv.next_step(frf), rv.NEXT_FAILED)
        self.assertIn("fitted", rv.NEXT_FITTED.lower())
        self.assertIn("registration", rv.NEXT_REGISTRATION.lower())

    def test_the_row_arrows_select_rows_and_the_shapes_follow(self):
        window, panel, review = self.review()
        before = self.assignments(review)
        self.assertGreaterEqual(len(review.state), 3)
        review.select_row(0)
        _settle(self.app)
        self.assertEqual(review.current, 0)
        self.assertFalse(review.nav_buttons[("row", -1)].isEnabled())
        self.assertTrue(review.step("row", +1))
        _settle(self.app)
        self.assertEqual(review.current, 1)
        self.assertEqual([index.row() for index in review.table.selectionModel().selectedRows()], [1])
        shown = self.combos(panel)
        review.select_row(2)  # a click on the table and the arrows are the same selection
        _settle(self.app)
        self.assertNotEqual(self.combos(panel), shown)  # both shapes follow the row
        self.assertTrue(review.step("row", -1))
        _settle(self.app)
        self.assertEqual(review.current, 1)
        self.assertEqual(self.combos(panel), shown)
        last = len(review.state) - 1
        review.select_row(last)
        _settle(self.app)
        self.assertFalse(review.nav_buttons[("row", +1)].isEnabled())
        self.assertFalse(review.step("row", +1))
        self.assertEqual(self.assignments(review), before)  # moving between rows assigns nothing

    def test_the_exp_and_fe_arrows_change_only_the_drawing(self):
        window, panel, review = self.review()
        review.select_row(1)
        _settle(self.app)
        before, row = self.assignments(review), review.current
        selected = [index.row() for index in review.table.selectionModel().selectedRows()]
        exp, fe = self.combos(panel)
        self.assertTrue(review.step("exp", +1))
        self.assertTrue(review.step("fe", -1) or review.step("fe", +1))
        _settle(self.app)
        self.assertEqual(self.combos(panel)[0], exp + 1)
        self.assertNotEqual(self.combos(panel)[1], fe)
        self.assertTrue(review.selection_label.text().startswith("Viewing EXP"))
        self.assertIn("not a candidate", review.selection_label.text())  # never shown as a pair or a candidate
        self.assertNotIn("validated", review.selection_label.text().lower())
        self.assertEqual(self.assignments(review), before)  # no FE choice changed
        self.assertEqual(review.current, row)  # no row changed
        self.assertEqual([index.row() for index in review.table.selectionModel().selectedRows()], selected)
        self.assertTrue(review.step("row", +1))  # the row arrows bring the shapes back to the row's candidate
        _settle(self.app)
        self.assertFalse(review.selection_label.text().startswith("Viewing EXP"))
        self.assertEqual(self.assignments(review), before)

    def test_the_divider_turns_with_the_width_and_maximize_gives_the_plots_the_page(self):
        window, panel, review = self.review((1920, 1080))
        self.assertEqual(review.splitter.orientation(), Qt.Orientation.Horizontal)  # the table beside the shapes
        handle = review.splitter.handle(1)
        self.assertIsInstance(handle, rp._Grip)
        self.assertTrue(handle.isVisible())
        sizes = review.splitter.sizes()
        review.splitter.moveSplitter(sizes[0] + 120, 1)  # what a drag of the grip does
        _settle(self.app)
        self.assertGreater(review.splitter.sizes()[0], sizes[0])
        for image in (panel.shape_panels[EXPERIMENTAL].image, panel.shape_panels[FE].image):
            self.assertTrue(image.isVisible())  # both pictures beside the table
        window.resize(900, 680)
        _settle(self.app)
        self.assertEqual(review.splitter.orientation(), Qt.Orientation.Vertical)  # narrow: the table above them
        self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0)
        window.resize(1366, 768)
        _settle(self.app)
        self.assertEqual(review.maximize_button.text(), rp.MAXIMIZE)
        review.maximize_button.click()
        _settle(self.app)
        self.assertTrue(review.maximized)
        self.assertEqual(review.maximize_button.text(), rp.RESTORE)
        self.assertFalse(review.top.isVisible() or review.table_pane.isVisible())
        self.assertTrue(review.views.isVisible() and review.shapes_area.isVisible())
        self.assertTrue(review.step("row", +1))  # the arrows still work on the maximized pictures
        review.maximize_button.click()
        _settle(self.app)
        self.assertFalse(review.maximized)
        self.assertTrue(review.top.isVisible() and review.table_pane.isVisible())

    def test_the_view_settings_are_one_press_away(self):
        window, panel, review = self.review()
        self.assertFalse(review.view_settings.isChecked())
        self.assertFalse(review.view_settings_shown())
        review.view_settings.setChecked(True)
        _settle(self.app)
        self.assertTrue(review.view_settings_shown())
        review.view_settings.setChecked(False)
        self.assertFalse(review.view_settings_shown())

    def test_a_row_click_in_a_narrow_window_brings_a_picture_into_the_low_pane(self):
        # With the table above the shapes the pane is low. The pictures of a row get their height only after the click,
        # so the check made at the click saw no picture and kept the pane at its top: a strip of the picture was shown
        # (62 px of 228 with DejaVu Sans, the Linux CI font). The check is made again once the pictures have a height.
        window, panel, review = self.review((900, 700))
        self.assertEqual(review.splitter.orientation(), Qt.Orientation.Vertical)
        bar, viewport = review.shapes_area.verticalScrollBar(), review.shapes_area.viewport()
        for row in (4, 2):
            review.select_row(row)
            self.wait(panel)
            _settle(self.app)
            images = [panel.shape_panels[side].image for side in (EXPERIMENTAL, FE)]
            shown = max(min(top + image.height(), bar.value() + viewport.height()) - max(top, bar.value())
                        for image in images
                        for top in [image.mapTo(review.shapes_area.widget(), image.rect().topLeft()).y()])
            self.assertGreaterEqual(shown, min(rp.PICTURE_IN_VIEW, viewport.height() - 8), (row, bar.value()))
        kept = bar.value()
        review.show_row(3)  # a programmatic redraw keeps the place
        self.wait(panel)
        _settle(self.app)
        self.assertEqual(bar.value(), kept)

    def test_four_window_sizes_have_no_sideways_scroll_and_both_shapes(self):
        window, panel, review = self.review()
        for size in SIZES:
            window.resize(*size)
            _settle(self.app)
            self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0, size)
            for side in (EXPERIMENTAL, FE):
                self.assertTrue(panel.shape_panels[side].image.isVisible(), (size, side))
            for button in review.nav_buttons.values():
                self.assertFalse(button.visibleRegion().isEmpty(), (size, button.text()))


class NavigationTests(r2._Project):
    def test_four_pages_and_method_validation_in_the_tools_menu(self):
        window = self.window()
        self.assertEqual([b.text() for b in window.sidebar.findChildren(QPushButton)], list(pw.PAGES))
        self.assertEqual(pw.PAGES, ("Analyze", "Review", "MAC / Points", "Material Estimation"))
        menus = {action.text(): action for action in window.menuBar().actions()}
        self.assertEqual([a.text() for a in menus["&Tools"].menu().actions()], [pw.METHOD_ACTION])
        window.method_action.trigger()
        self.app.processEvents()
        self.assertEqual(window.stack.currentIndex(), pw.METHOD_PAGE)
        self.assertIs(window.stack.currentWidget().widget().findChild(type(window.materials_workspace)),
                      window.materials_workspace)
        self.assertFalse(any(button.isChecked() for button in window.nav.buttons()))  # no page of the list is marked
        workspace = window.materials_workspace
        self.assertGreater(workspace.tabs.count(), 1)  # its benchmarks, inspection and saved results are all there
        self.assertIn("Material Estimation", workspace.tuning_button.text())
        window.show_page(pw.ESTIMATION_PAGE)
        self.assertTrue(window.nav.button(pw.ESTIMATION_PAGE).isChecked())
        self.assertIs(pw.TUNING_PAGE, pw.ESTIMATION_PAGE)
        self.assertIs(pw.MATERIALS_PAGE, pw.METHOD_PAGE)


class EstimationTests(p3._Tuning):
    def test_each_sample_type_has_the_four_tabs(self):
        window, panel = self.window()
        self.assertEqual(rtp.TABS, ("Setup", "Frequencies", "Results", "Diagnostics"))
        for name in (rm.WORKFLOW_ORTHOTROPIC, rm.WORKFLOW_ISOTROPIC, rm.WORKFLOW_BEAM, rm.WORKFLOW_FE):
            panel.set_workflow(name)
            _settle(self.app)
            self.assertEqual([panel.tabs.tabText(i) for i in range(panel.tabs.count())], list(rtp.TABS), name)
            for tab in rtp.TABS:
                panel.show_tab(tab)
                _settle(self.app, 3)
                self.assertEqual(panel.current_tab(), tab)
                self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0, (name, tab))
            panel.show_tab(rtp.RESULTS_TAB)
            self.assertTrue(panel.no_result.isVisible(), name)  # nothing calculated yet, and the page says so

    def test_the_tabs_hold_what_the_task_names(self):
        window, panel = self.window()
        panel.set_workflow(rm.WORKFLOW_ORTHOTROPIC)
        g = self.given["orthotropic_plate"]
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        page = panel.tabs.page_of
        setup, frequencies, results, diagnostics = (rtp.TABS.index(tab) for tab in rtp.TABS)
        for widget in (panel.plate_button, panel.reg_fields["length"], panel.reg_fields["mass"],
                       panel.reg_categories["mass"], panel.reg_source_kind, panel.reg_fields["source"]):
            self.assertEqual(page(widget), setup, widget.objectName())
        for widget in (panel._tables["records"], panel.role_combos[1], panel.reg_fixed, panel.run_button):
            self.assertEqual(page(widget), frequencies, widget.objectName())
        for widget in (panel.presentation, panel.plate_tiles, panel.plot, panel.export_button):
            self.assertEqual(page(widget), results, widget.objectName())
        for widget in (panel.review_button, panel.mapping_fold.toggle):
            self.assertEqual(page(widget), diagnostics, widget.objectName())
        panel.show_tab(rtp.DIAGNOSTICS_TAB)
        self.assertTrue(panel.review_button.isVisible())  # the shape review is offered before any calculation
        self.assertTrue(panel.review_button.isEnabled())
        panel.set_workflow(rm.WORKFLOW_BEAM)
        for widget, tab in ((panel.beam_choose_button, setup), (panel.beam_fields["free_length"], setup),
                            (panel.beam_assign, frequencies), (panel.beam_run_button, frequencies),
                            (panel.beam_export_button, results), (panel.beam_measurement_fold.toggle, diagnostics)):
            self.assertEqual(page(widget), tab, widget.objectName())

    def test_the_results_tab_opens_after_a_calculation_and_nothing_is_lost_between_tabs(self):
        window, panel = self.window()
        g = self.beam(panel)
        entered = {key: field.text() for key, field in panel.beam_fields.items()}
        panel.show_tab(rtp.SETUP_TAB)
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        self.app.processEvents()
        self.assertEqual(panel.current_tab(), rtp.RESULTS_TAB)
        self.assertFalse(panel.no_result.isVisible())
        block, cells = panel.beam_block, panel.table_cells("beam_frequencies")
        for tab in rtp.TABS + (rtp.RESULTS_TAB,):
            panel.show_tab(tab)
            _settle(self.app, 3)
        panel.set_workflow(rm.WORKFLOW_ORTHOTROPIC)
        panel.set_workflow(rm.WORKFLOW_BEAM)
        self.assertIs(panel.beam_block, block)
        self.assertEqual(panel.table_cells("beam_frequencies"), cells)
        self.assertEqual({key: field.text() for key, field in panel.beam_fields.items()}, entered)
        # an edit of an input still clears the result, as before
        panel.beam_fields["free_length"].setText(str(g["beam"]["free_length"] * 1.01))
        panel.beam_fields["free_length"].textEdited.emit(panel.beam_fields["free_length"].text())
        self.app.processEvents()
        self.assertIsNone(panel.beam_block)
        panel.show_tab(rtp.RESULTS_TAB)
        self.assertTrue(panel.no_result.isVisible())

    def test_export_and_reopening_of_a_result_shows_it_on_the_results_tab(self):
        window, panel = self.window()
        self.beam(panel)
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        self.app.processEvents()
        cells = panel.table_cells("beam_frequencies")
        target = Path(self.folder.name) / "ux02_beam.json"
        self.assertTrue(panel.export_beam(str(target)), panel.beam_message.text())
        window2, other = self.window()
        other.show_tab(rtp.SETUP_TAB)
        self.assertTrue(other.open_beam_result(str(target)), other.beam_message.text())
        self.app.processEvents()
        self.assertEqual(other.workflow, rm.WORKFLOW_BEAM)
        self.assertEqual(other.current_tab(), rtp.RESULTS_TAB)
        self.assertEqual(other.table_cells("beam_frequencies"), cells)

    def test_a_cancelled_calculation_keeps_the_inputs(self):
        window, panel = self.window()
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        g = self.given["isotropic_plate"]
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        values = {key: g["plate"][key] for key in ("length", "width", "thickness", "mass")}
        panel.set_quick(**values)
        panel.set_quick(confirmed=True, fixed=True)
        entered = {key: field.text() for key, field in panel.quick_fields.items()}
        self.assertTrue(panel.run_quick(), panel.message.text())
        cancelled = panel.cancel()
        self.wait(panel)
        self.assertEqual({key: field.text() for key, field in panel.quick_fields.items()}, entered)
        if cancelled and panel.iso_block is None:
            panel.show_tab(rtp.RESULTS_TAB)
            self.assertTrue(panel.no_result.isVisible())
        for tab in rtp.TABS:
            panel.show_tab(tab)
            _settle(self.app, 3)
        self.assertEqual({key: field.text() for key, field in panel.quick_fields.items()}, entered)

    def test_four_window_sizes_on_every_tab(self):
        window, panel = self.window()
        self.beam(panel)
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        for size in SIZES:
            window.resize(*size)
            for tab in rtp.TABS:
                panel.show_tab(tab)
                _settle(self.app, 4)
                self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0, (size, tab))
                self.assertTrue(panel.tabs.bar.isVisible())


class ProvenanceTests(p3._Tuning):
    def test_the_statement_is_made_of_the_users_choice_and_words_only(self):
        self.assertEqual(rm.compose_source("", ""), "")
        self.assertEqual(rm.compose_source("", "  sheet 12  "), "sheet 12")
        self.assertEqual(rm.compose_source("specimen", ""), "Measured on this specimen")
        self.assertEqual(rm.compose_source("drawing", "drawing 7"), "Drawing or specification: drawing 7")
        self.assertEqual(rm.compose_source("unknown", ""), "")  # no kind is invented
        self.assertEqual([key for key, _text in rm.SOURCE_KINDS], ["specimen", "drawing", "datasheet", "report"])
        for words in ("Measured", "Declared", "Fixed", "Estimated", "No value is entered or assumed by the program"):
            self.assertIn(words, rm.VALUE_KINDS_TEXT)

    def test_nothing_is_chosen_for_the_user_and_an_empty_source_is_refused(self):
        window, panel = self.window()
        panel.set_workflow(rm.WORKFLOW_ORTHOTROPIC)
        g = self.given["orthotropic_plate"]
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        self.assertEqual(panel.reg_source_kind.value(), "")  # nothing is chosen for the user
        self.assertTrue(all(choice.value() == "" for choice in panel.reg_categories.values()))
        panel.set_plate(source="", categories=CATEGORIES, **g["plate"])
        panel.reg_fixed.setChecked(True)
        self.assertFalse(panel.run())  # neither a kind nor words: refused by the existing validation
        self.assertIn("source", panel.marked())
        self.assertEqual(panel.current_tab(), rtp.SETUP_TAB)  # the refusal brings its field into view
        panel.reg_source_kind.set_value("specimen")
        self.assertEqual(panel._plate_texts()["source"], "Measured on this specimen")
        self.assertNotIn("source", panel.marked())
        panel.reg_fields["source"].setText("caliper and scale, 12 Nov")
        self.assertEqual(panel._plate_texts()["source"], "Measured on this specimen: caliper and scale, 12 Nov")
        plate, problems = panel._plate()
        self.assertIsNotNone(plate, problems)

    def test_the_beam_takes_its_source_the_same_way(self):
        window, panel = self.window()
        g = self.beam(panel)
        self.assertEqual(panel.beam_source_kind.value(), "")
        panel.set_beam(source="", source_kind="report")
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        self.assertIn("Earlier test report", str(panel.beam_block))
        for name in g["beam"]:
            self.assertEqual(panel.beam_categories[name].value(), bae.MEASURED)  # as the user set them


if __name__ == "__main__":
    unittest.main()
