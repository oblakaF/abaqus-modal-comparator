"""ORTHOTROPIC-NU-01: the nu12 profile of a free orthotropic plate with E1 = E2 (synthetic plates only).

Every "measured" frequency is made by the Kirchhoff-Ritz surrogate itself at a higher degree (14) than the profile uses
(10), from known E, G12 and nu12: no real data, no Abaqus. Each scenario is solved once per class.
"""

from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services import orthotropic_nu_profile as onp  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402

E_TRUE, G_TRUE = 50000.0, 4000.0
DEGREE = 10
COARSE = {"nu_step": 0.05, "ln_ratio_step": 0.2}


def plate(a=300.0, b=200.0, t=2.0, m=180.0) -> rre.Plate:
    return rre.Plate(a, b, t, m, 0.0, categories=(rre.MEASURED,) * 4 + (rre.DECLARED,), inputs_source="synthetic test plate")


def spectrum(p: rre.Plate, nu: float, E=E_TRUE, G=G_TRUE, degree=14, count=30) -> np.ndarray:
    return rft.Surrogate(onp._inputs(p, nu, G / E), degree, count).frequencies(E, E, G)


def observations(p, nu, roles, noise=0.0, seed=1, E=E_TRUE, G=G_TRUE) -> tuple:
    """``roles``: (true rank, role, declared rank) per record, numbered from 1."""
    hz = spectrum(p, nu, E, G)
    rng = np.random.default_rng(seed)
    return tuple(rft.Observation(record, float(hz[true - 1]) * math.exp(noise * rng.standard_normal()), role, declared)
                 for record, (true, role, declared) in enumerate(roles, start=1))


def by_rank(fit: int, holdout: int) -> list:
    return [(k, rft.FIT if k <= fit else rft.HOLDOUT, k) for k in range(1, fit + holdout + 1)]


def run(p, obs, reference_nu=0.2, reference_ratio=0.1, **options) -> dict:
    return onp.run_profile(onp.ProfileRequest(p, obs, reference_nu, reference_ratio, degree=DEGREE, **options))


class RectangularRecoveryTests(unittest.TestCase):
    """Noise-free data of a 300 x 200 mm plate: nu12 = 0.3 is recovered and resolved."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate()
        cls.obs = observations(cls.plate, 0.3, by_rank(10, 2))
        cls.block = run(cls.plate, cls.obs, frequency_sd_ln=0.002)

    def test_nu12_E_and_G12_are_recovered_and_nu12_is_resolved(self):
        best = self.block["best"]
        self.assertAlmostEqual(best["nu"], 0.3, delta=1.0e-3)
        self.assertAlmostEqual(best["E"] / E_TRUE, 1.0, delta=1.0e-3)
        self.assertAlmostEqual(best["G12"] / G_TRUE, 1.0, delta=1.0e-3)
        self.assertLess(best["fit_rms_ln"], 1.0e-4)
        self.assertEqual(self.block["nu_resolution"]["verdict"], onp.NU_RESOLVED)
        self.assertEqual(self.block["presentation"]["kind"], "CONDITIONAL_RESEARCH_ESTIMATE")
        self.assertEqual(self.block["engineering_constants"]["best"]["nu12"], best["nu"])

    def test_bending_stiffnesses_are_reported_apart_from_the_engineering_constants(self):
        truth = onp.bending(E_TRUE, G_TRUE, 0.3, 2.0)
        found = self.block["bending_stiffness"]["best"]
        for key in ("D11", "D22", "D12", "D66", "H"):
            self.assertAlmostEqual(found[key] / truth[key], 1.0, delta=3.0e-3, msg=key)
        self.assertEqual(self.block["bending_stiffness"]["unit"], "N m")
        self.assertIn("do not depend on the entered thickness", self.block["bending_stiffness"]["statement"])
        self.assertIn("through the entered thickness", self.block["engineering_constants"]["statement"])

    def test_every_minimum_is_kept_and_sorted_by_the_fit_records(self):
        minima = self.block["minima"]
        self.assertGreater(len(minima), 1)  # the other basins of the (nu12, G12/E) plane are listed, not dropped
        self.assertEqual([m["cost"] for m in minima], sorted(m["cost"] for m in minima))
        self.assertEqual(self.block["best"]["nu"], minima[0]["nu"])

    def test_the_jacobian_is_the_analytic_one_and_agrees_with_finite_differences(self):
        best, ident = self.block["best"], self.block["identifiability"]
        J = np.array(ident["J"])
        self.assertEqual(ident["parameters"], ["ln_E", "ln_G12", "nu12"])
        np.testing.assert_allclose(np.array(ident["column_sum_E_G"]), 0.5, atol=1.0e-8)  # f ~ sqrt(common stiffness)
        ranks = [best["rank_now"][record] for record in ident["records"]]
        h = 1.0e-5

        def ln_f(lnE, lnG, nu):
            E, G = math.exp(lnE), math.exp(lnG)
            hz = rft.Surrogate(onp._inputs(self.plate, nu, G / E), DEGREE, 22).frequencies(E, E, G)
            return np.log([hz[r - 1] for r in ranks])

        p = np.array([math.log(best["E"]), math.log(best["G12"]), best["nu"]])
        columns = []
        for k in range(3):
            up, down = p.copy(), p.copy()
            up[k] += h
            down[k] -= h
            columns.append((ln_f(*up) - ln_f(*down)) / (2 * h))
        np.testing.assert_allclose(J, np.column_stack(columns), atol=2.0e-5)

    def test_identifiability_svd_condition_and_correlation(self):
        ident = self.block["identifiability"]
        self.assertEqual(ident["practical_rank"], 3)
        self.assertLess(ident["condition_number"], rft.CONDITION_LIMIT)
        s = ident["singular_values"]
        self.assertEqual(s, sorted(s, reverse=True))
        corr = np.array(ident["correlation"])
        np.testing.assert_allclose(np.diag(corr), 1.0, atol=1.0e-9)
        self.assertTrue(np.all(np.abs(corr) <= 1.0 + 1.0e-9))
        fractions = np.array(ident["energy_fractions"]["rows"])
        np.testing.assert_allclose(fractions.sum(axis=1), 1.0, atol=1.0e-6)  # J11 + J22 + J12 + J66 = 1 per mode

    def test_input_sensitivities_exact_and_numerical(self):
        rows = {row["input"]: row for row in self.block["sensitivity"]["rows"]}
        self.assertEqual(rows["thickness"]["values"]["ln_E"], -3.0)
        self.assertEqual(rows["thickness"]["values"]["nu12"], 0.0)
        self.assertEqual(rows["thickness"]["values"]["ln_D11"], 0.0)
        self.assertEqual(rows["mass"]["values"]["ln_D66"], 1.0)
        for name in ("length", "width"):
            self.assertEqual(rows[name]["status"], "ASSESSED", rows[name].get("reason"))
        length, width = rows["length"]["values"], rows["width"]["values"]
        # a plate scaled as a whole (mass held) keeps its shape: nu12 does not move and every D goes as the scale squared
        self.assertAlmostEqual(length["nu12"] + width["nu12"], 0.0, delta=0.02)
        self.assertAlmostEqual(length["ln_D11"] + width["ln_D11"], 2.0, delta=0.02)
        self.assertAlmostEqual(length["ln_D66"] + width["ln_D66"], 2.0, delta=0.02)
        frequency = self.block["sensitivity"]["frequency"]
        self.assertEqual(np.array(frequency["d_parameter_d_ln_f"]).shape, (3, 10))
        combined = self.block["sensitivity"]["combined"]  # only a frequency SD was declared
        self.assertIsNone(combined["nu12"]["sd_inputs"])  # no input SD declared: no number, not a zero
        self.assertGreater(combined["nu12"]["sd_frequencies"], 0.0)

    def test_convergence_close_modes_and_the_existing_service_agree(self):
        convergence = self.block["convergence"]
        self.assertEqual(convergence["status"], "CONVERGED")
        self.assertEqual(convergence["degrees"], [DEGREE, DEGREE + onp.CONVERGENCE_DEGREES])
        self.assertLess(abs(convergence["estimate_change"]["nu12"]), onp.CONVERGENCE_NU)
        checks = self.block["mode_checks"]
        self.assertIn([4, 5], [group["ritz_ranks"] for group in checks["close_groups"]])
        self.assertEqual(checks["permutations"], [])
        self.assertEqual(checks["predicted_modes_without_a_record"], [])
        cross = self.block["tuning_cross_check"]
        self.assertEqual(cross["status"], rft.SUPPORTED)
        self.assertLess(abs(cross["relative_difference"]["E"]), 1.0e-6)
        self.assertLess(abs(cross["relative_difference"]["G12"]), 1.0e-6)

    def test_bounds_are_mathematical_numerical_and_no_prior_is_assumed(self):
        bounds = self.block["bounds"]
        self.assertEqual(bounds["mathematical"]["nu12"], [-1.0, 1.0])
        low, high, _step = bounds["numerical"]["nu12"]
        self.assertTrue(-1.0 < low < high < 1.0)
        self.assertIsNone(bounds["prior"])

    def test_a_residual_based_interval_of_noise_free_data_is_not_justified(self):
        # the "measured" frequencies come from degree 14 and the profile uses degree 10: the residuals are the Ritz
        # discretization alone (about 1e-5). An interval built on them would say nothing about the material; the
        # declared-SD interval is the meaningful one.
        residual = self.block["statistics"]["residual_sd"]
        self.assertLess(residual["sd_ln"], 1.0e-4)
        self.assertFalse(residual["justified"])
        self.assertTrue(any("numerical, not measurement scatter" in why for why in residual["not_justified_because"]))
        self.assertIn("does not cover a wrong model", self.block["statistics"]["statement"])
        declared = self.block["statistics"]["declared_sd"]
        self.assertTrue(declared["justified"], declared["not_justified_because"])
        low, high = declared["interval"]["nu12"]
        self.assertLess(low, 0.3)
        self.assertGreater(high, 0.3)


class SquareRecoveryTests(unittest.TestCase):
    """A square plate with E1 = E2 has symmetric pairs of equal frequencies. nu12 = 0.05 is recovered."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate(250.0, 250.0)
        cls.block = run(cls.plate, observations(cls.plate, 0.05, by_rank(10, 2)))

    def test_nu12_is_recovered_and_the_pairs_are_named(self):
        best = self.block["best"]
        self.assertAlmostEqual(best["nu"], 0.05, delta=1.0e-3)
        self.assertAlmostEqual(best["G12"] / G_TRUE, 1.0, delta=1.0e-3)
        self.assertEqual(self.block["nu_resolution"]["verdict"], onp.NU_RESOLVED)
        self.assertTrue(self.block["identifiability"]["records_in_clusters"])
        self.assertTrue(any("cluster" in note for note in self.block["nu_resolution"]["notes"]))

    def test_every_fit_branch_is_followed_also_inside_the_pairs(self):
        best = self.block["best"]
        self.assertEqual(best["lost_fit_records"], [])
        for record, mac in best["lowest_step_mac"].items():
            self.assertGreaterEqual(mac, rre.TRACKING_MINIMUM_MAC, record)

    def test_a_pair_is_followed_as_a_subspace_and_a_split_pair_is_not(self):
        square = plate(250.0, 250.0)
        tracker = rre.BranchTracker(onp._inputs(square, 0.2, 0.1), (1000.0, 1000.0, 100.0), 12, 12, range(1, 11))

        def solve(p, nu):
            return rre._solve(onp._inputs(p, nu, 0.08), 12, tracker.count, (1000.0, 1000.0, 80.0))

        start, moved = solve(square, 0.05), solve(square, 0.1)
        pair = [i for cluster in start.clusters for i in cluster if i < 12]
        self.assertTrue(pair)
        _columns, single = tracker.assign(moved, start, np.arange(12))
        _columns, followed = onp._assign(tracker, moved, start, np.arange(12))
        self.assertLess(min(single[pair]), rre.TRACKING_MINIMUM_MAC)  # one mode of an equal pair is not defined
        self.assertGreaterEqual(min(followed[pair]), rre.TRACKING_MINIMUM_MAC)  # its subspace is followed
        np.testing.assert_array_equal(np.delete(followed, pair), np.delete(single, pair))  # nothing else changes
        split = solve(plate(252.5, 250.0), 0.05)  # 1 % longer: the pairs split into separate frequencies
        self.assertEqual([c for c in split.clusters if max(c) < 12], [])
        _columns, single = tracker.assign(split, start, np.arange(12))
        _columns, followed = onp._assign(tracker, split, start, np.arange(12))
        np.testing.assert_array_equal(followed, single)

    def test_an_order_change_inside_a_pair_is_not_a_convergence_failure(self):
        convergence = self.block["convergence"]
        self.assertEqual(convergence["status"], "CONVERGED")
        for item in self.block["mode_checks"]["permutations"]:
            self.assertTrue(item["inside_a_cluster"], item)

    def test_a_changed_side_of_a_pair_is_not_assessed_and_says_why(self):
        rows = {row["input"]: row for row in self.block["sensitivity"]["rows"]}
        for name in ("length", "width"):
            self.assertEqual(rows[name]["status"], "NOT_ASSESSED")
            self.assertIsNone(rows[name]["values"])
            self.assertIn("close or equal Ritz frequencies", rows[name]["reason"])


class NoisyObservationTests(unittest.TestCase):
    """0.3 % noise on ln f (a typical draw), the same SD declared: the statistical intervals cover the true nu12 and
    stay apart from the wider diagnostic range."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate()
        cls.input_sd = {"length": 0.001, "width": 0.001, "thickness": 0.01, "mass": 0.002}
        cls.block = run(cls.plate, observations(cls.plate, 0.3, by_rank(10, 2), noise=0.003, seed=5),
                        frequency_sd_ln=0.003, input_sd=cls.input_sd)

    def test_the_intervals_cover_the_truth_and_are_justified(self):
        stats = self.block["statistics"]
        for kind in ("declared_sd", "residual_sd"):
            part = stats[kind]
            self.assertTrue(part["justified"], (kind, part["not_justified_because"]))
            low, high = part["interval"]["nu12"]
            self.assertLess(low, 0.3, kind)
            self.assertGreater(high, 0.3, kind)
        self.assertTrue(stats["declared_sd"]["residual_consistency"]["consistent"])
        half = (stats["declared_sd"]["interval"]["nu12"][1] - stats["declared_sd"]["interval"]["nu12"][0]) / 2
        sd = stats["declared_sd"]["linearized_sd"]["nu12"]
        self.assertAlmostEqual(half / (1.96 * sd), 1.0, delta=0.15)  # profile and linearization agree near the minimum

    def test_the_diagnostic_range_is_not_a_confidence_interval(self):
        span = self.block["nu_resolution"]["diagnostic_range"]
        self.assertIn("NOT a confidence interval", span["meaning"])
        declared = self.block["statistics"]["declared_sd"]["interval"]["nu12"]
        self.assertLess(span["nu12"][0], declared[0])
        self.assertGreater(span["nu12"][1], declared[1])
        self.assertIn("does not cover a wrong model", self.block["statistics"]["statement"])

    def test_residuals_larger_than_the_declared_sd_make_the_interval_unjustified(self):
        best = self.block["best"]
        stats = onp.statistics(self.block["profile"], best, self.block["identifiability"], onp.NU_RESOLVED, 10, 0.0005)
        self.assertFalse(stats["declared_sd"]["residual_consistency"]["consistent"])
        self.assertFalse(stats["declared_sd"]["justified"])
        self.assertTrue(any("larger than the declared SD" in why for why in stats["declared_sd"]["not_justified_because"]))

    def test_the_combined_input_uncertainty_is_propagated(self):
        sensitivity = self.block["sensitivity"]
        rows = {row["input"]: row for row in sensitivity["rows"]}
        combined = sensitivity["combined"]
        for quantity in ("nu12", "ln_E", "ln_G12", "ln_D11", "ln_D66"):
            expected = math.sqrt(sum((rows[name]["values"][quantity] * sd) ** 2 for name, sd in self.input_sd.items()))
            self.assertAlmostEqual(combined[quantity]["sd_inputs"], expected, places=12, msg=quantity)
        self.assertEqual(combined["nu12"]["parts"]["thickness"], 0.0)  # thickness and mass do not move nu12
        self.assertEqual(combined["nu12"]["parts"]["mass"], 0.0)
        self.assertGreater(combined["nu12"]["parts"]["length"], 0.0)  # the aspect ratio does
        self.assertAlmostEqual(combined["ln_E"]["parts"]["thickness"], 0.03, places=12)
        self.assertAlmostEqual(combined["nu12"]["sd_frequencies"],
                               self.block["statistics"]["declared_sd"]["linearized_sd"]["nu12"], places=12)


class WeakSensitivityTests(unittest.TestCase):
    """A 400 x 50 mm strip with its six lowest modes: the modes react to nu12 almost as to E and G12. Refused."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate(400.0, 50.0, 2.0, 90.0)
        cls.block = run(cls.plate, observations(cls.plate, 0.3, by_rank(6, 1)), reference_nu=0.3, reference_ratio=0.08)

    def test_nu12_is_not_resolved_and_no_engineering_constant_is_given(self):
        resolution = self.block["nu_resolution"]
        self.assertEqual(resolution["verdict"], onp.NU_NOT_RESOLVED)
        self.assertTrue(any("WHOLE range" in reason for reason in resolution["reasons"]), resolution["reasons"])
        self.assertGreater(self.block["identifiability"]["condition_number"], 10.0)
        self.assertIsNone(self.block["engineering_constants"]["best"])
        self.assertTrue(self.block["engineering_constants"]["not_reported_because"])
        self.assertEqual(self.block["presentation"]["kind"], "DIAGNOSTIC_ONLY")
        for kind in ("declared_sd", "residual_sd"):
            part = self.block["statistics"][kind]
            self.assertFalse(part is not None and part.get("justified"), kind)

    def test_the_bending_stiffness_ranges_are_still_reported(self):
        span = self.block["nu_resolution"]["diagnostic_range"]
        for key in ("D11", "D66", "H", "E", "G12"):
            self.assertEqual(len(span[key]), 2, key)
        # D66 is fixed far better than nu12: its range over the whole nu12 range is a few per cent
        self.assertLess(span["D66"][1] / span["D66"][0] - 1.0, 0.1)


class CompetingMinimaTests(unittest.TestCase):
    """Four lowest modes of the rectangular plate: a second minimum fits within the diagnostic level. Both are kept."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate()
        cls.block = run(cls.plate, observations(cls.plate, 0.3, by_rank(4, 1)))

    def test_the_competing_minimum_is_listed_and_none_is_chosen(self):
        resolution = self.block["nu_resolution"]
        self.assertEqual(resolution["verdict"], onp.NU_NOT_RESOLVED)
        self.assertTrue(resolution["competing"])
        nus = [m["nu"] for m in self.block["minima"]]
        self.assertTrue(any(abs(nu - 0.3) < 2.0e-3 for nu in nus))
        self.assertTrue(any(nu < 0.0 and m["fit_rms_ln"] <= rft.MISFIT_RMS
                            for nu, m in zip(nus, self.block["minima"])))
        self.assertIsNone(self.block["engineering_constants"]["best"])


class BoundaryMinimumTests(unittest.TestCase):
    """nu12 = 0.97 is admissible but outside the numerical range: the lowest residual is at its upper end."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate()
        cls.block = run(cls.plate, observations(cls.plate, 0.97, by_rank(10, 2)), reference_nu=0.94,
                        reference_ratio=0.08)

    def test_a_boundary_solution_is_refused(self):
        best = self.block["best"]
        self.assertIn("NU12_UPPER", best["boundary"])
        resolution = self.block["nu_resolution"]
        self.assertEqual(resolution["verdict"], onp.NU_NOT_RESOLVED)
        self.assertTrue(any("boundary solution" in reason for reason in resolution["reasons"]))
        self.assertIn("upper", resolution["diagnostic_range"]["touches"])
        rows = {row["input"]: row for row in self.block["sensitivity"]["rows"]}
        for name in ("length", "width"):  # an estimate held at a bound shows no sensitivity: none is given
            self.assertEqual(rows[name]["status"], "NOT_ASSESSED")
            self.assertIn("end of the range", rows[name]["reason"])


class CorrespondenceTests(unittest.TestCase):
    """Wrong correspondences give no confident nu12 (coarse grid)."""

    def test_two_exchanged_ranks_are_a_high_misfit(self):
        p = plate()
        roles = [(1, rft.FIT, 1), (2, rft.FIT, 3), (3, rft.FIT, 2)] + [(k, rft.FIT, k) for k in range(4, 9)] + [
            (9, rft.HOLDOUT, 9), (10, rft.HOLDOUT, 10)]
        block = run(p, observations(p, 0.3, roles), **COARSE)
        self.assertEqual(block["fit_quality"]["verdict"], rft.HIGH_MISFIT)
        self.assertEqual(block["nu_resolution"]["verdict"], onp.NU_NOT_RESOLVED)
        self.assertEqual(block["presentation"]["kind"], "DIAGNOSTIC_ONLY")

    def test_a_missed_mode_is_named_when_the_ranks_are_right(self):
        p = plate()
        roles = [(k, rft.FIT, k) for k in (1, 2, 4, 5, 6, 7, 8, 9)] + [(10, rft.HOLDOUT, 10)]
        block = run(p, observations(p, 0.3, roles), **COARSE)
        missing = [item["ritz_rank"] for item in block["mode_checks"]["predicted_modes_without_a_record"]]
        self.assertEqual(missing, [3])
        self.assertAlmostEqual(block["best"]["nu"], 0.3, delta=2.0e-3)

    def test_a_far_reference_point_changes_the_order_and_the_misfit_shows_it(self):
        # the records are numbered by the frequency order of the plate itself; at a reference point far from it the
        # Ritz modes of those ranks are other modes: the permutations are reported and no confident nu12 is given
        p = plate()
        block = run(p, observations(p, 0.97, by_rank(10, 2)), reference_nu=0.0, reference_ratio=0.3, **COARSE)
        self.assertEqual(block["nu_resolution"]["verdict"], onp.NU_NOT_RESOLVED)
        self.assertTrue(block["mode_checks"]["permutations"])


class HoldoutAndPriorTests(unittest.TestCase):
    """HOLDOUT records and a declared prior choose nothing (coarse grid)."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate()
        cls.obs = observations(cls.plate, 0.3, by_rank(8, 3))
        cls.block = run(cls.plate, cls.obs, **COARSE)

    def test_changed_holdout_frequencies_change_no_minimum_and_no_verdict(self):
        moved = tuple(o if o.role == rft.FIT else rft.Observation(o.record, o.hz * 1.1, o.role, o.surrogate_rank)
                      for o in self.obs)
        other = run(self.plate, moved, **COARSE)
        self.assertEqual([round(m["nu"], 9) for m in other["minima"]], [round(m["nu"], 9) for m in self.block["minima"]])
        self.assertEqual(other["best"]["E"], self.block["best"]["E"])
        self.assertEqual(other["nu_resolution"]["verdict"], self.block["nu_resolution"]["verdict"])
        self.assertEqual(other["fit_quality"]["holdout_verdict"], rft.HOLDOUT_DISAGREES)
        self.assertNotEqual(other["best"]["holdout_rms_ln"], self.block["best"]["holdout_rms_ln"])
        self.assertEqual(other["presentation"]["kind"], "DIAGNOSTIC_ONLY")  # shown as diagnostic, still not re-selected

    def test_a_declared_prior_is_compared_and_changes_nothing(self):
        prior = (0.0, 0.15, "woven fabric literature range (test)")
        other = run(self.plate, self.obs, nu_prior=prior, **COARSE)
        self.assertEqual(other["best"]["nu"], self.block["best"]["nu"])
        self.assertEqual(other["nu_resolution"], self.block["nu_resolution"])
        compared = other["bounds"]["prior"]
        self.assertEqual(compared["kind"], "MATERIAL_SPECIFIC_PRIOR_NOT_USED_IN_THE_ESTIMATE")
        self.assertFalse(compared["best_inside"])  # the data disagree with this prior; the prior does not win


class RefusalTests(unittest.TestCase):
    """Refused before anything is solved."""

    def test_three_fit_records_are_not_enough(self):
        p = plate()
        with self.assertRaises(rre.EstimationRefused) as caught:
            run(p, observations(p, 0.3, by_rank(3, 2)))
        self.assertIn("at least 4", str(caught.exception))

    def test_inadmissible_and_invalid_requests(self):
        p = plate()
        obs = observations(p, 0.3, by_rank(6, 0))
        for options, text in (({"reference_nu": 1.2}, "reference nu12"), ({"reference_ratio": 0.0}, "G12 / E"),
                              ({"frequency_sd_ln": -0.01}, "frequency standard uncertainty"),
                              ({"nu_prior": (0.2, 0.1, "x")}, "prior")):
            arguments = {"reference_nu": 0.2, "reference_ratio": 0.1, **options}
            with self.assertRaises(rre.EstimationRefused, msg=text) as caught:
                onp.run_profile(onp.ProfileRequest(p, obs, degree=DEGREE, **arguments))
            self.assertIn(text, str(caught.exception))
        doubled = obs[:-1] + (rft.Observation(6, obs[-1].hz, rft.FIT, 5),)
        with self.assertRaises(rft.TuningRefused):
            run(p, doubled)
        unsourced = rre.Plate(300.0, 200.0, 2.0, 180.0, 0.0, categories=(rre.MEASURED,) * 5, inputs_source="")
        with self.assertRaises(rre.EstimationRefused):
            run(unsourced, obs)


class CancelTests(unittest.TestCase):
    def test_a_cancelled_profile_returns_nothing(self):
        import threading

        p = plate()
        cancel = threading.Event()
        cancel.set()
        request = onp.ProfileRequest(p, observations(p, 0.3, by_rank(6, 1)), 0.2, 0.1, degree=DEGREE)
        self.assertIsNone(onp.run_profile(request, cancel=cancel))


if __name__ == "__main__":
    unittest.main()
