"""MAT-5: specimen inputs (length, width, thickness, mass) in place of the INP values in Research Tuning. Every frequency
here is computed by the surrogate itself for a synthetic plate; no measured data, no Abaqus."""

from __future__ import annotations

from dataclasses import asdict, replace
import hashlib
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_real_fit_r1_tuning import _PageHarness, _files, rft  # noqa: E402

from new_gui import research_tuning_model as rm  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_stability as rfs  # noqa: E402

M, D = rft.MEASURED, rft.DECLARED_ASSUMPTION
SHEET = "synthetic measurement sheet"
# The synthetic specimen: another thickness, plan and mass than the INP (0.875 mm, 301 x 300 mm, 118.36 g)
LENGTH, WIDTH, THICKNESS, MASS = 298.0, 297.0, 0.93, 121.0
E_TRUE, G_TRUE = 47000.0, 5600.0


def _override(name, value, category=M, source=SHEET, uncertainty=None):
    return rft.SpecimenOverride(name, value, category, source, uncertainty)


def _full():
    return (_override("length", LENGTH), _override("width", WIDTH), _override("thickness", THICKNESS, uncertainty=0.01),
            _override("mass", MASS))


def _specimen_plate(inputs):
    """The synthetic specimen, built here without the code under test."""
    density = MASS * 1e-6 / (LENGTH * WIDTH * THICKNESS)
    return replace(inputs, a_mm=LENGTH, b_mm=WIDTH, thickness_mm=THICKNESS, density_t_mm3=density)


def _records(inputs, E1=E_TRUE, E2=E_TRUE, G12=G_TRUE, count=9, degree=10):
    spectrum = rft.Surrogate(inputs, degree, 16).frequencies(E1, E2, G12)
    return [(k + 1, float(spectrum[k])) for k in range(count)]


def _request(records, specimen=(), form=rft.TIED):
    return rft.TuningRequest(rft.observations_by_rank(records, holdout=(8, 9)), form, degree=10, specimen=tuple(specimen))


class Values(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = rft.read_inp(_files() / "plate.inp")

    def test_without_an_override_the_inp_values_are_used(self):
        self.assertIs(rft.specimen_inputs(self.inputs, ()), self.inputs)
        self.assertEqual(rft.specimen_record(self.inputs, ()), {})
        self.assertEqual(rm.specimen_rows({}), ())

    def test_the_density_follows_from_the_mass_and_the_dimensions_in_the_right_units(self):
        plate = (_override("length", 200.0), _override("width", 100.0), _override("thickness", 2.0), _override("mass", 60.0))
        used = rft.specimen_inputs(self.inputs, plate)  # 60 g in 40 cm3: 1500 kg/m3
        self.assertAlmostEqual(used.density_t_mm3 / 1.5e-9, 1.0, places=12)
        self.assertAlmostEqual(used.mass_g, 60.0, places=10)
        self.assertAlmostEqual(used.geometry().surface_mass_kg_m2, 3.0, places=10)
        record = rft.specimen_record(self.inputs, plate)
        self.assertAlmostEqual(record["used_values"]["surface_mass_kg_m2"], 3.0, places=10)
        self.assertEqual(record["origin"]["density_t_mm3"], rft.DERIVED_MEASURED)
        self.assertEqual((used.E1, used.nu12, used.G12), (self.inputs.E1, self.inputs.nu12, self.inputs.G12))

    def test_without_a_mass_the_inp_density_is_held_and_said(self):
        record = rft.specimen_record(self.inputs, (_override("thickness", 0.9),))
        self.assertEqual(record["used_values"]["density_t_mm3"], self.inputs.density_t_mm3)
        self.assertEqual((record["origin"]["density_t_mm3"], record["origin"]["a_mm"], record["origin"]["thickness_mm"]),
                         (rft.FROM_INP, rft.FROM_INP, M))
        self.assertNotIn(record["origin"]["mass_g"], (M, rft.FROM_INP))  # it follows from both, and is no measured mass
        self.assertIn("not a measured mass", " ".join(record["notes"]))

    def test_a_density_from_mixed_values_is_never_called_measured(self):
        record = rft.specimen_record(self.inputs, (_override("mass", MASS),))
        self.assertEqual(record["origin"]["density_t_mm3"], rft.DERIVED_MIXED)
        self.assertIn("Incomplete specimen data", " ".join(record["notes"]))
        self.assertAlmostEqual(record["used_values"]["mass_g"], MASS, places=9)
        declared = rft.specimen_record(self.inputs, _full()[:3] + (_override("mass", MASS, D),))
        self.assertEqual((declared["origin"]["mass_g"], declared["origin"]["density_t_mm3"]), (D, rft.DERIVED_MIXED))

    def test_a_missing_uncertainty_is_not_available_and_a_stated_one_is_kept(self):
        record = rft.specimen_record(self.inputs, _full())
        stated = {o["quantity"]: (o["uncertainty"], o["uncertainty_status"]) for o in record["overrides"]}
        self.assertEqual(stated["length"], (None, "NOT_AVAILABLE"))
        self.assertEqual(stated["thickness"], (0.01, "STATED_BY_THE_USER"))
        self.assertIn("not propagated", " ".join(record["notes"]))

    def test_invalid_or_unsourced_values_are_refused(self):
        for bad in (_override("thickness", 0.0), _override("thickness", -1.0), _override("mass", math.nan),
                    _override("mass", math.inf), _override("mass", True), _override("density", 1.5e-9),
                    _override("length", 300.0, ""), _override("length", 300.0, "IMPORTED FROM THE FE MODEL"),
                    _override("length", 300.0, M, "  "), _override("length", 300.0, uncertainty=0.0)):
            with self.subTest(bad=bad), self.assertRaises(rft.TuningRefused):
                rft.specimen_inputs(self.inputs, (bad,))
        with self.assertRaisesRegex(rft.TuningRefused, "more than once"):
            rft.specimen_inputs(self.inputs, (_override("mass", 1.0), _override("mass", 2.0)))
        with mock.patch.object(rft, "solve_ritz", side_effect=AssertionError("nothing may be solved")):
            with self.assertRaises(rft.TuningRefused):
                rft.run_tuning(self.inputs, _request([(k, 20.0 * k) for k in range(1, 10)], (_override("mass", -5.0),)))

    def test_the_categories_are_those_of_the_plate_routes(self):
        self.assertEqual((rft.MEASURED, rft.DECLARED_ASSUMPTION), (rre.MEASURED, rre.DECLARED))

    def test_the_form_refuses_a_partly_filled_line_and_completes_nothing(self):
        empty = ("", "", "", "")
        self.assertEqual(rm.parse_specimen({"length": empty}), ())
        self.assertEqual(rm.parse_specimen({"thickness": ("0,93", M, SHEET, "")}), (_override("thickness", 0.93),))
        for line, said in ((("", M, SHEET, ""), "not entered"), (("abc", M, SHEET, ""), "not a number"),
                           (("0.9", "", SHEET, ""), "measured or a declared"), (("0.9", M, "", ""), "comes from"),
                           (("0.9", M, SHEET, "x"), "uncertainty"), (("", "", "", "0.1"), "not entered")):
            with self.subTest(line=line), self.assertRaisesRegex(rft.TuningRefused, said):
                rm.parse_specimen({"thickness": line})


def as_read(inputs) -> dict:
    """The INP values as a result holds them: a uniform plate is written as it always was, without a thickness field."""
    values = asdict(inputs)
    assert values.pop("thickness_shape") is None
    return values


class Fit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = _files() / "plate.inp"
        cls.before = hashlib.sha256(cls.path.read_bytes()).hexdigest()
        cls.inputs = rft.read_inp(cls.path)
        cls.records = _records(_specimen_plate(cls.inputs))
        cls.elastic = tuple((k + 7, hz) for k, (_r, hz) in enumerate(_records(cls.inputs, 56000.0, 56000.0, 5000.0)))
        cls.default = rft.run_tuning(cls.inputs, _request(cls.records), cls.elastic)
        cls.request = _request(cls.records, _full())
        cls.result = rft.run_tuning(cls.inputs, cls.request, cls.elastic)

    def saved(self, result, **changes):
        document = json.loads(json.dumps(rft.export_document(result, self.inputs, {"inp": str(self.path)})))
        document.update(changes)
        path = Path(tempfile.mkdtemp()) / "result.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def test_the_measured_values_reach_the_forward_model(self):
        self.assertEqual(self.result.status, rft.SUPPORTED, self.result.reasons)
        self.assertAlmostEqual(self.result.estimates["E (E1 = E2)"] / E_TRUE, 1.0, places=5)
        self.assertAlmostEqual(self.result.estimates["G12"] / G_TRUE, 1.0, places=5)
        self.assertGreater(abs(self.default.estimates["E (E1 = E2)"] / E_TRUE - 1.0), 0.05)  # what the INP values carry

    def test_the_default_result_is_the_one_of_a_request_without_the_field(self):
        self.assertEqual(self.default.specimen, {})
        self.assertEqual(self.default.assumptions, rft.ASSUMPTIONS)
        self.assertEqual(self.default.inputs, as_read(self.inputs))
        self.assertIsNotNone(rft.export_document(self.default, self.inputs, {})["abaqus_elastic_candidate"])
        self.assertIs(rm.frequency_headers(self.default), rm.FREQUENCY_HEADERS)
        self.assertIn("ASSUMED (INP), FIXED", [q["category"] for q in self.default.quantities])
        self.assertNotIn("Specimen", " ".join(self.default.warnings))

    def test_inp_entered_and_derived_values_stay_apart(self):
        self.assertEqual(self.result.inputs, as_read(self.inputs))  # the INP as read
        rows = {row[0]: row for row in rm.specimen_rows(self.result.specimen)}
        self.assertEqual(rows["Thickness"][1:5], ("0.875 mm", "0.93 mm", "0.93 mm", M))
        self.assertEqual(rows["Density"][2], "not entered")
        self.assertEqual(rows["Density"][4], rft.DERIVED_MEASURED)
        self.assertIn("NOT_AVAILABLE", rows["Mass"][5])
        self.assertIn(SHEET, rows["Mass"][5])
        table = {q["quantity"].split(" ")[0]: q for q in self.result.quantities}
        self.assertEqual(table["Thickness"]["category"], M + ", FIXED")
        self.assertIn("INP: 0.875", table["Thickness"]["source"])
        self.assertEqual(table["nu12"]["category"], "ASSUMED (INP), FIXED, NOT IDENTIFIED")

    def test_the_surrogate_check_against_abaqus_keeps_the_inp_plate(self):
        self.assertEqual(self.result.surrogate, self.default.surrogate)

    def test_no_elastic_block_is_written_for_an_inp_of_other_thickness_and_density(self):
        document = rft.export_document(self.result, self.inputs, {})
        self.assertIsNone(document["abaqus_elastic_candidate"])
        self.assertEqual(document["abaqus_elastic_candidate_withheld"], rft.SPECIMEN_BLOCK_WITHHELD)
        sources = rm.Sources(self.inputs, None, (), (), "", "e.unv", "0" * 64, "Set", tuple(self.records))
        self.assertEqual(rm.abaqus_export_unavailable(self.default, sources), "")
        self.assertIn("ithheld", rm.abaqus_export_unavailable(self.result, sources))
        self.assertIn("no *Elastic block", rm.candidate_note(self.result))

    def test_export_and_reopen_keep_values_and_sources(self):
        result, stability = rm.open_saved(self.saved(self.result))
        self.assertIsNone(stability)
        self.assertEqual(result.specimen, self.result.specimen)
        self.assertEqual([o["source"] for o in result.specimen["overrides"]], [SHEET] * 4)
        self.assertEqual(rm.specimen_rows(result.specimen), rm.specimen_rows(self.result.specimen))
        self.assertEqual(rm.frequency_headers(result)[4], rm.SPECIMEN_FREQUENCY_HEADER)

    def test_an_export_of_an_earlier_version_opens_as_an_inp_result(self):
        path = self.saved(self.default)
        document = json.loads(path.read_text(encoding="utf-8"))
        del document["specimen"]
        path.write_text(json.dumps(document), encoding="utf-8")
        self.assertEqual(rm.open_saved(path)[0].specimen, {})

    def test_an_altered_specimen_part_is_refused(self):
        def altered(change):
            part = json.loads(json.dumps(self.result.specimen))
            change(part)
            return part

        for change in (lambda p: p["used_values"].update(thickness_mm=0.875), lambda p: p["origin"].update(mass_g=rft.FROM_INP),
                       lambda p: p["overrides"][0].update(source=""), lambda p: p["overrides"].clear(),
                       lambda p: p.pop("origin"), lambda p: p["inp_values"].update(mass_g=1.0)):
            with self.subTest(change=change), self.assertRaisesRegex(rft.TuningRefused, "damaged|cannot be used"):
                rm.open_saved(self.saved(self.result, specimen=altered(change)))

    def test_both_axis_assignments_stay_and_none_is_chosen(self):
        plate = _specimen_plate(self.inputs)
        result = rft.run_tuning(self.inputs, _request(_records(plate, 60000.0, 44000.0, 4800.0), _full(), rft.FREE))
        self.assertEqual(result.status, rft.MIRROR, result.reasons)
        self.assertEqual([a["assignment"] for a in result.axis_assignments], ["assignment A", "assignment B"])
        self.assertIsNone(result.candidate)
        self.assertAlmostEqual(result.estimates["E_stiff"] / 60000.0, 1.0, places=2)
        self.assertEqual(len(rm.axis_rows(rm.open_saved(self.saved(result))[0])), 2)

    def test_the_stability_check_names_the_values_it_used(self):
        used = rft.specimen_inputs(self.inputs, self.request.specimen)
        raw = rfs.run_stability(used, self.request, self.result)
        named = rm.specimen_stability(raw, self.result)
        fixed = named["fixed_inputs"]
        self.assertEqual((fixed["inp_values"]["thickness_mm"], fixed["used_values"]["thickness_mm"]), (0.875, THICKNESS))
        self.assertNotIn("INP", fixed["relation"])
        self.assertNotIn("fixed at the INP values", " ".join(named["assessment"]["parameter_accuracy"]["reasons"]))
        self.assertIn(M, " ".join(named["assessment"]["parameter_accuracy"]["reasons"]))
        self.assertEqual(raw["fixed_inputs"]["inp_values"]["thickness_mm"], THICKNESS)  # the service's own part is not edited
        self.assertIs(rm.specimen_stability(raw, self.default), raw)

    def test_the_inp_file_is_not_changed(self):
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), self.before)


class Page(_PageHarness):
    def page(self):
        inputs = rft.read_inp(_files() / "plate.inp")
        window, panel, _inputs = self.loaded(_records(_specimen_plate(inputs)))
        panel.degree.setText("10")
        return window, panel

    def enter(self, panel):
        panel.set_specimen(length=(LENGTH, M, SHEET), width=(WIDTH, M, SHEET), thickness=(THICKNESS, M, SHEET, "0.01"),
                           mass=(MASS, M, SHEET))

    def test_entries_are_used_shown_exported_and_reopened(self):
        _window, panel = self.page()
        self.assertEqual(panel.build_request().specimen, ())
        self.assertEqual(panel.inp_fixed_note.text(), rm.SPECIMEN_INP_NOTE)
        self.enter(panel)
        entered = {row[0]: row for row in panel.table_cells("specimen_entered")}
        self.assertEqual(entered["Thickness"][1:4], ["0.875 mm", "0.93 mm", "0.93 mm"])
        self.assertIn("in place of the INP values", panel.inp_fixed_note.text())
        self.assertTrue(panel.run(), panel.message.text())
        self.assertFalse(panel.specimen_fold.body.isEnabled())  # nothing changes under a running fit
        self.wait(panel)
        self.assertAlmostEqual(panel.result.estimates["E (E1 = E2)"] / E_TRUE, 1.0, places=4)
        shown = panel.table_cells("specimen")
        self.assertEqual(shown, [list(row) for row in rm.specimen_rows(panel.result.specimen)])
        self.assertFalse(panel.specimen_title.isHidden())
        self.assertFalse(panel.abaqus_button.isEnabled())
        target = Path(tempfile.mkdtemp()) / "proposal.json"
        self.assertTrue(panel.export(str(target)))
        self.assertTrue(panel.open_result(str(target)), panel.message.text())
        self.assertEqual(panel.table_cells("specimen"), shown)

    def test_a_changed_entry_clears_the_result(self):
        _window, panel = self.page()
        self.assertTrue(panel.run())
        self.wait(panel)
        self.assertNotIn("specimen", panel._tables)
        self.assertTrue(panel.specimen_title.isHidden())
        panel.specimen_fields["thickness"]["value"].setText("0.9")  # not complete yet: the old result is already stale
        self.assertIsNone(panel.result)
        self.assertEqual(panel.state.text(), rm.STALE_TEXT)
        self.assertFalse(panel.run())
        self.assertIn("comes from", panel.message.text())
        self.enter(panel)
        self.assertTrue(panel.run())
        self.wait(panel)
        self.assertIsNotNone(panel.result)
        panel.specimen_fields["mass"]["source"].setText("another sheet")  # the provenance is part of the result
        self.assertIsNone(panel.result)
        panel.clear_specimen()
        self.assertEqual(panel.build_request().specimen, ())
        self.assertNotIn("specimen_entered", panel._tables)

    def test_entries_do_not_pass_to_another_plate(self):
        _window, panel = self.page()
        self.enter(panel)
        sources = panel.sources
        with mock.patch.object(rm, "read_sources", return_value=sources):
            panel.choose_file("unv", panel.paths["unv"])  # the same file again
            self.wait(panel)
            self.assertEqual(len(panel.build_request().specimen), 4)
            panel.choose_file("unv", "other.unv")
            self.wait(panel)
        self.assertEqual(panel.build_request().specimen, ())
        self.assertEqual(panel.specimen_message.text(), rm.SPECIMEN_CLEARED)


if __name__ == "__main__":
    unittest.main()
