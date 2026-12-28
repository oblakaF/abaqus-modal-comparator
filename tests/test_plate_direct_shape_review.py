"""PLATE-DIRECT-SHAPE-REVIEW-01: measured shapes of a standalone plate against Kirchhoff-Ritz shapes (no Abaqus, no FE model).

Synthetic plates only. The "measured" shapes are Ritz shapes at KNOWN constants, sampled at points whose positions are
written in a coordinate document; the route gets the modal set, the document, the user's statements and the entered
plate. What is checked:

* known shapes are found again: every record resembles its own Ritz mode, and the full MAC matrix is given;
* a complex shape is compared as read: a common phase changes nothing, and an imaginary part is not dropped;
* invalid coordinates are refused, and nothing is turned, shifted or interpolated to make a document fit;
* only the measured DOFs are used; a set that measures several components, or has no measured-DOF mask, is refused for
  shapes and stays good for frequencies;
* ambiguous records and groups of close Ritz modes are listed separately, and no record is excluded;
* without a point mapping there is no shape review, and the frequency-only diagnostic is unchanged;
* coordinates of another session stay a CONDITIONAL carryover in every output, also in a saved file;
* the page runs the review in the real window and exports it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from modal_core import modal_assurance_criterion  # noqa: E402
from plate_forward_support import AbaqusForbiddenMixin  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from services import standalone_plate_estimation as spe  # noqa: E402

CATEGORIES = (rre.MEASURED, rre.MEASURED, rre.MEASURED, rre.MEASURED, rre.DECLARED)
ORTHOTROPIC = (30000.0, 20000.0, 9000.0)  # MPa
ISOTROPIC = (70000.0, 70000.0, 26923.0)
SAME_SESSION = spe.MappingStatement("grid sheet of this session", True, True, True, "")
CARRIED = spe.MappingStatement("scan reconstruction of an earlier session", True, True, False,
                               "the owner's statement that the same points were scanned")


def plate_of(length=400.0, width=250.0, reference=ORTHOTROPIC, **changes) -> rre.Plate:
    values = dict(length_mm=length, width_mm=width, thickness_mm=2.0, mass_g=320.0, nu12=0.3, categories=CATEGORIES,
                  inputs_source="synthetic test plate", reference=tuple(reference))
    values.update(changes)
    return rre.Plate(**values)


def grid(plate: rre.Plate, nx=9, ny=7, margin=12.0) -> tuple:
    """(point ids, xy in mm in the corner frame): a regular grid inside the plate, ids not in geometric order."""
    xs, ys = np.meshgrid(np.linspace(margin, plate.length_mm - margin, nx), np.linspace(margin, plate.width_mm - margin, ny))
    xy = np.column_stack((xs.ravel(), ys.ravel()))
    ids = [101 + 3 * index for index in range(len(xy))]
    return ids, xy


def ritz_at(plate: rre.Plate, xy_mm: np.ndarray, constants, count=12, degree=14) -> tuple:
    """(Hz, shapes (DOFs, modes)) of the free Ritz plate at ``constants``, transverse w at the points. Made with the
    forward services directly, with the corner -> centre shift written here, not taken from the code under test."""
    x = (xy_mm[:, 0] - 0.5 * plate.length_mm) * 1.0e-3
    y = (xy_mm[:, 1] - 0.5 * plate.width_mm) * 1.0e-3
    directions = np.tile(np.array([0.0, 0.0, 1.0]), (len(x), 1))
    frame = rre.Frame(x, y, directions, None, ())
    holder = SimpleNamespace(labels=tuple(f"p{i}:z" for i in range(len(x))), registration={"registration_hash": "test"})
    solution = rre._solve(rre.plate_inputs(plate), degree, count, constants)
    shapes = rre._ritz_shapes(solution, rre.observation_set(holder, frame))
    return [float(v) for v in solution.frequencies_hz[:count]], shapes[:, :count]


def mode(number, hz, ids, values, component=2, mask=True, junk=0.0):
    """One record as the importer gives it: three components per point, an explicit measured-DOF mask."""
    vectors = np.full((len(ids), 3), junk, dtype=complex)
    vectors[:, component] = values
    measured = np.zeros((len(ids), 3), dtype=bool)
    measured[:, component] = True
    return SimpleNamespace(number=number, frequency_hz=hz, node_ids=np.array(ids), coordinates=np.zeros((len(ids), 3)),
                           vectors=vectors, measured_dofs=measured if mask else None, metadata={})


def modal_set(modes) -> spe.PlateModalSet:
    return spe.modal_set(experimental_file="plate.unv", experimental_path="", experimental_sha256="a" * 64,
                         experimental_size=1, modal_set_title="PolyMAX synthetic",
                         records=[(m.number, m.frequency_hz) for m in modes], modes=modes)


def document(ids, xy, plate=None, **more) -> spe.PointMapping:
    body = {"point_ids": list(ids), "xy_mm": [[float(a), float(b)] for a, b in xy]}
    if plate is not None:
        body["plate_mm"] = [plate.length_mm, plate.width_mm]
    body.update(more)
    return spe.point_coordinates(body, file="points.json", sha256="b" * 64, size=1)


class _Known(AbaqusForbiddenMixin, unittest.TestCase):
    """An orthotropic plate measured at 63 points: eight records, each the Ritz mode of its rank at the known constants,
    with a different complex phase and scale on every record."""

    _shared: dict = {}

    @classmethod
    def setUpClass(cls):
        shared = _Known._shared
        if not shared:
            plate = plate_of()
            ids, xy = grid(plate)
            hz, shapes = ritz_at(plate, xy, ORTHOTROPIC)
            factors = [(0.4 + k) * np.exp(1j * (0.3 + 0.7 * k)) for k in range(8)]
            modes = [mode(k + 1, hz[k], ids, factors[k] * shapes[:, k]) for k in range(8)]
            shared.update(plate=plate, ids=ids, xy=xy, hz=hz, shapes=shapes, factors=factors, modes=modes,
                          pset=modal_set(modes), mapping=document(ids, xy, plate))
            shared["review"] = spe.shape_review(shared["pset"], shared["mapping"], SAME_SESSION, plate)
        for name, value in shared.items():
            setattr(cls, name, value)

    def refused(self, code, *args, **kwargs):
        with self.assertRaises(rre.EstimationRefused) as caught:
            spe.shape_review(*args, **kwargs)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        return str(caught.exception)


class KnownShapeTests(_Known):
    def test_every_record_resembles_its_own_ritz_mode(self):
        review = self.review
        mac = np.array(review["mac"])
        self.assertEqual(mac.shape, (8, len(review["ranks"])))  # the full matrix: every record against every shown rank
        self.assertGreaterEqual(len(review["ranks"]), 8)
        for row in review["records_review"]:
            self.assertEqual(row["best_rank"], row["record"])
            self.assertGreater(row["best_mac"], 0.9999)
            self.assertAlmostEqual(row["best_hz"], self.hz[row["record"] - 1], places=6)
            self.assertAlmostEqual(row["frequency_difference"], 0.0, places=9)
            self.assertGreater(row["span_share"], 0.9999)
        self.assertTrue(np.allclose(review["ritz_hz"][:8], self.hz[:8]))

    def test_the_matrix_is_the_mac_of_the_measured_values_with_the_ritz_shapes(self):
        """Independent of the code under test: MAC of the values as written, with shapes evaluated here."""
        mac = np.array(self.review["mac"])
        for row in range(8):
            for column in range(8):
                expected = modal_assurance_criterion(self.modes[row].vectors[:, 2], self.shapes[:, column])
                self.assertAlmostEqual(mac[row, column], expected, places=9)

    def test_the_review_pairs_nothing_fits_nothing_and_excludes_nothing(self):
        review = self.review
        self.assertEqual([row["record"] for row in review["records_review"]], list(range(1, 9)))
        self.assertEqual(review["reference"], dict(zip(("E1", "E2", "G12"), ORTHOTROPIC)))  # the declared constants
        self.assertIn("NO_PAIRING", review["label"])
        self.assertIn("NOT_A_REGISTRATION", review["label"])
        self.assertNotIn("pairs", review)
        self.assertTrue(any("no record is excluded" in text for text in review["limitations"]))

    def test_the_points_are_placed_by_their_ids_not_by_their_order(self):
        order = np.random.default_rng(3).permutation(len(self.ids))
        shuffled = document([self.ids[i] for i in order], self.xy[order], self.plate)
        review = spe.shape_review(self.pset, shuffled, SAME_SESSION, self.plate)
        self.assertTrue(np.allclose(review["mac"], self.review["mac"], atol=1.0e-12))

    def test_other_reference_constants_give_other_shapes_and_nothing_is_fitted(self):
        other = plate_of(reference=(30000.0, 30000.0, 4000.0))
        review = spe.shape_review(self.pset, self.mapping, SAME_SESSION, other)
        self.assertEqual(review["reference"], {"E1": 30000.0, "E2": 30000.0, "G12": 4000.0})
        self.assertFalse(np.allclose(review["ritz_hz"][:8], self.hz[:8], rtol=1.0e-3))
        self.assertLess(min(row["best_mac"] for row in review["records_review"]), 0.999)

    def test_a_shifted_document_is_not_corrected(self):
        shifted = document(self.ids, self.xy + np.array([10.0, 0.0]), self.plate)  # still inside the plate
        review = spe.shape_review(self.pset, shifted, SAME_SESSION, self.plate)
        self.assertLess(min(row["best_mac"] for row in review["records_review"]), 0.999)
        self.assertTrue(any("No other orientation, mirror or offset was tried" in line[1] for line in review["frame"]))


class ComplexShapeTests(_Known):
    def test_a_common_phase_and_scale_change_nothing(self):
        turned = [mode(m.number, m.frequency_hz, self.ids, m.vectors[:, 2] * (2.5 * np.exp(1j * (1.1 + m.number))))
                  for m in self.modes]
        review = spe.shape_review(modal_set(turned), self.mapping, SAME_SESSION, self.plate)
        self.assertTrue(np.allclose(review["mac"], self.review["mac"], atol=1.0e-12))

    def test_a_real_shape_with_a_phase_is_shown_as_real(self):
        for row in self.review["records_review"]:
            self.assertAlmostEqual(row["real_share"], 1.0, places=9)
        drawn = np.array(self.review["display"]["measured"])
        for k in range(8):
            self.assertAlmostEqual(modal_assurance_criterion(drawn[k], self.shapes[:, k]), 1.0, places=9)

    def test_an_imaginary_part_is_kept_in_the_comparison(self):
        """Record 1 = mode 1 + i mode 2: it is as much mode 2 as mode 1, and a real-part reading would hide that."""
        a, b = self.shapes[:, 0], self.shapes[:, 1]
        mixed = a / np.linalg.norm(a) + 1j * b / np.linalg.norm(b)
        modes = [mode(1, self.hz[0], self.ids, mixed)] + list(self.modes[1:])
        review = spe.shape_review(modal_set(modes), self.mapping, SAME_SESSION, self.plate)
        row = np.array(review["mac"])[0]
        self.assertAlmostEqual(row[0], modal_assurance_criterion(mixed, a), places=9)
        self.assertAlmostEqual(row[1], modal_assurance_criterion(mixed, b), places=9)
        self.assertLess(abs(row[0] - row[1]), 0.05)
        self.assertLess(row[0], 0.6)  # the real part alone would give 1.0 with mode 1
        self.assertAlmostEqual(review["records_review"][0]["real_share"], 0.5, places=6)
        self.assertGreater(review["records_review"][0]["span_share"], 0.9999)  # it lies inside the Ritz modes


class CoordinateTests(_Known):
    def test_a_measured_point_without_a_coordinate(self):
        text = self.refused(spe.MAPPING_REQUIRED, self.pset, document(self.ids[1:], self.xy[1:], self.plate), SAME_SESSION,
                            self.plate)
        self.assertIn("no position is guessed or interpolated", text)

    def test_a_point_outside_the_plate(self):
        xy = self.xy.copy()
        xy[5, 0] = self.plate.length_mm + 3.0
        text = self.refused(spe.MAPPING_REQUIRED, self.pset, document(self.ids, xy, self.plate), SAME_SESSION, self.plate)
        self.assertIn("lie outside the entered", text)

    def test_coordinates_in_another_unit_are_not_rescaled(self):
        text = self.refused(spe.MAPPING_REQUIRED, self.pset, document(self.ids, self.xy * 1.0e-3 + 500.0), SAME_SESSION,
                            self.plate)
        self.assertIn("outside", text)

    def test_two_points_at_one_position_and_points_on_one_line(self):
        xy = self.xy.copy()
        xy[7] = xy[8]
        self.assertIn("share a position", self.refused(spe.MAPPING_REQUIRED, self.pset, document(self.ids, xy, self.plate),
                                                       SAME_SESSION, self.plate))
        line = np.column_stack((np.linspace(10.0, 390.0, len(self.ids)), np.full(len(self.ids), 100.0)))
        self.assertIn("on one line", self.refused(spe.MAPPING_REQUIRED, self.pset, document(self.ids, line, self.plate),
                                                  SAME_SESSION, self.plate))

    def test_a_document_for_another_plate_plan_is_not_turned(self):
        turned = document(self.ids, self.xy, plate_of(length=250.0, width=400.0))
        text = self.refused(spe.MAPPING_REQUIRED, self.pset, turned, SAME_SESSION, self.plate)
        self.assertIn("Nothing is turned, exchanged or scaled", text)

    def test_unusable_documents(self):
        def refused(body):
            with self.assertRaises(rre.EstimationRefused) as caught:
                spe.point_coordinates(body, file="points.json", sha256="b" * 64)
            self.assertEqual(caught.exception.code, rre.INVALID_INPUT)
            return str(caught.exception)

        self.assertIn("needs the point ids", refused({"xy_mm": [[1, 2]]}))
        self.assertIn("more than once", refused({"point_ids": [1, 2, 1], "xy_mm": [[1, 2], [3, 4], [5, 6]]}))
        self.assertIn("not a finite number", refused({"point_ids": [1, 2], "xy_mm": [[1, 2], [float("nan"), 4]]}))
        self.assertIn("not a number", refused({"point_ids": [1, 2], "xy_mm": [[1, 2], ["x", 4]]}))
        self.assertIn("exactly x and y", refused({"point_ids": [1, 2], "xy_mm": [[1, 2, 3], [3, 4, 5]]}))
        self.assertIn("coordinates of shape", refused({"point_ids": [1, 2, 3], "xy_mm": [[1, 2], [3, 4]]}))
        self.assertIn("holds no point", refused({"point_ids": [], "xy_mm": []}))
        self.assertIn("two positive numbers", refused({"point_ids": [1], "xy_mm": [[1, 2]], "plate_mm": [300, -1]}))
        self.assertIn("every row needs", refused([[1, 2.0], [2, 3.0, 4.0]]))
        with self.assertRaises(rre.EstimationRefused):
            spe.point_coordinates({"point_ids": [1], "xy_mm": [[1, 2]]}, file="points.json", sha256="")

    def test_rows_and_the_scan_reconstruction_form_are_read_alike(self):
        rows = [[str(i), f"{x}", f"{y}"] for i, (x, y) in zip(self.ids, self.xy)]
        from_rows = spe.point_coordinates(rows, file="points.csv", sha256="c" * 64)
        recon = spe.point_coordinates({"unv_node_ids": self.ids, "scan_points_panel_mm": self.xy.tolist(),
                                       "panel_dimensions_mm": [400.0, 250.0], "schema": "x/v1",
                                       "status": "RESEARCH_ONLY. Session A", "sources": {"svd": {"file": "a.svd"}}},
                                      file="recon.json", sha256="d" * 64)
        self.assertEqual(recon.source["document_status"], "RESEARCH_ONLY. Session A")
        self.assertEqual(recon.source["document_sources"], "svd: a.svd")
        for mapping in (from_rows, recon):
            review = spe.shape_review(self.pset, mapping, SAME_SESSION, self.plate)
            self.assertTrue(np.allclose(review["mac"], self.review["mac"], atol=1.0e-12))


class MeasuredDofTests(_Known):
    def test_values_at_unmeasured_components_are_not_read(self):
        junk = [mode(m.number, m.frequency_hz, self.ids, m.vectors[:, 2], junk=7.0 + 3.0j) for m in self.modes]
        pset = modal_set(junk)
        self.assertEqual(set(pset.shapes.components), {"z"})
        self.assertEqual(pset.shapes.values.shape, (8, len(self.ids)))
        review = spe.shape_review(pset, self.mapping, SAME_SESSION, self.plate)
        self.assertTrue(np.allclose(review["mac"], self.review["mac"], atol=1.0e-12))
        self.assertEqual(review["dof_count"], len(self.ids))
        self.assertEqual(review["mapping"]["component"], "z")

    def test_a_set_with_two_measured_components_is_refused_not_projected(self):
        modes = []
        for m in self.modes:
            item = mode(m.number, m.frequency_hz, self.ids, m.vectors[:, 2])
            item.measured_dofs[:, 0] = True
            modes.append(item)
        text = self.refused(rre.UNSUPPORTED_MEASUREMENT, modal_set(modes), self.mapping, SAME_SESSION, self.plate)
        self.assertIn("treats no other measurement as transverse motion", text)

    def test_the_user_must_state_that_the_component_is_normal_to_the_plate(self):
        statement = spe.MappingStatement("sheet", True, False, True, "")
        self.assertIn("normal to the plate", self.refused(spe.MAPPING_REQUIRED, self.pset, self.mapping, statement, self.plate))

    def test_without_a_measured_dof_mask_shapes_are_refused_and_frequencies_stay(self):
        modes = [mode(m.number, m.frequency_hz, self.ids, m.vectors[:, 2], mask=False) for m in self.modes]
        pset = modal_set(modes)
        self.assertIsNone(pset.shapes)
        self.assertIn("no explicit measured-DOF mask", pset.shapes_problem)
        text = self.refused(rre.UNSUPPORTED_MEASUREMENT, pset, self.mapping, SAME_SESSION, self.plate)
        self.assertIn("frequency-only diagnostic stays available", text)
        self.assertEqual(pset.identity, self.pset.identity)  # the frequency route does not depend on the shapes
        observations = rft.observations_by_rank(pset.records, holdout=(7, 8))
        spe.check_request(pset, self.plate, rft.TuningRequest(observations, rft.FREE))

    def test_records_on_different_points_or_with_a_missing_value(self):
        modes = list(self.modes[:-1]) + [mode(8, self.hz[7], self.ids[::-1], self.shapes[:, 7])]
        self.assertIn("not given on the same points", modal_set(modes).shapes_problem)
        values = self.shapes[:, 7].astype(complex)
        values[4] = np.nan
        modes = list(self.modes[:-1]) + [mode(8, self.hz[7], self.ids, values)]
        self.assertIn("no value at a measured DOF", modal_set(modes).shapes_problem)


class AmbiguityTests(AbaqusForbiddenMixin, unittest.TestCase):
    """A nearly square isotropic plate has close Ritz modes; records that mix them are ambiguous, and are kept."""

    @classmethod
    def setUpClass(cls):
        cls.plate = plate_of(301.0, 300.0, ISOTROPIC, mass_g=490.0)
        cls.ids, cls.xy = grid(cls.plate, 11, 11, 8.0)
        cls.hz, cls.shapes = ritz_at(cls.plate, cls.xy, ISOTROPIC)
        probe = spe.shape_review(modal_set([mode(k + 1, cls.hz[k], cls.ids, cls.shapes[:, k]) for k in range(6)]),
                                 document(cls.ids, cls.xy, cls.plate), SAME_SESSION, cls.plate)
        cls.group = next(g["ranks"] for g in probe["groups"] if len(g["ranks"]) == 2 and max(g["ranks"]) <= 6)
        a, b = (cls.shapes[:, rank - 1] / np.linalg.norm(cls.shapes[:, rank - 1]) for rank in cls.group)
        modes = [mode(k + 1, cls.hz[k], cls.ids, cls.shapes[:, k]) for k in range(6)]
        for rank, values in zip(cls.group, (0.6 * a + 0.8 * b, 0.8 * a - 0.6 * b)):  # the pair, turned in its own plane
            modes[rank - 1] = mode(rank, cls.hz[rank - 1], cls.ids, values)
        cls.pset = modal_set(modes)
        cls.review = spe.shape_review(cls.pset, document(cls.ids, cls.xy, cls.plate), SAME_SESSION, cls.plate)

    def test_records_in_a_group_of_close_modes_are_ambiguous_and_say_why(self):
        rows = {row["record"]: row for row in self.review["records_review"]}
        for rank in self.group:
            self.assertTrue(rows[rank]["ambiguous"])
            self.assertIn("close Ritz modes", rows[rank]["reasons"][0])
            self.assertLess(rows[rank]["best_mac"], 0.7)
            self.assertGreater(rows[rank]["span_share"], 0.9999)
        self.assertTrue(set(self.group) <= set(self.review["ambiguous_records"]))
        clear = [row for row in rows.values() if not row["ambiguous"]]
        self.assertTrue(clear)
        for row in clear:
            self.assertGreater(row["best_mac"], 0.9999)

    def test_the_group_is_listed_separately_with_its_subspace_value(self):
        group = next(g for g in self.review["groups"] if g["ranks"] == self.group)
        members = {record: (mac, share) for record, _rank, mac, share in group["records"]}
        for record, (mac, share) in members.items():
            self.assertLess(mac, 0.7)  # no single Ritz mode is the record
            self.assertGreater(share, 0.9999)  # the pair of Ritz modes holds it
        if len(members) >= 2:
            self.assertGreater(group["subspace_mac"], 0.9999)
            self.assertIn("not an identity of any record", group["subspace_note"])
        self.assertEqual(sorted(g["ranks"] for g in self.review["groups"]),
                         sorted(g for g in (self.review["close_groups"] + [d for d in self.review["degenerate_groups"]
                                                                          if d not in self.review["close_groups"]])))

    def test_no_record_is_excluded_or_paired(self):
        self.assertEqual([row["record"] for row in self.review["records_review"]], [1, 2, 3, 4, 5, 6])
        self.assertEqual(np.array(self.review["mac"]).shape[0], 6)
        for row in self.review["records_review"]:
            self.assertNotIn("pair", row)
            self.assertNotIn("excluded", row)

    def test_two_records_that_resemble_one_mode_are_both_ambiguous(self):
        modes = [mode(k + 1, self.hz[k], self.ids, self.shapes[:, k]) for k in range(6)]
        modes[5] = mode(6, self.hz[5], self.ids, self.shapes[:, 0] * (1.0 + 0.2j))  # record 6 repeats mode 1
        review = spe.shape_review(modal_set(modes), document(self.ids, self.xy, self.plate), SAME_SESSION, self.plate)
        rows = {row["record"]: row for row in review["records_review"]}
        self.assertEqual((rows[1]["best_rank"], rows[6]["best_rank"]), (1, 1))
        self.assertTrue(rows[1]["ambiguous"] and rows[6]["ambiguous"])
        self.assertIn("resemble the same Ritz mode 1 most", " ".join(rows[1]["reasons"] + rows[6]["reasons"]))
        self.assertNotEqual(rows[6]["nearest_rank"], 1)  # by frequency it is another mode; both facts are shown

    def test_the_rank_hypothesis_is_compared_and_not_changed(self):
        observations = rft.observations_by_rank(self.pset.records, holdout=(6,))
        table = spe.review_correspondence(self.review, self.pset, document(self.ids, self.xy, self.plate), SAME_SESSION,
                                          self.plate, observations)
        verdicts = {row["record"]: row["verdict"] for row in table["rows"]}
        self.assertEqual(len(verdicts), 6)
        for rank in self.group:
            self.assertEqual(verdicts[rank], rre.UNCERTAIN)
        self.assertEqual([o.role for o in observations], [rft.FIT] * 5 + [rft.HOLDOUT])  # as the user set them


class MappingStatusTests(_Known):
    def test_without_a_document_there_is_no_shape_review(self):
        text = self.refused(spe.MAPPING_REQUIRED, self.pset, None, None, self.plate)
        self.assertIn("No independently established physical point mapping", text)
        self.assertIn("frequency-only diagnostic stays available", text)

    def test_every_statement_is_needed_and_none_is_assumed(self):
        text = self.refused(spe.MAPPING_REQUIRED, self.pset, self.mapping, spe.MappingStatement(), self.plate)
        for part in ("where the point coordinates come from", "in the plate frame", "normal to the plate",
                     "carryover from the other session rests"):
            self.assertIn(part, text)

    def test_a_carryover_needs_its_basis_and_stays_conditional(self):
        without = spe.MappingStatement("reconstruction", True, True, False, "")
        self.assertIn("stays conditional", self.refused(spe.MAPPING_REQUIRED, self.pset, self.mapping, without, self.plate))
        review = spe.shape_review(self.pset, self.mapping, CARRIED, self.plate)
        self.assertEqual(review["mapping"]["status"], spe.MAPPING_CONDITIONAL)
        self.assertTrue(review["mapping"]["conditional"])
        self.assertTrue(review["limitations"][0].startswith("CONDITIONAL"))
        self.assertIn("the owner's statement that the same points were scanned", review["limitations"][0])
        lines = dict(review["frame"])
        self.assertIn("CONDITIONAL CARRYOVER, NOT VERIFIED", lines["Session of the coordinates"])
        self.assertTrue(lines["Point mapping"].startswith(spe.MAPPING_CONDITIONAL))
        self.assertTrue(np.allclose(review["mac"], self.review["mac"]))  # the numbers are the same; the status is not

    def test_the_same_session_is_declared_never_verified(self):
        self.assertEqual(self.review["mapping"]["status"], spe.MAPPING_DECLARED)
        self.assertIn("NOT_VERIFIED", self.review["mapping"]["status"])
        self.assertIn("POINT_MAPPING_DECLARED_NOT_VERIFIED", self.review["label"])
        self.assertIn("no instrument record to check them against", self.review["limitations"][0])

    def test_the_review_needs_declared_reference_constants(self):
        neutral = plate_of(reference=spe.NEUTRAL_REFERENCE)
        self.assertIn("DECLARED reference stiffnesses", self.refused(rre.INVALID_INPUT, self.pset, self.mapping,
                                                                      SAME_SESSION, neutral))

    def test_a_review_is_current_only_for_what_it_was_made_for(self):
        key = spe.review_key(self.pset, self.mapping, CARRIED, self.plate, 14)
        self.assertEqual(key, spe.review_key(self.pset, self.mapping, CARRIED, self.plate, 14))
        for other in (spe.review_key(self.pset, self.mapping, SAME_SESSION, self.plate, 14),
                      spe.review_key(self.pset, self.mapping, CARRIED, plate_of(mass_g=321.0), 14),
                      spe.review_key(self.pset, document(self.ids, self.xy + 1.0, self.plate), CARRIED, self.plate, 14),
                      spe.review_key(self.pset, self.mapping, CARRIED, self.plate, 12)):
            self.assertNotEqual(key, other)


class SavedReviewTests(_Known):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.carried = spe.shape_review(cls.pset, cls.mapping, CARRIED, cls.plate)

    def test_the_saved_review_holds_the_tables_and_not_the_drawn_shapes(self):
        saved = json.loads(json.dumps(spe.review_document(self.carried)))
        self.assertNotIn("display", saved)
        opened = spe.review_from_document(saved)
        self.assertEqual(opened["mac"], saved["mac"])
        self.assertEqual(opened["mapping"]["status"], spe.MAPPING_CONDITIONAL)
        self.assertEqual(opened["ambiguous_records"], self.carried["ambiguous_records"])

    def test_a_file_cannot_drop_its_label_or_its_limitations(self):
        saved = json.loads(json.dumps(spe.review_document(self.carried)))
        saved["label"], saved["limitations"] = "VERIFIED REGISTRATION", []
        saved["mapping"]["status"] = "VERIFIED"
        opened = spe.review_from_document(saved)
        self.assertEqual(opened["label"], spe.SHAPE_LABEL)
        self.assertEqual(opened["mapping"]["status"], spe.MAPPING_CONDITIONAL)  # an unknown status is never the better one
        self.assertTrue(opened["limitations"][0].startswith("CONDITIONAL"))

    def test_damaged_reviews_are_refused(self):
        good = json.loads(json.dumps(spe.review_document(self.carried)))
        for change in (lambda d: d.update(schema="other/1"), lambda d: d.pop("mac"), lambda d: d["mac"][0].pop(),
                       lambda d: d["mac"][0].__setitem__(0, 2.0), lambda d: d.update(records_review=[{"record": 1}])):
            broken = json.loads(json.dumps(good))
            change(broken)
            with self.assertRaises(rft.TuningRefused):
                spe.review_from_document(broken)

    def test_a_review_kept_beside_a_fit_takes_no_part_in_it(self):
        """The frequency-only fit of the exact spectrum, once with and once without the review: the same result."""
        pset = self.pset
        request = rft.TuningRequest(rft.observations_by_rank(pset.records, holdout=(7, 8)), rft.FREE)
        plain_result, plain = spe.run_estimation(pset, self.plate, request)
        result, block = spe.run_estimation(pset, self.plate, request, review=self.carried)
        self.assertIsNone(plain["shape_review"])
        self.assertEqual(block["shape_review"]["mapping"]["status"], spe.MAPPING_CONDITIONAL)
        self.assertEqual(result.fitted, plain_result.fitted)
        self.assertEqual(result.status, plain_result.status)
        self.assertEqual(block["presentation"], plain["presentation"])  # still frequency-only, never supported
        self.assertIn(block["presentation"]["verdict"], (spe.FREQUENCY_ONLY, spe.COMPETING))
        self.assertEqual(block["correspondence"]["kind"], rre.RANK_HYPOTHESIS)
        self.assertTrue(all(row["status"] == spe.UNRESOLVED for row in block["identities"]["rows"]))
        document_ = json.loads(json.dumps(spe.export_document(result, block), default=str))
        opened = spe.block_from_export(document_, rft.result_from_export(document_))
        self.assertEqual(opened["shape_review"]["mapping"]["status"], spe.MAPPING_CONDITIONAL)
        self.assertEqual(opened["shape_review"]["label"], spe.SHAPE_LABEL)
        document_[spe.EXPORT_KEY]["shape_review"]["mac"][0][0] = -1.0
        with self.assertRaises(rft.TuningRefused):
            spe.block_from_export(document_, rft.result_from_export(document_))


def write_modal_file(path: Path, frequencies, shapes, node_ids) -> Path:
    """A PolyMAX-like UNV (datasets 15 and 55): the given shapes as the z component at the given node ids. The node
    coordinates of the file are those of a scanner frame and say nothing about the plate."""
    import pyuff

    path = Path(path)
    n = len(node_ids)
    nodes = np.asarray(node_ids)
    scan = np.random.default_rng(5).uniform(-0.2, 0.2, (n, 2))
    uff = pyuff.UFF(str(path))
    uff.write_sets(pyuff.prepare_15(node_nums=nodes, def_cs=np.zeros(n, dtype=int), disp_cs=np.zeros(n, dtype=int),
                                    color=np.ones(n, dtype=int), x=scan[:, 0], y=scan[:, 1], z=np.full(n, -1.15)), "add")
    for k, f in enumerate(frequencies):
        w = 2 * np.pi * f
        values = shapes[:, k] * np.exp(1j * (0.2 + 0.5 * k))
        uff.write_sets(pyuff.prepare_55(id1="PolyMAX", id2="synthetic", id3="x", id4="x", id5="x", model_type=1,
                                        analysis_type=3, data_ch=2, spec_data_type=11, data_type=5, n_data_per_node=3,
                                        load_case=1, mode_n=k + 1, eig=-0.003 * w + 1j * w, modal_a=1 + 0j, modal_b=1 + 0j,
                                        node_nums=nodes, r1=np.zeros(n, complex), r2=np.zeros(n, complex), r3=values,
                                        return_full_dict=True), "add")
    text = path.read_text()
    path.write_text(text.replace("        11         5         6", "        11         5         3"))
    return path


class PageTests(AbaqusForbiddenMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from new_gui.theme import create_application

        cls.app = QApplication.instance() or create_application([])
        cls.folder = Path(tempfile.mkdtemp())
        cls.plate = plate_of()
        cls.ids, cls.xy = grid(cls.plate)
        cls.hz, cls.shapes = ritz_at(cls.plate, cls.xy, ORTHOTROPIC, count=10)
        cls.unv = write_modal_file(cls.folder / "plate.unv", cls.hz, cls.shapes, cls.ids)
        cls.points = cls.folder / "points.json"
        cls.points.write_text(json.dumps({
            "schema": "research/test/corrected-scan-reconstruction/v1", "unv_node_ids": cls.ids,
            "scan_points_panel_mm": cls.xy.tolist(), "panel_dimensions_mm": [400.0, 250.0],
            "status": "RESEARCH_ONLY. Session A; its use for session B rests on the owner's statement",
            "sources": {"svd": {"file": "session_A.svd"}}}), encoding="utf-8")
        cls.csv = cls.folder / "points.csv"
        cls.csv.write_text("id;x_mm;y_mm\n" + "\n".join(f"{i};{x:.6f};{y:.6f}".replace(".", ",")
                                                         for i, (x, y) in zip(cls.ids, cls.xy)), encoding="utf-8")

    def panel(self):
        from new_gui import production_window as pw

        window = pw.ProductionWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.resize(1366, 768)
        window.show()
        window.show_page(pw.TUNING_PAGE)
        self.app.processEvents()
        panel = window.research_tuning
        panel._ask_confirm = lambda title, text: True
        self.addCleanup(panel.shutdown)
        self.window = window
        return panel

    def wait(self, panel, limit=240.0):
        end = time.monotonic() + limit
        while panel.busy() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()

    def entered(self, panel, reference=True):
        self.assertTrue(panel.choose_plate_file(str(self.unv)))
        self.wait(panel)
        fields = dict(length=400, width=250, thickness=2, mass=320, nu12=0.3, source="synthetic sheet",
                      categories=dict(zip(rre.INPUT_NAMES, CATEGORIES)))
        if reference:
            fields.update(E1=ORTHOTROPIC[0], E2=ORTHOTROPIC[1], G12=ORTHOTROPIC[2])
        panel.set_plate(**fields)
        self.app.processEvents()
        return panel

    def carried(self, panel, points=None):
        self.assertTrue(panel.choose_points_file(str(points or self.points)))
        panel.set_mapping(evidence="scan reconstruction of session A", frame=True, normal=True, session=False,
                          carryover="the owner's statement that the same points were scanned")
        self.app.processEvents()
        return panel

    def reviewed(self, panel):
        self.assertTrue(panel.review_shapes(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.review, panel.message.text())
        return panel

    def test_without_a_document_the_review_is_refused_and_the_frequency_route_is_untouched(self):
        panel = self.entered(self.panel())
        self.assertTrue(panel.shown(panel.review_button))
        self.assertEqual(panel.review_button.text(), "Review shapes at the reference constants")
        self.assertFalse(panel.review_shapes())
        self.assertIn("No independently established physical point mapping", panel.message.text())
        self.assertIn("frequency-only diagnostic stays available", panel.message.text())
        self.assertIsNone(panel.review)
        self.assertEqual(len(panel.role_combos), 10)  # the records and roles of the frequency route are as before
        self.assertIn("read: 63 measured DOFs at 63 points, component z", str(panel.table_cells("standalone_identity")))
        self.assertTrue(panel.run_button.isEnabled())

    def test_the_review_shows_frequencies_the_full_mac_matrix_shapes_and_the_conditional_status(self):
        panel = self.reviewed(self.carried(self.entered(self.panel())))
        review = panel.review
        self.assertEqual(review["mapping"]["status"], spe.MAPPING_CONDITIONAL)
        mac = panel.table_cells("reg_mac")
        self.assertEqual(len(mac), 10)
        self.assertEqual(len(mac[0]), 2 + len(review["ranks"]))  # every record against every shown Ritz mode
        for row, cells in enumerate(mac):
            self.assertEqual(cells[2 + row], "1.000")
        records = panel.table_cells("plate_shape_records")
        self.assertEqual([cells[0] for cells in records], [str(n) for n in range(1, 11)])
        self.assertEqual(records[0][2], "rank 1")
        self.assertEqual(records[0][4], "+0.0%")
        frame = str(panel.table_cells("reg_frame"))
        self.assertIn("CONDITIONAL CARRYOVER, NOT VERIFIED", frame)
        self.assertIn("RESEARCH_ONLY. Session A", frame)  # what the document says about itself is shown
        self.assertIn("session_A.svd", frame)
        self.assertIn("CONDITIONAL", panel.state.text())
        self.assertTrue(panel.shown(panel.shape_limits))
        self.assertIn("CONDITIONAL: the point coordinates were recorded in another session", panel.shape_limits.text())
        self.assertTrue(panel.shape_plot_data.startswith(b"\x89PNG"))
        self.assertEqual(panel.shape_rank.currentData(), 1)
        first = panel.shape_plot_data
        panel.shape_record.setCurrentIndex(4)
        self.app.processEvents()
        self.assertEqual(panel.shape_rank.currentData(), review["records_review"][4]["best_rank"])
        self.assertNotEqual(panel.shape_plot_data, first)
        self.assertTrue(panel.shown(panel.review_boxes["plate_shape_ambiguous"][0]))  # shown separately, also when empty
        self.assertTrue(panel.shown(panel.review_boxes["plate_shape_groups"][0]))
        self.assertEqual(len(panel.table_cells("reg_correspondence")), 10)  # the rank hypothesis against the shapes
        self.assertIn("changes neither the hypothesis nor the fit", panel.review_summary.text())
        self.assertEqual({combo.currentData() for combo in panel.role_combos.values()} - {rft.FIT, rft.HOLDOUT}, set())
        self.assertIsNone(panel.result)  # a review is not a fit

    def test_a_changed_statement_plate_or_document_drops_the_review_and_keeps_the_fixing(self):
        panel = self.reviewed(self.carried(self.entered(self.panel())))
        panel.reg_fixed.setChecked(True)
        panel.set_mapping(session=True)
        self.app.processEvents()
        self.assertIsNone(panel.review)
        self.assertFalse(panel.shape_limits.isVisible())
        self.assertNotIn("reg_mac", panel._tables)
        self.assertTrue(panel.reg_fixed.isChecked())
        self.reviewed(panel)
        self.assertEqual(panel.review["mapping"]["status"], spe.MAPPING_DECLARED)
        panel.set_plate(mass=321)
        self.app.processEvents()
        self.assertIsNone(panel.review)
        self.reviewed(panel)
        self.assertTrue(panel.clear_points())
        self.assertIsNone(panel.review)
        self.assertIsNone(panel.mapping)
        self.assertFalse(panel.map_checks["frame"][0].isChecked())  # no statement survives its document
        self.assertEqual(panel.map_fields["evidence"][1].text(), "")

    def test_statements_are_needed_and_a_wrong_document_is_refused(self):
        panel = self.entered(self.panel())
        self.assertTrue(panel.choose_points_file(str(self.points)))
        self.assertFalse(panel.review_shapes())
        self.assertIn("State where the point coordinates come from", panel.message.text())
        panel.set_mapping(evidence="sheet", frame=True, normal=True)
        self.assertFalse(panel.review_shapes())
        self.assertIn("carryover from the other session rests", panel.message.text())
        bad = self.folder / "bad.json"
        bad.write_text(json.dumps({"point_ids": self.ids[:5], "xy_mm": self.xy[:5].tolist()}), encoding="utf-8")
        self.carried(panel, bad)
        self.assertFalse(panel.review_shapes())
        self.assertIn("have no coordinate in the document", panel.message.text())
        self.assertFalse(panel.choose_points_file(str(self.folder / "missing.json")))
        self.assertIn("Not read", panel.points_state.text())
        self.assertIsNone(panel.mapping)

    def test_the_reference_constants_must_be_declared(self):
        panel = self.carried(self.entered(self.panel(), reference=False))
        self.assertFalse(panel.review_shapes())
        self.assertIn("DECLARED reference stiffnesses", panel.message.text())

    def test_a_csv_document_and_the_export_of_the_review(self):
        panel = self.reviewed(self.carried(self.entered(self.panel()), self.csv))
        self.assertEqual(panel.table_cells("reg_mac")[3][5], "1.000")
        target = self.folder / "review.json"
        self.assertTrue(panel.export_shape_review(str(target)))
        saved = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual(saved["schema"], spe.SHAPE_SCHEMA)
        self.assertNotIn("display", saved["shape_review"])
        opened = spe.review_from_document(saved["shape_review"])
        self.assertEqual(opened["mapping"]["status"], spe.MAPPING_CONDITIONAL)
        text = target.with_suffix(".txt").read_text(encoding="utf-8")
        for part in ("full MAC matrix", "CONDITIONAL CARRYOVER", "Limitations", "Ambiguous records",
                     "pairs nothing, registers nothing"):
            self.assertIn(part, text)

    def test_a_fit_keeps_the_review_beside_it_and_stays_frequency_only(self):
        panel = self.reviewed(self.carried(self.entered(self.panel())))
        panel.parameterization.setCurrentIndex(panel.parameterization.findData(rft.FREE))
        panel.reg_fixed.setChecked(True)
        asked = []
        panel._ask_confirm = lambda title, text: asked.append(text) or True
        self.assertTrue(panel.run(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.result, panel.message.text())
        self.assertIn("A shape review is kept beside the result as a diagnostic only", asked[0])
        self.assertIn("CONDITIONAL CARRYOVER", asked[0])
        block = panel.block
        self.assertEqual(block["shape_review"]["mapping"]["status"], spe.MAPPING_CONDITIONAL)
        self.assertIn(block["presentation"]["verdict"], (spe.FREQUENCY_ONLY, spe.COMPETING))
        self.assertTrue(all(row["status"] == spe.UNRESOLVED for row in block["identities"]["rows"]))
        self.assertIsNotNone(panel.review)  # the fit did not consume or change the review
        summary = panel.summary_document()
        for part in ("CONDITIONAL CARRYOVER of point coordinates from another session", "full MAC matrix",
                     "The fit used frequencies only"):
            self.assertIn(part, summary)
        target = self.folder / "estimate.json"
        self.assertTrue(panel.export(str(target)))
        self.assertTrue(panel.open_result(str(target)), panel.message.text())
        self.assertEqual(panel.block["shape_review"]["mapping"]["status"], spe.MAPPING_CONDITIONAL)
        self.assertIn("CONDITIONAL CARRYOVER", panel.summary_document())


if __name__ == "__main__":
    unittest.main()
