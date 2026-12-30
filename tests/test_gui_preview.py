"""GUI-PREVIEW-R1: the experimental interface shows and drives the existing estimation page; it decides nothing itself.

Offscreen, synthetic frequencies of the plate model at known moduli, no Abaqus."""

from __future__ import annotations

import json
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

from services import research_frequency_tuning as rft  # noqa: E402

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # the core installation has no Qt
    QApplication = None

FREE_PLATE = {"length": "300", "width": "298", "thickness": "2", "mass": "260", "nu12": "0.3"}
FREE_TRUE = (60000.0, 20000.0, 4000.0)
ISO_PLATE = {"length": "300", "width": "200", "thickness": "2", "mass": "324", "nu12": "0.33"}


class Launchers(unittest.TestCase):
    def test_the_preview_has_its_own_launcher_and_the_usual_ones_do_not_open_it(self):
        raw = (ROOT / "RUN_GUI_PREVIEW.cmd").read_bytes()
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"))
        text, usual = raw.decode("ascii"), (ROOT / "RUN_NEW_GUI.cmd").read_text(encoding="utf-8")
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
        if path is not None:
            self.assertTrue(self.session.load(str(path)))
            self.wait()
        self.go()

    def calculate(self):
        self.window.show_page("Frequencies")
        self.go()
        if not self.session.confirmed():
            self.records.confirm.click()
        self.go()
        self.assertTrue(self.window.calculate.isEnabled(), self.window.state.text())
        self.window.calculate.click()
        self.assertEqual(self.session.busy(), self.answer)

    def treatments(self) -> dict:
        return {cells[0].text(): (cells[1].text(), cells[2].text()) for cells in self.setup.treatment if cells[0].text()}

    def test_the_plate_is_entered_before_a_file_and_what_is_missing_stands_beside_calculate(self):
        self.assertIn("Preview", self.window.windowTitle())
        self.assertEqual(self.window.tag.text(), "PREVIEW")
        self.assertTrue(self.window.calculate.isVisible() and self.window.cancel.isVisible())
        self.assertFalse(self.window.calculate.isEnabled())
        self.assertIn("load the modal file", self.window.state.text())
        self.assertIn("ν12", self.window.state.text())
        self.assertTrue(all(self.setup.fields[k].isVisible() for k in FREE_PLATE))
        self.fill(FREE_PLATE)
        self.assertEqual(self.window.state.text(), "To do: load the modal file.")
        self.fill({}, self.free)
        self.assertEqual(self.setup.fields["length"].text(), "300")
        self.assertEqual(self.window.state.text(), "To do: confirm the mode assignment.")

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
        self.assertFalse(self.setup.fields["nu12"].isEnabled())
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
        self.assertFalse(self.window.calculate.isEnabled())
        self.records.ranks[2].setText("1")
        self.go()
        self.assertTrue(self.records.problem.isVisible())
        self.assertFalse(self.records.confirm.isEnabled())

    def test_unusable_search_settings_are_named_and_not_passed_over(self):
        self.fill(FREE_PLATE, self.free)
        self.setup.search["E1"][2].setText("30000")
        self.go()
        self.assertIn("E1: enter both ends of the search range", self.window.state.text())
        self.setup.search["E1"][2].setText("many")
        self.go()
        self.assertIn("not a number", self.window.state.text())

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
        self.assertIn("Not unique", view.headline)
        self.assertIn("Not a validated or accepted material property", self.results.limitation.text())
        self.assertGreaterEqual(self.results.solutions.columnCount(), 3)
        self.assertEqual(self.results.metrics["Estimate"].text(), "0.00%")
        self.results.chart_kind.buttons["errors"].click()
        self.assertEqual(self.results.chart.kind, "errors")
        for fold in self.results.folds.values():
            fold.expand()
        self.go()
        table = self.results.folds["search"].body.findChild(type(self.results.parameters), "previewTable_search_0").cells()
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
        self.answer = False  # a declined confirmation starts nothing
        self.window.calculate.click()
        self.assertFalse(self.session.busy())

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
