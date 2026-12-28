"""THIN-PLATE-QUICK-ESTIMATION-01: the quick form of the isotropic plate on the Research Tuning page.

A modal file, four measured values, one confirmation of them and of the plate model, the proposed ranks and roles with
their own confirmation, and one Calculate. The form starts the estimation of ``standalone_isotropic_plate`` that the
detailed workflow starts (nu on the service's profile); it holds no solver, no material value and no pairing.

- synthetic isotropic plates of two sizes and materials are estimated through the form;
- missing and invalid entries, a missing confirmation, an incomplete or ambiguous correspondence are refused and said;
- the ranks are a proposal by frequency order, said to be unverified, and nothing starts until the user confirms them;
- the first record is kept, and a record is excluded only by the user;
- a plate whose records do not resolve nu is shown as NU_NOT_RESOLVED with ranges, not with a number;
- the quick and the detailed workflow give the same result for the same inputs;
- a result is exported and opened again; the form stays inside a 900 px window.

Synthetic inputs only (made with the forward services, written as a PolyMAX-like UNV). Qt offscreen; no window appears
and no input is sent. No Abaqus."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from plate_forward_support import AbaqusForbiddenMixin  # noqa: E402
from new_gui import research_tuning_model as rm  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from services import standalone_isotropic_plate as sip  # noqa: E402
from services import standalone_plate_estimation as spe  # noqa: E402
import test_plate_direct_shape_review as support  # noqa: E402

# (length, width, thickness in mm, mass in g, hidden E in MPa, hidden nu): never entered anywhere
PLATES = {"polymer": (300.0, 200.0, 2.0, 320.0, 4.21e4, 0.31),
          "metal": (420.0, 260.0, 3.2, 2740.0, 1.93e5, 0.27),
          "square": (250.0, 250.0, 2.0, 320.0, 1.9e5, 0.22)}  # close modes: its branches are lost over nu
SAVED_KEYS = ("best", "minima", "profile", "rows", "nu_resolution", "presentation", "sensitivity", "fit_quality")


def plain(value):
    return json.loads(json.dumps(value))


class ModelTests(AbaqusForbiddenMixin, unittest.TestCase):
    RECORDS = tuple((k, 100.0 * k) for k in range(1, 9))

    def rows(self, changed=None):
        rows = {record: (str(record), rft.HOLDOUT if record > 6 else rft.FIT) for record, _hz in self.RECORDS}
        rows.update(changed or {})
        return rows

    def test_the_plate_is_four_measured_values_and_a_numerical_reference(self):
        plate, problems = rm.quick_plate({"length": "300", "width": "200", "thickness": "2,0", "mass": "320"}, "0.3")
        self.assertEqual(problems, [])
        self.assertEqual((plate.length_mm, plate.width_mm, plate.thickness_mm, plate.mass_g, plate.nu12), (300.0, 200.0, 2.0, 320.0, 0.3))
        self.assertEqual(plate.categories, (rre.MEASURED,) * 4 + (rre.DECLARED,))
        self.assertEqual(plate.reference, spe.NEUTRAL_REFERENCE)  # no modulus of a material
        self.assertIn("confirmed by the user as measured", plate.inputs_source)
        self.assertEqual((rm.QUICK_REFERENCE_NU, rm.QUICK_DEGREE), (0.3, 14))
        for name in ("steel", "aluminium", "density", "GPa"):
            self.assertNotIn(name, " ".join(key + caption for key, caption in rm.QUICK_FIELDS).lower())

    def test_missing_and_invalid_values_are_named(self):
        for texts, nu, part in (({"length": "", "width": "200", "thickness": "2", "mass": "320"}, "0.3", "Length (mm) is not entered"),
                                ({"length": "abc", "width": "200", "thickness": "2", "mass": "320"}, "0.3", "'abc' is not a number"),
                                ({"length": "300", "width": "200", "thickness": "-2", "mass": "320"}, "0.3", "Thickness must be a positive number"),
                                ({"length": "300", "width": "200", "thickness": "2", "mass": "0"}, "0.3", "Mass must be a positive number"),
                                ({"length": "300", "width": "200", "thickness": "2", "mass": "320"}, "", "Reference nu"),
                                ({"length": "300", "width": "200", "thickness": "2", "mass": "320"}, "0.7", "outside the range")):
            plate, problems = rm.quick_plate(texts, nu)
            self.assertIsNone(plate)
            self.assertIn(part, " ".join(problems))
        self.assertEqual([rm.quick_degree(text) for text in ("14", " 4 ", "24", "3", "25", "x", "", "14.5")],
                         [14, 4, 24, None, None, None, None, None])

    def test_the_table_is_read_as_it_stands_and_nothing_is_completed(self):
        observations = rm.quick_observations(self.RECORDS, self.rows())
        self.assertEqual(observations, rft.observations_by_rank(self.RECORDS, holdout=(7, 8)))
        self.assertEqual((observations[0].record, observations[0].role, observations[0].surrogate_rank), (1, rft.FIT, 1))
        moved = rm.quick_observations(self.RECORDS, self.rows({3: ("4", rft.FIT), 4: ("3", rft.FIT)}))
        self.assertEqual({o.record: o.surrogate_rank for o in moved}[3], 4)
        dropped = rm.quick_observations(self.RECORDS, self.rows({2: ("", rft.EXCLUDED)}))  # by the user's choice only
        self.assertEqual([(o.record, o.role, o.surrogate_rank) for o in dropped][:3],
                         [(1, rft.FIT, 1), (2, rft.EXCLUDED, 0), (3, rft.FIT, 3)])  # no record takes the place
        for changed, part in (({3: ("", rft.FIT)}, "record 3 has no rank"), ({3: ("x", rft.FIT)}, "is not a whole number"),
                              ({3: ("0", rft.FIT)}, "is not a whole number"), ({3: ("3", "")}, "record 3 has no role"),
                              ({3: ("2", rft.FIT)}, "rank 2 is assigned to records 2, 3")):
            with self.assertRaises(ValueError) as refused:
                rm.quick_observations(self.RECORDS, self.rows(changed))
            self.assertIn(part, str(refused.exception))
        missing = self.rows()
        del missing[5]
        with self.assertRaises(ValueError) as refused:
            rm.quick_observations(self.RECORDS, missing)
        self.assertIn("record 5 has no role", str(refused.exception))

    def test_a_narrow_frequency_drawing_keeps_its_whole_title(self):
        rows = [{"record": k, "role": "FIT", "exp_hz": 100.0 * k, "model_hz": 101.0 * k} for k in range(1, 6)]
        for width in (900, 560, 380):
            self.assertTrue(rm.frequency_plot(rows, "the isotropic Ritz plate", width, 280).startswith(b"\x89PNG"))


class PageTests(AbaqusForbiddenMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from new_gui.theme import create_application

        cls.app = QApplication.instance() or create_application([])
        cls.folder = Path(tempfile.mkdtemp())
        cls.files = {}
        for name, (length, width, thickness, mass, E, nu) in PLATES.items():
            plate = support.plate_of(length, width, spe.NEUTRAL_REFERENCE, nu12=rm.QUICK_REFERENCE_NU, thickness_mm=thickness,
                                     mass_g=mass)
            ids, xy = support.grid(plate)
            hz, shapes = support.ritz_at(sip.isotropic_plate(plate, nu), xy, (E, E, sip.shear(E, nu)), count=10)
            cls.files[name] = support.write_modal_file(cls.folder / f"{name}.unv", hz, shapes, ids)

    def panel(self, width=1366, height=768):
        from new_gui import production_window as pw

        window = pw.ProductionWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.resize(width, height)
        window.show()
        window.show_page(pw.TUNING_PAGE)
        panel = window.research_tuning
        self.asked = []
        panel._ask_confirm = lambda title, text: self.asked.append(title) or True
        self.addCleanup(panel.shutdown)
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        self.app.processEvents()
        self.window = window
        return panel

    def wait(self, panel, limit=600.0):
        end = time.monotonic() + limit
        while panel.busy() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        for _ in range(5):
            self.app.processEvents()
        self.assertFalse(panel.busy())

    def loaded(self, panel, name):
        self.assertTrue(panel.choose_plate_file(str(self.files[name])))
        self.wait(panel)
        self.assertTrue(panel.standalone, panel.message.text())
        return PLATES[name]

    def entered(self, panel, name, **changed):
        length, width, thickness, mass, _E, _nu = self.loaded(panel, name)
        panel.set_quick(**dict(dict(length=length, width=width, thickness=thickness, mass=mass), **changed))
        return PLATES[name]

    def calculated(self, panel, name):
        truth = self.entered(panel, name, confirmed=True, fixed=True)
        self.assertTrue(panel.run_quick(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.iso_block, panel.message.text())
        return truth, panel.iso_block

    # ------------------------------------------------------------------------------------------ the form

    def test_the_isotropic_plate_opens_with_the_quick_form_and_keeps_the_detailed_workflow(self):
        panel = self.panel()
        self.assertEqual(panel.iso_view, rm.ISO_VIEW_QUICK)
        self.assertTrue(panel.shown(panel.quick_area) and panel.shown(panel.iso_view_choice))
        self.assertEqual(list(panel.quick_fields), ["length", "width", "thickness", "mass"])  # nothing else is asked for
        for field in panel.quick_fields.values():
            self.assertTrue(field.isVisible())
            self.assertEqual(field.text(), "")
        self.assertEqual((panel.quick_nu.text(), panel.quick_degree.text()), ("0.3", "14"))
        self.assertFalse(panel.shown(panel.quick_nu) or panel.shown(panel.quick_degree))  # in Advanced settings, closed
        for part in ("Numerical settings, not material values", "default 0.3", "default 14"):
            self.assertIn(part, rm.QUICK_ADVANCED_TEXT)
        self.assertEqual((panel.quick_run_button.text(), panel.quick_run_button.property("kind")), ("Calculate", "primary"))
        self.assertFalse(panel.quick_run_button.isEnabled())  # no file yet
        self.assertEqual(panel.quick_state.text(), rm.QUICK_STATE_NONE)
        self.assertFalse(panel.quick_confirm.isChecked() or panel.quick_fixed.isChecked())
        self.assertTrue(panel.shown(panel.quick_statement))  # what is confirmed is in view, in one sentence
        for part in ("measured on this plate", "thin, homogeneous, isotropic", "rectangular", "free on all edges"):
            self.assertIn(part, panel.quick_statement.text())
        for hidden in (panel.iso_run_button, panel.run_button, panel.iso_mode, panel.declared, panel.degree,
                       panel.quick_modes):
            self.assertFalse(panel.shown(hidden))
        for part in ("thin isotropic rectangular plate", "no modulus, density or Poisson ratio is entered or assumed",
                     "not a material property", "detailed workflow"):
            self.assertIn(part, panel.standalone_intro.text())
        length, width, thickness, mass, _E, _nu = self.entered(panel, "polymer")
        self.assertTrue(panel.shown(panel.quick_modes) and panel.quick_run_button.isEnabled())
        self.assertEqual(panel.quick_state.text(), rm.QUICK_STATE_READ)
        self.assertFalse(panel.shown(panel.registered_form))  # the long form belongs to the detailed workflow
        with self.assertRaises(ValueError):
            panel.set_isotropic_view("OTHER")
        panel.set_isotropic_view(rm.ISO_VIEW_DETAILED)  # the detailed workflow, as it was
        self.app.processEvents()
        for shown in (panel.iso_run_button, panel.iso_mode, panel.declared, panel.degree, panel.reg_fixed,
                      panel.points_button, panel.registered_form):
            self.assertTrue(panel.shown(shown))  # WORKSPACE-UX-02: on its tab
        self.assertFalse(panel.shown(panel.quick_area))
        self.assertEqual([panel.reg_fields[key].text() for key in ("length", "width", "thickness", "mass")],
                         [f"{value:g}" for value in (length, width, thickness, mass)])  # carried, not retyped
        self.assertEqual(panel.reg_fields["nu12"].text(), "")  # nothing else is filled for the user
        panel.set_workflow(rm.WORKFLOW_ORTHOTROPIC)
        self.assertFalse(panel.shown(panel.iso_view_choice) or panel.shown(panel.quick_area))
        self.assertTrue(panel.shown(panel.run_button) and panel.shown(panel.registered_form))
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        panel.set_isotropic_view(rm.ISO_VIEW_QUICK)
        self.assertTrue(panel.shown(panel.quick_area))
        self.assertEqual(panel.quick_fields["length"].text(), f"{length:g}")

    def test_missing_values_and_a_missing_confirmation_start_nothing(self):
        panel = self.panel()
        self.assertFalse(panel.run_quick())  # no file
        self.loaded(panel, "polymer")
        for values, part in ((dict(), "Length (mm) is not entered"),
                             (dict(length=300, width=200, thickness="thin", mass=320), "'thin' is not a number"),
                             (dict(length=300, width=200, thickness=-2, mass=320), "Thickness must be a positive number"),
                             (dict(thickness=2, reference_nu="0.9"), "outside the range"),
                             (dict(reference_nu="0.3", degree="40"), "Ritz basis degree (Advanced settings)"),
                             (dict(degree="14"), "confirm the statement about the measured values and the plate model")):
            panel.set_quick(**values)
            self.assertFalse(panel.run_quick(), part)
            self.assertIn("Not calculated", panel.quick_message.text())
            self.assertIn(part, panel.quick_message.text())
            self.assertTrue(panel.quick_message.isVisible())
        panel.set_quick(confirmed=True)
        panel.set_quick(mass=321)  # the confirmation was given for other values
        self.assertFalse(panel.quick_confirm.isChecked())
        self.assertFalse(panel.busy())
        self.assertIsNone(panel.iso_block)
        self.assertEqual(self.asked, [])

    def test_the_ranks_are_a_proposal_that_the_user_confirms_or_corrects(self):
        panel = self.panel()
        self.entered(panel, "polymer", confirmed=True)
        rows = panel.quick_rows()
        self.assertEqual([rows[record][0] for record in sorted(rows)], [str(k) for k in range(1, 11)])  # frequency order
        self.assertEqual([rows[record][1] for record in sorted(rows)], [rft.FIT] * 8 + [rft.HOLDOUT] * 2)
        self.assertNotIn(rft.EXCLUDED, [role for _rank, role in rows.values()])  # the program excludes nothing
        self.assertEqual(rows[1], ("1", rft.FIT))  # the first record is in the estimate
        for part in ("frequency order", "UNVERIFIED hypothesis", "no shape was compared"):
            self.assertIn(part, panel.quick_rank_note.text())
        self.assertTrue(panel.shown(panel.quick_rank_note))
        self.assertFalse(panel.quick_fixed.isChecked())
        self.assertFalse(panel.run_quick())
        self.assertIn("a proposal until you confirm them", panel.quick_message.text())
        panel.set_quick(fixed=True)
        panel.set_quick(ranks={3: 4})  # an edit withdraws the confirmation, and the doubled rank is refused
        self.assertFalse(panel.quick_fixed.isChecked())
        panel.set_quick(fixed=True)
        self.assertFalse(panel.run_quick())
        self.assertIn("rank 4 is assigned to records 3, 4", panel.quick_message.text())
        panel.set_quick(ranks={3: ""})
        self.assertFalse(panel.run_quick())
        self.assertIn("record 3 has no rank", panel.quick_message.text())
        panel.set_quick(ranks={3: 3}, roles={record: rft.HOLDOUT for record in range(3, 9)})
        self.assertFalse(panel.quick_fixed.isChecked())  # a role change withdraws it too
        panel.set_quick(fixed=True)
        self.assertFalse(panel.run_quick())
        self.assertIn("E and nu together need at least three", panel.quick_message.text())
        panel.set_quick(roles={2: rft.EXCLUDED})  # the user's own exclusion: the rank goes with it
        self.assertFalse(panel.quick_rank_fields[2].isEnabled())
        self.assertTrue(panel.quick_rank_fields[1].isEnabled())
        self.assertFalse(panel.busy())
        self.assertIsNone(panel.iso_block)

    # ------------------------------------------------------------------------------------------ results

    def test_two_plates_of_different_size_and_material_are_estimated(self):
        for name in ("polymer", "metal"):
            with self.subTest(plate=name):
                panel = self.panel()
                (length, width, thickness, mass, E, nu), block = self.calculated(panel, name)
                self.assertEqual(self.asked, [])  # the two confirmations of the form, and no further question
                self.assertEqual(block["nu_mode"], sip.NU_ESTIMATED)
                self.assertEqual(block["nu_resolution"]["verdict"], sip.NU_RESOLVED, block["nu_resolution"])
                self.assertAlmostEqual(block["best"]["nu"], nu, places=3)  # the file keeps six digits of a frequency
                self.assertAlmostEqual(block["best"]["E"] / E, 1.0, places=3)
                self.assertEqual(block["presentation"]["verdict"], sip.DIAGNOSTIC_ONLY)  # no shape was compared
                self.assertIn("DIAGNOSTIC ONLY", panel.iso_presentation.text())
                self.assertTrue(panel.iso_card.isVisible() and panel.iso_presentation.isVisible())
                tiles = {caption: (value, note) for caption, value, note in panel.tile_texts(panel.iso_tiles)}
                shown = float(tiles["E (Young's modulus)"][0].split("(")[1].split(" GPa")[0])
                self.assertAlmostEqual(shown / (E / 1000.0), 1.0, places=3)
                self.assertIn("GPa", tiles["E (Young's modulus)"][0])
                self.assertEqual(tiles["nu (Poisson ratio)"][0][:4], f"{nu:.2f}")
                density = mass * 1.0e-3 / (length * width * thickness * 1.0e-9)
                self.assertIn(f"{density:.5g}"[:4], tiles["Density"][0])
                self.assertIn("kg/m", tiles["Density"][0])
                self.assertIn("N m", tiles["D (flexural rigidity)"][0])
                frequencies = panel.table_cells("iso_frequencies")
                self.assertEqual(len(frequencies), 10)
                self.assertEqual(frequencies[0][:3], ["1", rft.FIT, "1"])  # the first record, fitted
                self.assertTrue(all(cells[5] != "—" and cells[6].endswith("%") for cells in frequencies))
                self.assertTrue(panel.iso_frequency_plot_data.startswith(b"\x89PNG"))
                self.assertTrue(panel.table_cells("iso_sensitivity"))  # the existing sensitivity, in its section
                self.assertIn("Quick estimation", block["plate"]["inputs_source"])
                self.assertIn("estimated", panel.quick_state.text())
                panel.set_quick(thickness=thickness * 1.1)  # an edit clears the live result at once
                self.assertIsNone(panel.iso_block)
                self.assertFalse(panel.iso_card.isVisible())

    def test_records_that_do_not_resolve_nu_give_ranges_and_no_number(self):
        panel = self.panel()
        _truth, block = self.calculated(panel, "square")
        self.assertEqual(block["nu_resolution"]["verdict"], sip.NU_NOT_RESOLVED)
        self.assertTrue(block["best"]["lost_branches"])  # the ambiguous branches are kept as the service found them
        values = {row["quantity"]: row for row in block["quantities"]}
        self.assertIsNone(values["nu"]["value"])
        self.assertIsNone(values["E"]["value"])
        self.assertIn(sip.NU_NOT_RESOLVED, panel.iso_presentation.text())
        self.assertIn("DIAGNOSTIC ONLY", panel.iso_presentation.text())
        layout = panel.iso_tiles.layout()
        tiles = {tile.caption.text(): tile for tile in (layout.itemAt(i).widget() for i in range(layout.count()))}
        for caption in ("nu (Poisson ratio)", "E (Young's modulus)"):
            self.assertEqual(tiles[caption].property("state"), rm.WARN)
            self.assertIn(" to ", tiles[caption].value.text())  # a range
            self.assertIn("NOT RESOLVED", tiles[caption].note.text())

    def test_the_quick_and_the_detailed_workflow_give_the_same_result(self):
        panel = self.panel()
        (length, width, thickness, mass, _E, _nu), quick = self.calculated(panel, "polymer")
        quick = plain({key: quick[key] for key in SAVED_KEYS + ("quantities", "assignments", "records", "reference_nu")})
        panel.set_isotropic_view(rm.ISO_VIEW_DETAILED)
        self.assertIsNotNone(panel.iso_block)  # showing the other workflow is not an edit: the result stays
        self.assertTrue(panel.iso_card.isVisible())
        self.assertEqual(panel.reg_fields["length"].text(), f"{length:g}")
        panel.set_plate(length=length, width=width, thickness=thickness, mass=mass, nu12=rm.QUICK_REFERENCE_NU,
                        source="synthetic sheet", categories=dict(zip(rre.INPUT_NAMES, support.CATEGORIES)))
        panel.iso_mode.set_value(sip.NU_ESTIMATED)
        self.assertEqual(panel.degree.text(), str(rm.QUICK_DEGREE))
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run_isotropic(), panel.message.text())
        self.wait(panel)
        detailed = panel.iso_block
        self.assertIsNotNone(detailed, panel.message.text())
        self.assertEqual(self.asked, ["Run one isotropic estimation"])  # the detailed workflow asks as before
        for key, value in quick.items():
            self.assertEqual(plain(detailed[key]), value, key)

    def test_a_result_is_exported_and_opened_again(self):
        panel = self.panel()
        _truth, block = self.calculated(panel, "polymer")
        keys = ("iso_quantities", "iso_minima", "iso_frequencies", "iso_profile", "iso_sensitivity")
        live = [panel.table_cells(key) for key in keys]
        tiles = panel.tile_texts(panel.iso_tiles)
        target = self.folder / "quick.json"
        self.assertTrue(panel.export_isotropic(str(target)))
        self.assertIn("RESEARCH SUMMARY - standalone isotropic plate", target.with_suffix(".txt").read_text(encoding="utf-8"))
        panel.set_quick(roles={8: rft.HOLDOUT})
        self.assertIsNone(panel.iso_block)
        self.assertTrue(panel.open_isotropic_result(str(target)), panel.message.text())
        self.assertEqual([panel.table_cells(key) for key in keys], live)
        self.assertEqual(panel.tile_texts(panel.iso_tiles), tiles)
        self.assertIn("No calculation was run", panel.iso_state.text())
        self.assertFalse(panel.iso_export_button.isEnabled())
        for key in SAVED_KEYS:
            self.assertEqual(plain(panel.iso_block[key]), plain(block[key]), key)
        self.assertTrue(panel.shown(panel.quick_area))  # the form stays, for the next calculation

    def test_the_form_stays_inside_a_900_px_window(self):
        panel = self.panel(900, 680)
        area = self.window.stack.currentWidget()
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(area.horizontalScrollBar().maximum(), 0)
        self.entered(panel, "polymer")
        panel.quick_advanced.expand()
        for _ in range(5):
            self.app.processEvents()
        self.assertTrue(panel.shown(panel.quick_modes) and panel.shown(panel.quick_nu))
        self.assertEqual(area.horizontalScrollBar().maximum(), 0)
        panel.reveal(panel.quick_modes)  # WORKSPACE-UX-02: the records table is on the Frequencies tab; it fits too
        for _ in range(5):
            self.app.processEvents()
        self.assertEqual(area.horizontalScrollBar().maximum(), 0)


if __name__ == "__main__":
    unittest.main()
