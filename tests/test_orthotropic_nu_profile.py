"""ORTHOTROPIC-NU-01 and -F1: the nu12 profile of a free orthotropic plate with E1 = E2 (synthetic plates only).

Every "measured" frequency is made by the Kirchhoff-Ritz surrogate itself at a higher degree (14) than the profile uses
(10), from known E, G12 and nu12: no real data, no Abaqus. Each scenario is solved once per class.
"""

from __future__ import annotations

import copy
import json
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
VERY_COARSE = {"nu_step": 0.1, "ln_ratio_step": 0.2}
ONE_PATH = {"tracking_check": False}  # where the second tracking path is not what a test is about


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
        cls.block = run(cls.plate, cls.obs, frequency_sd_ln=0.002, **COARSE)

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
        self.assertEqual(bounds["mathematical"]["E"], [0.0, None])  # null: no bound on that side (strict JSON)
        low, high, _step = bounds["numerical"]["nu12"]
        self.assertEqual([low, high], [onp.NU_LOW, onp.NU_HIGH])
        self.assertAlmostEqual(bounds["numerical"]["G12_over_E"][1], onp.RATIO_HIGH, places=12)
        self.assertIsNone(bounds["prior"])

    def test_reference_assumptions_and_estimates_are_kept_apart(self):
        kinds = self.block["parameter_kinds"]
        self.assertEqual(kinds["numerical_reference"]["kind"], "NUMERICAL_REFERENCE_NOT_A_MATERIAL_VALUE")
        self.assertEqual(kinds["numerical_reference"]["nu12"], 0.2)
        self.assertEqual(kinds["entered_inputs"]["kind"], "ENTERED_PLATE_INPUTS")
        self.assertNotIn("nu12", self.block["plate"])  # the nu12 field of a plate declaration is not an input here
        self.assertEqual(kinds["model_assumptions"]["kind"], "DECLARED_MODEL_ASSUMPTIONS_NOT_VERIFIED")
        self.assertEqual(kinds["material_prior"]["declared"], None)
        self.assertEqual(kinds["estimated"]["kind"], "ESTIMATED_CONDITIONAL")
        self.assertEqual(kinds["estimated"]["engineering_constants"]["nu12"], self.block["best"]["nu"])
        statuses = {item["name"]: item["status"] for item in self.block["numerical_policies"]}
        self.assertEqual(statuses["convergence: largest nu12 change"], onp.PROVISIONAL)
        self.assertEqual(statuses["diagnostic level (MISFIT_RMS)"], "EXISTING_LEVEL_OF_research_frequency_tuning")

    def test_lost_branches_are_tracked_and_never_evidence(self):
        tracking = self.block["tracking"]
        self.assertEqual(tracking["paths"], list(onp.PATHS))
        self.assertGreater(tracking["fit_branch_lost_nodes"], 0)  # far from the reference the branches veer and cross
        self.assertEqual(tracking["inadmissible_nodes"], int(round(tracking["inadmissible_fraction"] * tracking["nodes"])))
        for point in self.block["profile"]:
            self.assertEqual(point["admissible"], not point["inadmissible_because"])
            if point["lost_fit_records"]:
                self.assertFalse(point["admissible"])
                self.assertIn(onp.LOST_BRANCH, point["inadmissible_because"])
        self.assertTrue(all(m["admissible"] for m in self.block["minima"]))
        self.assertTrue(all(not m["admissible"] for m in self.block["inadmissible_minima"]))
        span = self.block["nu_resolution"]["diagnostic_range"]
        self.assertEqual(span["kind"], onp.DIAGNOSTIC_KIND)
        for point in self.block["profile"]:  # the range is made of admissible points only
            if span["nu12"][0] <= point["nu"] <= span["nu12"][1]:
                self.assertTrue(point["admissible"], point["nu"])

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
        cls.block = run(cls.plate, observations(cls.plate, 0.05, by_rank(10, 2)), **COARSE)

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

    def test_the_exact_crossing_at_nu12_zero_does_not_break_the_branches(self):
        # with E1 = E2 the 2nd and 3rd modes of a square plate are equal at nu12 = 0, a grid node: there a single mode
        # is not defined; the branches are followed through it as a subspace and recognised again beyond it
        tracking = self.block["tracking"]
        self.assertGreater(tracking["degenerate_nodes"], 0)
        self.assertGreater(tracking["second_path"]["reordered_inside_a_cluster_nodes"], 0)  # pairs: not a disagreement
        on_zero = [p for p in self.block["profile"] if abs(p["nu"]) < 1.0e-9]
        self.assertTrue(on_zero and on_zero[0]["admissible"], on_zero)
        self.assertTrue(all(p["admissible"] for p in self.block["profile"] if -0.3 <= p["nu"] <= 0.3))


class TrackingPathTests(unittest.TestCase):
    """The two tracking paths and the clusters of equal frequencies, on small grids around the square plate's exact
    crossing at nu12 = 0 (degree 10)."""

    @classmethod
    def setUpClass(cls):
        cls.square = plate(250.0, 250.0)
        nu = [-0.05, -0.025, 0.0, 0.025, 0.05]
        ln = [math.log(0.07), math.log(0.08), math.log(0.09)]
        cls.fields = {}
        for order in onp.PATHS:
            field = onp.Field(cls.square, 0.05, 0.08, 12, DEGREE, range(1, 11), nu, ln, order=order)
            field.build()
            cls.fields[order] = field

    def test_without_the_subspace_step_the_crossing_is_ambiguous(self):
        field = self.fields[onp.PATHS[0]]
        zero, before = field._node_solution(2, 1), field._node_solution(3, 1)
        self.assertIn((1, 2), [tuple(c) for c in zero.clusters])  # modes 2 and 3 are equal at nu12 = 0
        _columns, mac = field.tracker.assign(zero, before, field.index[3, 1])
        self.assertLess(min(mac[1:3]), rre.TRACKING_MINIMUM_MAC)  # one mode of the pair: about 0.5 each

    def test_both_paths_follow_every_branch_through_the_crossing_and_agree(self):
        first, second = self.fields[onp.PATHS[0]], self.fields[onp.PATHS[1]]
        for field in (first, second):
            self.assertTrue(np.all(field.lowest >= rre.TRACKING_MINIMUM_MAC), field.order)
            self.assertTrue(np.all(field.degenerate[2]), field.order)  # the nu12 = 0 row
            self.assertFalse(np.any(field.degenerate[[0, 1, 3, 4]]), field.order)
        check = first.compare(second)
        self.assertEqual(check["disagreeing_nodes"], 0)
        self.assertEqual(check["unconfirmed_nodes"], 0)
        self.assertTrue(np.all(first.admissible()))
        # beyond the crossing each branch has its own symmetric mode again: the same mode on both sides of nu12 = 0
        hz = first.hz[:, 1, :3]
        self.assertLess(hz[4, 1], hz[4, 2])  # at nu12 = 0.05 the 2nd branch is below the 3rd ...
        self.assertGreater(hz[0, 1], hz[0, 2])  # ... and at -0.05 above it: they cross, each keeps its own shape

    def test_a_node_the_paths_disagree_on_is_inadmissible(self):
        first = copy.deepcopy(self.fields[onp.PATHS[0]])
        second = copy.deepcopy(self.fields[onp.PATHS[1]])
        branch = int(first.fit_branches[0])
        second.label[4, 2, branch] = second.label[4, 2, branch] + 7  # the other path followed it to another mode
        check = first.compare(second)
        self.assertEqual(check["disagreeing_nodes"], 1)
        self.assertFalse(first.admissible()[4, 2])
        self.assertTrue(first.at(0.05, math.log(0.09))["path_disagrees"])
        point = onp.evaluate(first.at(0.05, math.log(0.09)),
                             observations(self.square, 0.05, by_rank(10, 0)), self.square.thickness_mm)
        self.assertFalse(point["admissible"])
        self.assertEqual(point["inadmissible_because"], [onp.PATH_DISAGREES])
        second.lowest[0, 0, branch] = 0.1  # the other path lost it where this one follows it: not confirmed
        self.assertEqual(first.compare(second)["unconfirmed_nodes"], 1)
        self.assertFalse(first.admissible()[0, 0])


class GridEndpointTests(unittest.TestCase):
    """Both ends of each numerical range are searched for every grid spacing (no solve)."""

    def test_exact_ends_for_divisible_and_non_divisible_spacings(self):
        p = plate()
        obs = observations(p, 0.3, by_rank(6, 0))
        for nu_step, ln_step in ((0.025, 0.1), (0.04, 0.15), (0.07, 0.13), (0.03, 0.2), (0.2, 0.07), (0.0123, 0.0456)):
            request = onp.ProfileRequest(p, obs, 0.2, 0.1, nu_step=nu_step, ln_ratio_step=ln_step)
            nu, ln = onp.grids(request)
            self.assertEqual((nu[0], nu[-1]), (onp.NU_LOW, onp.NU_HIGH), nu_step)
            self.assertEqual((ln[0], ln[-1]), (math.log(onp.RATIO_LOW), math.log(onp.RATIO_HIGH)), ln_step)
            for grid, step in ((nu, nu_step), (ln, ln_step)):
                spacing = np.diff(grid)
                self.assertLessEqual(spacing.max(), step + 1.0e-12)
                np.testing.assert_allclose(spacing, spacing[0], rtol=1.0e-9)
            record = onp.search_record(request)
            self.assertEqual(record["nu12"]["searched"], [onp.NU_LOW, onp.NU_HIGH])
            self.assertEqual(record["nu12"]["requested_step"], nu_step)
            self.assertAlmostEqual(record["nu12"]["actual_step"], float(nu[1] - nu[0]), places=15)
            self.assertEqual(record["nu12"]["nodes"], nu.size)
            self.assertAlmostEqual(record["G12_over_E"]["searched"][1], onp.RATIO_HIGH, places=12)

    def test_the_former_grid_did_not_reach_the_upper_ratio(self):
        # the default ln step 0.1 does not divide ln(10 / 0.001): a grid stepped from the lower end stops at 9.93
        low, high = math.log(onp.RATIO_LOW), math.log(onp.RATIO_HIGH)
        stepped = np.arange(low, high + 0.05, 0.1)
        self.assertLess(math.exp(stepped[stepped <= high + 1.0e-12][-1]), 9.95)
        _nu, ln = onp.grids(onp.ProfileRequest(plate(), (), 0.2, 0.1))
        self.assertAlmostEqual(math.exp(ln[-1]), onp.RATIO_HIGH, places=12)


def _synthetic(nu: float, cost: float, admissible: bool = True) -> dict:
    """A profile point with the fields the resolution and interval rules read (no solve)."""
    return {"nu": nu, "ln_ratio": math.log(0.08), "ratio": 0.08, "E": 50000.0, "G12": 4000.0, "D11": 36.6, "D12": 11.0,
            "D66": 2.67, "H": 16.3, "cost": cost, "fit_rms_ln": math.sqrt(cost / 10.0), "holdout_rms_ln": None,
            "admissible": admissible, "lost_fit_records": [] if admissible else [3], "boundary": [],
            "next_to_inadmissible": False}


class InadmissibleRegionTests(unittest.TestCase):
    """Inadmissible points, minima and intervals by the rules alone (synthetic profiles, no solve)."""

    IDENT = {"practical_rank": 3, "condition_number": 3.0, "records_in_clusters": []}
    CONVERGED = {"status": "CONVERGED"}

    @staticmethod
    def quadratic(nu: float) -> float:
        return 1.0e-8 + 0.01 * (nu - 0.3) ** 2

    def points(self, bad=()) -> list:
        nus = np.round(np.arange(-0.95, 0.951, 0.05), 10)
        return [_synthetic(float(nu), self.quadratic(float(nu)), not any(abs(nu - b) < 1.0e-9 for b in bad)) for nu in nus]

    def test_an_interval_stops_at_an_inadmissible_point_and_is_not_justified(self):
        points = self.points(bad=(0.35,))
        best = {**_synthetic(0.3, self.quadratic(0.3)), "boundary": []}
        limit = best["cost"] + 0.002 ** 2 * 3.841
        refit = lambda nu, _hint: self.quadratic(nu)  # noqa: E731
        interval = onp._interval(points, limit, refit, best)
        self.assertEqual(interval["stopped_at_inadmissible"], ["upper"])
        self.assertEqual(interval["nu12"][1], 0.3)  # not across the inadmissible point
        self.assertTrue(interval["crossings"][0]["verified"])
        self.assertFalse(interval["verified"])
        ident = {**self.IDENT, "J": [[0.4, 0.1, 0.2], [0.1, 0.4, -0.1], [0.3, 0.2, 0.3], [0.45, 0.05, 0.1]]}
        ident["practical_rank"] = 3
        judged = onp.judge_statistics({"declared_sd": interval, "residual_sd": None}, best, ident, onp.NU_RESOLVED, 10,
                                      0.002)
        self.assertFalse(judged["declared_sd"]["justified"])
        self.assertTrue(any("inadmissible region" in why for why in judged["declared_sd"]["not_justified_because"]))

    def test_an_interval_end_that_is_not_a_crossing_is_not_verified(self):
        points = self.points()
        best = {**_synthetic(0.3, self.quadratic(0.3)), "boundary": []}
        limit = best["cost"] + 0.002 ** 2 * 3.841
        refit = lambda nu, _hint: self.quadratic(nu) + 1.0  # noqa: E731  # disagrees with the profile
        interval = onp._interval(points, limit, refit, best)
        self.assertFalse(any(c["verified"] for c in interval["crossings"]))
        self.assertFalse(interval["verified"])

    def test_the_diagnostic_range_holds_admissible_points_only_and_names_the_rest(self):
        points = self.points(bad=(0.45, 0.5))
        level = 0.02
        span = onp.diagnostic_range(points, level)
        self.assertEqual(span["kind"], onp.DIAGNOSTIC_KIND)
        self.assertEqual(span["inadmissible_nu12"], [[0.45, 0.5]])
        self.assertTrue(span["meets_inadmissible"])
        self.assertFalse(span["contiguous"])  # it continues beyond the inadmissible region
        within = [p["nu"] for p in points if p["admissible"] and p["fit_rms_ln"] <= level]
        self.assertEqual(span["nu12"], [min(within), max(within)])

    def test_minima_of_inadmissible_regions_are_listed_apart_and_never_chosen(self):
        points = self.points()
        best = {**_synthetic(0.3, 1.0e-8), "boundary": []}
        far = {**_synthetic(-0.6, 9.0e-3, admissible=False), "boundary": []}  # 3 % RMS: outside the level
        near = {**_synthetic(-0.4, 1.0e-6, admissible=False), "boundary": []}  # within the level
        resolved = onp.resolution([best], [far], points, self.IDENT, self.CONVERGED)
        self.assertEqual(resolved["verdict"], onp.NU_RESOLVED, resolved["reasons"])
        self.assertTrue(any("listed apart" in note for note in resolved["notes"]))
        hidden = onp.resolution([best], [near, far], points, self.IDENT, self.CONVERGED)
        self.assertEqual(hidden["verdict"], onp.NU_NOT_RESOLVED)
        self.assertTrue(any("inadmissible regions" in reason for reason in hidden["reasons"]))
        self.assertEqual(len(hidden["inadmissible_within_level"]), 1)
        self.assertEqual(hidden["competing"], [])  # not a competing hypothesis either

    def test_a_minimum_at_the_edge_of_an_inadmissible_region_or_none_at_all_is_not_resolved(self):
        points = self.points()
        edge = {**_synthetic(0.3, 1.0e-8), "boundary": [], "next_to_inadmissible": True}
        resolved = onp.resolution([edge], [], points, self.IDENT, self.CONVERGED)
        self.assertEqual(resolved["verdict"], onp.NU_NOT_RESOLVED)
        self.assertTrue(any("edge of an inadmissible region" in reason for reason in resolved["reasons"]))
        nothing = {**_synthetic(0.3, 1.0e-8, admissible=False), "boundary": [], "next_to_inadmissible": True}
        resolved = onp.resolution([], [nothing], points, self.IDENT, self.CONVERGED)
        self.assertEqual(resolved["verdict"], onp.NU_NOT_RESOLVED)
        self.assertTrue(any("No admissible minimum" in reason for reason in resolved["reasons"]))


class NoisyObservationTests(unittest.TestCase):
    """0.3 % noise on ln f (a typical draw), the same SD declared: the statistical intervals cover the true nu12 and
    stay apart from the wider diagnostic range."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate()
        cls.input_sd = {"length": 0.001, "width": 0.001, "thickness": 0.01, "mass": 0.002}
        cls.block = run(cls.plate, observations(cls.plate, 0.3, by_rank(10, 2), noise=0.003, seed=5),
                        frequency_sd_ln=0.003, input_sd=cls.input_sd, **COARSE)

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

    def test_a_coarser_and_a_finer_grid_give_the_same_result(self):
        coarse = run(self.plate, observations(self.plate, 0.3, by_rank(10, 2), noise=0.003, seed=5),
                     frequency_sd_ln=0.003, **VERY_COARSE, **ONE_PATH)
        fine = self.block
        self.assertAlmostEqual(coarse["search"]["nu12"]["actual_step"], 0.1, places=12)
        self.assertLess(fine["search"]["nu12"]["actual_step"], coarse["search"]["nu12"]["actual_step"])
        self.assertAlmostEqual(coarse["best"]["nu"], fine["best"]["nu"], delta=1.0e-4)
        self.assertAlmostEqual(coarse["best"]["E"] / fine["best"]["E"], 1.0, delta=1.0e-5)
        self.assertAlmostEqual(coarse["best"]["G12"] / fine["best"]["G12"], 1.0, delta=1.0e-5)
        self.assertEqual(coarse["nu_resolution"]["verdict"], fine["nu_resolution"]["verdict"])
        for k in (0, 1):  # interval ends are roots of the refitted profile: they do not depend on the grid
            self.assertAlmostEqual(coarse["statistics"]["declared_sd"]["interval"]["nu12"][k],
                                   fine["statistics"]["declared_sd"]["interval"]["nu12"][k], delta=2.0e-4)
        self.assertTrue(coarse["statistics"]["declared_sd"]["interval"]["verified"])


class WeakSensitivityTests(unittest.TestCase):
    """A 400 x 50 mm strip with its six lowest modes: the modes react to nu12 almost as to E and G12. Refused."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate(400.0, 50.0, 2.0, 90.0)
        cls.block = run(cls.plate, observations(cls.plate, 0.3, by_rank(6, 1)), reference_nu=0.3, reference_ratio=0.08,
                        **COARSE, **ONE_PATH)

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

    def test_the_refined_minimum_follows_the_narrow_valley_and_does_not_depend_on_the_grid(self):
        # D66 is fixed far better than the grid spacing of G12/E: a grid minimum lies where the valley passes a node,
        # and its refinement is centred again until it settles inside its bracket
        best = self.block["best"]
        self.assertTrue(best["refinement"]["settled"])
        self.assertAlmostEqual(best["nu"], 0.3, delta=0.01)
        self.assertLess(best["fit_rms_ln"], 1.0e-4)
        coarse = run(self.plate, observations(self.plate, 0.3, by_rank(6, 1)), reference_nu=0.3, reference_ratio=0.08,
                     **VERY_COARSE)
        self.assertAlmostEqual(coarse["best"]["nu"], best["nu"], delta=1.0e-4)
        for block in (coarse, self.block):  # a point of a flat valley that does not settle is marked so
            for item in block["minima"][1:]:
                self.assertIn("settled", item["refinement"])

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
        cls.block = run(cls.plate, observations(cls.plate, 0.3, by_rank(4, 1)), **VERY_COARSE, **ONE_PATH)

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
                        reference_ratio=0.08, **COARSE, **ONE_PATH)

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

    def test_the_upper_end_is_searched_with_a_spacing_that_does_not_divide_the_range(self):
        # 0.07 does not divide 1.9: a grid stepped from -0.95 would end at 0.93 and miss the end the data point to
        block = run(self.plate, observations(self.plate, 0.97, by_rank(10, 2)), reference_nu=0.94, reference_ratio=0.08,
                    nu_step=0.07, ln_ratio_step=0.15, tracking_check=False)
        search = block["search"]["nu12"]
        self.assertEqual(search["searched"], [onp.NU_LOW, onp.NU_HIGH])
        self.assertLess(search["actual_step"], 0.07)
        self.assertEqual(block["best"]["nu"], onp.NU_HIGH)
        self.assertIn("NU12_UPPER", block["best"]["boundary"])
        self.assertEqual(block["nu_resolution"]["verdict"], onp.NU_NOT_RESOLVED)
        self.assertIsNone(block["tracking"]["second_path"])


class NarrowIntervalTests(unittest.TestCase):
    """An off-grid nu12 (0.3125 between the coarse nodes 0.30 and 0.35) and a small declared SD: the 95 % interval is
    much narrower than the grid spacing and holds no grid node."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate()
        cls.block = run(cls.plate, observations(cls.plate, 0.3125, by_rank(10, 2)), frequency_sd_ln=0.0002, **COARSE)

    def test_the_interval_is_built_around_the_refined_minimum_and_its_ends_are_verified(self):
        declared = self.block["statistics"]["declared_sd"]
        interval = declared["interval"]
        low, high = interval["nu12"]
        self.assertTrue(declared["justified"], declared["not_justified_because"])
        self.assertTrue(interval["verified"])
        self.assertTrue(interval["contains_refined_minimum"])
        self.assertLess(low, 0.3125)
        self.assertGreater(high, 0.3125)
        self.assertLess(high - low, 0.1 * self.block["search"]["nu12"]["actual_step"])
        self.assertEqual([p["nu"] for p in self.block["profile"] if low <= p["nu"] <= high], [])  # no grid node inside
        for crossing in interval["crossings"]:
            self.assertTrue(crossing["verified"], crossing)
            self.assertAlmostEqual(crossing["bracket"][0], self.block["best"]["nu"], places=12)  # from the minimum
            self.assertLessEqual(crossing["g_inside"], 0.0)
            self.assertGreater(crossing["g_outside"], 0.0)
            self.assertTrue(all(value <= 0.0 for value in crossing["interior"]))
        half = (high - low) / 2.0
        self.assertAlmostEqual(half / (1.96 * declared["linearized_sd"]["nu12"]), 1.0, delta=0.05)

    def test_the_grid_points_alone_would_give_no_interval(self):
        limit = self.block["statistics"]["declared_sd"]["interval"]["limit_cost"]
        self.assertIsNone(onp._interval(self.block["profile"], limit)["nu12"])  # the former construction


class CorrespondenceTests(unittest.TestCase):
    """Wrong correspondences give no confident nu12 (very coarse grid)."""

    def test_two_exchanged_ranks_are_a_high_misfit(self):
        p = plate()
        roles = [(1, rft.FIT, 1), (2, rft.FIT, 3), (3, rft.FIT, 2)] + [(k, rft.FIT, k) for k in range(4, 9)] + [
            (9, rft.HOLDOUT, 9), (10, rft.HOLDOUT, 10)]
        block = run(p, observations(p, 0.3, roles), **VERY_COARSE, **ONE_PATH)
        self.assertEqual(block["fit_quality"]["verdict"], rft.HIGH_MISFIT)
        self.assertEqual(block["nu_resolution"]["verdict"], onp.NU_NOT_RESOLVED)
        self.assertEqual(block["presentation"]["kind"], "DIAGNOSTIC_ONLY")

    def test_a_missed_mode_is_named_when_the_ranks_are_right(self):
        p = plate()
        roles = [(k, rft.FIT, k) for k in (1, 2, 4, 5, 6, 7, 8, 9)] + [(10, rft.HOLDOUT, 10)]
        block = run(p, observations(p, 0.3, roles), **VERY_COARSE, **ONE_PATH)
        missing = [item["ritz_rank"] for item in block["mode_checks"]["predicted_modes_without_a_record"]]
        self.assertEqual(missing, [3])
        self.assertAlmostEqual(block["best"]["nu"], 0.3, delta=2.0e-3)

    def test_a_far_reference_point_changes_the_order_and_the_misfit_shows_it(self):
        # the records are numbered by the frequency order of the plate itself; at a reference point far from it the
        # Ritz modes of those ranks are other modes: the permutations are reported and no confident nu12 is given
        p = plate()
        block = run(p, observations(p, 0.97, by_rank(10, 2)), reference_nu=0.0, reference_ratio=0.3, **VERY_COARSE, **ONE_PATH)
        self.assertEqual(block["nu_resolution"]["verdict"], onp.NU_NOT_RESOLVED)
        self.assertTrue(block["mode_checks"]["permutations"])


class HoldoutAndPriorTests(unittest.TestCase):
    """HOLDOUT records and a declared prior choose nothing (very coarse grid)."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate()
        cls.obs = observations(cls.plate, 0.3, by_rank(8, 3))
        cls.block = run(cls.plate, cls.obs, **VERY_COARSE, **ONE_PATH)

    def test_changed_holdout_frequencies_change_no_minimum_and_no_verdict(self):
        moved = tuple(o if o.role == rft.FIT else rft.Observation(o.record, o.hz * 1.1, o.role, o.surrogate_rank)
                      for o in self.obs)
        other = run(self.plate, moved, **VERY_COARSE, **ONE_PATH)
        self.assertEqual([round(m["nu"], 9) for m in other["minima"]], [round(m["nu"], 9) for m in self.block["minima"]])
        self.assertEqual(other["best"]["E"], self.block["best"]["E"])
        self.assertEqual(other["nu_resolution"]["verdict"], self.block["nu_resolution"]["verdict"])
        self.assertEqual(other["fit_quality"]["holdout_verdict"], rft.HOLDOUT_DISAGREES)
        self.assertNotEqual(other["best"]["holdout_rms_ln"], self.block["best"]["holdout_rms_ln"])
        self.assertEqual(other["presentation"]["kind"], "DIAGNOSTIC_ONLY")  # shown as diagnostic, still not re-selected

    def test_a_declared_prior_is_compared_and_changes_nothing(self):
        prior = (0.0, 0.15, "woven fabric literature range (test)")
        other = run(self.plate, self.obs, nu_prior=prior, **VERY_COARSE, **ONE_PATH)
        self.assertEqual(other["best"]["nu"], self.block["best"]["nu"])
        self.assertEqual(other["nu_resolution"], self.block["nu_resolution"])
        compared = other["bounds"]["prior"]
        self.assertEqual(compared["kind"], "MATERIAL_SPECIFIC_PRIOR_NOT_USED_IN_THE_ESTIMATE")
        self.assertFalse(compared["best_inside"])  # the data disagree with this prior; the prior does not win


class PersistenceTests(unittest.TestCase):
    """Save and reopen: strict JSON, the same block, and every verdict computed again from the saved facts (coarse grid,
    noisy data, declared SDs and a prior so that every part is present)."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate()
        cls.block = run(cls.plate, observations(cls.plate, 0.3, by_rank(10, 2), noise=0.003, seed=5),
                        frequency_sd_ln=0.003, input_sd={"length": 0.001, "thickness": 0.01},
                        nu_prior=(0.1, 0.4, "test prior"), **COARSE)
        cls.text = json.dumps(onp.export_document(cls.block), allow_nan=False)

    def reopen(self, change=None) -> dict:
        document = json.loads(self.text)
        if change is not None:
            change(document[onp.EXPORT_KEY])
        return onp.block_from_export(document)

    def refused(self, change, text: str = ""):
        with self.assertRaises(rft.TuningRefused) as caught:
            self.reopen(change)
        self.assertIn(text, str(caught.exception))

    def test_save_and_reopen_give_the_same_block(self):
        self.assertEqual(self.block["nu_resolution"]["verdict"], onp.NU_RESOLVED)
        self.assertEqual(self.reopen(), self.block)
        self.assertNotIn("NaN", self.text)
        self.assertNotIn("Infinity", self.text)

    def test_saved_verdicts_are_not_read_but_computed_again(self):
        def forge(saved):
            saved["nu_resolution"] = {"verdict": onp.NU_RESOLVED, "reasons": [], "notes": [], "competing": []}
            saved["statistics"]["declared_sd"]["justified"] = True
            saved["presentation"]["kind"] = "CONDITIONAL_RESEARCH_ESTIMATE"
            saved["convergence"]["status"] = "CONVERGED"
            saved["engineering_constants"]["best"]["nu12"] = 0.25
        self.assertEqual(self.reopen(forge), self.block)

        def unresolved(saved):  # a competing minimum saved as evidence makes the reopened verdict NOT_RESOLVED
            rival = copy.deepcopy(saved["minima"][0])
            rival["nu"], rival["grid_node"] = -0.2, [15, 30]
            rival.update(onp.bending(rival["E"], rival["G12"], -0.2, self.plate.thickness_mm))
            factor = 1.0 + 1.0e-6
            rival["residual"] = {r: v * factor for r, v in rival["residual"].items()}
            rival["cost"] *= factor * factor
            rival["fit_rms_ln"] *= factor
            if rival["holdout_rms_ln"] is not None:
                rival["holdout_rms_ln"] *= factor
            saved["minima"].insert(1, rival)
        reopened = self.reopen(unresolved)
        self.assertEqual(reopened["nu_resolution"]["verdict"], onp.NU_NOT_RESOLVED)
        self.assertIsNone(reopened["engineering_constants"]["best"])

    def test_tampered_or_damaged_records_are_refused(self):
        self.assertGreater(len(self.block["minima"]), 1)

        def changed_cost(saved):
            saved["profile"][10]["cost"] *= 0.5

        def moved_best(saved):
            saved["best"]["nu"] += 0.01

        def moved_stiffness(saved):
            saved["minima"][0]["D66"] *= 1.01

        def lost_but_admissible(saved):
            point = min(saved["profile"], key=lambda p: abs(p["nu"] - 0.3))
            self.assertTrue(point["admissible"])
            point["lost_fit_records"] = [1]
            point["lost_branches"] = [1]

        def other_sd(saved):
            saved["request"]["frequency_sd_ln"] = 0.004

        def interval_outside(saved):
            saved["interval_evidence"]["declared_sd"]["nu12"][1] = 0.99

        def not_a_number(saved):
            saved["profile"][3]["E"] = float("nan")

        def unknown_field(saved):
            saved["comment"] = "edited by hand"

        def missing_field(saved):
            del saved["jacobian"]

        def other_grid(saved):
            saved["search"]["nu12"]["searched"] = [-0.9, 0.95]

        def exact_row(saved):
            saved["sensitivity_rows"][0]["values"]["ln_E"] = -2.0

        def unsorted(saved):
            saved["minima"].reverse()

        def bad_request(saved):
            saved["request"]["reference_nu"] = 1.5

        def unassessed_number(saved):
            saved["sensitivity_rows"][3] = {"input": "width", "method": "numerical", "status": "NOT_ASSESSED",
                                            "values": {"nu12": 0.1}, "reason": "x"}

        for change, text in ((changed_cost, "cost"), (moved_best, ""), (moved_stiffness, "D66"),
                             (lost_but_admissible, "inadmissibility"), (other_sd, "level"),
                             (interval_outside, "searched range"), (not_a_number, "not finite"),
                             (unknown_field, "unknown fields"), (missing_field, "incomplete"), (other_grid, "grid"),
                             (exact_row, "exact"), (unsorted, ""), (bad_request, "request"),
                             (unassessed_number, "width")):
            with self.subTest(change.__name__):
                self.refused(change, text)

    def test_a_file_of_another_kind_or_version_is_refused(self):
        for document in ({}, {"schema": "orthotropic-nu-profile/1", "label": onp.LABEL},
                         {**json.loads(self.text), "extra": 1}):
            with self.assertRaises(rft.TuningRefused):
                onp.block_from_export(document)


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
