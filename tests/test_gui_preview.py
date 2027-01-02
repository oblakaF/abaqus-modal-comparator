"""GUI-PREVIEW-R1, -R2: the experimental interface shows and drives the existing estimation page; it decides nothing itself.

Offscreen, synthetic frequencies of the plate model at known moduli, no Abaqus."""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from services import standalone_plate_estimation as spe  # noqa: E402

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # the core installation has no Qt
    QApplication = None

FREE_PLATE = {"length": "300", "width": "298", "thickness": "2", "mass": "260", "nu12": "0.3"}
FREE_TRUE = (60000.0, 20000.0, 4000.0)
ISO_PLATE = {"length": "300", "width": "200", "thickness": "2", "mass": "324", "nu12": "0.33"}
SQUARE_PLATE = {"length": "300", "width": "300", "thickness": "2", "mass": "262", "nu12": "0.1"}
SQUARE_TRUE = (52000.0, 38000.0, 4200.0)  # with E1 and E2 exchanged the frequencies fit within the diagnostic level too
SCAN_ANGLE = 38.0  # degrees


def scanned_file(path: Path, tilt: float = 0.0) -> Path:
    """The square plate with its shapes and the measurement grid as a scanner writes it: in metres, turned, off-centre."""
    import numpy as np
    import pyuff
    from test_plate_direct_shape_review import grid, ritz_at

    plate = rre.Plate(300.0, 300.0, 2.0, 262.0, 0.1, (rre.MEASURED,) * 4 + (rre.DECLARED,), "synthetic", reference=SQUARE_TRUE)
    ids, xy = grid(plate, 9, 9)
    hz, shapes = ritz_at(plate, xy, SQUARE_TRUE)
    a, nodes, zero = math.radians(SCAN_ANGLE), np.array(ids), np.zeros(len(ids), int)
    scan = np.array([0.021, -0.172]) + (xy[:, :1] * [math.cos(a), math.sin(a)] + xy[:, 1:] * [-math.sin(a), math.cos(a)]) / 1000.0
    unv = pyuff.UFF(str(path))
    unv.write_sets(pyuff.prepare_164(units_code=9, units_description="USER_DEFINED", temp_mode=1, length=1.0, force=1.0, temp=1.0,
                                     temp_offset=273.15), "add")
    unv.write_sets(pyuff.prepare_15(node_nums=nodes, def_cs=zero, disp_cs=zero, color=zero + 1, x=scan[:, 0], y=scan[:, 1],
                                    z=-1.0 + tilt * scan[:, 0]), "add")
    none = np.zeros(len(ids), complex)
    for k, f in enumerate(hz):
        pole = 2 * math.pi * f * complex(-0.003, 1.0)
        unv.write_sets(pyuff.prepare_55(
            id1="PolyMAX", id2="synthetic", id3="x", id4="x", id5="x", model_type=1, analysis_type=3, data_ch=2, spec_data_type=11,
            data_type=5, n_data_per_node=3, load_case=1, mode_n=k + 1, eig=pole, modal_a=1 + 0j, modal_b=1 + 0j, node_nums=nodes,
            r1=none, r2=none, r3=shapes[:, k] / np.abs(shapes[:, k]).max() * np.exp(1j * (0.2 + 0.4 * k)), return_full_dict=True), "add")
    text = path.read_text()  # curve-fitted data of the third displacement component only
    path.write_text(text.replace("        11         5         6", "        11         5         3"))
    return path


class Launchers(unittest.TestCase):
    def test_the_preview_has_its_own_launcher_and_the_usual_ones_do_not_open_it(self):
        text, usual = (ROOT / "RUN_GUI_PREVIEW.cmd").read_text(encoding="ascii"), (ROOT / "RUN_NEW_GUI.cmd").read_text(encoding="utf-8")
        self.assertIn("-m new_gui_preview", text)
        self.assertIn("PREVIEW", text)
        pins = [line for line in usual.splitlines() if line.startswith('set "QT_PINS=')]
        self.assertEqual(len(pins), 1)
        self.assertIn(pins[0], text.splitlines())
        for name in ("RUN_PROGRAM.cmd", "RUN_NEW_GUI.cmd"):
            self.assertNotIn("preview", (ROOT / name).read_text(encoding="utf-8").lower(), name)
        self.assertIn("RUN_NEW_GUI.cmd", (ROOT / "RUN_PROGRAM.cmd").read_text(encoding="utf-8"))


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class Preview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from new_gui.theme import create_application
        from test_plate_direct_estimation import write_modal_file

        cls.app = QApplication.instance() or create_application([])
        cls.folder = Path(tempfile.mkdtemp())

        def spectrum(texts, moduli):
            sizes = [float(texts[k]) for k in ("length", "width", "thickness", "mass", "nu12")]
            density = sizes[3] * 1e-6 / (sizes[0] * sizes[1] * sizes[2])
            inputs = rft.AbaqusPlateInputs("", "", "synthetic", "LAMINA", 1e3, 1e3, None, sizes[4], None, None, 1e3, None, None,
                                           density, sizes[2], sizes[0], sizes[1], False)
            return [float(f) for f in rft.Surrogate(inputs, 10, 14).frequencies(*moduli)[:12]]

        cls.free = write_modal_file(cls.folder / "ortho.unv", spectrum(FREE_PLATE, FREE_TRUE))
        cls.tied = write_modal_file(cls.folder / "tied.unv", spectrum(ISO_PLATE, (45000.0, 45000.0, 6000.0)))
        cls.square = scanned_file(cls.folder / "square.unv")
        cls.iso = write_modal_file(cls.folder / "iso.unv", spectrum(ISO_PLATE, (70000.0, 70000.0, 70000.0 / 2.66)))

    def setUp(self):
        from new_gui_preview.window import PreviewWindow

        self.asked, self.answer = [], True
        self.window = PreviewWindow(ask_confirm=lambda title, text: (self.asked.append(text), self.answer)[1])
        self.window.ask_close = lambda _unsaved: True
        self.window.show()
        self.session = self.window.session
        self.setup = self.window.pages["Setup"]
        self.records = self.window.pages["Frequencies"]
        self.results = self.window.pages["Results"]
        self.addCleanup(self._close)
        self.go()

    def _close(self):
        self.window.close()
        self.window.deleteLater()
        self.go()

    def go(self, turns: int = 6):
        for _ in range(turns):
            self.app.processEvents()

    def wait(self, limit: float = 90.0):
        end = time.monotonic() + limit
        while self.session.busy():
            self.assertLess(time.monotonic(), end, "the calculation did not end")
            self.app.processEvents()
            time.sleep(0.005)
        self.go()

    def fill(self, texts, path=None):
        for key, text in texts.items():
            self.setup.fields[key].setText(text)
        self.setup.numbers["degree"][1].setText("10")
        self.setup.origin.choose("specimen")
        self.setup.nu_kind.choose(rre.DECLARED)
        if path is not None:
            self.assertTrue(self.session.load(str(path)))
            self.wait()
        self.go()

    def calculate(self):
        self.assertEqual(self.session.missing(), [])
        self.window.calculate.click()
        self.assertEqual(self.session.busy(), self.answer)

    def needed(self) -> list:
        return [text for _page, text, _key in self.session.missing()]

    def treatments(self) -> dict:
        return {cells[0].text(): (cells[1].text(), cells[2].text()) for cells in self.setup.treatment if cells[0].text()}

    def test_the_plate_is_entered_before_a_file_and_what_is_missing_stands_beside_calculate(self):
        self.assertIn("Preview", self.window.windowTitle())
        self.assertEqual(self.window.tag.text(), "PREVIEW")
        self.assertTrue(self.window.calculate.isVisible() and self.window.cancel.isVisible())
        self.assertTrue(self.window.calculate.isEnabled())  # it leads to what is missing
        self.assertEqual(self.window.state.text(), "Still needed:")
        self.assertEqual(self.window.links[0].text(), "load the modal file")
        self.assertIn("enter ν12", self.needed())
        self.window.show_page("Results")
        self.window.calculate.click()
        self.assertEqual((self.window.page(), self.session.busy(), self.asked), ("Setup", False, []))
        self.assertTrue(all(self.setup.fields[k].isVisible() for k in FREE_PLATE))
        self.fill(FREE_PLATE)
        self.assertEqual(self.needed(), ["load the modal file"])
        self.fill({}, self.free)
        self.assertEqual(self.setup.fields["length"].text(), "300")
        self.assertEqual(self.needed(), [])
        self.assertIn("for your confirmation", self.window.state.text())

    def test_a_fixed_poisson_ratio_must_be_stated_as_measured_or_assumed(self):
        from new_gui_preview import session as ss

        self.fill(FREE_PLATE, self.free)
        self.setup.nu_kind.choose("")
        self.go()
        self.assertEqual(self.needed(), ["state what ν12 is: measured or assumed"])
        self.setup.fields["nu12"].setText("")
        self.go()
        self.assertEqual(self.needed(), ["enter ν12"])  # no value is put in its place
        self.setup.type.buttons[ss.ISOTROPIC].click()  # E and ν estimated: the numerical reference is 0.3 and nothing is asked
        self.go()
        self.assertEqual(self.needed(), [])
        self.assertFalse(self.setup.fields["nu12"].isVisible())
        self.assertEqual(self.session.plate_texts()["nu12"], "0.3")

    def test_every_mode_says_what_is_estimated_and_what_an_entry_is_used_for(self):
        from new_gui_preview import session as ss

        self.fill({**FREE_PLATE, "E1": "60000", "E2": "20000", "G12": "4000"})
        self.assertEqual({k: v[0] for k, v in self.treatments().items()},
                         {"E1": "Estimated", "E2": "Estimated", "G12": "Estimated", "ν12": "Fixed"})
        self.assertIn("shape reference only", self.treatments()["E1"][1])
        self.setup.options[ss.TIED][1].chosen.emit(ss.TIED)
        self.go()
        self.assertEqual(self.treatments()["E1 = E2"][0], "Estimated")
        self.assertEqual(self.treatments()["ν12"], ("Fixed", "0.3"))
        self.setup.options[ss.WITH_NU][1].chosen.emit(ss.WITH_NU)
        self.go()
        self.assertEqual(self.treatments()["ν12"], ("Estimated", "0.3 is not used in this mode"))
        self.assertFalse(self.setup.fields["nu12"].isVisible())
        self.setup.type.buttons[ss.ISOTROPIC].click()
        self.go()
        self.assertEqual(self.treatments()["ν"][0], "Estimated")
        self.setup.options[ss.ISO_HELD][1].chosen.emit(ss.ISO_HELD)
        self.go()
        self.assertEqual(self.treatments()["ν"], ("Fixed", "0.3"))

    def test_the_assignment_is_proposed_for_every_record_and_an_edit_withdraws_the_confirmation(self):
        self.fill(FREE_PLATE, self.free)
        self.window.show_page("Frequencies")
        self.go()
        roles = self.session.engine.roles()
        self.assertEqual(roles[1], rft.FIT)  # the first mode is never left out by itself
        self.assertNotIn(rft.EXCLUDED, roles.values())
        self.assertFalse(self.session.confirmed())
        self.records.confirm.click()
        self.go()
        self.assertTrue(self.session.confirmed())
        self.records.uses[12].buttons[rft.EXCLUDED].click()
        self.go()
        self.assertFalse(self.records.confirm.isChecked())
        self.records.ranks[2].setText("1")
        self.go()
        self.assertTrue(self.records.problem.isVisible())
        self.assertFalse(self.records.confirm.isEnabled())

    def test_unusable_search_settings_are_named_and_not_passed_over(self):
        self.fill(FREE_PLATE, self.free)
        self.setup.search["E1"][2].setText("30000")
        self.go()
        self.assertEqual(self.needed(), ["E1: enter both ends of the search range"])
        self.window.calculate.click()
        self.assertTrue(self.setup.search["E1"][2].isVisible())  # the folded settings are opened
        self.setup.search["E1"][2].setText("many")
        self.go()
        self.assertIn("not a number", self.needed()[0])

    def test_an_orthotropic_plate_from_the_file_to_a_reopened_result(self):
        self.fill(FREE_PLATE, self.free)
        for name, low, high in (("E1", "2000", "200000"), ("E2", "2000", "200000")):
            for place, text in ((2, low), (3, high)):
                self.setup.search[name][place].setText(text)
        self.calculate()
        self.assertIn("2000", self.asked[-1])  # the stated range is part of what is confirmed
        self.go()
        self.assertTrue(self.window.cancel.isEnabled())
        self.assertFalse(self.window.calculate.isEnabled())
        self.wait()
        self.assertEqual(self.window.page(), "Results")
        view = self.results.view
        values = {row[0].split(" ")[0]: row for row in view.parameters}
        self.assertEqual((values["E1"][1], values["E2"][1], values["G12"][1]), ("60.00 GPa", "20.00 GPa", "4.000 GPa"))
        self.assertEqual(values["ν12"][1:3], ("0.3", "Fixed"))
        self.assertEqual(view.tone, "warn")  # competing solutions and an unverified assignment are never shown as settled
        self.assertEqual(view.headline, "Unresolved: two assignments of the stiff direction fit")
        self.assertIn("Not a validated or accepted material property", self.results.limitation.text())
        self.assertEqual(len(view.solutions), 2)  # one for each material orientation; poor local minima are counted, not listed
        self.assertEqual({m["orientation"] for m in self.session.engine.block["minima"]}, {rft.AS_STATED, rft.TURNED})
        facts = dict(row[:2] for table in view.sections[-1].tables for row in table.rows if len(row) == 2)
        self.assertGreater(int(facts["Further local solutions, worse than all listed"]), 0)
        self.assertEqual(self.results.metrics["Estimate"].text(), "0.00%")
        self.results.chart_kind.buttons["errors"].click()
        self.assertEqual(self.results.chart.kind, "errors")
        for fold in self.results.folds.values():
            fold.expand()
        self.go()
        table = self.results.folds["advanced"].body.findChild(type(self.results.parameters), "previewTable_advanced_1").cells()
        self.assertIn("stated by you", table[0])
        saved = self.folder / "ortho.json"
        self.assertTrue(self.session.export(str(saved)))
        self.assertEqual(json.loads(saved.read_text(encoding="utf-8"))["request"]["bounds"]["E1"], [2000.0, 200000.0])
        self.fill({"mass": "261"})  # another plate: the old numbers are gone
        self.assertIsNone(self.results.view)
        self.window.show_page("Setup")
        with mock.patch.object(rft.Surrogate, "solution", side_effect=AssertionError("recalculated")):
            self.assertTrue(self.window.open_result(str(saved)))
            self.go()
        self.assertEqual(self.window.page(), "Results")
        self.assertEqual(self.results.view.parameters, view.parameters)
        self.assertEqual(self.results.view.solutions, view.solutions)
        self.assertIn("nothing was recalculated", self.results.limitation.text())
        self.assertFalse(self.window.export_result.isEnabled())

    def test_a_calculation_is_cancelled_and_leaves_no_result(self):
        self.fill(FREE_PLATE, self.free)
        self.calculate()
        self.go()
        self.window.cancel.click()
        self.wait()
        self.assertIsNone(self.results.view)
        self.assertTrue(self.window.calculate.isEnabled())
        self.records.confirm.setChecked(False)
        self.session.confirm(False)
        self.answer = False  # a declined confirmation starts nothing and confirms nothing
        self.window.calculate.click()
        self.assertFalse(self.session.busy())
        self.assertFalse(self.session.confirmed())

    def test_the_dialog_of_calculate_shows_the_assignment_and_leads_to_its_edit(self):
        from new_gui_preview.window import CalculateDialog

        self.fill(FREE_PLATE, self.free)
        self.window.show_page("Frequencies")
        self.go()
        self.records.uses[12].buttons[rft.EXCLUDED].click()
        self.go()
        dialog = CalculateDialog(self.session, "the whole statement", self.window)
        self.addCleanup(dialog.deleteLater)
        rows = dialog.table.cells()
        self.assertEqual((rows[0][2:], rows[11][2:]), (["Estimate", "1"], ["Ignore", "—"]))
        dialog._edit()
        self.assertTrue(dialog.edit)
        self.assertEqual(dialog.result(), 0)

    def place_points(self):
        form = self.records.form
        self.window.show_page("Frequencies")
        self.records.shapes.expand()
        self.go()
        self.assertEqual(form.unit.currentData(), "1000")  # the file's own unit record; nothing else is proposed
        self.assertIn("the angle of the length direction", self.session.points_missing())
        form.numbers["angle"].setText(f"{SCAN_ANGLE:g}")
        form.turn.choose("ccw")
        form.corner.choose("centred")
        form.basis.setText("photo of the setup")
        self.go()
        self.assertFalse(self.session.points_ready())  # a complete entry is not a confirmation
        for check in form.confirm.values():
            check.click()
            self.go()
        self.assertTrue(self.session.points_ready(), self.session.points_missing())

    def test_competing_solutions_are_compared_by_their_shapes_and_reopened_without_a_calculation(self):
        self.fill({**SQUARE_PLATE}, self.square)
        for key, text in (("low_thickness", "1.95"), ("high_thickness", "2.05")):
            self.setup.range_fields[key].setText(text)
        self.go()
        self.place_points()
        self.calculate()
        self.wait()
        view = self.results.view
        # ABM-PLATE-H-01: with the Poisson ratio turned together with the axes the two solutions fit exactly alike on a square
        # plate, so the result says which direction is stiff stays open (before, a held nu12 made them look merely similar)
        self.assertIn("two assignments of the stiff direction fit", view.headline)
        errors = [s.rms_estimate for s in view.primary]
        self.assertAlmostEqual(errors[0], errors[1], delta=1e-6)
        nu = sorted(s.values["nu12"] if "nu12" in s.values else rft.minimum_nu(m, 0.1)
                    for s, m in zip(view.primary, self.session.engine.block["minima"]))
        self.assertAlmostEqual(nu[1] / nu[0], 52.0 / 38.0, delta=1e-3)
        self.assertEqual([s.letter for s in view.primary], ["A", "B"])
        self.assertEqual(list(self.results.switch.buttons), ["1", "2"])
        shapes = {item["number"]: item["shapes"]["mac"] for item in view.comparison["solutions"]}
        self.assertGreater(min(shapes[1][k][k] for k in range(12)), 0.99)
        self.assertLess(shapes[2][3][3], 0.1)
        shown = (view.parameters, view.rows, view.current.number)
        self.results.shapes.record.choose(4)
        self.results.switch.buttons["2"].click()
        self.go()
        other = self.results.view
        self.assertNotEqual((other.parameters, other.rows, other.current.number), shown)
        self.assertEqual(other.headline, view.headline)  # displaying a solution accepts nothing
        self.assertEqual(self.results.shapes.record.currentData(), 4)
        self.assertEqual(self.results.shapes.rank.currentData(), 4)  # the assigned mode, not the most alike
        self.assertIn("most alike: mode", self.results.shapes.by_solution.cells()[3][3])
        self.assertFalse(self.results.shapes.picture.grab().isNull())
        effects = next(section for section in other.sections if section.key == "inputs")
        self.assertIn("not statistical confidence intervals", effects.note)
        # an uncertainty that was not stated is not made up: the effect of one percent stands in its place, named as that
        self.assertEqual(effects.tables[0].headers[3:], ("Mass +1 %", "Thickness 1.95 to 2.05 mm"))
        # a poor local minimum is no longer listed as a solution beside them; it is counted under the diagnostics
        self.assertEqual(len(other.solutions), 2)
        facts = dict(row[:2] for table in other.sections[-1].tables for row in table.rows if len(row) == 2)
        self.assertGreater(int(facts["Further local solutions, worse than all listed"]), 0)

        saved = self.folder / "square.json"
        self.assertTrue(self.session.export(str(saved)))
        document = json.loads(saved.read_text(encoding="utf-8"))
        placement = document[spe.COMPARISON_KEY]["solutions"][0]["shapes"]["mapping"]
        self.assertIn("photo of the setup", json.dumps(placement))
        self.assertIn("38 deg", json.dumps(placement))
        earlier = self.folder / "square_r1.json"
        document.pop(spe.COMPARISON_KEY)
        earlier.write_text(json.dumps(document), encoding="utf-8")
        self.records.form.numbers["angle"].setText("40")  # other positions: the shapes go, the frequency estimate stays
        self.go()
        self.assertIsNone(self.results.view.comparison["display"])
        self.results.verticalScrollBar().setValue(300)
        self.assertGreater(self.results.verticalScrollBar().value(), 0)
        moved = self.square.with_name("moved.unv")
        self.square.rename(moved)  # the source file is out of reach
        self.addCleanup(lambda: moved.rename(self.square))
        with mock.patch.object(rft.Surrogate, "solution", side_effect=AssertionError("recalculated")), \
                mock.patch.object(rre, "_solve", side_effect=AssertionError("recalculated")):
            self.assertTrue(self.window.open_result(str(saved)), self.window.state.text())
            self.go()
            again = self.results.view
            self.assertEqual(self.results.verticalScrollBar().value(), 0)  # the conclusion of the opened result is in view
            self.assertEqual((again.parameters, again.rows), shown[:2])
            self.assertEqual({i["number"]: i["shapes"]["mac"] for i in again.comparison["solutions"]}, shapes)
            self.assertFalse(self.results.shapes.picture.grab().isNull())
            self.assertTrue(self.window.open_result(str(earlier)), self.window.state.text())
            self.go()
            self.assertIsNone(self.results.view.comparison)  # a result of the first preview opens as it was
            self.assertEqual(self.results.view.parameters, shown[0])

    def test_a_file_without_usable_point_positions_says_what_is_missing(self):
        self.fill(SQUARE_PLATE, scanned_file(self.folder / "tilted.unv", tilt=0.2))
        self.assertEqual(len(self.session.records), 12, self.window.state.text())
        self.assertIsNone(self.session.geometry())
        self.assertIn("do not lie in the x-y plane", self.session.geometry_problem())
        self.window.show_page("Frequencies")
        self.records.shapes.expand()
        self.go()
        self.assertIn(self.session.geometry_problem(), self.records.form.found.text())

    def test_an_isotropic_plate_with_nu_estimated_and_held(self):
        from new_gui_preview import session as ss

        self.setup.type.buttons[ss.ISOTROPIC].click()
        self.fill(ISO_PLATE, self.iso)
        self.calculate()
        self.wait()
        values = {row[0]: row for row in self.results.view.parameters}
        self.assertEqual((values["E"][1:3], values["ν"][2], values["G"][2]), (("70.00 GPa", "Estimated"), "Estimated", "Calculated"))
        self.assertAlmostEqual(float(values["ν"][1]), 0.33, delta=0.002)
        self.assertIn("not verified", self.results.view.headline)
        saved = self.folder / "iso.json"
        self.assertTrue(self.session.export(str(saved)))
        self.setup.options[ss.ISO_HELD][1].chosen.emit(ss.ISO_HELD)
        self.go()
        self.assertIsNone(self.results.view)  # the other mode is another question
        self.calculate()
        self.wait()
        self.assertEqual({row[0]: row for row in self.results.view.parameters}["ν"][2], "Fixed")
        self.assertTrue(self.window.open_result(str(saved)))
        self.go()
        self.assertEqual({row[0]: row for row in self.results.view.parameters}, values)

    def test_the_poisson_ratio_mode_shows_a_known_share_of_the_work(self):
        from new_gui import research_tuning_model as rm
        from new_gui_preview import session as ss

        self.setup.options[ss.WITH_NU][1].chosen.emit(ss.WITH_NU)
        self.fill({**ISO_PLATE, "nu12": ""}, self.tied)
        with mock.patch.dict(rm.NU_GRID_OPTIONS, {"nu_step": 0.1, "ln_ratio_step": 0.2, "tracking_check": False}):
            self.calculate()
            self.assertIsNotNone(self.session.progress())
            self.wait()
        values = {row[0]: row for row in self.results.view.parameters}
        self.assertEqual(list(values), ["E1 = E2", "G12", "ν12"])
        self.assertEqual(self.results.view.kind, "profile")
        self.assertNotIn("Fixed", [row[2] for row in values.values()])
        self.assertEqual(self.results.view.comparison["held"], [])
        saved = self.folder / "nu.json"
        self.assertTrue(self.session.export(str(saved)))
        compared = self.results.view.comparison["solutions"]
        self.assertTrue(self.window.open_result(str(saved)), self.window.state.text())
        self.go()
        self.assertEqual(self.results.view.comparison["solutions"], compared)

    def test_the_fe_and_beam_workflows_stay_within_reach(self):
        from new_gui import research_tuning_model as rm
        from new_gui_preview.window import EXISTING

        self.window.show_page(EXISTING)
        self.go()
        self.assertEqual(self.window.existing.workflow, rm.WORKFLOW_FE)
        self.assertIsNot(self.window.existing, self.session.engine)
        self.window.show_page("Setup")
        self.assertEqual(self.window.page(), "Setup")

    def test_a_file_that_is_no_result_is_refused_in_words(self):
        other = self.folder / "other.json"
        other.write_text("{}", encoding="utf-8")
        self.assertFalse(self.window.open_result(str(other)))
        self.assertIn("Not opened", self.window.state.text())


if __name__ == "__main__":
    unittest.main()
