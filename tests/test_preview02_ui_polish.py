"""WINDOWS-PREVIEW-02 (UI polish): the sample-type selector of Research Tuning, the collapsed explanations, the entry
grids of the cantilever beam, the summary tiles and the drawings of a result, and the narrow-window layout.

Presentation only: every number here is made by the services on synthetic inputs (the portable build's own self-check
inputs); nothing is paired, chosen or fitted by a widget. Qt offscreen; no window appears and no input is sent."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

from new_gui import production_window as pw  # noqa: E402
from new_gui import research_tuning_model as rm  # noqa: E402
from new_gui.theme import STYLE, create_application  # noqa: E402
from new_gui.tuning_widgets import AssignmentGrid, Details, Fold, PointGrid, Tile  # noqa: E402
from services import beam_analytical_estimation as bae  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import standalone_isotropic_plate as sip  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n"


def _build_module():
    spec = importlib.util.spec_from_file_location("build_portable_rc6_ui", REPO / "packaging" / "portable_rc6" / "build_portable.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_application(["test"])
        cls.folder = tempfile.TemporaryDirectory()
        build = _build_module()
        build.write_self_check_inputs(Path(cls.folder.name))
        cls.given = json.loads((Path(cls.folder.name) / build.SELF_CHECK_INPUTS).read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def window(self, width=1366, height=768):
        window = pw.ProductionWindow()
        window.resize(width, height)
        window.show()
        window.show_page(pw.TUNING_PAGE)
        self.app.processEvents()
        self.addCleanup(window.close)
        panel = window.research_tuning
        panel._ask_confirm = lambda title, text: True
        return window, panel

    def wait(self, panel, limit=300.0):
        end = time.monotonic() + limit
        while panel.busy() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        for _ in range(5):
            self.app.processEvents()
        self.assertFalse(panel.busy())

    def beam(self, panel, shapes=True, **changed):
        g = self.given["cantilever_beam"]
        self.assertTrue(panel.choose_beam_file(g["unv"]))
        self.wait(panel)
        values = dict(g["beam"], **changed)
        panel.set_beam(source="synthetic sheet", categories={name: bae.MEASURED for name in g["beam"]},
                       assignments=g["assignments"], **values)
        if shapes:
            panel.set_beam(kind=bae.ROVING_EXCITATION, axis=g["axis"], clamp_coordinate=g["clamp_coordinate"],
                           factor=g["factor_to_mm"])
            self.assertTrue(panel.take_beam_positions())
            panel.set_beam(signs=g["signs"], applied="raw", transverse=True, reciprocity=True, evidence="synthetic sheet")
        return g

    def plate(self, panel, name="isotropic_plate"):
        g = self.given[name]
        self.assertTrue(panel.choose_plate_file(g["unv"]))
        self.wait(panel)
        panel.set_plate(source="synthetic sheet", categories=dict(zip(rre.INPUT_NAMES, (rre.MEASURED,) * 4 + (rre.DECLARED,))),
                        **g["plate"])
        return g


class SampleTypeTests(_Page):
    def test_one_sample_type_is_shown_at_a_time_and_nothing_is_cleared_by_changing_it(self):
        window, panel = self.window()
        self.assertEqual(panel.workflow, rm.WORKFLOW_ORTHOTROPIC)
        self.assertEqual([text for _key, text in rm.WORKFLOW_CHOICES][:3], ["Orthotropic plate", "Isotropic plate", "Cantilever beam"])
        # THIN-PLATE-QUICK-ESTIMATION-01: the isotropic type opens with its quick form, which stands in for section 2
        shown = {rm.WORKFLOW_ORTHOTROPIC: {"plate", "setup", "results"}, rm.WORKFLOW_ISOTROPIC: {"plate", "isotropic"},
                 rm.WORKFLOW_BEAM: {"beam"}, rm.WORKFLOW_FE: {"fe", "setup", "results"}}
        for name, groups in shown.items():
            panel.set_workflow(name)
            self.app.processEvents()
            self.assertEqual({key for key, group in panel._groups.items() if group.isVisible()}, groups, name)
            self.assertEqual(panel.workflow_choice.value(), name)
            self.assertEqual(panel.workflow_note.text(), rm.WORKFLOW_TEXT[name])
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        panel.set_isotropic_view(rm.ISO_VIEW_DETAILED)
        self.app.processEvents()
        self.assertEqual({key for key, group in panel._groups.items() if group.isVisible()}, {"plate", "setup", "isotropic"})
        panel.set_isotropic_view(rm.ISO_VIEW_QUICK)
        with self.assertRaises(ValueError):
            panel.set_workflow("SOMETHING_ELSE")
        # the label of the FE input route is not shown over a plate or a beam
        panel.set_workflow(rm.WORKFLOW_BEAM)
        self.assertFalse(panel.banner.isVisible())
        # what was entered for one type is kept while another is shown
        self.plate(panel, "isotropic_plate")
        self.assertIn(panel.workflow, (rm.WORKFLOW_ORTHOTROPIC, rm.WORKFLOW_ISOTROPIC))
        panel.set_workflow(rm.WORKFLOW_BEAM)
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        self.assertTrue(panel.standalone)
        self.assertEqual(panel.reg_fields["length"].text(), str(self.given["isotropic_plate"]["plate"]["length"]))

    def test_an_action_of_a_sample_type_shows_that_type(self):
        window, panel = self.window()
        self.beam(panel, shapes=False)
        self.assertEqual(panel.workflow, rm.WORKFLOW_BEAM)
        self.plate(panel)
        self.assertEqual(panel.workflow, rm.WORKFLOW_ORTHOTROPIC)
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        self.plate(panel)  # the plate types share the file: choosing it again keeps the type that is shown
        self.assertEqual(panel.workflow, rm.WORKFLOW_ISOTROPIC)
        self.assertFalse(panel.use_registered())  # the FE routes (here: no comparison on Analyze)
        self.assertEqual(panel.workflow, rm.WORKFLOW_FE)

    def test_only_the_controls_of_the_shown_plate_type_are_offered(self):
        window, panel = self.window()
        self.plate(panel)
        panel.set_workflow(rm.WORKFLOW_ORTHOTROPIC)
        self.app.processEvents()
        for widget in (panel.run_button, panel.parameterization, panel.review_button, panel.plate_open_button):
            self.assertTrue(panel.shown(widget))
        # MANUAL-USER-UX-01 (owner-authorised change): the search range and the optional reference constants are in
        # sections that are closed by default and open with one press
        for widget, fold in ((panel.search, panel.numeric_fold), (panel.reg_fields["E1"], panel.reference_fold)):
            self.assertFalse(fold.toggle.isChecked())
            self.assertFalse(panel.shown(widget))
            fold.toggle.click()
            self.assertTrue(panel.shown(widget))
            fold.toggle.click()
        for widget in (panel.iso_run_button, panel.iso_mode, panel.iso_open_button):
            self.assertFalse(panel.shown(widget))
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        self.app.processEvents()
        # THIN-PLATE-QUICK-ESTIMATION-01: the quick form has one primary action of its own; the detailed controls follow
        for widget in (panel.quick_run_button, panel.iso_open_button, panel.quick_area):
            self.assertTrue(panel.shown(widget))
        for widget in (panel.iso_run_button, panel.run_button, panel.iso_mode, panel.declared):
            self.assertFalse(panel.shown(widget))
        self.assertEqual(panel.quick_run_button.property("kind"), "primary")
        panel.set_isotropic_view(rm.ISO_VIEW_DETAILED)
        self.app.processEvents()
        self.assertFalse(panel.shown(panel.quick_run_button))
        for widget in (panel.iso_run_button, panel.iso_mode, panel.iso_open_button, panel.declared, panel.degree,
                       panel.reg_fields["nu12"], panel.reg_fixed, panel.points_button, panel.cancel_button):
            self.assertTrue(panel.shown(widget))
        for widget in (panel.run_button, panel.parameterization, panel.search, panel.review_button, panel.reg_fields["E1"],
                       panel.track_check, panel.plate_open_button):
            self.assertFalse(panel.shown(widget))
        self.assertEqual(panel.standalone_title.text(), rm.ISO_CARD_TITLE)
        self.assertEqual(panel.iso_run_button.property("kind"), "primary")
        self.assertIn('QPushButton[kind="primary"]', STYLE)


class ExplanationTests(_Page):
    def test_an_explanation_is_collapsed_keeps_its_words_and_opens_with_one_press(self):
        details = Details("Every word of the explanation.", "About this")
        details.show()
        self.addCleanup(details.close)
        self.assertEqual(details.text(), "Every word of the explanation.")
        self.assertFalse(details.body.isVisible())
        self.assertEqual(details.toggle.toolTip(), details.text())  # the same words, one hover away
        details.toggle.click()
        self.assertTrue(details.body.isVisible())
        details.setText("Other words.")
        self.assertEqual((details.body.text(), details.toggle.toolTip()), ("Other words.", "Other words."))
        fold = Fold("Diagnostics")
        fold.show()
        self.addCleanup(fold.close)
        self.assertFalse(fold.body.isVisible())
        fold.expand()
        self.assertTrue(fold.body.isVisible())

    def test_the_page_keeps_every_explanation_and_shows_the_warnings(self):
        window, panel = self.window()
        self.plate(panel, "orthotropic_plate")
        for details, words in ((panel.standalone_intro, rm.STANDALONE_INTRO), (panel.category_note, rm.STANDALONE_CATEGORY_NOTE),
                               (panel.track_note, rm.TRACK_TEXT), (panel.correspondence_hint, rm.CORRESPONDENCE_HINT)):
            self.assertIsInstance(details, Details)
            self.assertEqual(details.text(), words)
            self.assertFalse(details.body.isVisible())
        # what limits the result is not behind a toggle: the review note of an unreviewed correspondence stays in view
        self.assertTrue(panel.shown(panel.review_note))
        self.assertEqual(panel.review_note.text(), rm.STANDALONE_RANK_NOTE)
        panel.set_ranges(low_thickness=1.9, high_thickness=2.1)
        self.assertTrue(panel.shown(panel.ranges_fold.body))  # what was entered is in view


class EntryGridTests(_Page):
    def test_the_assignment_grid_writes_and_reads_the_assignments_text_and_sets_nothing_itself(self):
        grid = AssignmentGrid()
        grid.set_records(((1, 10.0), (2, 63.0), (3, 177.0)))
        seen = []
        grid.edited.connect(seen.append)
        self.assertEqual(grid.text(), "")  # nothing is assigned by the program
        mode, role = grid.rows[1]
        mode.setCurrentIndex(mode.findData(1))
        self.assertEqual(seen[-1], "1:1:?")  # a mode without a role is not an assignment the page accepts
        with self.assertRaises(ValueError):
            rm.parse_beam_assignments(seen[-1])
        role.setCurrentIndex(role.findData("FIT"))
        grid.rows[3][1].setCurrentIndex(grid.rows[3][1].findData("EXCLUDED"))
        self.assertEqual(seen[-1], "1:1:FIT, 3:EXCLUDED")
        self.assertEqual(rm.parse_beam_assignments(seen[-1]), {1: (1, "FIT"), 3: (None, "EXCLUDED")})
        self.assertFalse(grid.rows[3][0].isEnabled())  # an excluded record has no mode
        count = len(seen)
        grid.set_text("1:2:HOLDOUT, 2:1:FIT")
        self.assertEqual(len(seen), count)  # reading the text is not an edit
        self.assertEqual(grid.text(), "1:2:HOLDOUT, 2:1:FIT")

    def test_the_point_grid_writes_and_reads_positions_and_directions(self):
        grid = PointGrid()
        grid.set_points((("4", "(0.185, 0, 0)"), ("5", "(0.17, 0, 0)")))
        seen = []
        grid.edited.connect(lambda positions, signs: seen.append((positions, signs)))
        self.assertEqual(grid.texts(), ("", ""))
        grid.set_texts("4:185, 5:170", "4:+, 5:-")
        self.assertEqual(seen, [])
        self.assertEqual(grid.texts(), ("4:185, 5:170", "4:+, 5:-"))
        self.assertEqual(rm.parse_beam_signs(grid.texts()[1]), (("4", 1), ("5", -1)))
        sign = grid.rows["4"][1]
        sign.setCurrentIndex(sign.findData("-"))
        self.assertEqual(seen[-1], ("4:185, 5:170", "4:-, 5:-"))

    def test_the_beam_form_shows_its_text_entries_as_rows_and_keeps_them_in_step(self):
        window, panel = self.window()
        g = self.beam(panel)
        declared = rm.parse_beam_assignments(g["assignments"])
        self.assertEqual(set(panel.beam_assign.rows), set(declared))
        for record, (mode, role) in declared.items():
            self.assertEqual((panel.beam_assign.rows[record][0].currentData(), panel.beam_assign.rows[record][1].currentData()),
                             (mode, role))
        self.assertEqual(rm.parse_beam_assignments(panel.beam_assign.text()), declared)
        self.assertEqual(rm.parse_beam_positions(panel.beam_points.texts()[0]),
                         rm.parse_beam_positions(panel.beam_fields["positions"].text()))
        self.assertTrue(panel.shown(panel.beam_measurement_fold.body))  # what was entered is in view
        # a row edit is an edit of the text the estimate reads
        first = min(declared)
        role = panel.beam_assign.rows[first][1]
        role.setCurrentIndex(role.findData("EXCLUDED"))
        self.assertEqual(rm.parse_beam_assignments(panel.beam_fields["assignments"].text())[first], (None, "EXCLUDED"))


class ResultTests(_Page):
    def test_a_beam_result_has_tiles_with_units_drawings_and_its_status_in_view(self):
        window, panel = self.window()
        self.beam(panel)
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        self.app.processEvents()
        block = panel.beam_block
        self.assertTrue(panel.shown(panel.beam_presentation))  # the status is never behind a toggle
        self.assertEqual(panel.beam_presentation.text(), rm.beam_presentation_text(block))
        tiles = panel.tile_texts(panel.beam_tiles)
        rows = {name: value for name, value, _c, _h in rm.beam_quantity_rows(block)}
        self.assertIn(("E (Young's modulus)", rows[rm.BEAM_QUANTITY_TEXT["E"]]), [(c, v) for c, v, _n in tiles])
        self.assertTrue(any(value.endswith("GPa") for _c, value, _n in tiles))  # the unit is on the tile
        self.assertTrue(any(caption == "FIT residual RMS" for caption, _v, _n in tiles))
        for key in ("frequency", "mac", "shape"):
            self.assertTrue(panel.beam_plot_data[key].startswith(PNG), key)
            self.assertTrue(panel.shown(panel.beam_plots[key]), key)
        self.assertTrue(panel.table_cells("beam_statements"))  # the separate statements are kept
        # MANUAL-USER-UX-01 (owner-authorised change): they are one press away, in the "why this verdict" part
        self.assertFalse(panel.shown(panel._tables["beam_statements"]))
        panel.beam_verdict_fold.toggle.click()
        self.assertTrue(panel.shown(panel._tables["beam_statements"]))
        self.assertFalse(panel.shown(panel.beam_detail_fold.body))  # diagnostics open with a click and are not lost
        self.assertTrue(panel.table_cells("beam_sensitivity"))
        self.assertEqual(panel.beam_run_button.property("kind"), "primary")

    def test_a_quantity_that_cannot_be_given_is_a_warning_tile_and_never_a_number(self):
        window, panel = self.window()
        self.beam(panel, shapes=False, mass="")
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        tiles = {tile.caption.text(): tile for tile in (panel.beam_tiles.layout().itemAt(i).widget()
                                                        for i in range(panel.beam_tiles.layout().count()))}
        tile = tiles["E (Young's modulus)"]
        self.assertEqual(tile.value.text(), "not available")
        self.assertEqual(tile.property("state"), rm.WARN)
        self.assertIn("needs", tile.note.text())
        self.assertFalse(panel.shown(panel.beam_plots["mac"]))  # no shape was compared: no MAC picture

    def test_an_isotropic_result_has_its_card_tiles_and_frequency_drawing(self):
        window, panel = self.window()
        self.plate(panel)
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        panel.iso_mode.set_value(sip.NU_ESTIMATED)
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run_isotropic(), panel.message.text())
        self.wait(panel)
        block = panel.iso_block
        self.assertIsNotNone(block, panel.message.text())
        self.assertTrue(panel.iso_card.isVisible() and panel.iso_presentation.isVisible())
        tiles = panel.tile_texts(panel.iso_tiles)
        self.assertEqual([caption for caption, _v, _n in tiles][:2], ["nu (Poisson ratio)", "E (Young's modulus)"])
        self.assertTrue(any("MPa" in value for _c, value, _n in tiles))
        self.assertTrue(panel.iso_frequency_plot_data.startswith(PNG))
        diagnostic = block["presentation"]["verdict"] == sip.DIAGNOSTIC_ONLY
        states = {tile.caption.text(): tile.property("state") for tile in (
            panel.iso_tiles.layout().itemAt(i).widget() for i in range(panel.iso_tiles.layout().count()))}
        self.assertEqual(states["E (Young's modulus)"], rm.WARN if diagnostic else rm.PLAIN)  # never a plain tile then
        self.assertTrue(panel.iso_export_button.isVisible() and panel.iso_export_button.isEnabled())

    def test_the_drawings_are_made_only_from_what_a_result_holds(self):
        rows = [{"record": 1, "role": "FIT", "exp_hz": 100.0, "model_hz": 101.0},
                {"record": 2, "role": "HOLDOUT", "exp_hz": 200.0, "model_hz": 198.0},
                {"record": 3, "role": "EXCLUDED", "exp_hz": 300.0, "model_hz": None}]
        self.assertTrue(rm.frequency_plot(rows, "a model").startswith(PNG))
        self.assertIsNone(rm.frequency_plot(rows[2:], "a model"))  # no model frequency: no drawing
        self.assertTrue(rm.mac_plot(["1", "2"], ["a", "b", "c"], [[1.0, 0.0, 0.1], [0.0, 0.9, 0.2]], "MAC").startswith(PNG))
        self.assertIsNone(rm.mac_plot([], [], [], "MAC"))
        self.assertIsNone(rm.beam_mac_plot({"shapes": None}))
        self.assertIsNone(rm.beam_shape_plot({"shapes": None}))
        tile = Tile("E", "1 GPa", "PRIMARY RESEARCH ESTIMATE: FREQUENCY-ONLY DIAGNOSTIC HYPOTHESIS", rm.WARN)
        self.assertEqual(tile.note.text(), "PRIMARY RESEARCH ESTIMATE: FREQUENCY-ONLY DIAGNOSTIC HYPOTHESIS")  # never cut short
        self.assertTrue(tile.note.wordWrap())


class NarrowWindowTests(_Page):
    def test_no_sample_type_makes_a_900_px_window_scroll_sideways(self):
        """The page of every sample type as it opens (the selector and the choices wrap). With records and a result the
        width depends on the fonts of the machine, so that is checked on the rendered screens, not here."""
        window, panel = self.window(900, 680)
        area = window.stack.currentWidget()
        for name, _text in rm.WORKFLOW_CHOICES:
            panel.set_workflow(name)
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(area.horizontalScrollBar().maximum(), 0, name)


if __name__ == "__main__":
    unittest.main()
