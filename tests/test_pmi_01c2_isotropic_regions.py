"""PMI-01C2-ISO (audit D-12): the nu regions of the isotropic plate profile stay apart, and the ranges of E and D hold
supported samples only.

Synthetic only. Most tests use written profile points (no solve); one small Ritz plate is estimated for the saved results.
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

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in ("src", "tests"):
    if str(ROOT / folder) not in sys.path:
        sys.path.insert(0, str(ROOT / folder))

from new_gui import research_tuning_model as rm  # noqa: E402
from services import orthotropic_nu_profile as onp  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from services import standalone_isotropic_plate as sip  # noqa: E402
import test_isotropic_plate_estimation as plates  # noqa: E402

LEVEL = rft.MISFIT_RMS
GRID = [round(sip.NU_LOW + k * sip.NU_STEP, 10) for k in range(140)]
RANK = {"practical_rank": 2}
WILD = 9.0e4  # an E that no supported sample has


def point(nu, rms, E=1.0e4, lost=(), boundary=None) -> dict:
    return {"nu": nu, "E": E, "G": sip.shear(E, nu), "D": sip.flexural_rigidity(E, nu, 2.0), "cost": 8.0 * rms * rms,
            "fit_rms_ln": rms, "holdout_rms_ln": None, "lost_fit_records": list(lost), "lost_branches": list(lost),
            "boundary": boundary}


def grid(rms, E=lambda nu: 1.0e4, lost=lambda nu: False) -> list:
    return [point(nu, rms(nu), E(nu), (3,) if lost(nu) else ()) for nu in GRID]


def two_basins(nu) -> float:
    return 0.1 * LEVEL + 0.1 * min(abs(nu + 0.5), abs(nu - 0.2))


def resolved(points, minima=None) -> dict:
    if minima is None:
        minima = sorted(points, key=lambda p: p["cost"])[:1]
    return sip.resolution(sip.NU_ESTIMATED, minima, points, RANK)


def spans(found) -> list:
    return [r["nu"] for r in found["interval"]["regions"]]


class RegionTests(unittest.TestCase):
    def test_one_connected_region(self):
        found = resolved(grid(lambda nu: 0.2 * abs(nu - 0.3)))
        span = found["interval"]
        self.assertEqual((found["verdict"], span["extent"]), (sip.NU_RESOLVED, onp.ONE_REGION))
        self.assertEqual(spans(found), [span["nu"]])
        self.assertEqual(span["regions"][0]["ends"], {"lower": onp.ABOVE_LEVEL, "upper": onp.ABOVE_LEVEL})
        self.assertEqual(found["notes"], [])
        self.assertIn("no proof that nu is identifiable", span["sampling"])

    def test_two_regions_stay_apart_with_their_own_e_and_d(self):
        points = grid(two_basins, lambda nu: WILD if abs(nu + 0.15) < 0.05 else 1.0e4 + 1.0e3 * nu)
        found = resolved(points)
        low, high = found["interval"]["regions"]
        self.assertLess(low["nu"][1], 0.0)
        self.assertGreater(high["nu"][0], 0.0)
        self.assertEqual(found["interval"]["extent"], onp.SEPARATE_REGIONS)
        for region in (low, high):
            held = [p for p in points if region["nu"][0] <= p["nu"] <= region["nu"][1]]
            for key in ("E", "D"):
                self.assertEqual(region[key], [min(p[key] for p in held), max(p[key] for p in held)])
        self.assertLess(low["E"][1], high["E"][0])
        self.assertLess(found["interval"]["E"][1], WILD)  # the rejected middle is in no range
        self.assertLess(found["interval"]["D"][1], sip.flexural_rigidity(WILD, 0.0, 2.0))
        self.assertTrue(any("2 separate regions, not one interval" in note for note in found["notes"]))

    def test_accepted_ends_with_a_rejected_interior_are_not_the_whole_range(self):
        found = resolved(grid(lambda nu: 0.1 * LEVEL + 0.05 * min(nu - sip.NU_LOW, sip.NU_HIGH - nu)))
        self.assertEqual((found["interval"]["touches"], len(spans(found))), (["lower", "upper"], 2))
        self.assertEqual(found["verdict"], sip.NU_NOT_RESOLVED)  # refused as before
        reason = next(text for text in found["reasons"] if "both ends" in text)
        self.assertNotIn("WHOLE", reason)
        self.assertIn("2 region(s)", reason)

    def test_a_flat_followed_profile_is_the_whole_range(self):
        found = resolved(grid(lambda nu: 0.1 * LEVEL + 1.0e-3 * abs(nu - 0.3)))
        self.assertTrue(any("WHOLE range" in text for text in found["reasons"]))
        self.assertEqual(spans(found), [[sip.NU_LOW, sip.NU_HIGH]])

    def test_a_lost_fit_branch_separates_regions_and_is_in_no_range(self):
        def lost(nu):
            return abs(nu) < 0.105

        found = resolved(grid(lambda nu: 0.1 * LEVEL + 1.0e-3 * abs(nu - 0.3), lambda nu: WILD if lost(nu) else 1.0e4, lost))
        span = found["interval"]
        self.assertEqual(spans(found), [[-0.9, -0.11], [0.11, 0.49]])
        self.assertEqual(span["regions"][0]["ends"]["upper"], onp.INADMISSIBLE_POINT)
        self.assertEqual(span["E"], [1.0e4, 1.0e4])
        self.assertEqual([(r["nu"], r["E"]) for r in span["unsupported"]], [([-0.1, 0.1], [WILD, WILD])])
        self.assertFalse(any("WHOLE" in text for text in found["reasons"]))

    def test_leaving_lost_points_out_makes_no_verdict_milder(self):
        found = resolved(grid(lambda nu: 0.1 * LEVEL + 1.0e-3 * abs(nu - 0.3), lost=lambda nu: nu < -0.495))
        self.assertEqual(spans(found), [[-0.49, 0.49]])
        self.assertEqual((found["verdict"], found["interval"]["touches"]), (sip.NU_NOT_RESOLVED, ["lower", "upper"]))

    def test_a_failed_point_ends_a_region(self):
        for value in (math.nan, math.inf, None):
            points = grid(lambda nu: 0.1 * LEVEL + 1.0e-3 * abs(nu - 0.3))
            points[GRID.index(0.1)].update(E=value, D=value, fit_rms_ln=value)
            found = resolved(points, [points[GRID.index(0.3)]])
            self.assertEqual(spans(found), [[-0.9, 0.09], [0.11, 0.49]])
            self.assertEqual(found["interval"]["regions"][0]["ends"]["upper"], onp.FAILED_POINT)
            self.assertEqual(found["interval"]["E"], [1.0e4, 1.0e4])


class RefinedMinimumTests(unittest.TestCase):
    def test_an_off_grid_minimum_is_a_region_of_its_own(self):
        found = resolved(grid(lambda nu: 2.5 * LEVEL), [point(0.3123, 0.1 * LEVEL, 12345.0)])
        self.assertEqual(spans(found), [[0.3123, 0.3123]])
        self.assertEqual(found["interval"]["E"], [12345.0, 12345.0])

    def test_a_minimum_extends_its_region_but_does_not_bridge_a_gap(self):
        points = grid(two_basins)
        best = min(points, key=lambda p: p["cost"])
        edge = spans(resolved(points))[0][1]
        self.assertEqual(spans(resolved(points, [best, point(edge + 0.004, 0.9 * LEVEL)]))[0][1], edge + 0.004)
        inside = resolved(points, [best, point(-0.153, 0.5 * LEVEL)])  # in the middle of the gap
        self.assertEqual(len(spans(inside)), 3)

    def test_a_lost_minimum_between_followed_nodes_is_a_gap(self):
        points = grid(lambda nu: 0.1 * LEVEL + 1.0e-3 * abs(nu - 0.3))
        found = resolved(points, [points[GRID.index(0.3)], point(0.1023, 0.1 * LEVEL, WILD, (3,))])
        self.assertEqual(spans(found), [[-0.9, 0.1], [0.11, 0.49]])
        self.assertEqual(found["interval"]["E"], [1.0e4, 1.0e4])

    def test_a_minimum_on_a_node(self):
        k = GRID.index(0.3)
        for shift in (0.0, 5.0e-8, -5.0e-8):
            points = grid(lambda nu: 0.2 * LEVEL + 0.01 * abs(nu - 0.3))
            points[k] = point(0.3, 3.0 * LEVEL, WILD)
            best = point(0.3 + shift, 0.1 * LEVEL)
            found = resolved(points, [best])
            self.assertEqual(len(spans(found)), 1, shift)  # the better solution at that nu stands
            self.assertEqual(found["interval"]["E"], [1.0e4, 1.0e4])
            points[k] = point(0.3, 0.05 * LEVEL, WILD, (3,))  # the node lost a branch: the minimum joins no neighbour
            self.assertEqual(spans(resolved(points, [best]))[1], [0.3 + shift] * 2, shift)
            self.assertEqual(len(spans(resolved(points, [best]))), 3)


class EmptyTests(unittest.TestCase):
    def test_no_profile_and_no_minimum_give_no_range_and_no_error(self):
        for points, minima in (([], []), (grid(two_basins), []), ([], [point(0.3, math.nan)])):
            found = resolved(points, minima)
            self.assertEqual(found["verdict"], sip.NU_NOT_RESOLVED)
            self.assertTrue(found["reasons"])
        self.assertIsNone(resolved([], [])["interval"]["E"])

    def test_a_profile_without_a_followed_point_supports_nothing(self):
        found = resolved(grid(lambda nu: 0.1 * LEVEL, lost=lambda nu: True))
        span = found["interval"]
        self.assertEqual((span["regions"], span["nu"], span["E"], span["D"], span["extent"]), ([], None, None, None, None))
        self.assertEqual(found["verdict"], sip.NU_NOT_RESOLVED)
        self.assertEqual([r["nu"] for r in span["unsupported"]], [[sip.NU_LOW, sip.NU_HIGH]])
        self.assertTrue(any("No nu is supported" in note for note in found["notes"]))


class VerdictTests(unittest.TestCase):
    """PMI-01C2-ISO-F1: a unique nu only where the profile supports one region and the reported point in it."""

    @staticmethod
    def near(nu) -> float:
        return 0.1 * LEVEL + 0.2 * abs(nu - 0.3)

    def refused(self, found, text, regions) -> None:
        self.assertEqual(found["verdict"], sip.NU_NOT_RESOLVED)
        self.assertEqual(len(spans(found)), regions)
        self.assertEqual(len(found["reasons"]), 1, found["reasons"])  # nothing else refuses it
        self.assertIn(text, found["reasons"][0])

    def test_one_supported_region_with_its_minimum_stays_resolved(self):
        for minima in (None, [point(0.3041, 0.05 * LEVEL)]):
            found = resolved(grid(self.near), minima)
            self.assertEqual((found["verdict"], found["reasons"], len(spans(found))), (sip.NU_RESOLVED, [], 1))

    def test_two_regions_with_one_listed_minimum_are_not_resolved(self):
        self.refused(resolved(grid(two_basins)), "2 separate regions of nu", 2)
        points = [point(p["nu"], p["fit_rms_ln"], lost=(3,) if p["nu"] == 0.33 else ()) for p in grid(self.near)]
        self.refused(resolved(points), "2 separate regions of nu", 2)  # one basin, cut by a lost branch

    def test_no_supported_region_is_not_resolved(self):
        self.refused(resolved([], [point(0.3, 0.1 * LEVEL)]), "No nu of the sampled profile is supported", 0)
        failed = point(0.3, 0.1 * LEVEL)
        failed["E"] = math.nan
        self.refused(resolved(grid(lambda nu: 2.5 * LEVEL), [failed]), "No nu of the sampled profile is supported", 0)

    def test_an_unsupported_best_point_is_not_resolved(self):
        points = grid(lambda nu: 2.5 * LEVEL)
        best = point(0.3, 0.1 * LEVEL)
        for bad in (point(0.3, 0.05 * LEVEL, lost=(3,)), point(0.3, math.nan)):
            points[GRID.index(0.3)] = bad  # the profile at the nu of the best point is no evidence
            self.refused(resolved(points, [best]), "is not supported by the profile", 1)
        points[GRID.index(0.3)] = point(0.3, 0.1 * LEVEL)
        failed = point(0.3, 0.1 * LEVEL)
        failed["D"] = math.nan
        self.refused(resolved(points, [failed]), "is not supported by the profile", 1)


class ResultTests(unittest.TestCase):
    """A 300 x 200 mm plate with E = 42.1 GPa and nu = 0.31, estimated once with its shapes left out."""

    @classmethod
    def setUpClass(cls):
        cls.case = plates.case((300.0, 200.0), 4.21e4, 0.31, by_shape=False)
        cls.block = plates.estimate(cls.case, shapes=False)

    def replaced(self, points) -> dict:
        """The block with another profile, completed by the service."""
        block = copy.deepcopy(self.block)
        block["profile"] = [{**p, "holdout_rms_ln": None} for p in points]
        best = min((p for p in points), key=lambda p: p["cost"])
        shared = {key: block["best"][key] for key in ("residual", "rank_now", "lowest_step_mac")}
        far = [p for p in points if p["nu"] > 0.0]
        minima = [best] + ([min(far, key=lambda p: p["cost"])] if best["nu"] < 0.0 else [])
        block["minima"] = [{**shared, **m} for m in minima]
        block["best"] = {**shared, **best}
        return sip.complete(block)

    def test_a_valid_estimated_nu_is_resolved_as_before(self):
        self.assertEqual(self.block["nu_resolution"]["verdict"], sip.NU_RESOLVED)
        self.assertAlmostEqual(self.block["best"]["nu"], 0.31, places=5)
        self.assertEqual(len(spans(self.block["nu_resolution"])), 1)
        values = {row["quantity"]: row for row in self.block["quantities"]}
        self.assertEqual((values["nu"]["value"], values["E"]["value"]), (self.block["best"]["nu"], self.block["best"]["E"]))

    def test_the_fixed_nu_route_has_no_regions_and_the_closed_form_value(self):
        block = plates.estimate(self.case, sip.NU_FIXED, 0.31, shapes=False)
        self.assertEqual(block["nu_resolution"], {
            "verdict": sip.NU_HELD, "reasons": ["nu is declared and held; it is not identified by this estimation."],
            "notes": [], "competing": [], "interval": None})
        values = {row["quantity"]: row for row in block["quantities"]}
        self.assertAlmostEqual(values["E"]["value"] / 4.21e4, 1.0, places=9)
        self.assertNotIn("regions", values["E"])
        self.assertIsNone(rm.isotropic_profile_plot(block))
        self.assertNotIn("diagnostic level (", rm.isotropic_notes_text(block))

    def test_changed_holdout_frequencies_change_no_region(self):
        moved = [o if o.role == rft.FIT else rft.Observation(o.record, o.hz * 1.01, o.role, o.surrogate_rank)
                 for o in self.case["observations"]]
        pset = plates.spe.modal_set(experimental_file="s", experimental_sha256="a" * 64,
                                    records=[(o.record, o.hz) for o in moved])
        other = sip.run_estimation(pset, self.case["plate"], moved, sip.NU_ESTIMATED, plates.REFERENCE_NU)
        self.assertNotEqual(other["best"]["holdout_rms_ln"], self.block["best"]["holdout_rms_ln"])
        self.assertEqual(other["nu_resolution"], self.block["nu_resolution"])

    def test_tables_tiles_notes_plot_and_report_show_the_regions_apart(self):
        block = self.replaced(grid(two_basins, lambda nu: WILD if abs(nu + 0.15) < 0.05 else 1.0e4 + 1.0e3 * nu))
        regions = block["nu_resolution"]["interval"]["regions"]
        self.assertEqual(len(regions), 2)
        rows = {row[0]: row for row in rm.isotropic_quantity_rows(block)}
        shown = " or ".join("{:.3f} to {:.3f}".format(*r["nu"]) for r in regions)
        self.assertEqual(rows["nu (Poisson ratio)"][1], f"NOT RESOLVED: {shown} not told apart")
        self.assertTrue(rows["E (Young's modulus)"][1].startswith(
            " or ".join("{:.0f} to {:.0f}".format(*r["E"]) for r in regions) + " MPa ("))
        self.assertIn("each separate region of nu", rows["D (flexural rigidity)"][3])
        tiles = {tile[0]: tile for tile in rm.isotropic_tiles(block)}
        for caption in ("nu (Poisson ratio)", "E (Young's modulus)", "D (flexural rigidity)"):
            self.assertEqual(tiles[caption][1:], ("range in 2 separate regions", "NOT RESOLVED, range shown", rm.WARN))
        notes = rm.isotropic_notes_text(block)
        self.assertIn("support 2 separate regions, not one range", notes)
        self.assertIn("This is not a confidence interval", notes)
        report = " ".join(rm.isotropic_summary_text(block).split())
        for text in (shown, "support 2 separate regions, not one range", "no proof that nu is identifiable"):
            self.assertIn(text, report)
        for text in (*rows["E (Young's modulus)"], notes):
            self.assertNotIn("90000", text)
        self.assertTrue(rm.isotropic_profile_plot(block, 400, 200))

    def test_an_unsupported_profile_shows_no_range_as_a_result(self):
        block = self.replaced(grid(lambda nu: 0.1 * LEVEL + 0.1 * abs(nu - 0.2), lost=lambda nu: True))
        values = {row["quantity"]: row for row in block["quantities"]}
        for key in ("nu", "E", "D"):
            self.assertEqual((values[key]["value"], values[key]["range"], values[key]["regions"]), (None, None, []))
            self.assertEqual(values[key]["status"], sip.NU_NOT_RESOLVED)
        for row in rm.isotropic_quantity_rows(block)[:3]:
            self.assertTrue(row[1].startswith("NOT RESOLVED: no supported range (FIT branch not followed, not evidence: "), row)
        self.assertEqual({t[2] for t in rm.isotropic_tiles(block)[:3]}, {"NOT RESOLVED, no supported range"})
        self.assertIn("no sampled nu is supported", rm.isotropic_summary_text(block))
        self.assertIn("FIT branch not followed", rm.isotropic_minima_rows(block)[0][7])

    def one_minimum(self) -> dict:
        """Two supported regions, only the lowest minimum listed."""
        block = self.replaced(grid(two_basins, lambda nu: 1.0e4 + 1.0e3 * nu))
        block["minima"] = block["minima"][:1]
        return sip.complete(block)

    def test_two_regions_with_one_minimum_withhold_the_unique_values(self):
        block = self.one_minimum()
        self.assertEqual((block["nu_resolution"]["verdict"], len(block["minima"])), (sip.NU_NOT_RESOLVED, 1))
        self.assertEqual(block["nu_resolution"]["competing"], [])
        values = {row["quantity"]: row for row in block["quantities"]}
        self.assertNotIn("G", values)
        for key in ("nu", "E", "D"):
            self.assertEqual((values[key]["value"], len(values[key]["regions"])), (None, 2))
        self.assertEqual(block["presentation"]["verdict"], sip.DIAGNOSTIC_ONLY)
        self.assertIn("2 separate regions of nu", block["statements"][1][2])
        self.assertIsNotNone(block["identifiability"]["statistical_sd"])  # the calculated value stays in the record
        self.assertIn("Statistical SD: not given, nu is not resolved.", rm.isotropic_notes_text(block))
        self.assertIn("Statistical SD (conditional on the model", rm.isotropic_notes_text(self.block))
        self.assertNotIn("nu ±", rm.isotropic_summary_text(block))

    def test_holdout_values_do_not_change_the_refusal(self):
        block = self.one_minimum()
        moved = copy.deepcopy(block)
        for k, p in enumerate(moved["profile"]):
            p["holdout_rms_ln"] = 0.001 * k
        self.assertEqual(sip.complete(moved)["nu_resolution"], block["nu_resolution"])

    def test_a_file_saved_as_resolved_opens_as_not_resolved_without_a_calculation(self):
        block = self.one_minimum()
        document = json.loads(json.dumps(sip.export_document(block)))
        document[sip.EXPORT_KEY]["nu_resolution"].update(verdict=sip.NU_RESOLVED, reasons=[])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "earlier.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            before = path.read_bytes()
            stop = AssertionError("a saved result is not calculated again")
            with mock.patch.object(sip, "point", side_effect=stop), mock.patch.object(rre, "_solve", side_effect=stop):
                opened = rm.open_isotropic(path)
            self.assertEqual(path.read_bytes(), before)
        for key in ("profile", "minima", "best", "identifiability", "nu_resolution", "quantities", "presentation"):
            self.assertEqual(json.loads(json.dumps(opened[key])), json.loads(json.dumps(block[key])), key)

    def earlier(self, block) -> dict:
        """The document as an earlier version saved it: one span, no regions."""
        document = json.loads(json.dumps(sip.export_document(block)))
        part = document[sip.EXPORT_KEY]
        for name in ("regions", "unsupported", "sampling", "extent"):
            part["nu_resolution"]["interval"].pop(name)
        for row in part["quantities"]:
            for name in ("regions", "unsupported", "extent"):
                row.pop(name, None)
        part["nu_resolution"]["interval"].update(nu=[-0.9, 0.49], E=[1.0e4, WILD])
        return document

    def test_an_earlier_file_keeps_its_facts_and_gets_the_regions_without_a_calculation(self):
        for block in (self.block, self.replaced(grid(two_basins))):
            with tempfile.TemporaryDirectory() as folder:
                path, again = Path(folder) / "earlier.json", Path(folder) / "again.json"
                path.write_text(json.dumps(self.earlier(block)), encoding="utf-8")
                before = path.read_bytes()
                stop = AssertionError("a saved result is not calculated again")
                with mock.patch.object(sip, "point", side_effect=stop), mock.patch.object(rre, "_solve", side_effect=stop):
                    opened = rm.open_isotropic(path)
                    rm.write_isotropic(opened, again)
                    second = rm.open_isotropic(again)
                self.assertEqual(path.read_bytes(), before)
            for key in ("profile", "minima", "best", "rows", "nu_resolution", "quantities", "presentation", "statements"):
                self.assertEqual(json.loads(json.dumps(opened[key])), json.loads(json.dumps(block[key])), key)
                self.assertEqual(second[key], opened[key], key)


if __name__ == "__main__":
    unittest.main()
