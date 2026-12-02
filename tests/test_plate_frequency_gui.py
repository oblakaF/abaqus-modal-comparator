"""PLATE-FREQUENCY-01: the page E. Frequency First in the window (Qt ``offscreen``; no Abaqus, no measured file).

Two synthetic plates of different sizes and models go through the page: the form, the synthetic observations, the
declaration, the diagnostics, the estimate, the report. Nothing is declared by the program; an edit removes a result;
measured records of the Workspace are diagnosed and never fitted; an FRF peak cannot be declared; the tab stays beside
the existing ones in a 900 px window.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services import plate_frequency_study as pf  # noqa: E402

try:
    from PySide6.QtWidgets import QApplication, QLabel

    HAVE_QT = True
except ImportError:  # pragma: no cover
    HAVE_QT = False

POLYMER = dict(length_mm=300.0, width_mm=200.0, thickness_mm=2.0, mass_g=320.0, poisson=0.31)
LAMINATE = dict(length_mm=420.0, width_mm=260.0, thickness_mm=3.2, mass_g=540.0, poisson=0.05,
                model=pf.ORTHOTROPIC)


def workspace_preview(frequencies, provisional=()):
    """A stand-in of the importer's preview: one modal set of measured records."""
    records = tuple(SimpleNamespace(number=i, frequency_hz=f, provisional=i in provisional, ambiguous=False,
                                    label="PROVISIONAL — NOT A VALIDATED FITTED MODE" if i in provisional
                                    else "dataset 55 record") for i, f in enumerate(frequencies, start=1))
    return SimpleNamespace(sets=(SimpleNamespace(records=records, title="Polymax — %d records" % len(records)),))


@unittest.skipUnless(HAVE_QT or os.environ.get("NEW_GUI_REQUIRE_QT") == "1", "PySide6 is not installed")
class FrequencyPageTests(unittest.TestCase):
    def setUp(self):
        from new_gui import window as wm

        self.wm = wm
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        patch = mock.patch.dict(os.environ, {"LOCALAPPDATA": directory.name})
        patch.start()
        self.addCleanup(patch.stop)
        self.app = QApplication.instance() or wm.create_application([])
        self.window = wm.MainWindow(ask_path=lambda kind, start: "")
        self.window.resize(1366, 768)
        self.window.show()
        self.addCleanup(self.window.close)
        self.panel = self.window.frequency
        self.window.show_page(wm.PLATE_PAGE)
        self.window.plate_tabs.setCurrentWidget(self.panel)
        self.app.processEvents()

    def texts(self) -> str:
        return "\n".join(w.text() for w in self.panel.findChildren(QLabel))

    def declare(self, fit, holdout=()):
        for number in fit:
            self.panel.set_assignment(number, number, pf.FIT)
        for number in holdout:
            self.panel.set_assignment(number, number, pf.HOLDOUT)

    def test_the_tab_is_beside_the_existing_ones_and_empty_before_use(self):
        tabs = self.window.plate_tabs
        self.assertEqual([tabs.tabText(i) for i in range(tabs.count())],
                         ["A. Current PLATE Study", "B. New Single Plate", "C. Physical Readiness", "D. FE Response",
                          "E. Frequency First"])
        self.assertIs(tabs.widget(0), self.window.plate)
        self.assertEqual(self.panel.badge.text(), "NOT RUN")
        self.assertFalse(self.panel.result_card.isVisible())
        self.assertFalse(self.panel.estimate_button.isEnabled())
        self.assertFalse(self.panel.export_button.isEnabled())
        self.assertFalse(self.panel.workspace_button.isEnabled())
        self.assertEqual(self.panel.records, [])
        self.assertTrue(all(not edit.text() for edit in self.panel.fields.values()))  # no value is prefilled
        self.assertTrue(all(not edit.text() for edit in self.panel.start.values()))
        self.assertFalse(self.window.busy())

    def test_isotropic_plate_from_form_to_report(self):
        panel = self.panel
        panel.set_plate(**POLYMER)
        panel.set_constants(start={"E": 3000.0}, truth={"E": 4210.0})
        self.assertFalse(panel.truth["G12"].isVisible())
        self.assertTrue(panel.make_synthetic())
        self.assertEqual(len(panel.records), 8)
        self.assertIn("SYNTHETIC_DEMONSTRATION", panel.source.text())
        self.assertTrue(all(not e.text() for e in panel.mode_edits.values()))  # nothing is declared by the program
        self.assertTrue(all(c.currentData() == pf.UNASSIGNED for c in panel.role_combos.values()))
        self.assertFalse(panel.run_estimate())  # nothing declared: refused with the reason
        self.assertIn("INSUFFICIENT_OBSERVATIONS: 0 FIT", panel.message.text())
        self.declare({1, 2, 3, 4, 5}, {6, 7})
        self.assertTrue(panel.run_diagnostics())
        self.assertEqual(panel.badge.text(), "READY FOR AN ESTIMATE")
        self.assertEqual(panel.tables["proximity"].rowCount(), 8)
        self.assertEqual(panel.tables["proximity"].item(0, 0).text(), "EXP1")
        self.assertIn("NOT A MODE PAIR", panel.tables["proximity"].item(0, 5).text())
        self.assertEqual(panel.tables["terms"].rowCount(), 7)
        self.assertEqual(len(panel.shape_labels), len(panel.diagnostics["reference"]["frequencies_hz"]))
        self.assertIn("EXP8", self.texts())  # the record left unassigned is stated
        self.assertTrue(panel.run_estimate())
        self.assertEqual(panel.badge.text(), "CONVERGED — CANDIDATE")
        self.assertAlmostEqual(panel.result["candidate"]["E"]["value_mpa"], 4210.0, delta=0.05)
        self.assertEqual(panel.tables["candidate"].item(0, 1).text(), "4210")
        self.assertIn("NOT A MATERIAL PROPERTY", self.texts())
        self.assertIn("Required for a physical material identification", self.texts())
        self.assertTrue(panel.export(str(self.dir)))
        self.assertEqual(len(list(self.dir.glob("plate_frequency_study_*"))), 3)
        self.assertIn("Report written", panel.export_status.text())

    def test_orthotropic_plate_of_another_size(self):
        panel = self.panel
        panel.set_plate(**LAMINATE)
        self.assertTrue(panel.truth["G12"].isVisible())
        panel.set_constants(start={"E_in_plane": 40000.0, "G12": 6000.0},
                            truth={"E_in_plane": 52000.0, "G12": 4300.0})
        self.assertTrue(panel.make_synthetic())
        self.assertEqual(panel.declared_to_fit(), 0)  # no mode is typed: the button declares nothing
        for number in (1, 2, 3, 4, 7):
            panel.mode_edits[number].setText(str(number))
        self.assertEqual(panel.declared_to_fit(), 5)
        panel.set_assignment(7, 7, pf.HOLDOUT)
        self.assertEqual([a.role for a in panel.assignments()],
                         [pf.FIT] * 4 + [pf.UNASSIGNED] * 2 + [pf.HOLDOUT, pf.UNASSIGNED])
        self.assertTrue(panel.run_estimate())
        self.assertAlmostEqual(panel.result["candidate"]["E_in_plane"]["value_mpa"], 52000.0, delta=2.0)
        self.assertAlmostEqual(panel.result["candidate"]["G12"]["value_mpa"], 4300.0, delta=0.2)
        self.assertEqual(panel.tables["candidate"].rowCount(), 2)
        self.assertEqual(panel.tables["identifiability"].item(0, 1).text(), "FULL_RANK")

    def test_refusals_are_shown_with_their_reasons(self):
        panel = self.panel
        panel.set_plate(**LAMINATE)
        panel.set_constants(start={"E_in_plane": 40000.0, "G12": 6000.0},
                            truth={"E_in_plane": 52000.0, "G12": 4300.0})
        panel.make_synthetic()
        self.declare({2})
        self.assertTrue(panel.run_diagnostics())
        self.assertEqual(panel.badge.text(), "NO ESTIMATE POSSIBLE")
        self.assertIn("INSUFFICIENT_OBSERVATIONS: 1 FIT record(s) for 2", self.texts())
        self.assertFalse(panel.run_estimate())
        self.assertIsNone(panel.result)
        panel.fields["thickness_mm"].setText("abc")
        self.assertFalse(panel.run_diagnostics())
        self.assertIn("Thickness (mm): 'abc' is not a number", panel.message.text())
        panel.set_plate(thickness_mm=None)
        self.assertFalse(panel.run_diagnostics())
        self.assertIn("the thickness is missing", panel.message.text())
        panel.set_plate(thickness_mm=3.2)
        panel.start["G12"].setText("")
        self.assertFalse(panel.run_diagnostics())
        self.assertIn("nothing is assumed", panel.message.text())

    def test_an_edit_removes_the_result(self):
        panel = self.panel
        panel.set_plate(**POLYMER)
        panel.set_constants(start={"E": 3000.0}, truth={"E": 4210.0})
        panel.make_synthetic()
        self.declare({1, 2, 3})
        self.assertTrue(panel.run_estimate())
        panel.fields["thickness_mm"].setText("2.1")  # any change of the text, typed or set
        self.assertIsNone(panel.result)
        self.assertIsNone(panel.diagnostics)
        self.assertEqual(panel.badge.text(), "NOT RUN")
        self.assertIn("run the diagnostics again", panel.message.text())
        self.assertFalse(panel.export_button.isEnabled())
        panel.set_plate(model=pf.ORTHOTROPIC)  # the synthetic observations belonged to the isotropic model
        self.assertEqual(panel.records, [])

    def test_measured_records_are_diagnosed_and_never_fitted(self):
        panel = self.panel
        frequencies = pf.reference_frequencies(pf.Plate(**POLYMER), {"E": 4210.0}, 6)
        preview = workspace_preview(frequencies, provisional={5})
        panel.set_inputs(None, None, preview, {"sha256": "0" * 64}, 0)
        self.assertTrue(panel.workspace_button.isEnabled())
        self.assertTrue(panel.use_workspace())
        self.assertIn("MEASURED records", panel.source.text())
        self.assertIn("5 of 6 are curve-fitted modes", panel.source.text())
        self.assertFalse(panel.mode_edits[5].isEnabled())  # an FRF peak cannot be declared
        self.assertFalse(panel.role_combos[5].isEnabled())
        self.assertTrue(panel.mode_edits[1].isEnabled())
        panel.set_plate(**POLYMER)
        panel.set_constants(start={"E": 3000.0})
        self.declare({1, 2, 3}, {4})
        self.assertTrue(panel.run_diagnostics())
        self.assertEqual(panel.badge.text(), "NO ESTIMATE POSSIBLE")
        self.assertIn("PHYSICAL_FREQUENCY_FIT_BLOCKED", self.texts())
        self.assertEqual(panel.tables["identifiability"].item(0, 1).text(), "FULL_RANK")
        self.assertEqual(panel.tables["terms"].rowCount(), 4)
        self.assertFalse(panel.run_estimate())
        self.assertIsNone(panel.result)
        self.assertIn("PHYSICAL_FREQUENCY_FIT_BLOCKED", panel.message.text())
        panel.set_inputs(None, None, workspace_preview(frequencies), {"sha256": "1" * 64}, 0)  # another file read
        self.assertEqual(panel.records, [])
        self.assertIn("were removed", panel.source.text())

    def test_the_page_fits_a_narrow_window(self):
        panel = self.panel
        panel.set_plate(**LAMINATE)
        panel.set_constants(start={"E_in_plane": 40000.0, "G12": 6000.0},
                            truth={"E_in_plane": 52000.0, "G12": 4300.0})
        panel.make_synthetic()
        self.declare({1, 2, 3, 4})
        self.assertTrue(panel.run_estimate())
        self.window.resize(900, 680)
        for _ in range(5):
            self.app.processEvents()
        area = self.window.stack.currentWidget()
        tabs = self.window.plate_tabs
        others = max(tabs.widget(i).minimumSizeHint().width() for i in range(tabs.count()) if tabs.widget(i) is not panel)
        # the page needs no horizontal scrolling, or (a machine without fonts measures every text wide) it is at
        # least not the page that makes the tabs wider
        self.assertTrue(area.horizontalScrollBar().maximum() == 0 or panel.minimumSizeHint().width() <= others,
                        (area.horizontalScrollBar().maximum(), panel.minimumSizeHint().width(), others))
        self.assertLessEqual(panel.minimumSizeHint().width(), 600)


if __name__ == "__main__":
    unittest.main()
