"""PMI-01C2 (audit D-12): disconnected regions of the nu12 profile are never one supported interval.

Synthetic only. Most tests use written profile points and closed-form refits (no solve); one small Ritz profile of a
synthetic plate is solved once for the saved results.
"""

from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from new_gui import research_tuning_model as rm  # noqa: E402
from services import orthotropic_nu_profile as onp  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402

LEVEL, FIT = rft.MISFIT_RMS, 10
GRID = [round(float(nu), 6) for nu in np.linspace(-0.95, 0.95, 77)]  # the service's own nodes, 0.025 apart
IDENT = {"practical_rank": 3, "condition_number": 3.0, "records_in_clusters": [],
         "J": [[0.4, 0.1, 0.2], [0.1, 0.4, -0.1], [0.3, 0.2, 0.3], [0.45, 0.05, 0.1]]}
CONVERGED = {"status": "CONVERGED"}


def point(nu, rms, admissible=True, **more) -> dict:
    """A profile point; E rises with nu12, so that the extent of a region can be told from that of another."""
    cost = FIT * rms * rms
    out = {"nu": nu, "ln_ratio": math.log(0.08), "ratio": 0.08, "E": 50000.0 + 1000.0 * nu, "G12": 4000.0, "D11": 36.6,
           "D12": 11.0, "D66": 2.67, "H": 16.3, "cost": cost, "fit_rms_ln": rms, "holdout_rms_ln": None,
           "admissible": admissible, "inadmissible_because": [] if admissible else [onp.LOST_BRANCH],
           "lost_fit_records": [] if admissible else [3], "boundary": [], "next_to_inadmissible": False,
           "refinement": {"recentred": 0, "settled": True}}
    return {**out, **more}


def grid(rms, bad=()) -> list:
    return [point(nu, rms(nu), not any(low <= nu <= high for low, high in bad)) for nu in GRID]


def two_basins(nu) -> float:
    return 0.1 * LEVEL + 0.1 * abs(abs(nu) - 0.5)


def resolved(points, minima=None, rejected=()) -> dict:
    if minima is None:
        minima = sorted((p for p in points if p["admissible"]), key=lambda p: p["cost"])[:1]
    return onp.resolution(minima, list(rejected), points, IDENT, CONVERGED)


def spans(regions) -> list:
    return [r["nu12"] for r in regions]


class RegionTests(unittest.TestCase):
    def test_one_connected_region(self):
        span = resolved(grid(lambda nu: 0.1 * abs(nu - 0.3)))["diagnostic_range"]
        self.assertEqual(len(span["regions"]), 1)
        self.assertEqual((span["extent"], span["contiguous"]), (onp.ONE_REGION, True))
        self.assertEqual(span["nu12"], span["regions"][0]["nu12"])
        self.assertEqual(span["regions"][0]["ends"], {"lower": onp.ABOVE_LEVEL, "upper": onp.ABOVE_LEVEL})

    def test_two_disconnected_regions_stay_apart_and_the_extrema_are_named_so(self):
        found = resolved(grid(two_basins))
        span = found["diagnostic_range"]
        low, high = span["regions"]
        self.assertLess(low["nu12"][1], 0.0)
        self.assertGreater(high["nu12"][0], 0.0)
        self.assertEqual((span["extent"], span["contiguous"]), (onp.SEPARATE_REGIONS, False))
        self.assertLess(low["E"][1], high["E"][0])  # the extent of each region is its own
        self.assertTrue(any("2 separate regions, not one interval" in note for note in found["notes"]), found["notes"])

    def test_both_ends_accepted_with_a_rejected_middle_is_not_the_whole_range(self):
        found = resolved(grid(lambda nu: 0.1 * LEVEL + 0.1 * (0.95 - abs(nu))))
        self.assertEqual(found["diagnostic_range"]["touches"], ["lower", "upper"])
        self.assertEqual(found["verdict"], onp.NU_NOT_RESOLVED)  # still refused
        self.assertFalse(any("WHOLE" in reason for reason in found["reasons"]))
        self.assertTrue(any("both ends" in reason and "2 separate regions" in reason for reason in found["reasons"]))

    def test_a_really_flat_profile_is_the_whole_range(self):
        found = resolved(grid(lambda nu: 0.1 * LEVEL))
        self.assertTrue(any("WHOLE range" in reason for reason in found["reasons"]))
        self.assertEqual(found["diagnostic_range"]["regions"][0]["ends"],
                         {"lower": onp.END_OF_RANGE, "upper": onp.END_OF_RANGE})
        self.assertIn("not a proof", found["diagnostic_range"]["sampling"])

    def test_inadmissible_and_failed_gaps_separate_regions(self):
        for bad, kind in ((dict(admissible=False), onp.INADMISSIBLE_POINT),
                          (dict(cost=math.nan, fit_rms_ln=math.nan), onp.FAILED_POINT)):
            points = [point(nu, 0.1 * LEVEL) if nu != 0.2 else {**point(nu, 0.1 * LEVEL), **bad} for nu in GRID]
            found = resolved(points)
            regions = found["diagnostic_range"]["regions"]
            self.assertEqual(spans(regions), [[-0.95, 0.175], [0.225, 0.95]], kind)
            self.assertEqual((regions[0]["ends"]["upper"], regions[1]["ends"]["lower"]), (kind, kind))
            self.assertFalse(any("WHOLE" in reason for reason in found["reasons"]))

    def test_a_declared_prior_inside_a_gap_does_not_overlap(self):
        points = grid(two_basins)
        span = resolved(points)["diagnostic_range"]
        for prior, overlaps in (((-0.1, 0.1, "x"), False), ((0.4, 0.6, "x"), True)):
            self.assertIs(onp.prior_comparison(prior, [], span, points[0])["diagnostic_range_overlaps"], overlaps)

    def test_holdout_changes_no_region(self):
        points = grid(two_basins)
        other = [dict(p, holdout_rms_ln=abs(p["nu"])) for p in points]
        self.assertEqual(resolved(points)["diagnostic_range"], resolved(other)["diagnostic_range"])


class EmptyTests(unittest.TestCase):
    def test_an_empty_profile_is_reported_and_not_an_error(self):
        found = resolved([], [])
        self.assertEqual(found["verdict"], onp.NU_NOT_RESOLVED)
        self.assertTrue(found["reasons"])
        self.assertEqual((found["diagnostic_range"]["regions"], found["diagnostic_range"]["nu12"]), ([], None))
        self.assertIsNone(onp._interval([], 1.0)["nu12"])
        self.assertIsNone(onp._interval([], 1.0, None, point(0.3, 0.001))["nu12"])

    def test_all_points_inadmissible(self):
        points = grid(lambda nu: 0.1 * LEVEL, bad=((-1.0, 1.0),))
        found = resolved(points, [], [points[10]])
        self.assertEqual(found["verdict"], onp.NU_NOT_RESOLVED)
        self.assertEqual(found["diagnostic_range"]["regions"], [])
        self.assertEqual(found["diagnostic_range"]["inadmissible_nu12"], [[-0.95, 0.95]])
        for best in (None, points[10]):
            self.assertIsNone(onp._interval(points, 1.0, None, best)["nu12"])


class RefinedMinimumTests(unittest.TestCase):
    def test_a_minimum_between_two_nodes_is_a_region_of_its_own(self):
        off = point(0.3123, 0.1 * LEVEL)
        regions = resolved(grid(lambda nu: 2.0 * LEVEL), [off])["diagnostic_range"]["regions"]
        self.assertEqual(spans(regions), [[0.3123, 0.3123]])
        self.assertEqual(regions[0]["minima"], [1])

    def test_a_minimum_extends_the_region_it_borders_and_a_higher_one_splits_nothing(self):
        points = grid(lambda nu: 0.1 * LEVEL if nu <= 0.3 else 2.0 * LEVEL)
        best = points[0]
        regions = resolved(points, [best, point(0.3123, 0.2 * LEVEL)])["diagnostic_range"]["regions"]
        self.assertEqual(spans(regions), [[-0.95, 0.3123]])
        # a local minimum of another G12/E above the level: the profile, the lowest fit at that nu12, is still within it
        regions = resolved(points, [best, point(0.1101, 3.0 * LEVEL)])["diagnostic_range"]["regions"]
        self.assertEqual(spans(regions), [[-0.95, 0.3]])

    def test_a_minimum_on_a_grid_node_keeps_the_better_admissible_solution(self):
        for shift in (0.0, 5.0e-10, -5.0e-8):
            points = [point(nu, 0.1 * abs(nu - 0.3) + 0.1 * LEVEL) for nu in GRID]
            k = GRID.index(0.3)
            points[k] = point(0.3, 5.0 * LEVEL)  # the grid row settled on a worse ratio
            best = point(0.3 + shift, 0.1 * LEVEL)
            regions = resolved(points, [best])["diagnostic_range"]["regions"]
            self.assertEqual(len(regions), 1, shift)  # the neighbours are within the level, and so is this nu12
            limit = 1.5 * best["cost"]
            interval = onp._interval(points, limit, lambda nu, _h: best["cost"] + (nu - best["nu"]) ** 2, best)
            self.assertAlmostEqual(interval["nu12"][1] - best["nu"], math.sqrt(0.5 * best["cost"]), delta=1.0e-6)
            self.assertTrue(interval["verified"])
            points[k] = point(0.3, 0.05 * LEVEL)  # and a better grid point is not replaced
            entry = next(p for p, numbers in onp._evidence(points, [best], "fit_rms_ln", LEVEL) if numbers)
            self.assertIs(entry, points[k])

    def test_a_minimum_on_an_inadmissible_node_is_kept_and_joins_nothing(self):
        points = grid(lambda nu: 0.1 * LEVEL, bad=((0.3, 0.3),))
        best = point(0.3, 0.05 * LEVEL)
        regions = resolved(points, [best])["diagnostic_range"]["regions"]
        self.assertEqual(spans(regions), [[-0.95, 0.275], [0.3, 0.3], [0.325, 0.95]])
        interval = onp._interval(points, 1.0e-3, None, best)
        self.assertEqual((interval["nu12"], interval["stopped_at_inadmissible"]), ([0.3, 0.3], ["lower", "upper"]))


class CrossingTests(unittest.TestCase):
    """nu12 = 0.3 is the minimum; the 95 % level is crossed at 0.3 -/+ 0.03, between grid nodes."""

    BEST = point(0.3, 0.002)
    LIMIT = BEST["cost"] + 0.03 ** 2

    def rms(self, nu) -> float:
        return math.sqrt((self.BEST["cost"] + (nu - 0.3) ** 2) / FIT)

    def interval(self, refit, minima=()):
        return onp._interval(grid(self.rms), self.LIMIT, refit, self.BEST, minima)

    def judge(self, interval, **more) -> dict:
        found = onp.judge_statistics({"declared_sd": None, "residual_sd": interval}, self.BEST, IDENT, onp.NU_RESOLVED, FIT,
                                     None, **more)
        return found["residual_sd"]

    def test_admissible_refits_verify_the_ends(self):
        interval = self.interval(lambda nu, _h: point(nu, self.rms(nu)))
        np.testing.assert_allclose(interval["nu12"], [0.27, 0.33], atol=1.0e-6)
        self.assertTrue(interval["verified"])
        self.assertEqual(interval["crossing_admissibility"], onp.ADMISSIBILITY_CHECKED)
        self.assertTrue(self.judge(interval)["justified"])

    def test_an_inadmissible_refit_in_the_bracket_is_no_crossing(self):
        interval = self.interval(lambda nu, _h: point(nu, self.rms(nu), not 0.3255 < nu < 0.3495))
        self.assertAlmostEqual(interval["nu12"][0], 0.27, places=6)
        self.assertEqual(interval["nu12"][1], 0.325)  # the last point inside; nothing is claimed beyond it
        self.assertEqual((interval["verified"], interval["stopped_at_inadmissible"]), (False, ["upper"]))
        crossing = interval["crossings"][1]
        self.assertEqual((crossing["verified"], crossing["not_evidence"]["kind"]), (False, onp.INADMISSIBLE_POINT))
        judged = self.judge(interval)
        self.assertFalse(judged["justified"])
        self.assertTrue(any("inadmissible region" in why for why in judged["not_justified_because"]))

    def test_a_failed_refit_is_no_crossing(self):
        def refused(nu, _hint):
            if 0.3255 < nu < 0.3495:
                raise rre.EstimationRefused(rre.MODEL_REFUSED, "synthetic refusal")
            return point(nu, self.rms(nu))

        def not_finite(nu, _hint):
            return point(nu, math.nan if 0.3255 < nu < 0.3495 else self.rms(nu))

        for refit in (refused, not_finite):
            interval = self.interval(refit)
            self.assertEqual((interval["nu12"][1], interval["verified"]), (0.325, False))
            self.assertEqual(interval["crossings"][1]["not_evidence"]["kind"], onp.FAILED_POINT)
            self.assertFalse(self.judge(interval)["justified"])

    def test_a_refit_without_an_admissibility_record_says_so(self):
        interval = self.interval(lambda nu, _h: FIT * self.rms(nu) ** 2)
        self.assertTrue(interval["verified"])
        self.assertEqual(interval["crossing_admissibility"], onp.ADMISSIBILITY_NOT_REPORTED)

    def test_another_minimum_between_nodes_within_the_level_is_another_region(self):
        other = point(-0.4567, math.sqrt(0.9 * self.LIMIT / FIT))
        refit = lambda nu, _h: point(nu, self.rms(nu))  # noqa: E731
        interval = self.interval(refit, [self.BEST, other])
        np.testing.assert_allclose(interval["nu12"], [0.27, 0.33], atol=1.0e-6)
        self.assertTrue(interval["other_regions_within"])
        self.assertFalse(self.judge(interval)["justified"])
        saved = self.interval(refit)  # as saved before: the other region was not seen
        self.assertFalse(saved["other_regions_within"])
        judged = self.judge(saved, points=grid(self.rms), minima=[self.BEST, other])
        self.assertTrue(any("[-0.457, -0.457]" in why for why in judged["not_justified_because"]))

    def test_the_diagnostic_range_is_not_the_statistical_interval(self):
        points = grid(self.rms)
        span = resolved(points, [self.BEST])["diagnostic_range"]
        interval = self.interval(lambda nu, _h: point(nu, self.rms(nu)))
        self.assertEqual((span["kind"], self.judge(interval)["kind"]), (onp.DIAGNOSTIC_KIND, onp.STATISTICAL_KIND))
        self.assertTrue(set(span["nu12"]) <= set(GRID))  # sampled points at the diagnostic level, not crossings
        self.assertGreater(span["nu12"][1], interval["nu12"][1])


class SavedTests(unittest.TestCase):
    """One small Ritz profile: 300 x 200 x 2 mm, E = 50, G12 = 4 GPa, nu12 = 0.3, noise-free, coarse grid."""

    @classmethod
    def setUpClass(cls):
        plate = rre.Plate(300.0, 200.0, 2.0, 180.0, 0.0, categories=(rre.MEASURED,) * 4 + (rre.DECLARED,),
                          inputs_source="synthetic test plate")
        hz = rft.Surrogate(onp._inputs(plate, 0.3, 0.08), 8, 20).frequencies(50000.0, 50000.0, 4000.0)
        observations = tuple(rft.Observation(k, float(hz[k - 1]), rft.FIT if k <= 8 else rft.HOLDOUT, k) for k in range(1, 11))
        cls.request = onp.ProfileRequest(plate, observations, 0.2, 0.1, degree=8, frequency_sd_ln=0.002, nu_step=0.1,
                                         ln_ratio_step=0.2, tracking_check=False)
        cls.block = onp.run_profile(cls.request)
        cls.source = {"experimental_file": "synthetic.unv", "experimental_path": "", "experimental_sha256": "0" * 64,
                      "experimental_size": 1, "modal_set_title": "synthetic", "other_fitted_sets": [],
                      "records": [[o.record, o.hz] for o in observations]}

    def reopened(self, change=None) -> dict:
        document = json.loads(json.dumps(onp.export_document(self.block)))
        if change is not None:
            change(document[onp.EXPORT_KEY])
        return onp.block_from_export(document)

    @staticmethod
    def earlier(saved) -> None:
        """The part as it was saved before PMI-01C2: no regions, no admissibility record."""
        for name in ("regions", "extent", "sampling"):
            saved["nu_resolution"]["diagnostic_range"].pop(name)
        for interval in saved["interval_evidence"].values():
            interval.pop("crossing_admissibility", None)

    def test_save_and_reopen_give_the_same_regions(self):
        self.assertTrue(self.block["nu_resolution"]["diagnostic_range"]["regions"])
        self.assertEqual(self.reopened(), self.block)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "nu.json"
            rm.write_nu(self.block, self.source, path)
            block, _source = rm.open_nu(path)
            self.assertEqual(block, self.block)
        text = rm.nu_summary_text(self.block, self.source)
        self.assertIn("not a proof of what is identifiable", text)
        self.assertNotIn(rm.NU_EARLIER_CROSSINGS, text)

    def test_an_earlier_file_opens_with_its_numbers_and_a_remark(self):
        block = self.reopened(self.earlier)
        self.assertEqual(block["nu_resolution"], self.block["nu_resolution"])  # the regions follow from the saved profile
        for name in ("declared_sd", "residual_sd"):
            self.assertEqual(block["interval_evidence"][name]["nu12"], self.block["interval_evidence"][name]["nu12"])
        self.assertTrue(block["statistics"]["declared_sd"]["justified"],
                        block["statistics"]["declared_sd"]["not_justified_because"])
        rows = {row[0]: row for row in rm.nu_interval_rows(block)}
        self.assertIn(rm.NU_EARLIER_CROSSINGS, rows["CONDITIONAL STATISTICAL INTERVAL with the declared SD"][3])

    def test_a_forged_region_is_not_read_and_a_forged_interval_is_refused(self):
        def one_region(saved):
            saved["nu_resolution"]["diagnostic_range"].update(regions=[], nu12=[-0.95, 0.95])

        self.assertEqual(self.reopened(one_region)["nu_resolution"], self.block["nu_resolution"])

        def across(saved):
            interval = saved["interval_evidence"]["declared_sd"]
            interval.update(nu12=[-0.95, 0.95], open=["lower", "upper"], crossings=[], verified=False)

        def through(saved):
            saved["interval_evidence"]["declared_sd"]["crossings"][0]["not_evidence"] = {"kind": onp.FAILED_POINT, "nu12": 0.2}

        for change, text in ((across, "it crosses the profile point"), (through, "a refit that is no evidence")):
            with self.assertRaisesRegex(rft.TuningRefused, text):
                self.reopened(change)

    def test_the_page_and_the_report_show_the_regions_apart(self):
        block = copy.deepcopy(self.block)
        points = grid(two_basins)
        block["nu_resolution"] = {**block["nu_resolution"], **resolved(points)}
        block["engineering_constants"]["best"] = None
        rows = rm.nu_interval_rows(block)
        self.assertEqual(rows[0][2], "2 separate regions")
        self.assertIn("not a supported range", rows[0][3])
        self.assertEqual([row[0].split(",")[0] for row in rows[1:3]], ["DIAGNOSTIC REGION 1 of 2", "DIAGNOSTIC REGION 2 of 2"])
        quantity = {row[0]: row for row in rm.nu_quantity_rows(block)}["nu12"]
        low, high = block["nu_resolution"]["diagnostic_range"]["regions"]
        self.assertEqual(quantity[3], f"{low['nu12'][0]:.4f} to {low['nu12'][1]:.4f} or {high['nu12'][0]:.4f} to "
                                      f"{high['nu12'][1]:.4f}")
        self.assertEqual({t[0]: t for t in rm.nu_tiles(block)}["nu12"][1], "range in 2 separate regions")
        self.assertIn("DIAGNOSTIC REGION 2 of 2", rm.nu_summary_text(block, self.source))
        self.assertTrue(rm.nu_profile_plot(block, 400, 200))

    def test_changed_holdout_frequencies_change_no_region_and_no_interval(self):
        moved = tuple(o if o.role == rft.FIT else rft.Observation(o.record, o.hz * 1.01, o.role, o.surrogate_rank)
                      for o in self.request.observations)
        other = onp.run_profile(onp.ProfileRequest(self.request.plate, moved, 0.2, 0.1, degree=8, frequency_sd_ln=0.002,
                                                   nu_step=0.1, ln_ratio_step=0.2, tracking_check=False))
        self.assertEqual(other["nu_resolution"]["diagnostic_range"], self.block["nu_resolution"]["diagnostic_range"])
        self.assertEqual(other["interval_evidence"], self.block["interval_evidence"])


if __name__ == "__main__":
    unittest.main()
