"""MATERIAL-ESTIMATION-NU-GUI-01: the estimated-nu12 form of the orthotropic plate on the Material Estimation page.

The form runs the research service ``orthotropic_nu_profile`` unchanged, in the page's worker, and shows its block: the
bending stiffnesses first, E1 = E2, G12 and nu12 only when nu12 is resolved, diagnostic ranges apart from conditional
statistical intervals, rejected candidates apart from minima. A saved result is the service's strict document with the
identity of the experimental file; it is reopened without any solve. The two fixed-nu12 forms keep working, and a refused
fixed-nu12 fit lists its numerical candidates as diagnostics only.

Synthetic data only; no Abaqus; coarse grids (a test seam of the page model) so that the module stays short.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from plate_forward_support import AbaqusForbiddenMixin  # noqa: E402
from services import orthotropic_nu_profile as onp  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
import test_plate_direct_shape_review as support  # noqa: E402

E_TRUE, G_TRUE, NU_TRUE = 50000.0, 4000.0, 0.3
COARSE = {"nu_step": 0.1, "ln_ratio_step": 0.2, "tracking_check": False}
DEGREE = 10
SHA = "0123456789abcdef" * 4


def synthetic_plate(nu=NU_TRUE) -> rre.Plate:
    return support.plate_of(300.0, 200.0, (1000.0, 1000.0, 100.0), nu12=nu, mass_g=180.0)


def spectrum(count=12) -> list:
    plate = synthetic_plate()
    _ids, xy = support.grid(plate)
    hz, _shapes = support.ritz_at(plate, xy, (E_TRUE, E_TRUE, G_TRUE), count=count)
    return [float(f) for f in hz]


def observations(hz, fit: int, holdout: int) -> tuple:
    return tuple(rft.Observation(k, hz[k - 1], rft.FIT if k <= fit else rft.HOLDOUT, k)
                 for k in range(1, fit + holdout + 1))


def source_of(obs) -> dict:
    return {"experimental_file": "plate.unv", "experimental_path": "D:/synthetic/plate.unv", "experimental_sha256": SHA,
            "experimental_size": 1234, "modal_set_title": "synthetic set", "other_fitted_sets": [],
            "records": [[o.record, o.hz] for o in obs]}


def run_block(obs, **options) -> dict:
    from new_gui import research_tuning_model as rm

    plate = rm.nu_plate({"length": "300", "width": "200", "thickness": "2", "mass": "180", "source": "synthetic sheet"},
                        dict(zip(rre.INPUT_NAMES, support.CATEGORIES)), {})[0]
    references = {"reference_nu": 0.3, "reference_ratio": 0.1, "frequency_sd_ln": options.pop("sd", None)}
    degree = options.pop("degree", DEGREE)
    with mock.patch.dict(rm.NU_GRID_OPTIONS, {**COARSE, **options}):
        return onp.run_profile(rm.nu_request(plate, obs, references, degree))


class ResolvedModelTests(AbaqusForbiddenMixin, unittest.TestCase):
    """Ten FIT and two HOLDOUT records: nu12 is resolved; the rows say what is estimated, what is a range and what is a
    justified statistical interval; the saved file reopens to the same rows without a solve."""

    @classmethod
    def setUpClass(cls):
        cls.obs = observations(spectrum(), 10, 2)
        cls.block = run_block(cls.obs, sd=0.002)
        cls.source = source_of(cls.obs)

    def test_nu12_e_and_g12_are_recovered_and_labelled(self):
        from new_gui import research_tuning_model as rm

        self.assertEqual(self.block["nu_resolution"]["verdict"], onp.NU_RESOLVED)
        rows = {row[0]: row for row in rm.nu_quantity_rows(self.block)}
        self.assertAlmostEqual(float(rows["nu12"][1]), NU_TRUE, delta=0.02)
        self.assertAlmostEqual(float(rows["E1 = E2 (MPa)"][1]) / E_TRUE, 1.0, delta=0.02)
        self.assertAlmostEqual(float(rows["G12 (MPa)"][1]) / G_TRUE, 1.0, delta=0.02)
        self.assertEqual(list(rows)[:4], ["D11 = D22 (N m)", "D12 (N m)", "D66 (N m)", "H = D12 + 2 D66 (N m)"])
        self.assertIn("CONDITIONAL RESEARCH ESTIMATE", rm.nu_presentation_text(self.block))
        self.assertIn("NOT_A_MATERIAL_PROPERTY", rm.nu_presentation_text(self.block))

    def test_diagnostic_range_and_statistical_interval_are_kept_apart(self):
        from new_gui import research_tuning_model as rm

        kinds = [row[0] for row in rm.nu_interval_rows(self.block)]
        self.assertTrue(kinds[0].startswith("DIAGNOSTIC RANGE, not a confidence interval"))
        self.assertTrue(all(kind.startswith("CONDITIONAL STATISTICAL INTERVAL") for kind in kinds[1:]))
        nu_row = {row[0]: row for row in rm.nu_quantity_rows(self.block)}["nu12"]
        self.assertNotEqual(nu_row[3], nu_row[4])  # the range is never shown as the interval
        unjustified = copy.deepcopy(self.block)
        for key in ("declared_sd", "residual_sd"):
            if unjustified["statistics"][key]:
                unjustified["statistics"][key]["justified"] = False
                unjustified["statistics"][key]["not_justified_because"] = ["test"]
        self.assertEqual({row[0]: row for row in rm.nu_quantity_rows(unjustified)}["nu12"][4],
                         "not given: not statistically justified")
        self.assertTrue(all(row[2] == "not given" for row in rm.nu_interval_rows(unjustified)[1:]))

    def test_references_inputs_assumptions_and_estimates_are_named_apart(self):
        from new_gui import research_tuning_model as rm

        kinds = {row[0]: row[1] for row in rm.nu_kind_rows(self.block)}
        self.assertEqual(kinds["Branch-tracking reference"], "NUMERICAL_REFERENCE_NOT_A_MATERIAL_VALUE")
        self.assertEqual(kinds["Entered plate"], "ENTERED_PLATE_INPUTS")
        self.assertEqual(kinds["Model assumptions"], "DECLARED_MODEL_ASSUMPTIONS_NOT_VERIFIED")
        self.assertEqual(kinds["Estimated"], "ESTIMATED_CONDITIONAL")
        self.assertTrue(all(row[2] in (onp.PROVISIONAL, onp.EXISTING_LEVEL) for row in rm.nu_policy_rows(self.block)))
        self.assertIn("branch tracking only", rm.NU_REFERENCE_CAPTION)
        self.assertIn("not material values", rm.NU_REFERENCE_TEXT)

    def test_rejected_minima_are_listed_apart_and_never_as_constants(self):
        from new_gui import research_tuning_model as rm

        rejected = rm.nu_rejected_rows(self.block)
        self.assertEqual(len(rejected), len(self.block["inadmissible_minima"]))
        self.assertTrue(all(onp.LOST_BRANCH in row[4] or onp.PATH_DISAGREES in row[4] for row in rejected))
        minima = rm.nu_minima_rows(self.block)
        self.assertEqual(minima[0][7].split(";")[0], "lowest admissible minimum")
        self.assertTrue(all(row[7].endswith("not chosen") for row in minima[1:]))

    def test_save_and_reopen_give_the_same_result_and_keep_the_source(self):
        from new_gui import research_tuning_model as rm

        folder = Path(tempfile.mkdtemp())
        path, text = rm.write_nu(self.block, self.source, folder / "nu.json")
        document = json.loads(path.read_text(encoding="utf-8"))
        json.dumps(document, allow_nan=False)
        self.assertEqual(document["profile"], json.loads(json.dumps(onp.export_document(self.block))))
        with mock.patch.object(onp, "run_profile", side_effect=AssertionError("no solve when a file is opened")):
            block, source = rm.open_nu(path)
        self.assertEqual(source, self.source)
        for rows in ("nu_quantity_rows", "nu_frequency_rows", "nu_minima_rows", "nu_rejected_rows", "nu_interval_rows",
                     "nu_sensitivity_rows", "nu_tracking_rows", "nu_kind_rows", "nu_policy_rows"):
            self.assertEqual(getattr(rm, rows)(block), getattr(rm, rows)(self.block), rows)
        summary = text.read_text(encoding="utf-8")
        for part in (SHA, "Branch-tracking reference (numerical, not a material value)", "Ranges and intervals",
                     "Rejected candidates at inadmissible points", "Numerical policies (provisional",
                     "releases no material property"):
            self.assertIn(part, summary)

    def test_tampered_or_damaged_files_are_refused(self):
        from new_gui import research_tuning_model as rm

        folder = Path(tempfile.mkdtemp())
        path, _text = rm.write_nu(self.block, self.source, folder / "nu.json")
        good = json.loads(path.read_text(encoding="utf-8"))

        def forged(change):
            document = copy.deepcopy(good)
            change(document)
            target = folder / "forged.json"
            target.write_text(json.dumps(document), encoding="utf-8")
            return target

        cases = {
            "schema": lambda d: d.update(schema="material-estimation-nu-gui/0"),
            "extra part": lambda d: d.update(note="x"),
            "missing source": lambda d: d.pop("source"),
            "sha": lambda d: d["source"].update(experimental_sha256="not a sha"),
            "moved record": lambda d: d["source"]["records"][0].__setitem__(1, d["source"]["records"][0][1] * 1.01),
            "missing record": lambda d: d["source"]["records"].pop(),
            "source field": lambda d: d["source"].update(extra=1),
            "profile schema": lambda d: d["profile"].update(schema="orthotropic-nu-profile/1"),
            "profile point": lambda d: d["profile"][onp.EXPORT_KEY]["profile"][3].update(fit_rms_ln=0.5),
            "minimum moved": lambda d: d["profile"][onp.EXPORT_KEY]["minima"][0].update(nu=0.1),
        }
        for name, change in cases.items():
            with self.subTest(name), self.assertRaises(rft.TuningRefused):
                rm.open_nu(forged(change))
        # a forged verdict is not read: every derived part is computed again from the saved evidence
        forged_path = forged(lambda d: d["profile"][onp.EXPORT_KEY]["presentation"].update(kind="FORGED"))
        block, _source = rm.open_nu(forged_path)
        self.assertEqual(block["presentation"], self.block["presentation"])
        self.assertFalse(rm.is_nu_export(folder / "missing.json"))


class UnresolvedModelTests(AbaqusForbiddenMixin, unittest.TestCase):
    """Four FIT records: a competing minimum fits within the diagnostic level. nu12 is not resolved, no engineering
    constant is given, the bending stiffnesses and the ranges are, and no minimum is chosen."""

    @classmethod
    def setUpClass(cls):
        cls.block = run_block(observations(spectrum(), 4, 1), degree=8)

    def test_no_constant_is_given_and_the_competitor_is_listed(self):
        from new_gui import research_tuning_model as rm

        self.assertEqual(self.block["nu_resolution"]["verdict"], onp.NU_NOT_RESOLVED)
        rows = {row[0]: row for row in rm.nu_quantity_rows(self.block)}
        for name in ("E1 = E2 (MPa)", "G12 (MPa)", "nu12"):
            self.assertEqual(rows[name][1], "NOT RESOLVED")
            self.assertEqual(rows[name][2], "NOT REPORTED: no unique value")
        self.assertEqual(rows["nu12"][4], "not given: not statistically justified")
        self.assertNotEqual(rows["D11 = D22 (N m)"][1], "NOT RESOLVED")  # the stiffness is still given
        self.assertIn("DIAGNOSTIC ONLY", rm.nu_presentation_text(self.block))
        statuses = [row[7] for row in rm.nu_minima_rows(self.block)]
        self.assertTrue(any("competing within the diagnostic level" in s and s.endswith("not chosen") for s in statuses))
        tiles = {t[0]: t for t in rm.nu_tiles(self.block)}
        self.assertEqual(tiles["nu12"][2], "NOT RESOLVED, range shown")
        self.assertTrue(tiles["nu12"][1].startswith("range "))
        self.assertEqual(tiles["nu12"][3], rm.WARN)


class RejectedCandidateModelTests(AbaqusForbiddenMixin, unittest.TestCase):
    """Refused fixed-nu12 fits list their numerical candidates with the search bounds and the reason, as diagnostics
    only: a search range that cannot hold the minimum (PARAMETER_AT_BOUND, NO_ESTIMATE) and starts that reach two
    minima (STARTS_DISAGREE). A supported fit lists none."""

    @classmethod
    def setUpClass(cls):
        from services import standalone_plate_estimation as spe

        hz = spectrum(10)
        cls.pset = spe.modal_set(experimental_file="plate.unv", experimental_sha256=SHA,
                                 records=[(k, f) for k, f in enumerate(hz, start=1)])
        plate = support.plate_of(300.0, 200.0, (30000.0, 30000.0, 3000.0), nu12=NU_TRUE, mass_g=180.0)
        observations_ = rft.observations_by_rank(cls.pset.records, holdout=(9, 10))
        cls.bound = spe.run_estimation(cls.pset, plate, rft.TuningRequest(observations_, rft.TIED, search_factor=1.001,
                                                                          degree=DEGREE))
        cls.single = spe.run_estimation(cls.pset, plate, rft.TuningRequest(observations_, rft.TIED, degree=DEGREE))
        # ABM-PLATE-H-01: the wide search leaves one minimum for the plate above; here different constants really compete
        other = support.plate_of(300.0, 200.0, (60000.0, 40000.0, 5000.0), nu12=0.3, mass_g=190.0)
        hz = rft.Surrogate(rre.plate_inputs(other), 8, 16).frequencies(60000.0, 40000.0, 5000.0)[:14]
        pset = spe.modal_set(experimental_file="other.unv", experimental_sha256=SHA,
                             records=[(k, float(f)) for k, f in enumerate(hz, start=1)])
        cls.starts = spe.run_estimation(pset, other, rft.TuningRequest(
            rft.observations_by_rank(pset.records, holdout=(13, 14)), rft.FREE, degree=8))

    def test_candidates_of_a_fit_at_a_bound_are_diagnostic_rows(self):
        from new_gui import research_tuning_model as rm

        result, block = self.bound
        self.assertEqual(result.status, rft.AT_BOUND)
        self.assertEqual(block["presentation"]["verdict"], rre.NO_ESTIMATE)
        rows = rm.rejected_candidate_rows(result, block)
        first = rows[0]
        self.assertEqual(first[0], "lowest cost")
        self.assertIn("E1 = E2", first[1])
        self.assertIn(" to ", first[2])
        self.assertIn("E1 = E2", first[3])  # the parameter that sits on its bound is named
        self.assertIn(rft.AT_BOUND, first[6])
        self.assertIn("NOT AN ESTIMATE", rm.REJECTED_NOTE)

    def test_every_minimum_of_disagreeing_starts_is_listed_and_none_is_chosen(self):
        from new_gui import research_tuning_model as rm

        result, block = self.starts
        self.assertEqual(result.status, rft.STARTS_DISAGREE)
        rows = rm.rejected_candidate_rows(result, block)
        self.assertEqual(len(rows), len(result.minima))
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual([row[0] for row in rows[1:]], [f"further minimum {k}" for k in range(2, len(rows) + 1)])
        self.assertTrue(all(rft.STARTS_DISAGREE in row[6] for row in rows))
        self.assertTrue(all(row[5] == "—" for row in rows[1:]))  # no residual is invented for them

    def test_a_supported_fit_lists_no_rejected_candidate(self):
        import dataclasses

        from new_gui import research_tuning_model as rm

        result, block = self.starts
        self.assertEqual(self.single[0].status, rft.SUPPORTED)
        self.assertEqual(rm.rejected_candidate_rows(*self.single), ())
        supported = dataclasses.replace(result, status=rft.SUPPORTED)
        self.assertEqual(rm.rejected_candidate_rows(supported, {"presentation": {"verdict": rre.SUPPORTED_ESTIMATE}}), ())
        self.assertEqual(rm.rejected_candidate_rows(None), ())
        self.assertEqual(rm.rejected_candidate_rows(dataclasses.replace(result, status=rft.CANCELLED)), ())


class PageTests(AbaqusForbiddenMixin, unittest.TestCase):
    """The three forms on the page, the estimated-nu12 run with progress, cancellation and stale results, saving and
    reopening, and the layout at four window widths."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from new_gui.theme import create_application

        cls.app = QApplication.instance() or create_application([])
        cls.folder = Path(tempfile.mkdtemp())
        plate = synthetic_plate()
        ids, xy = support.grid(plate)
        hz, shapes = support.ritz_at(plate, xy, (E_TRUE, E_TRUE, G_TRUE), count=12)
        cls.unv = support.write_modal_file(cls.folder / "plate.unv", hz, shapes, ids)
        cls.grid = mock.patch.dict("new_gui.research_tuning_model.NU_GRID_OPTIONS", COARSE)
        cls.grid.start()

    @classmethod
    def tearDownClass(cls):
        cls.grid.stop()

    def panel(self, width=1366):
        from new_gui import production_window as pw

        window = pw.ProductionWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.resize(width, 900)
        window.show()
        window.show_page(pw.TUNING_PAGE)
        self.app.processEvents()
        panel = window.research_tuning
        self.asked = []
        panel._ask_confirm = lambda title, text: self.asked.append(text) or True
        self.addCleanup(panel.shutdown)
        self.window = window
        return panel

    def wait(self, panel, limit=300.0):
        end = time.monotonic() + limit
        while panel.busy() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()

    def entered(self, panel, form=None):
        from new_gui import research_tuning_model as rm

        self.assertTrue(panel.choose_plate_file(str(self.unv)))
        self.wait(panel)
        panel.set_plate(length=300, width=200, thickness=2, mass=180, nu12=0.3, source="synthetic sheet",
                        categories=dict(zip(rre.INPUT_NAMES, support.CATEGORIES)))
        panel.degree.setText(str(DEGREE))
        for record in range(1, 13):
            panel.set_role(record, rft.FIT if record <= 10 else rft.HOLDOUT)
        panel.parameterization.setCurrentIndex(panel.parameterization.findData(form or rm.NU_FORM))
        self.app.processEvents()
        return panel

    def estimated(self, panel):
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.nu_block, panel.message.text())
        return panel

    def test_three_forms_and_the_reference_is_a_numerical_setting(self):
        from new_gui import research_tuning_model as rm

        panel = self.entered(self.panel(), form=rft.TIED)
        forms = [panel.parameterization.itemData(i) for i in range(panel.parameterization.count())]
        self.assertEqual(forms, [rft.TIED, rft.FREE, rm.NU_FORM])
        self.assertTrue(panel.nu_reference.isHidden())
        self.assertTrue(panel.reg_fields["nu12"].isEnabled())
        panel.parameterization.setCurrentIndex(2)
        self.app.processEvents()
        self.assertFalse(panel.nu_reference.isHidden())  # under Numerical settings (Advanced), with its own captions
        self.assertTrue(panel.numeric_fold.isAncestorOf(panel.nu_reference))
        self.assertFalse(panel.shown(panel.nu_reference))  # Advanced: in the closed numerical settings
        panel.numeric_fold.expand()
        self.app.processEvents()
        self.assertTrue(panel.shown(panel.nu_reference))
        self.assertEqual(panel.nu_reference.text(), "0.3")
        self.assertEqual(panel.nu_ratio.text(), "0.1")
        self.assertFalse(panel.reg_fields["nu12"].isEnabled())  # nu12 is estimated: the entered one is not an input
        self.assertIn("not used", panel.reg_fields["nu12"].toolTip())
        self.assertEqual(panel.run_button.text(), "Estimate nu12, E1 = E2 and G12...")

    def test_a_fixed_nu12_form_still_fits_and_a_refused_one_lists_its_candidates(self):
        panel = self.entered(self.panel(), form=rft.TIED)
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.result)  # the fixed-nu12 fit runs as before
        self.assertIsNone(panel.nu_block)
        self.assertFalse(panel.nu_card.isVisibleTo(panel))
        self.assertEqual(panel.result.status, rft.SUPPORTED)  # ABM-PLATE-H-01: one minimum; a second one was a poor local end
        self.assertEqual(len(panel.result.minima), 1)
        self.assertFalse(panel.shown(panel.rejected_title))
        panel.search.setText("1.001")  # a range that cannot hold the minimum
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run(), panel.message.text())
        self.wait(panel)
        self.assertEqual(panel.result.status, rft.AT_BOUND)
        self.assertTrue(panel.shown(panel.rejected_title))
        self.assertIn("NOT AN ESTIMATE", panel.rejected_note.text())
        cells = panel.table_cells("rejected")
        self.assertEqual(cells[0][0], "lowest cost")
        self.assertIn(rft.AT_BOUND, cells[0][6])
        self.assertNotIn("reg_constants", panel._tables)  # no engineering constant is shown for a refused fit
        self.assertNotIn("estimates", panel._tables)
        self.assertNotIn("candidate", panel._tables)

    def test_the_estimate_runs_opens_results_saves_and_reopens(self):
        from new_gui import research_tuning_model as rm

        panel = self.entered(self.panel())
        self.assertFalse(panel.run())  # the correspondence is not fixed: nothing starts
        self.assertIn("is not fixed", panel.message.text())
        panel.show_tab("Setup")
        self.estimated(panel)
        confirm = self.asked[0]
        for part in ("UNKNOWN nu12", "Branch-tracking reference (numerical, not a material value): nu12 0.3, G12 / E 0.1",
                     "Material properties: none entered or assumed", "Lowest measured record 1: FIT",
                     "No MAC enters the estimate"):
            self.assertIn(part, confirm)
        self.assertEqual(panel.current_tab(), "Results")  # the finished result is shown
        self.assertIsNone(panel.result)  # no fixed-nu12 fit ran in its place
        block = panel.nu_block
        self.assertEqual(block["nu_resolution"]["verdict"], onp.NU_RESOLVED)
        self.assertEqual([o[0] for o in block["assignments"]], list(range(1, 13)))  # nothing was dropped
        quantities = {row[0]: row for row in panel.table_cells("nu_quantities")}
        self.assertAlmostEqual(float(quantities["nu12"][1]), NU_TRUE, delta=0.02)
        self.assertIn("CONDITIONAL RESEARCH ESTIMATE", panel.nu_presentation.text())
        self.assertTrue(panel.nu_plot_data.startswith(b"\x89PNG"))
        self.assertEqual(len(panel.table_cells("nu_frequencies")), 12)
        for key in ("nu_intervals", "nu_minima", "nu_tracking", "nu_kinds", "nu_policies", "nu_statements"):
            self.assertIn(key, panel._tables)
        self.assertEqual(panel.tabs.page_of(panel._tables["nu_policies"]), panel.tabs.indexOf(
            panel.tab_pages["Diagnostics"]))  # the details are on Diagnostics
        self.assertEqual(panel.tabs.page_of(panel._tables["nu_quantities"]), panel.tabs.indexOf(
            panel.tab_pages["Results"]))
        target = self.folder / "estimate.json"
        self.assertTrue(panel.export_nu(str(target)), panel.message.text())
        document = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(document["source"]["experimental_file"], "plate.unv")
        self.assertEqual(len(document["source"]["experimental_sha256"]), 64)
        self.assertTrue(target.with_suffix(".txt").exists())
        live = {key: panel.table_cells(key) for key in ("nu_quantities", "nu_frequencies", "nu_minima", "nu_intervals")}
        panel.set_plate(mass=181)  # an edit clears the live result at once
        self.assertIsNone(panel.nu_block)
        self.assertFalse(panel.nu_card.isVisibleTo(panel))
        with mock.patch.object(onp, "run_profile", side_effect=AssertionError("no solve when a file is opened")):
            self.assertTrue(panel.open_result(str(target)), panel.message.text())
        self.assertEqual({key: panel.table_cells(key) for key in live}, live)
        self.assertIn("No calculation was run", panel.nu_saved_note.text())
        self.assertIn("was not re-read", panel.nu_saved_note.text())
        self.assertFalse(panel.nu_export_button.isEnabled())  # a saved result is not exported again
        self.assertEqual(panel.parameterization.currentData(), rm.NU_FORM)
        bad = self.folder / "bad.json"
        document["source"]["records"].pop()
        bad.write_text(json.dumps(document), encoding="utf-8")
        self.assertFalse(panel.open_result(str(bad)))
        self.assertIn("Not opened", panel.message.text())

    def test_progress_cancel_and_stale_results(self):
        panel = self.entered(self.panel())
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run(), panel.message.text())
        self.assertTrue(panel.cancel_button.isEnabled())
        self.assertFalse(panel.nu_reference.isEnabled())  # nothing it rests on can change while it runs
        self.assertFalse(panel.parameterization.isEnabled())
        end = time.monotonic() + 60.0
        while "Ritz solves" not in panel.state.text() and panel.busy() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertIn("Profile over nu12 and G12 / E", panel.state.text())  # progress
        self.assertTrue(panel.cancel())
        self.wait(panel)
        self.assertIsNone(panel.nu_block)
        self.assertIn("cancelled. No result", panel.state.text())
        self.estimated(panel)
        panel.nu_reference.setText("0.25")  # a numerical setting of the result changed
        self.assertIsNone(panel.nu_block)
        self.estimated(panel)
        panel.set_role(12, rft.EXCLUDED)  # a role changed
        self.assertIsNone(panel.nu_block)

    def test_layout_at_four_window_widths(self):
        from new_gui import research_tuning_model as rm

        panel = self.entered(self.panel())
        self.estimated(panel)
        target = self.folder / "layout.json"
        self.assertTrue(panel.export_nu(str(target)))
        for width in (900, 1366, 1920, 3840):
            with self.subTest(width=width):
                panel = self.panel(width)
                self.assertTrue(panel.open_result(str(target)), panel.message.text())
                for tab in ("Results", "Diagnostics"):
                    panel.show_tab(tab)
                    self.app.processEvents()
                    self.assertEqual(self.window.stack.currentWidget().horizontalScrollBar().maximum(), 0, (width, tab))
                panel.show_tab("Results")
                self.app.processEvents()
                self.assertTrue(panel.shown(panel.nu_presentation))
                self.assertTrue(panel.shown(panel.nu_tiles))
                self.assertTrue(panel.shown(panel._tables["nu_quantities"]))
                self.assertGreater(panel.nu_plot.height(), 0)
                self.assertLessEqual(panel.nu_plot.shown_width(), panel.nu_plot.width() + 1)
                self.assertEqual(rm.NU_TITLE, panel.nu_card.findChildren(type(panel.nu_counts))[0].text())


if __name__ == "__main__":
    unittest.main()
