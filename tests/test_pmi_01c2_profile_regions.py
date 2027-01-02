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
from unittest import mock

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


class VerdictTests(unittest.TestCase):
    """PMI-01C2-ISO-F1: a unique nu12 only where the profile supports one region and the reported point in it."""

    @staticmethod
    def near(nu) -> float:
        return 0.1 * LEVEL + 0.1 * abs(nu - 0.3)

    def refused(self, found, text, regions) -> None:
        self.assertEqual(found["verdict"], onp.NU_NOT_RESOLVED)
        self.assertEqual(len(found["diagnostic_range"]["regions"]), regions)
        self.assertEqual(len(found["reasons"]), 1, found["reasons"])  # nothing else refuses it
        self.assertIn(text, found["reasons"][0])

    def test_one_supported_region_with_its_minimum_stays_resolved(self):
        for minima in (None, [point(0.3041, 0.05 * LEVEL)]):
            found = resolved(grid(self.near), minima)
            self.assertEqual((found["verdict"], found["reasons"]), (onp.NU_RESOLVED, []))
            self.assertEqual(len(found["diagnostic_range"]["regions"]), 1)

    def test_two_regions_with_one_listed_minimum_are_not_resolved(self):
        self.refused(resolved(grid(two_basins)), "2 separate regions of nu12", 2)
        self.refused(resolved(grid(self.near, bad=((0.35, 0.35),))), "2 separate regions of nu12", 2)

    def test_no_supported_region_is_not_resolved(self):
        self.refused(resolved([], [point(0.3, 0.1 * LEVEL)]), "No nu12 of the sampled profile is supported", 0)
        failed = point(0.3, 0.1 * LEVEL, cost=math.nan)
        self.refused(resolved(grid(lambda nu: 2.0 * LEVEL), [failed]), "No nu12 of the sampled profile is supported", 0)

    def test_an_unsupported_best_point_is_not_resolved(self):
        failed = point(0.31, 0.05 * LEVEL, cost=math.nan)
        self.refused(resolved(grid(self.near), [failed]), "is not supported by the profile", 1)
        points = grid(lambda nu: 2.0 * LEVEL)
        for bad in (point(0.3, 0.05 * LEVEL, False), point(0.3, math.nan)):
            points[GRID.index(0.3)] = bad  # the profile at the nu12 of the best point is no evidence
            self.refused(resolved(points, [point(0.3, 0.1 * LEVEL)]), "is not supported by the profile", 1)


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
        judged = self.judge(interval)
        self.assertEqual((judged["justified"], judged["not_justified_because"]),
                         (False, ["the refits at the interval ends did not report their admissibility"]))

    def test_an_interval_without_the_admissibility_record_keeps_its_ends_and_is_not_justified(self):
        interval = self.interval(lambda nu, _h: point(nu, self.rms(nu)))
        interval.pop("crossing_admissibility")
        judged = self.judge(interval)
        self.assertFalse(judged["justified"])
        self.assertEqual(judged["interval"], interval)
        self.assertTrue(all("was not recorded" in why for why in judged["not_justified_because"]))

    def test_incomplete_or_contradictory_crossing_evidence_is_not_justified(self):
        good = self.interval(lambda nu, _h: point(nu, self.rms(nu)))

        def crossing(k, **change):
            return lambda i: i["crossings"][k].update(change)

        changes = {
            "one end only": lambda i: i["crossings"].pop(),
            "no crossing": lambda i: i["crossings"].clear(),
            "one side twice": lambda i: i["crossings"].__setitem__(1, copy.deepcopy(i["crossings"][0])),
            "three crossings": lambda i: i["crossings"].append(copy.deepcopy(i["crossings"][0])),
            "interval not verified": lambda i: i.update(verified=False),
            "no evidence": crossing(0, not_evidence={"kind": onp.FAILED_POINT, "nu12": 0.26}),
            "inner refit above": crossing(0, g_inside=1.0),
            "outer refit within": crossing(0, g_outside=-1.0),
            "interior above": crossing(1, interior=[-1.0, 1.0, -1.0]),
            "interior too short": crossing(1, interior=[-1.0]),
            "no interior": lambda i: i["crossings"][1].pop("interior"),
            "no value": lambda i: i["crossings"][1].pop("g_outside"),
            "not finite": crossing(1, g_end=math.nan),
            "no bracket": lambda i: i["crossings"][1].pop("bracket"),
            "bracket the wrong way": lambda i: i["crossings"][1]["bracket"].reverse(),
            "end outside its bracket": lambda i: i.update(nu12=[0.2, i["nu12"][1]]),
            "without the minimum": lambda i: i.update(nu12=[0.31, i["nu12"][1]]),
        }
        self.assertTrue(self.judge(good)["justified"])
        for name, change in changes.items():
            with self.subTest(name):
                interval = copy.deepcopy(good)
                change(interval)
                judged = self.judge(interval)
                self.assertFalse(judged["justified"])
                self.assertTrue(any("incomplete or contradicts itself" in why for why in judged["not_justified_because"]),
                                judged["not_justified_because"])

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
        self.assertNotIn(rm.NU_HISTORICAL, text)
        declared = self.block["statistics"]["declared_sd"]
        self.assertTrue(declared["justified"], declared["not_justified_because"])
        shown = "{:.4f} to {:.4f}".format(*declared["interval"]["nu12"])
        self.assertEqual({row[0]: row for row in rm.nu_quantity_rows(self.block)}["nu12"][4], shown)
        self.assertEqual(self.row(self.block)[2], shown)

    @staticmethod
    def row(block) -> tuple:
        return {row[0]: row for row in rm.nu_interval_rows(block)}["CONDITIONAL STATISTICAL INTERVAL with the declared SD"]

    def test_an_earlier_file_opens_with_its_interval_as_historical_and_not_justified(self):
        block = self.reopened(self.earlier)
        self.assertEqual(block["nu_resolution"], self.block["nu_resolution"])  # the regions follow from the saved profile
        for name in ("declared_sd", "residual_sd"):
            self.assertEqual(block["interval_evidence"][name]["nu12"], self.block["interval_evidence"][name]["nu12"])
        declared = block["statistics"]["declared_sd"]
        self.assertFalse(declared["justified"])
        self.assertEqual(declared["not_justified_because"],  # nothing else is wrong with it
                         ["the admissibility of the refits at the interval ends was not recorded (saved by an earlier version)"])

    def test_historical_ends_read_the_same_in_every_table_and_in_the_report(self):
        block = self.reopened(self.earlier)
        ends = "{:.4f} to {:.4f}".format(*block["interval_evidence"]["declared_sd"]["nu12"])
        primary = {row[0]: row for row in rm.nu_quantity_rows(block)}["nu12"][4]
        detail = self.row(block)
        self.assertEqual(primary, f"not justified; {rm.NU_HISTORICAL} (declared SD): {ends}")
        self.assertEqual(detail[2], f"{rm.NU_HISTORICAL}: {ends}")
        self.assertTrue(detail[3].startswith("NOT JUSTIFIED: " + rm.NU_HISTORICAL_TEXT))
        text = rm.nu_summary_text(block, self.source)
        for shown in (primary, detail[2], "not a currently justified confidence interval"):
            self.assertIn(shown, " ".join(text.split()))
        self.assertNotIn("justified; 95%", " ".join(text.split()))

    def test_a_historical_file_is_opened_without_a_calculation_and_stays_historical_when_saved_again(self):
        with tempfile.TemporaryDirectory() as folder:
            path, again = Path(folder) / "earlier.json", Path(folder) / "again.json"
            document = json.loads(json.dumps(rm.nu_export_document(self.block, self.source)))
            self.earlier(document["profile"][onp.EXPORT_KEY])
            path.write_text(json.dumps(document), encoding="utf-8")
            before = path.read_bytes()
            stop = AssertionError("a saved result is not calculated again")
            with mock.patch.object(onp, "run_profile", side_effect=stop), mock.patch.object(rre, "_solve", side_effect=stop), \
                    mock.patch.object(onp, "_interval", side_effect=stop):
                block, source = rm.open_nu(path)
                rm.write_nu(block, source, again)
                second, _source = rm.open_nu(again)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(second, block)
            self.assertEqual(second["interval_evidence"], json.loads(before)["profile"][onp.EXPORT_KEY]["interval_evidence"])
            saved = json.loads(again.read_text(encoding="utf-8"))["profile"][onp.EXPORT_KEY]
            self.assertFalse(saved["statistics"]["declared_sd"]["justified"])
            self.assertIn(rm.NU_HISTORICAL, again.with_suffix(".txt").read_text(encoding="utf-8"))

    def test_an_interval_whose_refits_gave_no_admissibility_shows_no_numbers(self):
        def cost_only(saved):
            for interval in saved["interval_evidence"].values():
                interval["crossing_admissibility"] = onp.ADMISSIBILITY_NOT_REPORTED

        block = self.reopened(cost_only)
        self.assertFalse(block["statistics"]["declared_sd"]["justified"])
        self.assertEqual(self.row(block)[2], "not given")
        self.assertEqual({row[0]: row for row in rm.nu_quantity_rows(block)}["nu12"][4],
                         "not given: not statistically justified")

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

    @staticmethod
    def second_region(saved) -> None:
        """The profile point next to nu12 = -0.25 fits within the level too, with no minimum listed there."""
        p = min(saved["profile"], key=lambda p: abs(p["nu"] + 0.25))
        p["residual"] = {record: 0.5 * value for record, value in p["residual"].items()}
        p.update(cost=0.25 * p["cost"], fit_rms_ln=0.5 * p["fit_rms_ln"], holdout_rms_ln=0.5 * p["holdout_rms_ln"])
        saved["minima"] = saved["minima"][:1]

    def test_two_regions_with_one_minimum_withhold_constants_and_intervals_also_in_a_saved_file(self):
        document = json.loads(json.dumps(rm.nu_export_document(self.block, self.source)))
        self.assertEqual(document["profile"][onp.EXPORT_KEY]["nu_resolution"]["verdict"], onp.NU_RESOLVED)
        self.second_region(document["profile"][onp.EXPORT_KEY])  # the saved verdict still says resolved
        with tempfile.TemporaryDirectory() as folder:
            path, again = Path(folder) / "earlier.json", Path(folder) / "again.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            before = path.read_bytes()
            stop = AssertionError("a saved result is not calculated again")
            with mock.patch.object(onp, "run_profile", side_effect=stop), mock.patch.object(rre, "_solve", side_effect=stop), \
                    mock.patch.object(onp, "_interval", side_effect=stop):
                block, source = rm.open_nu(path)
                rm.write_nu(block, source, again)
                self.assertEqual(rm.open_nu(again)[0], block)
            self.assertEqual(path.read_bytes(), before)
        found = block["nu_resolution"]
        self.assertEqual((found["verdict"], len(found["diagnostic_range"]["regions"]), len(block["minima"])),
                         (onp.NU_NOT_RESOLVED, 2, 1))
        self.assertEqual(len(found["reasons"]), 1, found["reasons"])
        self.assertIsNone(block["engineering_constants"]["best"])
        declared = block["statistics"]["declared_sd"]
        self.assertEqual((declared["justified"], declared["not_justified_because"]), (False, ["nu12 is not resolved"]))
        self.assertEqual(block["interval_evidence"], self.block["interval_evidence"])  # the calculated evidence stays
        rows = {row[0]: row for row in rm.nu_quantity_rows(block)}
        for name in ("E1 = E2 (MPa)", "G12 (MPa)", "nu12"):
            self.assertEqual(rows[name][1], "NOT RESOLVED")
            self.assertIn(" or ", rows[name][3])
        self.assertEqual(rows["nu12"][4], "not given: not statistically justified")
        self.assertEqual(self.row(block)[2], "not given")

    def test_without_a_region_the_tiles_name_no_range(self):
        block = copy.deepcopy(self.block)
        block["nu_resolution"] = resolved([], [point(0.3, 0.1 * LEVEL)])
        block["engineering_constants"]["best"] = None
        self.assertEqual({t[0]: t for t in rm.nu_tiles(block)}["nu12"][1:3],
                         ("no supported range", "NOT RESOLVED, no supported range"))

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
