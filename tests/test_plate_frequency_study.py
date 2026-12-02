"""PLATE-FREQUENCY-01: the frequency-first research study of one rectangular plate (headless; no Abaqus, no Qt).

The analytical reference against closed-form and published values; the sensitivities, rank and estimate through the
existing Stage-A services; the recovery of known constants from SYNTHETIC observations of plates of different sizes,
models and boundary conditions; and the refusals: too few observations, rank deficiency, ambiguous assignments,
FRF peaks, a physical record set. Missing modes and a wrong geometry are shown as what they are. No value is released.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from scipy import linalg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services import generic_plate_offline_study as off  # noqa: E402
from services import plate_frequency_study as pf  # noqa: E402

ALUMINIUM = pf.Plate(300.0, 300.0, 2.0, density_kg_m3=2700.0, poisson=0.3)
POLYMER = pf.Plate(300.0, 200.0, 2.0, mass_g=320.0, poisson=0.31)  # isotropic, free
LAMINATE = pf.Plate(420.0, 260.0, 3.2, mass_g=540.0, poisson=0.05, model=pf.ORTHOTROPIC)  # balanced, free
SUPPORTED = pf.Plate(500.0, 350.0, 4.0, density_kg_m3=1550.0, boundary="SSSS", poisson=0.08, model=pf.ORTHOTROPIC)
POLYMER_TRUTH = {"E": 4210.0}
LAMINATE_TRUTH = {"E_in_plane": 52000.0, "G12": 4300.0}
SUPPORTED_TRUTH = {"E_in_plane": 61000.0, "G12": 5200.0}


def wide(start, factor=5.0):
    return {k: (v / factor, v * factor) for k, v in start.items()}


def declared(records, fit, holdout=(), shift=None):
    """Assignments: record n is reference mode n (or ``shift[n]``); FIT, HOLDOUT, else UNASSIGNED."""
    shift = shift or {}
    return [pf.Assignment(r.number, shift.get(r.number, r.number),
                          pf.FIT if r.number in fit else (pf.HOLDOUT if r.number in holdout else pf.UNASSIGNED))
            for r in records]


def navier(plate, values, m, n):
    """The closed-form frequency (Hz) of mode (m, n) of a simply supported specially orthotropic plate."""
    point = pf.Reference(plate).point(values)
    a, b = plate.length_mm / 1000.0, plate.width_mm / 1000.0
    energy = (point.D11 * ((m / a) ** 4 + (n / b) ** 4) + 2.0 * (point.D12 + 2.0 * point.D66) * (m * n / (a * b)) ** 2)
    return (math.pi / 2.0) * math.sqrt(energy / plate.areal_mass())


class ReferenceTests(unittest.TestCase):
    def test_free_square_plate_is_the_published_one(self):
        """Leissa (1973): ω a² √(ρ h / D) of the free square plate, ν = 0.3."""
        f = pf.reference_frequencies(ALUMINIUM, {"E": 70000.0}, 6)
        d = 70000.0e6 * 0.002 ** 3 / (12.0 * (1.0 - 0.09))
        got = [2.0 * math.pi * x * 0.09 * math.sqrt(2700.0 * 0.002 / d) for x in f]
        for value, expected in zip(got, (13.468, 19.596, 24.270, 34.801, 34.801, 61.093)):
            self.assertAlmostEqual(value, expected, delta=2.0e-3)

    def test_simply_supported_plates_are_the_closed_form(self):
        for plate, values in ((pf.Plate(400.0, 300.0, 2.0, density_kg_m3=2700.0, boundary="SSSS", poisson=0.3),
                               {"E": 70000.0}), (SUPPORTED, SUPPORTED_TRUTH)):
            exact = sorted(navier(plate, values, m, n) for m in range(1, 7) for n in range(1, 7))[:8]
            for got, expected in zip(pf.reference_frequencies(plate, values, 8), exact):
                self.assertAlmostEqual(got / expected, 1.0, delta=2.0e-5)

    def test_clamped_square_plate_is_the_published_one(self):
        plate = pf.Plate(300.0, 300.0, 2.0, density_kg_m3=2700.0, boundary="CCCC", poisson=0.3)
        d = 70000.0e6 * 0.002 ** 3 / (12.0 * (1.0 - 0.09))
        f = pf.reference_frequencies(plate, {"E": 70000.0}, 1)[0]
        self.assertAlmostEqual(2.0 * math.pi * f * 0.09 * math.sqrt(5.4 / d), 35.985, delta=0.01)

    def test_the_reduced_coordinates_are_the_ritz_model_at_their_point(self):
        reference = pf.Reference(LAMINATE)
        point = reference.point(LAMINATE_TRUTH)
        stiffness = point.D11 * reference.k11 + point.D12 * reference.k12 + point.D66 * reference.k66
        direct = np.sqrt(linalg.eigh(stiffness, eigvals_only=True)[3:15] / reference.mass_scale) / (2.0 * math.pi)
        np.testing.assert_allclose(reference.solve(LAMINATE_TRUTH, 12).frequencies_hz, direct, rtol=1e-9)
        self.assertEqual(reference.size, pf.REDUCED)

    def test_a_shape_is_drawn_with_its_two_signs(self):
        (hz, grid), = pf.reference_shapes(POLYMER, POLYMER_TRUTH, 1, points=9)
        data, width, height = pf.shape_rgb(grid)
        self.assertEqual((width, height, len(data)), (9, 9, 9 * 9 * 3))
        self.assertAlmostEqual(float(np.max(np.abs(grid))), 1.0)
        self.assertLess(float(grid.min()), -0.5)  # the twist of a free plate has both signs
        self.assertGreater(hz, 0.0)

    def test_rigid_body_modes_follow_the_edges(self):
        self.assertEqual([pf.rigid_body_modes(b) for b in ("FFFF", "SFFF", "SFSF", "SSFF", "CFFF", "SSSS")],
                         [3, 1, 0, 0, 0, 0])
        f = pf.reference_frequencies(pf.Plate(300.0, 200.0, 2.0, mass_g=320.0, boundary="SFFF", poisson=0.3),
                                     {"E": 4000.0}, 3)
        self.assertTrue(all(x > 1.0 for x in f))

    def test_a_plate_without_a_reference_is_refused_with_every_reason(self):
        cases = {
            "length": pf.Plate(None, 200.0, 2.0, mass_g=1.0, poisson=0.3),
            "neither a mass nor a density": pf.Plate(300.0, 200.0, 2.0, poisson=0.3),
            "Poisson ratio is missing": pf.Plate(300.0, 200.0, 2.0, mass_g=320.0),
            "outside [0, 0.5)": pf.Plate(300.0, 200.0, 2.0, mass_g=320.0, poisson=0.5),
            "BOUNDARY_NOT_SUPPORTED": pf.Plate(300.0, 200.0, 2.0, mass_g=320.0, poisson=0.3, boundary="rubber bands"),
            "THICK_PLATE": pf.Plate(300.0, 200.0, 12.0, mass_g=320.0, poisson=0.3),
            "material model": pf.Plate(300.0, 200.0, 2.0, mass_g=320.0, poisson=0.3, model="SANDWICH"),
        }
        for text, plate in cases.items():
            with self.assertRaises(pf.StudyRefused) as refused:
                pf.Reference(plate)
            self.assertIn(text, str(refused.exception))

    def test_density_is_the_fixed_one_or_derived_from_the_mass(self):
        self.assertAlmostEqual(POLYMER.density(), 0.320 / (0.3 * 0.2 * 0.002))
        self.assertIn("DERIVED", POLYMER.density_source())
        both = pf.Plate(300.0, 200.0, 2.0, mass_g=320.0, density_kg_m3=2700.0, poisson=0.3)
        self.assertEqual(both.density(), 2700.0)
        self.assertTrue(any("the mass gives" in note for note in pf.plate_notes(both)))

    def test_no_specimen_constant_and_no_second_optimiser(self):
        source = (ROOT / "src" / "services" / "plate_frequency_study.py").read_text(encoding="utf-8")
        for word in ("M11", "300by300", "261027", "scipy.optimize", "least_squares", "minimize("):
            self.assertNotIn(word, source)
        self.assertIn("run_bounded_lm", source)


class SensitivityTests(unittest.TestCase):
    def test_isotropic_frequencies_go_as_the_root_of_e(self):
        s = pf.sensitivities(pf.Reference(POLYMER), POLYMER_TRUTH, [1, 2, 3, 4])
        for row in s["rows"].values():
            self.assertAlmostEqual(row["E"], 0.5, places=9)
        self.assertTrue(s["check"]["consistent"])

    def test_orthotropic_sensitivities_add_up_and_differ_between_modes(self):
        s = pf.sensitivities(pf.Reference(LAMINATE), LAMINATE_TRUTH, [1, 2, 3, 4])
        rows = s["rows"]
        for row in rows.values():
            self.assertAlmostEqual(row["E_in_plane"] + row["G12"], 0.5, places=8)
        self.assertGreater(rows[1]["G12"], 0.4)  # the first mode of a free plate is the twist
        self.assertGreater(rows[2]["E_in_plane"], 0.4)
        e = dict(LAMINATE_TRUTH, G12=LAMINATE_TRUTH["G12"] * 1.01)
        up = pf.reference_frequencies(LAMINATE, e, 4)
        base = pf.reference_frequencies(LAMINATE, LAMINATE_TRUTH, 4)
        for mode in (1, 2, 3, 4):
            self.assertAlmostEqual(math.log(up[mode - 1] / base[mode - 1]) / math.log(1.01), rows[mode]["G12"], delta=2e-3)

    def test_identifiability_is_the_existing_service(self):
        with mock.patch.object(pf.pi, "analyse_practical_identifiability",
                               wraps=pf.pi.analyse_practical_identifiability) as analyse:
            rows = pf.sensitivities(pf.Reference(LAMINATE), LAMINATE_TRUTH, [1, 2, 3])["rows"]
            result = pf.identifiability(LAMINATE, rows, [1, 2, 3], 0.003)
        self.assertEqual(analyse.call_count, 1)
        self.assertTrue(result["full_rank"])
        self.assertEqual(result["rcond"], 1.0e-3)
        self.assertEqual(set(result["sd_ln"]), {"E_in_plane", "G12"})


class RecoveryTests(unittest.TestCase):
    def recover(self, plate, truth, start, fit, holdout=(), count=8, **synthetic):
        records, made = pf.synthetic_records(plate, truth, count, **synthetic)
        result = pf.estimate(plate, records, start, wide(start), declared(records, fit, holdout), made=made)
        return records, result

    def test_isotropic_plate_is_recovered(self):
        _records, result = self.recover(POLYMER, POLYMER_TRUTH, {"E": 3000.0}, {1, 2, 3, 4, 5}, {6, 7})
        self.assertEqual(result["status"], "CONVERGED")
        self.assertAlmostEqual(result["recovery"]["E"]["error_percent"], 0.0, delta=1e-3)
        self.assertEqual(result["consistency"]["state"], "WITHIN_DECLARED_SIGMA")
        self.assertAlmostEqual(result["derived"]["G_mpa"], result["candidate"]["E"]["value_mpa"] / 2.62, delta=1e-6)
        holdout = [t for t in result["terms"] if t["role"] == pf.HOLDOUT]
        self.assertEqual(len(holdout), 2)
        self.assertTrue(all(abs(t["difference_percent"]) < 1e-3 for t in holdout))

    def test_orthotropic_plate_of_another_size_is_recovered(self):
        start = {"E_in_plane": 40000.0, "G12": 6000.0}
        _records, result = self.recover(LAMINATE, LAMINATE_TRUTH, start, {1, 2, 3, 4}, {7})
        self.assertEqual(result["status"], "CONVERGED")
        for name in ("E_in_plane", "G12"):
            self.assertAlmostEqual(result["recovery"][name]["error_percent"], 0.0, delta=2e-3)
        self.assertEqual(result["identifiability"]["status"], "FULL_RANK")
        self.assertAlmostEqual(result["derived"]["D66_Nm"], result["candidate"]["G12"]["value_mpa"] * 1e6
                               * 0.0032 ** 3 / 12.0, delta=1e-6)

    def test_simply_supported_orthotropic_plate_is_recovered_from_a_far_start(self):
        start = {"E_in_plane": 25000.0, "G12": 12000.0}
        _records, result = self.recover(SUPPORTED, SUPPORTED_TRUTH, start, {1, 2, 3}, {6})
        for name in ("E_in_plane", "G12"):
            self.assertAlmostEqual(result["recovery"][name]["error_percent"], 0.0, delta=2e-3)
        self.assertGreaterEqual(len(result["rounds"]), 2)  # the reference was rebuilt at the new point

    def test_noise_gives_an_estimate_within_its_conditional_sd(self):
        records, made = pf.synthetic_records(POLYMER, POLYMER_TRUTH, 8, noise_sd=0.002, seed=3)
        result = pf.estimate(POLYMER, records, {"E": 5000.0}, wide({"E": 5000.0}),
                             declared(records, {1, 2, 3, 4, 5, 6, 7, 8}), sigma=0.002, made=made)
        sd = result["candidate"]["E"]["sd_ln"]
        self.assertAlmostEqual(sd, 2.0 * 0.002 / math.sqrt(8), delta=1e-6)  # s = 0.5 in every term
        self.assertLess(abs(math.log(result["candidate"]["E"]["value_mpa"] / 4210.0)), 4.0 * sd)

    def test_the_estimate_is_the_existing_bounded_lm(self):
        records, made = pf.synthetic_records(POLYMER, POLYMER_TRUTH, 4)
        with mock.patch.object(pf, "run_bounded_lm", wraps=pf.run_bounded_lm) as lm:
            pf.estimate(POLYMER, records, {"E": 3000.0}, wide({"E": 3000.0}), declared(records, {1, 2}), made=made)
        self.assertGreaterEqual(lm.call_count, 1)

    def test_a_result_is_a_candidate_and_nothing_is_released(self):
        _records, result = self.recover(POLYMER, POLYMER_TRUTH, {"E": 3000.0}, {1, 2, 3})
        for label in ("NUMERICAL_RESEARCH_CANDIDATE", "NOT_A_RELEASE_VALUE", "NOT_A_MATERIAL_PROPERTY"):
            self.assertIn(label, result["labels"])
        self.assertTrue(any("SYNTHETIC" in label for label in result["labels"]))
        self.assertEqual(result["approved_material_values"]["status"], "NOT_AVAILABLE")
        with self.assertRaises(off.ReleaseRefused):
            pf.release_material_values(result)

    def test_report_is_written_and_reopens_as_json(self):
        _records, result = self.recover(LAMINATE, LAMINATE_TRUTH, {"E_in_plane": 40000.0, "G12": 6000.0},
                                        {1, 2, 3, 4})
        with tempfile.TemporaryDirectory() as folder:
            written = pf.export_report(result, folder)
            self.assertEqual({p.suffix for p in written}, {".json", ".md", ".csv"})
            data = json.loads(written[0].read_text(encoding="utf-8"))
            self.assertEqual(data["candidate"]["G12"]["value_mpa"], result["candidate"]["G12"]["value_mpa"])
            text = written[1].read_text(encoding="utf-8")
            self.assertIn("SYNTHETIC_DEMONSTRATION", text)
            self.assertIn("Approved material values", text)
            self.assertIn("Required for a physical material identification", text)


class RefusalTests(unittest.TestCase):
    def setUp(self):
        self.records, self.made = pf.synthetic_records(LAMINATE, LAMINATE_TRUTH, 8)
        self.start = {"E_in_plane": 40000.0, "G12": 6000.0}

    def refused(self, plate, records, start, assignments, **kwargs):
        with self.assertRaises(pf.StudyRefused) as refused:
            pf.estimate(plate, records, start, wide(start), assignments, **kwargs)
        return refused.exception.reasons

    def test_too_few_observations(self):
        reasons = self.refused(LAMINATE, self.records, self.start, declared(self.records, {2}))
        self.assertTrue(any(r.startswith("INSUFFICIENT_OBSERVATIONS: 1 FIT record(s) for 2") for r in reasons))
        reasons = self.refused(POLYMER, *pf.synthetic_records(POLYMER, POLYMER_TRUTH, 3)[:1], {"E": 3000.0}, [])
        self.assertTrue(any(r.startswith("INSUFFICIENT_OBSERVATIONS: 0 FIT") for r in reasons))

    def test_rank_deficiency_gives_no_estimate(self):
        """Modes (1, 1) and (2, 2) of a simply supported plate have the same sensitivities: two terms, rank 1."""
        frequencies = pf.reference_frequencies(SUPPORTED, SUPPORTED_TRUTH, 12)
        first = navier(SUPPORTED, SUPPORTED_TRUTH, 1, 1)
        pair = [int(np.argmin(np.abs(np.array(frequencies) - f))) + 1 for f in (first, 4.0 * first)]
        records, made = pf.synthetic_records(SUPPORTED, SUPPORTED_TRUTH, 12)
        assignments = [pf.Assignment(r.number, r.number, pf.FIT if r.number in pair else pf.UNASSIGNED)
                       for r in records]
        diagnostics = pf.diagnose(SUPPORTED, records, SUPPORTED_TRUTH, assignments)
        self.assertEqual(diagnostics["identifiability"]["status"], "RANK_DEFICIENT")
        self.assertEqual(diagnostics["identifiability"]["rank"], 1)
        self.assertIsNone(diagnostics["identifiability"]["sd_ln"])
        reasons = self.refused(SUPPORTED, records, SUPPORTED_TRUTH, assignments, made=made)
        self.assertTrue(any(r.startswith("RANK_DEFICIENT: rank 1 < 2") for r in reasons))

    def test_an_assignment_that_a_frequency_cannot_decide_is_refused(self):
        """A square plate has equal reference frequencies 4 and 5."""
        records, made = pf.synthetic_records(ALUMINIUM, {"E": 70000.0}, 6)
        diagnostics = pf.diagnose(ALUMINIUM, records, {"E": 60000.0}, declared(records, {1, 4}, {5}))
        self.assertIn(["FE4", "FE5"], diagnostics["reference_close_groups"])
        self.assertTrue(any(r.startswith("AMBIGUOUS_ASSIGNMENT: EXP4 ↔ FE4") for r in diagnostics["gate"]))
        self.assertTrue(any(r.startswith("AMBIGUOUS_ASSIGNMENT: EXP5") for r in diagnostics["gate"]))  # HOLDOUT too
        self.assertTrue(next(t for t in diagnostics["terms"] if t["record"] == 5)["ambiguous"])
        result = pf.estimate(ALUMINIUM, records, {"E": 60000.0}, wide({"E": 60000.0}),
                             declared(records, {1, 2, 3}), made=made)  # without the pair it runs
        self.assertAlmostEqual(result["recovery"]["E"]["error_percent"], 0.0, delta=1e-3)

    def test_declaration_errors(self):
        twice = declared(self.records, {1, 2, 3}, shift={3: 2})
        self.assertTrue(any(r.startswith("DUPLICATE_MODE: reference mode 2") for r in
                            self.refused(LAMINATE, self.records, self.start, twice)))
        no_mode = [pf.Assignment(1, None, pf.FIT), pf.Assignment(2, 2, pf.FIT), pf.Assignment(3, 3, pf.FIT)]
        self.assertTrue(any("never taken from a frequency" in r for r in
                            self.refused(LAMINATE, self.records, self.start, no_mode)))
        start = dict(self.start)
        with self.assertRaises(pf.StudyRefused) as refused:
            pf.estimate(LAMINATE, self.records, start, {"E_in_plane": (1.0, 2.0), "G12": (1000.0, 9000.0)},
                        declared(self.records, {1, 2, 3}), made=self.made)
        self.assertTrue(any(r.startswith("BOUNDS: the bounds of E_in_plane") for r in refused.exception.reasons))

    def test_an_frf_peak_is_not_a_fitted_mode(self):
        records = [pf.Record(r.number, r.hz, r.number != 2, "PROVISIONAL — NOT A VALIDATED FITTED MODE"
                             if r.number == 2 else r.label, True) for r in self.records]
        reasons = self.refused(LAMINATE, records, self.start, declared(records, {1, 2, 3, 4}))
        self.assertTrue(any(r.startswith("FRF_PEAK_NOT_A_MODE: EXP2") for r in reasons))

    def test_measured_records_are_diagnosed_and_never_fitted(self):
        records = [pf.Record(r.number, r.hz, True, "dataset 55 record") for r in self.records]  # not synthetic
        assignments = declared(records, {1, 2, 3, 4}, {7})
        diagnostics = pf.diagnose(LAMINATE, records, self.start, assignments)
        self.assertEqual(diagnostics["kind"], pf.PHYSICAL)
        self.assertEqual([r for r in diagnostics["gate"]], [pf.PHYSICAL_FIT_BLOCKED])
        self.assertEqual(diagnostics["identifiability"]["status"], "FULL_RANK")  # the diagnostics are complete
        self.assertEqual(len(diagnostics["terms"]), 5)
        self.assertEqual(self.refused(LAMINATE, records, self.start, assignments), (pf.PHYSICAL_FIT_BLOCKED,))
        mixed = records[:1] + list(self.records[1:])
        self.assertEqual(pf.study_kind(mixed), pf.PHYSICAL)  # one measured record makes the set a physical one


class DeclarationTests(unittest.TestCase):
    def test_nothing_is_paired_or_dropped_by_the_program(self):
        records, _made = pf.synthetic_records(LAMINATE, LAMINATE_TRUTH, 6)
        diagnostics = pf.diagnose(LAMINATE, records, {"E_in_plane": 40000.0, "G12": 6000.0})
        self.assertEqual(diagnostics["terms"], [])  # no assignment is made from the frequencies
        self.assertEqual(diagnostics["unassigned_records"], [1, 2, 3, 4, 5, 6])
        self.assertEqual([row["exp"] for row in diagnostics["proximity"]], [1, 2, 3, 4, 5, 6])  # EXP1 is there
        self.assertTrue(all(row["status"] == pf.PROXIMITY_ONLY for row in diagnostics["proximity"]))
        self.assertEqual(len(diagnostics["records"]), 6)
        left_out = pf.diagnose(LAMINATE, records, {"E_in_plane": 40000.0, "G12": 6000.0},
                               declared(records, {2, 3, 4}))
        self.assertEqual(left_out["unassigned_records"], [1, 5, 6])  # the user's choice, stated
        self.assertEqual(left_out["missing_reference_modes"], [1])

    def test_a_missing_mode_declared_as_missing_is_recovered(self):
        records, made = pf.synthetic_records(LAMINATE, LAMINATE_TRUTH, 7, missing=(3,))
        self.assertEqual(len(records), 6)
        mode = {int(k): v for k, v in made["reference_mode_of_record"].items()}
        roles = {1: pf.FIT, 2: pf.FIT, 3: pf.FIT, 6: pf.HOLDOUT}  # records 4 and 5 are within 3 %: left unassigned
        assignments = [pf.Assignment(r.number, mode[r.number], roles.get(r.number, pf.UNASSIGNED)) for r in records]
        start = {"E_in_plane": 40000.0, "G12": 6000.0}
        result = pf.estimate(LAMINATE, records, start, wide(start), assignments, made=made)
        self.assertEqual(result["missing_reference_modes"], [3, 5, 6])
        self.assertEqual(result["unassigned_records"], [4, 5])
        self.assertAlmostEqual(result["recovery"]["G12"]["error_percent"], 0.0, delta=2e-3)
        self.assertEqual(result["consistency"]["state"], "WITHIN_DECLARED_SIGMA")

    def test_a_missing_mode_declared_as_present_is_shown_by_the_residuals(self):
        records, made = pf.synthetic_records(LAMINATE, LAMINATE_TRUTH, 7, missing=(3,))
        start = {"E_in_plane": 40000.0, "G12": 6000.0}
        result = pf.estimate(LAMINATE, records, start, wide(start), declared(records, {1, 2, 3}, {6}), made=made)
        self.assertEqual(result["consistency"]["state"], "INCONSISTENT_WITH_DECLARED_SIGMA")
        self.assertTrue(any("not supported" in line for line in result["limits"]))
        self.assertGreater(max(abs(v["error_percent"]) for v in result["recovery"].values()), 1.0)


class GeometryTests(unittest.TestCase):
    def test_a_wrong_length_is_shown_by_the_residuals(self):
        records, made = pf.synthetic_records(POLYMER, POLYMER_TRUTH, 6)
        wrong = pf.Plate(345.0, 200.0, 2.0, mass_g=320.0, poisson=0.31)
        result = pf.estimate(wrong, records, {"E": 3000.0}, wide({"E": 3000.0}), declared(records, {1, 2, 3, 4}, {5}),
                             made=made)
        self.assertEqual(result["consistency"]["state"], "INCONSISTENT_WITH_DECLARED_SIGMA")
        self.assertGreater(abs(result["recovery"]["E"]["error_percent"]), 5.0)

    def test_a_wrong_thickness_moves_the_candidate_and_is_not_seen(self):
        records, made = pf.synthetic_records(POLYMER, POLYMER_TRUTH, 6)
        wrong = pf.Plate(300.0, 200.0, 2.1, mass_g=320.0, poisson=0.31)  # +5 % thickness, the mass as measured
        result = pf.estimate(wrong, records, {"E": 3000.0}, wide({"E": 3000.0}), declared(records, {1, 2, 3, 4}, {5}),
                             made=made)
        self.assertEqual(result["consistency"]["state"], "WITHIN_DECLARED_SIGMA")  # nothing shows it
        self.assertAlmostEqual(result["candidate"]["E"]["value_mpa"] / 4210.0, (2.0 / 2.1) ** 3, delta=1e-5)
        self.assertTrue(any("E ∝ m L⁴ / h³" in line for line in result["limits"]))
        self.assertTrue(any("1 % in h is 3 % in E" in line for line in pf.PHYSICAL_REQUIREMENTS))


class ImportTests(unittest.TestCase):
    def test_records_of_the_importer_keep_their_kind(self):
        def record(number, hz, provisional=False, ambiguous=False):
            return SimpleNamespace(number=number, frequency_hz=hz, provisional=provisional, ambiguous=ambiguous,
                                   label="PROVISIONAL — NOT A VALIDATED FITTED MODE" if provisional else "fitted")

        preview = SimpleNamespace(sets=(SimpleNamespace(records=(record(1, 51.2), record(2, 80.0, provisional=True),
                                                                record(3, 99.0, ambiguous=True))),))
        records = pf.records_from_preview(preview, 0)
        self.assertEqual([(r.number, r.hz, r.fitted, r.synthetic) for r in records],
                         [(1, 51.2, True, False), (2, 80.0, False, False), (3, 99.0, False, False)])
        with self.assertRaises(pf.StudyRefused):
            pf.records_from_preview(preview, None)
        self.assertEqual(pf.study_kind(records), pf.PHYSICAL)

    def test_a_missing_file_is_refused(self):
        with self.assertRaises(pf.StudyRefused):
            pf.read_modal_file(Path(tempfile.gettempdir()) / "no_such_modal_file.unv")


if __name__ == "__main__":
    unittest.main()
