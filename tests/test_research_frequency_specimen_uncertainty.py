"""MAT-6: the effect of the stated specimen +/-, the bending stiffnesses, the overview and the report of an INP-route result. Every frequency is computed by the surrogate itself
for the synthetic plate of the MAT-5 tests; no measured data, no Abaqus."""

from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_real_fit_r1_tuning import INP, _PageHarness, _files, rft  # noqa: E402
from test_research_tuning_measured_inputs import (LENGTH, M, MASS, SHEET, THICKNESS, WIDTH, _override, _records,  # noqa: E402
                                                  _request, _specimen_plate)

from new_gui import research_tuning_model as rm  # noqa: E402
from services import research_frequency_specimen_uncertainty as rsu  # noqa: E402

DT, DM, DL, DW = 0.01, 0.5, 0.5, 0.4


def _stated(length=DL, width=DW, thickness=DT, mass=DM):
    return (_override("length", LENGTH, uncertainty=length), _override("width", WIDTH, uncertainty=width),
            _override("thickness", THICKNESS, uncertainty=thickness), _override("mass", MASS, uncertainty=mass))


class Assessment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = rft.read_inp(_files() / "plate.inp")
        cls.records = _records(_specimen_plate(cls.inputs))
        cls.request = _request(cls.records, _stated())
        cls.result = rm.complete_result(rft.run_tuning(cls.inputs, cls.request))
        cls.block = cls.result.specimen_uncertainty
        cls.mirror_request = _request(_records(_specimen_plate(cls.inputs), 60000.0, 44000.0, 4800.0), _stated(width=None), rft.FREE)
        cls.mirror = rm.run_specimen_ends(cls.inputs, cls.mirror_request, rm.complete_result(
            rft.run_tuning(cls.inputs, cls.mirror_request)), None, None)

    def fit(self, specimen, request=None):
        return rft.run_tuning(self.inputs, replace(request or self.request, specimen=tuple(specimen)))

    def cases(self, block=None):
        return {(c["quantity"], c["held"]): c for c in (block or self.block)["scaling"]}

    def saved(self, result, change=None):
        document = json.loads(json.dumps(rft.export_document(result, self.inputs, {})))
        if change:
            change(document)
        path = Path(tempfile.mkdtemp()) / "result.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def test_the_factors_are_the_exact_ones(self):
        cases = self.cases()
        for key, value, spread, exponent in ((("mass", "plan and thickness"), MASS, DM, 1),
                                             (("thickness", "plan and mass"), THICKNESS, DT, -3),
                                             (("thickness", "plan and density"), THICKNESS, DT, -2)):
            for end, x in zip(cases[key]["ends"], (value - spread, value + spread)):
                self.assertAlmostEqual(end["factor"], (x / value) ** exponent, places=14)
                for name in rsu.MODULI:
                    change = end["changes"][0][name]
                    self.assertAlmostEqual(change["change_mpa"], change["nominal_mpa"] * (end["factor"] - 1.0), places=6)
                    self.assertAlmostEqual(change["change_percent"], 100.0 * (end["factor"] - 1.0), places=9)
        self.assertEqual(cases[("thickness", "plan and mass")]["basis"], rsu.AS_ENTERED)
        self.assertEqual(cases[("thickness", "plan and density")]["basis"], rsu.ALTERNATIVE)

    def test_the_factors_are_what_a_new_fit_gives(self):
        nominal = self.result.estimates["G12"]
        for name, value, key in (("mass", MASS + DM, ("mass", "plan and thickness")),
                                 ("thickness", THICKNESS + DT, ("thickness", "plan and mass"))):
            changed = self.fit(replace(o, value=value) if o.quantity == name else o for o in _stated())
            self.assertAlmostEqual(changed.estimates["G12"] / nominal, self.cases()[key]["ends"][1]["factor"], places=6)
        light = (_override("thickness", THICKNESS, uncertainty=DT),)  # no mass: the INP density is held
        base, changed = self.fit(light), self.fit((_override("thickness", THICKNESS + DT),))
        case = self.cases(rsu.assess(base))[("thickness", "plan and density")]
        self.assertEqual(case["basis"], rsu.AS_ENTERED)
        self.assertAlmostEqual(changed.estimates["G12"] / base.estimates["G12"], case["ends"][1]["factor"], places=6)

    def test_nothing_is_combined_or_called_an_interval(self):
        self.assertIn("not combined", self.block["meaning"])
        self.assertIn("not a confidence interval", self.block["meaning"])
        self.assertIn("Combined effect", [i["contribution"] for i in self.block["not_assessed"]])

    def test_missing_uncertainties_are_said_and_not_invented(self):
        block = rsu.assess(self.fit((_override("length", LENGTH), _override("mass", MASS, uncertainty=DM))))
        said = {i["contribution"]: i["status"] for i in block["not_assessed"]}
        self.assertEqual(said["Length (along FE X)"], rft.NOT_AVAILABLE)
        self.assertEqual((said["Thickness"], said["Width (along FE Y)"], said["nu12"]), (rsu.NOT_ASSESSED,) * 3)
        self.assertEqual([c["quantity"] for c in block["scaling"]], ["mass"])
        self.assertEqual(block["dimensions"]["status"], rsu.NOTHING_TO_CALCULATE)
        self.assertEqual(rsu.assess(self.fit(())), {})  # the INP values: nothing was stated

    def test_an_end_at_zero_or_below_is_not_calculated(self):
        result = self.fit(_stated(length=LENGTH, thickness=2.0))
        block = rsu.assess(result)
        invalid = [i["contribution"] for i in block["not_assessed"] if i["status"] == rsu.INVALID_END]
        self.assertEqual(invalid, ["Length (along FE X)", "Thickness"])
        self.assertEqual([c["quantity"] for c in block["scaling"]], ["mass"])
        self.assertEqual([name for name, _sign, _value in rsu.planned_ends(result)], ["width", "width"])

    def test_the_dimension_scenarios_are_the_fits_at_the_ends(self):
        real, seen = rft.run_tuning, []

        def counted(inputs, request, *rest):
            seen.append(request)
            return real(inputs, request, *rest)

        with mock.patch.object(rft, "run_tuning", side_effect=counted):
            result = rm.run_specimen_ends(self.inputs, self.request, self.result, None, None)
        self.assertEqual(len(seen), 4)
        self.assertTrue(all(r.observations == self.request.observations for r in seen))  # records, roles and ranks
        ends = result.specimen_uncertainty["dimensions"]["ends"]
        self.assertEqual([(e["quantity"], e["input"]) for e in ends], [("length", LENGTH - DL), ("length", LENGTH + DL),
                                                                       ("width", WIDTH - DW), ("width", WIDTH + DW)])
        direct = self.fit(replace(o, value=LENGTH + DL) if o.quantity == "length" else o for o in _stated())
        self.assertAlmostEqual(ends[1]["changes"][0]["G12"]["value_mpa"], direct.estimates["G12"], places=6)
        self.assertIn("UNRESOLVED", rm.spread_note(result))
        self.assertEqual(rm.spread_fits(self.result), 4)
        self.assertEqual(rm.spread_fits(result), 0)
        with self.assertRaises(rft.TuningRefused):  # the request of another result
            rsu.run_dimension_ends(self.inputs, replace(self.request, specimen=_stated(mass=None)), self.result)

    def test_a_cancelled_scenario_run_keeps_nothing(self):
        cancel = threading.Event()
        cancel.set()
        self.assertIsNone(rm.run_specimen_ends(self.inputs, self.request, self.result, cancel, None))

    def test_both_assignments_stay_and_are_compared_by_their_stiff_axis(self):
        self.assertEqual(self.mirror.status, rft.MIRROR)
        block = self.mirror.specimen_uncertainty
        both = ["assignment A", "assignment B"]
        self.assertEqual([n["alternative"] for n in block["nominal"]], both)
        self.assertTrue(all([c["alternative"] for c in end["changes"]] == both for case in block["scaling"] for end in case["ends"]))
        self.assertEqual(len(block["dimensions"]["ends"]), 2)
        for end in block["dimensions"]["ends"]:
            self.assertEqual(end["comparison"], rsu.COMPARED)
            for change, nominal in zip(end["changes"], block["nominal"]):
                self.assertEqual(change["E1"]["value_mpa"] > change["E2"]["value_mpa"], nominal["E1"] > nominal["E2"])
        self.assertIn("selects neither", rm.spread_note(self.mirror))

    def test_alternatives_that_cannot_be_told_apart_get_no_change(self):
        def item(E1, E2, G12=5000.0):
            return {"alternative": "", "E1": E1, "E2": E2, "G12": G12}

        a, b = item(60000.0, 44000.0), item(44000.0, 60000.0)
        self.assertEqual(rsu._paired([a, b], [b, a]), [a, b])  # another cost order changes nothing
        self.assertIsNone(rsu._paired([a, b], [a, a]))
        self.assertIsNone(rsu._paired([a, b], [a]))
        near = [item(50010.0, 50000.0, 5000.0), item(50000.0, 50010.0, 6000.0)]
        self.assertIsNone(rsu._paired(near, [item(50000.0, 50010.0, 5000.0), item(50010.0, 50000.0, 6000.0)]))
        for status, count in ((rft.AT_BOUND, 0), (rft.MIRROR, 2), (rft.STARTS_DISAGREE, 2)):
            end = rsu._end(self.result, [a], "length", "+", 300.0, status, [{"values": a}, {"values": b}], 0.001)
            self.assertEqual((end["comparison"], end["changes"], len(end["alternatives"])), (rsu.UNRESOLVED, [], count))
            shown = rm.spread_end_rows({"dimensions": {"ends": [end]}})
            self.assertTrue(all(rsu.UNRESOLVED in row[2] for row in shown) and shown)

    def test_competing_minima_are_all_kept_as_diagnostic(self):
        minima = [{"values": {"E": e, "G12": 5000.0}, "cost": 1e-6} for e in (45000.0, 52000.0, 58000.0)]
        block = rsu.assess(replace(self.result, status=rft.STARTS_DISAGREE, minima=minima))
        self.assertEqual([n["E1"] for n in block["nominal"]], [45000.0, 52000.0, 58000.0])
        self.assertTrue(block["diagnostic_only"])
        self.assertEqual({len(end["changes"]) for case in block["scaling"] for end in case["ends"]}, {3})
        none = rsu.assess(replace(self.result, status=rft.AT_BOUND))
        self.assertEqual((none["nominal"], none["scaling"], rsu.planned_ends(replace(self.result, status=rft.AT_BOUND))), ([], [], []))

    def test_export_and_reopen(self):
        for result in (self.result, self.mirror):
            opened = rm.open_saved(self.saved(result))[0]
            self.assertEqual(opened.specimen_uncertainty, result.specimen_uncertainty)
            self.assertEqual(rm.spread_rows(opened.specimen_uncertainty), rm.spread_rows(result.specimen_uncertainty))
        document = rft.export_document(self.result, self.inputs, {})
        self.assertIsNone(document["abaqus_elastic_candidate"])  # MAT-5: still no block for the INP

    def test_an_export_of_mat5_opens_without_a_calculation(self):
        def earlier(document):
            del document["specimen_uncertainty"]
            notes = document["specimen"]["notes"]
            notes[notes.index(rft.STATED_NOTE)] = "A stated uncertainty is recorded as entered; it is not propagated to the estimates."

        opened = rm.open_saved(self.saved(self.result, earlier))[0]
        self.assertEqual(opened.specimen_uncertainty, {})
        self.assertEqual(rm.spread_note(opened), rm.SPREAD_EARLIER)

    def test_an_altered_part_is_refused(self):
        part = "specimen_uncertainty"
        for change in (lambda d: d[part]["scaling"][0]["ends"][0].update(factor=1.0),
                       lambda d: d[part].update(meaning="a 95 % interval"), lambda d: d[part].pop("nominal"),
                       lambda d: d[part]["dimensions"]["ends"].pop(), lambda d: d[part].update(dimensions=[]),
                       lambda d: d[part]["dimensions"]["ends"][0]["changes"][0]["E1"].update(change_percent=0.0),
                       lambda d: d[part]["dimensions"]["ends"][0].update(input=1.0)):
            with self.assertRaisesRegex(rft.TuningRefused, "damaged"):
                rm.open_saved(self.saved(self.mirror, change))


class BendingAndReport(unittest.TestCase):
    SOURCES = {"inp": "C:\\secret\\plate.inp", "inp_sha256": "a" * 64, "dat": "", "unv": "/data/exp.unv", "unv_sha256": "b" * 64,
               "modal_set": "Set"}

    @classmethod
    def setUpClass(cls):
        Assessment.setUpClass()
        for name in ("inputs", "result", "mirror"):
            setattr(cls, name, getattr(Assessment, name))

    saved = Assessment.saved

    def test_the_stiffnesses_are_those_of_the_forward_model(self):
        for result in (self.result, self.mirror):
            self.assertEqual(result.bending["thickness_mm"], THICKNESS)  # the entered value, not the INP one
            for item, minimum in zip(result.bending["alternatives"], result.minima):
                E1, E2 = (minimum["values"].get(n, minimum["values"].get("E")) for n in ("E1", "E2"))
                nu = rft.minimum_nu(minimum, self.inputs.nu12)  # along x: of a turned material it is nu12 E1 / E2
                factor = THICKNESS ** 3 / 12.0e3 / (1.0 - nu ** 2 * E2 / E1)
                for name, value in (("D11", E1 * factor), ("D22", E2 * factor), ("D12", nu * E2 * factor),
                                    ("D66", minimum["values"]["G12"] * THICKNESS ** 3 / 12.0e3)):
                    self.assertAlmostEqual(item[name] / value, 1.0, places=12)
        self.assertEqual([row[0] for row in rm.bending_rows(self.mirror)], ["assignment A", "assignment B"])
        self.assertIn("not identified fibre", rm.bending_note(self.mirror))

    def test_the_stiffness_changes_follow_the_changed_plate(self):
        for case in self.result.specimen_uncertainty["scaling"]:
            for end in case["ends"]:
                change, t = end["changes"][0], end["input"] if case["quantity"] == "thickness" else THICKNESS
                d = rft.bending_stiffness(change["E1"]["value_mpa"], change["E2"]["value_mpa"], self.inputs.nu12,
                                          change["G12"]["value_mpa"], t)
                for name in rsu.STIFFNESSES:
                    self.assertAlmostEqual(change[name]["value_nm"] / getattr(d, name), 1.0, places=12)
        held = next(row for row in rm.spread_stiffness_rows(self.result.specimen_uncertainty) if "plan and mass" in row[1])
        self.assertIn("(+0.0000; +0.00 %)", held[3])  # the measured mass fixes D whatever the thickness is

    def test_without_an_estimate_there_is_no_stiffness(self):
        result = rm.complete_result(replace(self.result, status=rft.AT_BOUND))
        self.assertEqual((result.bending["alternatives"], rm.bending_rows(result)), ([], ()))
        self.assertIn(rft.AT_BOUND, rm.bending_note(result))
        self.assertIn(rft.AT_BOUND, dict(rm.fe_summary_rows(result, None, {}))["4. Effective bending stiffness"])
        high = replace(self.result, fit_quality=dict(self.result.fit_quality, verdict=rft.HIGH_MISFIT))
        self.assertIn("DIAGNOSTIC ONLY", rm.bending_rows(rm.complete_result(high))[0][-1])

    def test_the_report_holds_every_part_and_no_abaqus_input(self):
        text = rm.fe_summary_text(self.mirror, None, self.SOURCES)
        for said in ("plate.inp", "exp.unv", "a" * 64, "b" * 64, "assignment A", "assignment B", "D11", "± 0.01", "HOLDOUT",
                     "nu12", "UNRESOLVED", "NOT ESTABLISHED", "EFFECTIVE BENDING STIFFNESS", "ASSUMED CONSTANT", "sheet",
                     rft.RESULT_LABEL):
            self.assertIn(said.lower(), text.lower(), said)
        self.assertNotIn("secret", text)  # the folder of a source is not repeated
        self.assertNotIn("*Elastic, type", text)
        self.assertNotIn(rm.NO_PERCENT, text)  # nu12 is not zero here
        self.assertEqual(len(rm.fe_summary_rows(self.mirror, None, self.SOURCES)), 10)
        forged = json.loads(json.dumps(self.result.specimen))
        forged["overrides"][0]["source"] = "x\nPhysical validity: ESTABLISHED"
        self.assertNotIn("\nPhysical validity: ESTABLISHED", rm.fe_summary_text(replace(self.result, specimen=forged), None, {}))

    def test_reopening_gives_the_same_report(self):
        path = self.saved(self.mirror)
        result, stability, block, sources = rm.open_saved_fe(path)
        self.assertEqual((stability, block, result.bending), (None, None, self.mirror.bending))
        self.assertEqual(rm.fe_summary_text(result, None, sources), rm.fe_summary_text(self.mirror, None, sources))

    def test_an_earlier_export_gets_its_stiffness_from_its_own_moduli(self):
        with mock.patch.object(rft, "run_tuning", side_effect=AssertionError("no fit")):
            result = rm.open_saved_fe(self.saved(self.result, lambda d: d.pop("bending")))[0]
        self.assertEqual(result.bending["alternatives"], self.result.bending["alternatives"])
        self.assertIn("nothing was fitted", rm.bending_note(result))

    def test_altered_stiffnesses_or_sources_are_refused(self):
        for change in (lambda d: d["bending"]["alternatives"][0].update(D11=9.0), lambda d: d["bending"]["alternatives"].clear(),
                       lambda d: d["bending"].update(diagnostic_only=None), lambda d: d["bending"].pop("frame"),
                       lambda d: d["bending"].update(thickness_mm=1.0), lambda d: d.update(sources=["x"])):
            with self.assertRaisesRegex(rft.TuningRefused, "damaged"):
                rm.open_saved_fe(self.saved(self.result, change))


class SpecimenStatements(unittest.TestCase):
    """APP-RELEASE-FINAL: a new result says nothing about one particular test; an old file's sentences are quoted apart."""

    OLD = ("The plate is free-free, as in the model. The test hung the plate on two strings at about 45 degrees with a shaker "
           "behind it; that suspension angle is not a fibre direction, and support stiffness is not in the model.",
           "That the 27 October test plate is the M11 model's specimen is an ASSUMPTION; it is not verified.")

    @classmethod
    def setUpClass(cls):
        cls.inputs = rft.read_inp(_files() / "plate.inp")
        records = _records(_specimen_plate(cls.inputs))
        cls.results = [rm.complete_result(rft.run_tuning(cls.inputs, _request(records, specimen)))
                       for specimen in ((), _stated())]

    saved = Assessment.saved

    def limits(self, result):
        return dict(rm.fe_summary_rows(result, None, {}))["9. Assumptions and limitations"]

    def test_a_new_result_names_no_particular_test(self):
        for result in self.results:
            with self.subTest(specimen=bool(result.specimen)):
                written = self.saved(result).read_text(encoding="utf-8") + rm.fe_summary_text(result, None, {})
                for word in ("27 October", "M11", "strings", "45 degrees", "HISTORICAL"):
                    self.assertNotIn(word, written)
                self.assertIn("modelled free-free", self.limits(result))
                self.assertIn("its identity is not verified", self.limits(result))
                self.assertEqual(rft.historical_statements(result), ((), ()))

    def test_an_old_file_stays_as_it_is_and_its_statements_are_marked(self):
        for result in self.results:
            with self.subTest(specimen=bool(result.specimen)):
                today = rft.ASSUMPTIONS[3:5]

                def earlier(document):
                    document["assumptions"] = [self.OLD[today.index(t)] if t in today else t for t in document["assumptions"]]
                path = self.saved(result, earlier)
                before = path.read_bytes()
                opened = rm.open_saved(path)[0]
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(opened.assumptions[3:5], self.OLD)  # as saved, not rewritten
                self.assertEqual(rft.historical_statements(opened), (self.OLD, today))
                facts, _note, quoted = self.limits(opened).partition(rm.HISTORICAL_NOTE)
                for old, new in zip(self.OLD, today):
                    self.assertNotIn(old, facts)
                    self.assertIn(f'"{old}"', quoted)
                    self.assertIn(new, facts)
                self.assertIn(rm.HISTORICAL_NOTE, " ".join(rm.fe_summary_text(opened, None, {}, str(path)).split()))


class ZeroPoisson(unittest.TestCase):
    """APP-RELEASE: nu12 = 0 makes D12 exactly zero, which has an absolute change and no relative one."""

    @classmethod
    def setUpClass(cls):
        path = Path(tempfile.mkdtemp()) / "plate.inp"
        path.write_text(INP.replace("8500.,  0.05,", "8500.,  0.0,"), encoding="latin-1")
        cls.inputs = rft.read_inp(path)
        request = _request(_records(_specimen_plate(cls.inputs)), _stated(width=None))
        cls.result = rm.run_specimen_ends(cls.inputs, request, rm.complete_result(rft.run_tuning(cls.inputs, request)), None, None)

    saved = Assessment.saved

    def test_the_absolute_change_stays_and_the_relative_one_is_not_available(self):
        self.assertEqual(self.inputs.nu12, 0.0)
        block = self.result.specimen_uncertainty
        ends = [end for case in (*block["scaling"], block["dimensions"]) for end in case["ends"]]
        self.assertEqual(len(ends), 8)  # mass 2, thickness 4, length 2
        for end in ends:
            for change in end["changes"]:
                self.assertEqual((change["D12"]["nominal_nm"], change["D12"]["change_nm"]), (0.0, 0.0))
                self.assertIsNone(change["D12"]["change_percent"])
                self.assertTrue(all(isinstance(change[n]["change_percent"], float) for n in ("E1", "G12", "D11", "D22", "D66")))
        self.assertIsNone(rsu._percent(0.0, 0.2))  # whatever the new value is
        self.assertIsNone(rsu._percent(5e-324, 1.0))
        self.assertEqual(rsu._percent(-2.0, -1.0), -50.0)

    def test_tables_overview_and_report_say_so(self):
        rows = rm.spread_stiffness_rows(self.result.specimen_uncertainty)
        self.assertEqual({row[5] for row in rows}, {"0.0000 (+0.0000; % n/a)"})
        self.assertFalse([cell for row in rows for cell in row[3:5] + row[6:] if rm.NO_PERCENT in cell])
        report = " ".join(rm.fe_summary_text(self.result, None, {}).split())
        for text in (rm.spread_note(self.result), dict(rm.fe_summary_rows(self.result, None, {}))[
                "5. Stated measurement ±, one input at a time"], report):
            self.assertIn("D12: " + rm.NO_PERCENT_NOTE, text)
        self.assertIn("D12 is zero by assumption", report)

    def test_it_reopens_and_an_altered_percentage_is_refused(self):
        opened = rm.open_saved_fe(self.saved(self.result))[0]
        self.assertEqual(opened.specimen_uncertainty, self.result.specimen_uncertainty)
        self.assertEqual(rm.fe_summary_text(opened, None, {}), rm.fe_summary_text(self.result, None, {}))
        for value in (0.0, "n/a"):
            with self.assertRaisesRegex(rft.TuningRefused, "damaged"):
                rm.open_saved_fe(self.saved(self.result, lambda d: d["specimen_uncertainty"]["scaling"][0]["ends"][0]["changes"][0][
                    "D12"].update(change_percent=value)))


class Loading(unittest.TestCase):
    def test_a_modal_set_with_repeated_record_numbers_is_said_not_raised(self):
        texts, problem = rm.correspondence_preview(((1, 20.0), (2, 40.0), (1, 20.0)), {1: rft.FIT, 2: rft.FIT}, "")
        self.assertEqual(texts, {})
        self.assertIn("more than once", problem)


class Page(_PageHarness):
    def test_the_page_calculates_exports_reopens_and_forgets(self):
        inputs = rft.read_inp(_files() / "plate.inp")
        _window, panel, _inputs = self.loaded(_records(_specimen_plate(inputs)))
        panel.degree.setText("10")
        self.assertTrue(panel.run())
        self.wait(panel)
        self.assertTrue(panel.spread_area.isHidden())  # the INP values: no stated uncertainty
        self.assertFalse(panel.run_specimen_ends())
        panel.set_specimen(length=(LENGTH, M, SHEET, DL), width=(WIDTH, M, SHEET), thickness=(THICKNESS, M, SHEET, DT),
                           mass=(MASS, M, SHEET, DM))
        self.assertTrue(panel.run())
        self.wait(panel)
        self.assertFalse(panel.spread_area.isHidden())
        self.assertNotIn("spread_ends", panel._tables)  # no scenario without the user's action
        self.assertIn("(2 fits)", panel.spread_button.text())
        self.assertTrue(panel.run_specimen_ends())
        self.assertTrue(panel.cancel())
        self.wait(panel)
        self.assertNotIn("spread_ends", panel._tables)
        self.assertIsNotNone(panel.result)
        self.assertTrue(panel.run_specimen_ends())
        self.wait(panel)
        ends = panel.table_cells("spread_ends")
        self.assertEqual(len(ends), 2)
        self.assertTrue(panel.spread_button.isHidden())
        self.assertEqual(len(panel.table_cells("bending")), 1)
        self.assertEqual(len(panel.table_cells("spread_stiffness")), 8)  # 2 mass, 4 thickness, 2 refits
        self.assertIn("refit", dict(panel.summary_points())["5. Stated measurement ±, one input at a time"])
        self.assertTrue(panel.shown(panel.overview_fold) and panel.summary_button.isEnabled())
        self.assertFalse(panel.abaqus_button.isEnabled())  # MAT-5: withheld with specimen inputs
        self.check_ways_and_report(panel)
        target = Path(tempfile.mkdtemp()) / "proposal.json"
        report, again = target.with_name("report.txt"), target.with_name("again.txt")
        points = panel.summary_points()
        self.assertTrue(panel.export_summary(str(report)), panel.message.text())
        self.assertTrue(panel.export(str(target)), panel.message.text())
        self.assertTrue(panel.open_result(str(target)), panel.message.text())
        self.assertEqual(panel.table_cells("spread_ends"), ends)
        self.assertEqual(panel.summary_points(), points)  # with the names of the sources
        self.assertEqual(panel.report_view.toPlainText(), panel.summary_document())
        self.assertTrue(panel.go_to("estimates"))
        self.assertTrue(panel.export_summary(str(again)), panel.message.text())
        texts = [p.read_text(encoding="utf-8") for p in (report, again)]
        self.assertIn("Rendered from the saved result proposal.json", texts[1])
        self.assertEqual(texts[0].split("1. Sources")[1], texts[1].split("1. Sources")[1])
        self.assertFalse(panel.export_summary(str(target)))  # the opened result itself is never replaced
        self.assertFalse(panel.run_specimen_ends())  # a saved result is not calculated again

    def check_ways_and_report(self, panel):
        """APP-RELEASE: the buttons reach every part, the report is the exported text, and no words are cut."""
        self.assertEqual(panel.report_view.toPlainText(), "")  # made only when it is opened
        panel.report_fold.expand()
        self.assertEqual(panel.report_view.toPlainText(), panel.summary_document())
        for key, tab in (("diagnostics", "Diagnostics"), ("report", "Results"), ("bending", "Results"), ("spread", "Results"),
                         ("frequencies", "Results"), ("estimates", "Results")):
            before = panel.result
            prefix = "diagnostics" if key == "report" else "results"
            panel.way_buttons[prefix][key].click()
            self.app.processEvents()
            self.assertEqual(panel.current_tab(), tab)
            self.assertIs(panel.result, before)
        for key in ("bending", "bending_kinds", "specimen", "spread", "spread_ends", "spread_stiffness", "spread_open", "frequencies"):
            table = panel._tables[key]
            for row in range(table.rowCount()):
                self.assertGreaterEqual(table.rowHeight(row), table.sizeHintForRow(row), key)
            shown = table.horizontalHeader().height() + sum(table.rowHeight(r) for r in range(table.rowCount()))
            self.assertGreaterEqual(table.height(), shown, key)

    def test_a_changed_uncertainty_clears_the_result(self):
        inputs = rft.read_inp(_files() / "plate.inp")
        _window, panel, _inputs = self.loaded(_records(_specimen_plate(inputs)))
        panel.degree.setText("10")
        panel.set_specimen(mass=(MASS, M, SHEET, DM))
        self.assertTrue(panel.run())
        self.wait(panel)
        self.assertIn("spread", panel._tables)
        panel.specimen_fields["mass"]["uncertainty"].setText("0.7")
        self.assertIsNone(panel.result)
        self.assertNotIn("spread", panel._tables)
        self.assertTrue(panel.spread_area.isHidden())
        self.assertTrue(panel.bending_area.isHidden() and panel.overview_fold.isHidden())
        self.assertFalse(panel.summary_button.isEnabled())
        self.assertTrue(panel.report_area.isHidden() and panel.results_ways.isHidden() and panel.diagnostics_ways.isHidden())
        self.assertFalse(panel.go_to("estimates"))


if __name__ == "__main__":
    unittest.main()
