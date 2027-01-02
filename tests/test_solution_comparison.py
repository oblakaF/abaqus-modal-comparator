"""GUI-PREVIEW-R2: measurement points kept in the modal file, and the competing solutions side by side at their own values.

Synthetic: shapes and frequencies are the Ritz model's own at known constants; no Abaqus, no measured data."""

from __future__ import annotations

import json
import math
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

from test_plate_direct_shape_review import ORTHOTROPIC, SAME_SESSION, _Known, grid, mode, plate_of
from services import registered_ritz_estimation as rre
from services import registered_ritz_uncertainty as rru
from services import research_frequency_tuning as rft
from services import standalone_plate_estimation as spe

ANGLE, CORNER = 38.0, (21.0, -172.0)  # the truth of the placement: degrees, mm


def scanned(xy, angle=ANGLE, corner=CORNER, turn=1, unit=1000.0):
    """Plate positions (mm) as a scanner writes them: turned, shifted, in metres, at a constant depth."""
    a = math.radians(angle)
    along, across = np.array([math.cos(a), math.sin(a)]), turn * np.array([-math.sin(a), math.cos(a)])
    flat = np.asarray(corner) + xy[:, :1] * along + xy[:, 1:] * across
    return np.column_stack((flat, np.full(len(flat), -900.0))) / unit


def modes_at(ids, xyz):
    item = mode(1, 100.0, ids, np.ones(len(ids)))
    item.coordinates = np.asarray(xyz, dtype=float)
    return [item]


class EmbeddedPoints(unittest.TestCase):
    def setUp(self):
        self.plate = plate_of()
        self.ids, self.xy = grid(self.plate)

    def found(self, xyz, **metadata):
        return spe.embedded_geometry(modes_at(self.ids, xyz), metadata)

    def test_the_stated_placement_gives_the_positions_on_the_plate(self):
        for turn in (1, -1):
            geometry, missing = self.found(scanned(self.xy, turn=turn), length_scale=1.0)
            self.assertEqual((missing, geometry.unit_mm), ("", 1000.0))
            for corner in (CORNER, None):  # the grid of this plate is centred, so both statements are true
                placed = spe.placed_points(geometry, spe.GeometryPlacement(1000.0, ANGLE, turn, corner), 400.0, 250.0)
                np.testing.assert_allclose(placed, self.xy, atol=1e-6)
            outline = spe.plate_outline(spe.GeometryPlacement(1000.0, ANGLE, turn, None), geometry, 400.0, 250.0)
            np.testing.assert_allclose(outline[0], CORNER, atol=1e-6)

    def test_another_statement_gives_other_positions_and_nothing_corrects_it(self):
        geometry, _missing = self.found(scanned(self.xy), length_scale=1.0)
        turned = spe.placed_points(geometry, spe.GeometryPlacement(1000.0, ANGLE + 90.0, 1, None), 400.0, 250.0)
        self.assertGreater(np.abs(turned - self.xy).max(), 50.0)

    def test_what_is_missing_is_said_exactly_and_nothing_is_invented(self):
        flat = scanned(self.xy)
        deep, double, holes = flat.copy(), flat.copy(), flat.copy()
        deep[0, 2] += 0.05
        double[1] = double[0]
        holes[3, 0] = np.nan
        for xyz, word in ((deep, "depth"), (double, "same x and y"), (holes, "incomplete"), (np.zeros_like(flat), "same x and y")):
            geometry, missing = self.found(xyz)
            self.assertIsNone(geometry)
            self.assertIn(word, missing)
        on_line = np.column_stack((np.arange(len(flat), dtype=float), 2.0 * np.arange(len(flat)), np.zeros(len(flat))))
        self.assertIn("one line", self.found(on_line)[1])
        self.assertIn("dataset 2420", self.found(flat, local_coordinate_system_diagnostics={
            "coordinate_system_dataset_2420_present": True})[1])
        bare = [SimpleNamespace(node_ids=None, coordinates=None)]
        self.assertIn("no coordinates", spe.embedded_geometry(bare)[1])
        self.assertIsNone(self.found(flat)[0].unit_mm)  # a file without a unit record: the user states the unit

    def test_a_placement_that_cannot_be_used_is_refused(self):
        pset = SimpleNamespace(geometry=self.found(scanned(self.xy))[0], geometry_problem="", source={})
        for placement in (spe.GeometryPlacement(0.0, 0.0), spe.GeometryPlacement(1.0, math.nan), spe.GeometryPlacement(1.0, 0.0, 0)):
            with self.assertRaises(rre.EstimationRefused):
                spe.embedded_mapping(pset, placement, 400.0, 250.0)


class Comparison(_Known):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        true = dict(zip(("E1", "E2", "G12"), ORTHOTROPIC), nu12=0.3)
        cls.solutions = [{"number": k, "values": values, "ranks": {r: r for r in range(1, 8)}} for k, values in
                         enumerate((true, {**true, "E1": true["E2"], "E2": true["E1"]}), start=1)]
        cls.observations = [rft.Observation(r, hz, rft.FIT if r < 7 else rft.HOLDOUT if r == 7 else rft.EXCLUDED, r if r < 8 else 0)
                            for r, hz in cls.pset.records]
        with mock.patch.object(rft, "run_tuning", side_effect=AssertionError("fitted")):
            cls.compared = cls.compare(cls.mapping, SAME_SESSION)

    @classmethod
    def compare(cls, mapping=None, statement=None, plate=None):
        return spe.compare_solutions(cls.pset, plate or cls.plate, "E1_E2_G12", cls.solutions, cls.observations, 14, mapping,
                                     statement)

    def test_every_solution_is_shown_at_its_own_fitted_values(self):
        true, other = self.compared["solutions"]
        for row in true["rows"][:7]:
            self.assertAlmostEqual(row["model_hz"] / row["exp_hz"], 1.0, places=6)
        self.assertIsNone(true["rows"][7]["rank"])
        self.assertGreater(min(true["shapes"]["mac"][k][k] for k in range(8)), 0.999)
        self.assertLess(min(other["shapes"]["mac"][k][k] for k in range(8)), 0.9)
        self.assertGreater(max(abs(a["model_hz"] / a["exp_hz"] - 1.0) for a in other["rows"][:7]), 0.01)
        # the entered reference constants of the plate take no part
        elsewhere = self.compare(self.mapping, SAME_SESSION, plate_of(reference=(1000.0, 1000.0, 1000.0)))
        self.assertEqual(elsewhere["solutions"], self.compared["solutions"])

    def test_the_sensitivities_follow_the_square_root_of_the_stiffness(self):
        for row in self.compared["solutions"][0]["rows"][:7]:
            slopes = row["sensitivity"]
            self.assertAlmostEqual(slopes["E1"] + slopes["E2"] + slopes["G12"], 0.5, places=5)
        values = self.solutions[0]["values"]
        up, down = (rre._solve(rre.plate_inputs(self.plate), 14, 12, (values["E1"], values["E2"], values["G12"] * f)).frequencies_hz[0]
                    for f in (1.001, 0.999))
        self.assertAlmostEqual(self.compared["solutions"][0]["rows"][0]["sensitivity"]["G12"],
                               math.log(up / down) / math.log(1.001 / 0.999), places=4)

    def test_without_points_the_reason_is_given_and_the_rest_is_complete(self):
        bare = self.compare()
        self.assertIn("not stated", bare["shapes_problem"])
        self.assertTrue(all(item["shapes"] is None and item["rows"][0]["sensitivity"] for item in bare["solutions"]))
        self.assertEqual(spe.without_shapes(self.compared, "moved")["shapes_problem"], "moved")

    def test_a_saved_comparison_opens_without_a_solve_and_a_changed_one_is_refused(self):
        saved = json.loads(json.dumps(self.compared))
        with mock.patch.object(rre, "_solve", side_effect=AssertionError("recalculated")):
            opened = spe.comparison_from_document(saved, self.solutions)
            self.assertEqual((opened["display"], opened["plate"]), (self.compared["display"], self.compared["plate"]))
            for was, now in zip(self.compared["solutions"], opened["solutions"]):
                self.assertEqual({**now, "shapes": now["shapes"]["mac"]}, {**was, "shapes": was["shapes"]["mac"]})
            for change in (lambda d: d["solutions"][0]["values"].update(E1=1.0), lambda d: d["solutions"].pop(),
                           lambda d: d["display"]["x_mm"].pop(), lambda d: d["solutions"][1]["ritz"].pop(),
                           lambda d: d.update(schema="other"), lambda d: d["solutions"][0]["rows"][0].update(model_hz=-1.0)):
                broken = json.loads(json.dumps(self.compared))
                change(broken)
                with self.assertRaises(rft.TuningRefused):
                    spe.comparison_from_document(broken, self.solutions)
            raised = json.loads(json.dumps(self.compared))
            raised["note"] = raised["solutions"][0]["shapes"]["label"] = "VERIFIED"
            opened = spe.comparison_from_document(raised, self.solutions)
            self.assertEqual((opened["note"], opened["solutions"][0]["shapes"]["label"]), (spe.COMPARISON_NOTE, spe.COMPARISON_LABEL))

    def test_mass_and_thickness_act_by_exact_scaling(self):
        values = self.solutions[0]["values"]
        for name, field, nominal in (("mass", "mass_g", 320.0), ("thickness", "thickness_mm", 2.0)):
            factor = rru.input_effect(name, nominal, 1.02 * nominal)
            scaled = tuple(values[k] * factor["moduli"] for k in ("E1", "E2", "G12"))
            again = rre._solve(rre.plate_inputs(plate_of(**{field: 1.02 * nominal})), 14, 8, scaled).frequencies_hz
            np.testing.assert_allclose(again[:8], self.hz[:8], rtol=1e-8)
        self.assertEqual(rru.input_effect("thickness", 2.0, 2.1)["stiffness"], 1.0)
        with self.assertRaises(rre.EstimationRefused):
            rru.input_effect("mass", 1.0, 0.0)


del _Known

if __name__ == "__main__":
    unittest.main()
