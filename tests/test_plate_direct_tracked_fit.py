"""PLATE-DIRECT-TRACKED-FIT-01: the standalone plate fit that follows the Ritz branches fixed after a shape review.

Synthetic plates only: the "measured" frequencies and shapes are those of the Ritz plate at KNOWN constants. The user's
part is played by the test: after the review it declares each record's Ritz mode AT THE REFERENCE CONSTANTS (here the
mode the review shows as most alike, which the test knows to be right), asks the fit to follow those modes and fixes the
correspondence. What is checked:

* the known stiffnesses are recovered when the order of the Ritz modes at the reference differs from the measured order
  (mode-order crossings), also for a low shear stiffness, where the rank-only fit ends far away;
* FIT, HOLDOUT and every minimum read the same branches;
* a result is never a supported or verified estimate, and a unique best MAC is not an identity;
* lost or ambiguous branches and competing minima are reported, and nothing is excluded;
* a stale review, mapping or statement is refused, and nothing falls back to a rank-only fit or refit;
* a conditional coordinate carryover stays conditional; a result is exported and reopened; the frequency-only route is
  unchanged.
"""

from __future__ import annotations

import copy
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
import time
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
import test_plate_direct_shape_review as shapes_support  # noqa: E402

plate_of, grid, ritz_at, mode = (shapes_support.plate_of, shapes_support.grid, shapes_support.ritz_at,
                                 shapes_support.mode)
modal_set, document = shapes_support.modal_set, shapes_support.document
SAME_SESSION, CARRIED, CATEGORIES = shapes_support.SAME_SESSION, shapes_support.CARRIED, shapes_support.CATEGORIES


def case(truth, reference, size, count, holdout, statement=SAME_SESSION, with_plan=True) -> dict:
    """A plate measured at its known constants, reviewed at other (declared) reference constants, with the
    correspondence the user would fix after looking at the review: each record's most alike Ritz mode there."""
    plate = plate_of(size[0], size[1], reference)
    ids, xy = grid(plate, 9, 7)
    hz, shapes = ritz_at(plate, xy, truth, count=count + 2)
    modes = [mode(k + 1, hz[k], ids, shapes[:, k] * np.exp(0.4j * k)) for k in range(count)]
    pset, mapping = modal_set(modes), document(ids, xy, plate if with_plan else None)
    review = spe.shape_review(pset, mapping, statement, plate)
    declared = {row["record"]: row["best_rank"] for row in review["records_review"]}
    request = rft.TuningRequest(rft.observations_by_rank(pset.records, holdout=holdout, declared=declared), rft.FREE,
                                rft.DECLARED)
    return dict(truth=truth, plate=plate, pset=pset, mapping=mapping, statement=statement, review=review,
                declared=declared, request=request, tracking=(mapping, statement), ids=ids, xy=xy, hz=hz)


def fitted(c: dict, **more) -> tuple:
    return spe.run_estimation(c["pset"], c["plate"], c["request"], review=c["review"], tracking=c["tracking"], **more)


def off(block_or_values, truth) -> float:
    values = block_or_values
    return max(abs(values[name] / known - 1.0) for name, known in zip(("E1", "E2", "G12"), truth))


class _Recovered(AbaqusForbiddenMixin, unittest.TestCase):
    """Two fits shared by the tests that only read them: an orthotropic plate and a low-shear plate, each reviewed at
    reference constants where the order of its modes is not the measured order."""

    _shared: dict = {}

    @classmethod
    def setUpClass(cls):
        shared = _Recovered._shared
        if not shared:
            shared["ortho"] = case((30000.0, 20000.0, 9000.0), (36000.0, 17000.0, 11000.0), (400.0, 250.0), 10, (9, 10),
                                   CARRIED)
            shared["ortho_result"], shared["ortho_block"] = fitted(shared["ortho"], ranges={"thickness": (1.9, 2.1)})
            shared["shear"] = case((60000.0, 40000.0, 5000.0), (50000.0, 50000.0, 8000.0), (300.0, 200.0), 9, (8, 9))
            shared["shear_result"], shared["shear_block"] = fitted(shared["shear"])
        for name, value in shared.items():
            setattr(cls, name, value)


class RecoveryTests(_Recovered):
    def test_the_orthotropic_stiffnesses_are_recovered_across_mode_order_crossings(self):
        crossed = {record: rank for record, rank in self.ortho["declared"].items() if record != rank}
        self.assertTrue(crossed, self.ortho["declared"])  # the reference order differs from the measured order
        result, block = self.ortho_result, self.ortho_block
        self.assertEqual(result.status, rft.SUPPORTED)
        self.assertEqual(len(result.minima), 1)
        self.assertLess(off(result.fitted, self.ortho["truth"]), 1.0e-5)
        d = rft.bending_stiffness(*self.ortho["truth"][:2], 0.3, self.ortho["truth"][2], 2.0)
        for name in ("D11", "D22", "D66"):
            self.assertAlmostEqual(block["stiffness"]["values"][name] / getattr(d, name), 1.0, places=5)
        self.assertEqual(block["branch"]["verdict"], rre.BRANCHES_TRACKED)
        for row in block["mac_change"]:
            self.assertEqual(row["fitted_rank"], row["record"])  # at the fitted values the order is the measured one
            self.assertGreater(row["fitted_mac"], 0.9999)
            self.assertEqual(row["reference_rank"], self.ortho["declared"][row["record"]])
        self.assertTrue(any(row["fitted_rank"] != row["reference_rank"] for row in block["mac_change"]))

    def test_exchanged_minima_of_a_tracked_fit_are_given_with_their_own_costs(self):
        """PMI-01A-F1. The tracked fit resolves this plate, so the second minimum is a stand-in; only words are tested."""
        minima = [{"values": {"E1": 30000.0, "E2": 20000.0, "G12": 9000.0}, "cost": 4.0e-6},
                  {"values": {"E1": 20100.0, "E2": 29900.0, "G12": 9010.0}, "cost": 1.0e-2}]
        result = replace(self.ortho_result, status=rft.MIRROR, minima=minima)
        block = json.loads(json.dumps(self.ortho_block))
        block["minima"] = [dict(block["minima"][0]), dict(block["minima"][0])]
        identities = " ".join(spe.tracked_identities_report(result, self.ortho["request"], self.ortho_block)["ambiguity"])
        constants = " ".join(spe.complete(block, result)["constants"]["reasons"])
        for text in (identities, constants):  # 8 FIT records: RMS = sqrt(2 cost / 8)
            self.assertIn("A has cost 4e-06, FIT RMS 0.001 in ln f; B has cost 0.01, FIT RMS 0.05 in ln f", text)
            self.assertIn("a lower cost does not establish it", text)
            self.assertIn("neither is chosen", text)
            self.assertNotIn("equally", text)

    def test_a_low_shear_plate_is_recovered_and_the_rank_only_fit_stays_a_hypothesis(self):
        result, block = self.shear_result, self.shear_block
        self.assertLess(off(result.fitted, self.shear["truth"]), 1.0e-5)
        self.assertEqual(len(result.minima), 1)
        plain_request = rft.TuningRequest(rft.observations_by_rank(self.shear["pset"].records, holdout=(8, 9)), rft.FREE)
        plain_result, plain = spe.run_estimation(self.shear["pset"], self.shear["plate"], plain_request)
        self.assertEqual(plain["correspondence"]["kind"], rre.RANK_HYPOTHESIS)  # the frequency-only route, as before
        self.assertIn(plain["presentation"]["verdict"], (spe.FREQUENCY_ONLY, spe.COMPETING))
        # ABM-PLATE-H-01: the wide search of the frequency-only fit finds these constants too (it missed them by a quarter)
        self.assertLess(min(off(m, self.shear["truth"]) for m in plain["minima"]), 1.0e-3)
        self.assertEqual(plain["minima"][0]["cost"], min(m["cost"] for m in plain_result.minima))

    def test_the_fit_minimized_frequencies_only_and_measured_shapes_took_no_part(self):
        """The same frequencies with other measured shapes (records exchanged in content, same declared branches): the
        fitted values do not move, because no MAC is in the objective."""
        c = self.ortho
        scrambled = [mode(k + 1, c["hz"][k], c["ids"], np.cos(0.01 * (k + 2) * c["xy"][:, 0]) + 0.3) for k in range(10)]
        pset = modal_set(scrambled)
        review = spe.shape_review(pset, c["mapping"], c["statement"], c["plate"])
        result, block = spe.run_estimation(pset, c["plate"], c["request"], review=review, tracking=c["tracking"])
        for name in ("E1", "E2", "G12"):
            self.assertAlmostEqual(result.fitted[name] / self.ortho_result.fitted[name], 1.0, places=9)
        self.assertFalse(block["presentation"]["numerically_consistent"])  # the shapes contradict, and that is said
        self.assertTrue(block["correspondence"]["fitted"]["contradicting"])

    def test_fit_holdout_and_minima_read_the_same_branches(self):
        c, result, block = self.ortho, self.ortho_result, self.ortho_block
        quality = result.fit_quality
        self.assertAlmostEqual(block["minima"][0]["holdout_rms_ln"], quality["holdout_rms_ln"], places=12)
        self.assertLess(quality["holdout_rms_ln"], 1.0e-8)
        holdout = [o for o in c["request"].observations if o.role == rft.HOLDOUT]
        self.assertNotEqual([o.surrogate_rank for o in holdout], [o.record for o in holdout])  # their order crosses
        plain = rft.Surrogate(rre.plate_inputs(c["plate"]), c["request"].degree, 16).frequencies(
            result.fitted["E1"], result.fitted["E2"], result.fitted["G12"])
        by_rank = float(np.sqrt(np.mean(np.square(rft._residuals(plain, holdout)))))
        self.assertGreater(by_rank, 1.0e-3)  # read by frequency rank the same prediction would look wrong
        for row in result.rows:
            if row["role"] != rft.EXCLUDED:
                self.assertLess(abs(row["ln_after"]), 1.0e-8)

    def test_d_is_primary_and_the_moduli_are_conditional_plate_edge_values(self):
        constants = self.ortho_block["constants"]
        self.assertEqual(constants["kind"], spe.PLATE_AXIS_VALUES)
        self.assertIn("Ex (along x = length a)", constants["rows"][0][0])
        self.assertIn("Shape-tracked diagnostic hypothesis", " ".join(constants["reasons"]))
        self.assertIn("the declared point mapping", constants["conditions"])
        self.assertEqual(constants["thickness_range_mm"], [1.9, 2.1])
        self.assertEqual(len(constants["thickness_rows"]), 3)


class StatusTests(_Recovered):
    def test_a_tracked_result_is_never_a_supported_or_verified_estimate(self):
        for block in (self.ortho_block, self.shear_block):
            self.assertEqual(block["presentation"]["verdict"], spe.SHAPE_TRACKED)
            self.assertNotEqual(block["presentation"]["verdict"], rre.SUPPORTED_ESTIMATE)
            self.assertEqual(block["label"], spe.LABEL_TRACKED)
            self.assertIn("NOT_A_VERIFIED_ESTIMATE", block["label"])
            self.assertIn("NO_MODE_IDENTITY_ESTABLISHED", block["label"])
            self.assertEqual(block["correspondence"]["kind"], rre.SHAPE_REVIEWED)
            self.assertEqual(block["validity"], spe.TRACKED_VALIDITY)

    def test_a_unique_best_mac_is_not_an_identity(self):
        block = self.ortho_block
        self.assertTrue(all(row["fitted_mac"] > 0.9999 and row["fitted_best_rank"] == row["fitted_rank"]
                            for row in block["mac_change"]))  # every record has one clear best Ritz mode
        rows = block["identities"]["rows"]
        self.assertTrue(all(row["status"] == spe.BRANCH_FIXED for row in rows))
        self.assertEqual(block["identities"]["unresolved_records"], [row["record"] for row in rows])
        self.assertIn("NO MODE IDENTITY IS ESTABLISHED", block["identities"]["statement"])
        self.assertIn(spe.NOT_AN_IDENTITY, block["identities"]["statement"])
        self.assertIn(spe.NOT_AN_IDENTITY, block["presentation"]["reasons"][0])
        statements = {row[0]: row for row in block["statements"]}
        self.assertIn("NO MODE IDENTITY IS ESTABLISHED", statements["5. Modal correspondence, branches and ambiguity"][2])
        self.assertEqual(statements["7. Physical validity"][1], rft.NOT_ESTABLISHED)

    def test_a_conditional_carryover_stays_conditional_everywhere(self):
        block = self.ortho_block  # fitted with coordinates carried over from another session
        self.assertTrue(block["shape_review"]["mapping"]["conditional"])
        self.assertIn("CONDITIONAL carryover of coordinates from another session", block["presentation"]["reasons"][0])
        self.assertTrue(block["identities"]["ambiguity"][0].startswith("CONDITIONAL"))
        self.assertIn("a CONDITIONAL carryover from another session", block["identities"]["statement"])
        quantities = {row["quantity"]: row for row in self.ortho_result.quantities}
        self.assertEqual(quantities["Point positions on the plate"]["category"],
                         "CONDITIONAL CARRYOVER FROM ANOTHER SESSION, NOT VERIFIED")
        self.assertIn("the owner's statement that the same points were scanned",
                      quantities["Point positions on the plate"]["source"])
        declared = self.shear_block  # the other plate: coordinates stated to be of the same session
        self.assertFalse(declared["shape_review"]["mapping"]["conditional"])
        self.assertIn("declared by the user and not verified", declared["presentation"]["reasons"][0])

    def test_a_holdout_branch_that_was_not_followed_is_said(self):
        block = self.shear_block
        lost = [row for row in block["branch"]["rows"] if row["role"] == rft.HOLDOUT and row["status"] != rre.TRACKED]
        if lost:
            self.assertFalse(block["presentation"]["numerically_consistent"])
            self.assertIn("prediction check is not established", " ".join(block["presentation"]["reasons"]))
            self.assertIn("not followed to the fitted values", " ".join(block["identities"]["ambiguity"]))
        else:
            self.assertTrue(all(row["status"] == rre.TRACKED for row in block["branch"]["rows"]))
        self.assertEqual(block["branch"]["verdict"], rre.BRANCHES_TRACKED)  # every FIT branch was followed


class AmbiguousBranchTests(AbaqusForbiddenMixin, unittest.TestCase):
    def test_lost_branches_and_competing_minima_are_reported_and_nothing_is_chosen(self):
        """A reference far from the plate: some fixed branches cannot be followed to the fitted values."""
        c = case((60000.0, 40000.0, 5000.0), (40000.0, 60000.0, 12000.0), (300.0, 200.0), 10, (9, 10))
        if len(set(c["declared"].values())) != len(c["declared"]):
            self.skipTest("the most alike modes are not one-to-one at this reference")
        result, block = fitted(c)
        self.assertIn(block["presentation"]["verdict"], (spe.SHAPE_TRACKED, spe.COMPETING_TRACKED))
        self.assertFalse(block["presentation"]["numerically_consistent"])
        self.assertEqual(len(block["minima"]), len(result.minima))
        self.assertEqual(sorted(row["record"] for row in block["mac_change"]), list(range(1, 11)))  # nothing excluded
        not_followed = [row for row in block["branch"]["rows"] if row["status"] != rre.TRACKED]
        self.assertTrue(not_followed or len(result.minima) > 1)
        for row in block["minima"]:
            self.assertIn("branch_verdict", row)
            self.assertIsNotNone(row["holdout_rms_ln"])
        if any(row["role"] == rft.FIT for row in not_followed):
            self.assertEqual(block["branch"]["verdict"], rre.BRANCH_NOT_IDENTIFIABLE)
            self.assertIn("could not be followed", " ".join(block["presentation"]["reasons"]))
            self.assertIn("not followed to the fitted values", " ".join(block["identities"]["ambiguity"]))
        if len(result.minima) > 1:
            self.assertEqual(block["presentation"]["verdict"], spe.COMPETING_TRACKED)
            self.assertIsNone(result.candidate)
            self.assertIn("none is chosen", " ".join(block["presentation"]["reasons"]))
            self.assertEqual(len(block["stiffness"]["alternatives"]), len(result.minima))

    def test_records_among_close_ritz_modes_keep_the_result_from_being_consistent(self):
        """A nearly square isotropic plate: two records are fixed into a pair of close Ritz modes."""
        plate = plate_of(301.0, 300.0, shapes_support.ISOTROPIC, mass_g=490.0)
        ids, xy = grid(plate, 9, 9, 8.0)
        hz, shapes = ritz_at(plate, xy, shapes_support.ISOTROPIC, count=8)
        mapping = document(ids, xy, plate)
        modes = [mode(k + 1, hz[k], ids, shapes[:, k]) for k in range(6)]
        probe = spe.shape_review(modal_set(modes), mapping, SAME_SESSION, plate)
        pair = next(g["ranks"] for g in probe["groups"] if len(g["ranks"]) == 2 and max(g["ranks"]) <= 5)
        a, b = (shapes[:, rank - 1] / np.linalg.norm(shapes[:, rank - 1]) for rank in pair)
        for rank, values in zip(pair, (0.6 * a + 0.8 * b, 0.8 * a - 0.6 * b)):  # the measured pair, turned in its plane
            modes[rank - 1] = mode(rank, hz[rank - 1], ids, values)
        pset = modal_set(modes)
        review = spe.shape_review(pset, mapping, SAME_SESSION, plate)
        request = rft.TuningRequest(rft.observations_by_rank(pset.records, holdout=(6,)), rft.TIED)
        result, block = spe.run_estimation(pset, plate, request, review=review, tracking=(mapping, SAME_SESSION))
        reasons = " ".join(block["presentation"]["reasons"])
        uncertain = block["correspondence"]["reference"]["uncertain"] + block["correspondence"]["fitted"]["uncertain"]
        self.assertTrue(uncertain)
        self.assertFalse(block["presentation"]["numerically_consistent"])
        self.assertIn("group agreement is not an identity", reasons)
        self.assertIn("lie among close Ritz modes", " ".join(block["identities"]["ambiguity"]))
        self.assertEqual(len(block["mac_change"]), 6)


class StaleReviewTests(_Recovered):
    def refused(self, code, **changes):
        c = dict(self.ortho)
        c.update(changes)
        with self.assertRaises(rre.EstimationRefused) as caught:
            fitted(c)
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        return str(caught.exception)

    def test_a_review_of_another_plate_statement_document_or_degree_is_refused(self):
        c = self.ortho
        never = "never becomes a rank-only fit by itself"
        self.assertIn(never, self.refused(rre.REVIEW_STALE, plate=plate_of(400.0, 250.0, c["plate"].reference, mass_g=321.0)))
        self.assertIn(never, self.refused(rre.REVIEW_STALE, tracking=(c["mapping"], SAME_SESSION)))
        moved = document(c["ids"], c["xy"] + 1.0, c["plate"])
        self.assertIn(never, self.refused(rre.REVIEW_STALE, tracking=(moved, c["statement"])))
        other_degree = rft.TuningRequest(c["request"].observations, rft.FREE, rft.DECLARED, degree=12)
        self.assertIn(never, self.refused(rre.REVIEW_STALE, request=other_degree))
        self.assertIn("no shape review to follow", self.refused(rre.REVIEW_STALE, review=None))

    def test_a_plain_review_of_the_registered_route_or_a_missing_mapping_is_refused(self):
        c = self.ortho
        foreign = dict(c["review"], schema=rre.SCHEMA)
        self.refused(rre.REVIEW_STALE, review=foreign)
        self.refused(spe.MAPPING_REQUIRED, tracking=(None, None))
        self.refused(spe.MAPPING_REQUIRED, tracking=(c["mapping"], spe.MappingStatement()))

    def test_a_rank_above_the_reviewed_modes_and_an_invalid_request_are_refused_before_a_fit(self):
        c = self.ortho
        solves = []
        high = dict(c["declared"])
        high[10] = len(c["review"]["ranks"]) + 3
        request = rft.TuningRequest(rft.observations_by_rank(c["pset"].records, holdout=(9, 10), declared=high), rft.FREE,
                                    rft.DECLARED)
        with self.assertRaises(rre.EstimationRefused):
            spe.run_estimation(c["pset"], c["plate"], request, progress=solves.append, review=c["review"],
                               tracking=c["tracking"])
        twice = dict(c["declared"])
        twice[2] = twice[1]
        with self.assertRaises(rft.TuningRefused):
            spe.run_estimation(c["pset"], c["plate"], rft.TuningRequest(
                rft.observations_by_rank(c["pset"].records, holdout=(9, 10), declared=twice), rft.FREE, rft.DECLARED),
                progress=solves.append, review=c["review"], tracking=c["tracking"])
        self.assertEqual(solves, [])

    def test_refits_are_tracked_or_reported_as_not_done_never_rank_only(self):
        """The input assessment of a tracked result: every refit asks for tracking again; a refit that tracking refuses
        (the document states another plate plan than the changed plate) is listed with its reason."""
        c, result = self.ortho, self.ortho_result
        calls, original = [], spe.run_estimation

        def spy(*args, **kwargs):
            calls.append(kwargs.get("tracking"))
            return original(*args, **kwargs)

        spe.run_estimation = spy
        try:
            found = spe.run_uncertainty(c["pset"], c["plate"], c["request"], result, {"mass": (310.0, 330.0)},
                                        tracking=c["tracking"], block=self.ortho_block)
        finally:
            spe.run_estimation = original
        self.assertTrue(calls)
        self.assertTrue(all(tracking is c["tracking"] for tracking in calls))  # no refit without the tracker
        rows = {row["input"]: row for row in found["sensitivity"] if row["method"].startswith("the same fit")}
        for name in ("length", "width"):  # the document's plate plan is not the changed plate: refused, and said
            self.assertNotEqual(rows[name]["status"], "ASSESSED")
            self.assertIn("The document gives its coordinates on a", rows[name]["reason"])
        self.assertEqual(rows["nu12"]["status"], "ASSESSED")
        log = found["tracked_refits"]
        self.assertEqual(len(log), found["refits"])
        self.assertEqual(sum(1 for entry in log if entry["status"] == "ASSESSED"), 2)  # the two nu12 refits
        self.assertTrue(all(entry["reason"] for entry in log if entry["status"] != "ASSESSED"))


class RefitContextTests(_Recovered):
    """PLATE-DIRECT-TRACKED-REFIT-FIX-01: the input assessment is refused at the service boundary unless it comes with
    the result's own provenance and, for a tracked result, the tracking context that result records."""

    def refused(self, code, part, **changes):
        c = self.ortho
        given = dict(pset=c["pset"], plate=c["plate"], request=c["request"], result=self.ortho_result,
                     tracking=c["tracking"], block=self.ortho_block)
        given.update(changes)
        calls, original = [], spe.run_estimation
        spe.run_estimation = lambda *args, **kwargs: calls.append(args) or original(*args, **kwargs)
        try:
            with self.assertRaises(rre.EstimationRefused) as caught:
                spe.run_uncertainty(given["pset"], given["plate"], given["request"], given["result"],
                                    {"mass": (310.0, 330.0)}, tracking=given["tracking"], block=given["block"])
        finally:
            spe.run_estimation = original
        self.assertEqual(caught.exception.code, code, str(caught.exception))
        self.assertIn(part, str(caught.exception))
        self.assertIn("nothing is refitted by frequency rank instead", str(caught.exception))
        self.assertEqual(calls, [])  # refused before any refit, of any kind

    def test_a_tracked_result_without_its_provenance_or_tracking_context_is_refused(self):
        self.refused(rre.INVALID_INPUT, "needs the result's own standalone-plate part", block=None)
        self.refused(spe.TRACKING_REQUIRED, "need the point mapping and the statement", tracking=None)
        self.refused(spe.TRACKING_REQUIRED, "need the point mapping and the statement", tracking=(None, None))
        unrecorded = {key: value for key, value in self.ortho_block.items() if key != "tracking"}
        self.refused(spe.TRACKING_REQUIRED, "does not record what it was tracked with", block=unrecorded)

    def test_a_stale_mapping_statement_plate_request_or_result_is_refused(self):
        c = self.ortho
        moved = document(c["ids"], c["xy"] + 1.0, c["plate"])
        changed = "the modal file, the point-coordinate document or a statement about it changed"
        self.refused(spe.TRACKING_MISMATCH, changed, tracking=(moved, c["statement"]))
        self.refused(spe.TRACKING_MISMATCH, changed, tracking=(c["mapping"], SAME_SESSION))
        self.refused(spe.TRACKING_MISMATCH, "another plate", plate=plate_of(400.0, 250.0, c["plate"].reference, mass_g=321.0))
        other = dict(c["declared"])
        other[7], other[8] = other[8], other[7]
        request = rft.TuningRequest(rft.observations_by_rank(c["pset"].records, holdout=(9, 10), declared=other), rft.FREE,
                                    rft.DECLARED)
        self.refused(spe.TRACKING_MISMATCH, "the fixed branches or roles changed", request=request)
        roles = rft.TuningRequest(rft.observations_by_rank(c["pset"].records, holdout=(10,), declared=c["declared"]),
                                  rft.FREE, rft.DECLARED)
        self.refused(spe.TRACKING_MISMATCH, "the fixed branches or roles changed", request=roles)
        fitted_ = dict(self.ortho_result.fitted, E1=self.ortho_result.fitted["E1"] * 1.01)
        self.refused(spe.TRACKING_MISMATCH, "not the estimate", result=replace(self.ortho_result, fitted=fitted_))
        self.refused(spe.TRACKING_MISMATCH, "another modal set",
                     pset=modal_set([mode(k + 1, c["hz"][k] * 1.001, c["ids"], np.ones(len(c["ids"]))) for k in range(10)]))

    def test_a_result_whose_own_branches_were_not_followed_is_not_assessed(self):
        block = copy.deepcopy(self.ortho_block)
        block["branch"]["verdict"] = rre.BRANCH_NOT_IDENTIFIABLE
        self.refused(rre.INVALID_INPUT, "FIT branches of the result itself were not followed", block=block)

    def test_a_frequency_only_result_is_assessed_as_before_and_never_with_a_tracking_context(self):
        c = self.shear
        request = rft.TuningRequest(rft.observations_by_rank(c["pset"].records, holdout=(8, 9)), rft.FREE)
        result, block = spe.run_estimation(c["pset"], c["plate"], request)
        self.assertFalse(spe.is_tracked(block))
        self.assertNotIn("tracking", block)
        single = replace(result, status=rft.SUPPORTED)  # stands for a frequency-only result with one estimate
        with self.assertRaises(rre.EstimationRefused) as caught:
            spe.run_uncertainty(c["pset"], c["plate"], request, single, {}, tracking=c["tracking"], block=block)
        self.assertEqual(caught.exception.code, spe.TRACKING_MISMATCH)
        self.assertIn("A tracking context was given for a frequency-only result", str(caught.exception))
        calls, original = [], spe.run_estimation

        def quick(*args, **kwargs):  # the refit itself is not what is tested here: how it is asked for is
            calls.append((args[2], kwargs))
            return single, block

        spe.run_estimation = quick
        try:
            found = spe.run_uncertainty(c["pset"], c["plate"], request, single, {"mass": (310.0, 330.0)}, block=block)
        finally:
            spe.run_estimation = original
        self.assertEqual(len(calls), found["refits"])
        self.assertTrue(all(asked is request and not kwargs for asked, kwargs in calls))  # the same plain rank request
        self.assertNotIn("tracked_refits", found)
        self.assertEqual({row["status"] for row in found["sensitivity"]}, {"ASSESSED"})


class RefitBranchTests(AbaqusForbiddenMixin, unittest.TestCase):
    """Refits of a tracked result on a changed plate. One assessment is shared: the plate widened from 250 to 300 mm,
    where two of the fixed reference modes change their order, and lengthened from 400 to 440 mm, where two fixed
    reference modes mix and cannot be told apart any more."""

    @classmethod
    def setUpClass(cls):
        cls.c = c = case((30000.0, 20000.0, 9000.0), (36000.0, 17000.0, 11000.0), (400.0, 250.0), 8, (7, 8),
                         with_plan=False)
        cls.result, cls.block = fitted(c)
        cls.asked, original = [], spe.run_estimation

        def spy(*args, **kwargs):
            cls.asked.append((args[1], args[2], kwargs.get("tracking")))
            return original(*args, **kwargs)

        spe.run_estimation = spy
        try:
            cls.found = spe.run_uncertainty(c["pset"], c["plate"], c["request"], cls.result,
                                            {"width": (250.0, 300.0), "length": (400.0, 440.0)}, tracking=c["tracking"],
                                            block=cls.block)
        finally:
            spe.run_estimation = original
        cls.log = cls.found["tracked_refits"]

    def entry(self, **changed):
        return next(entry for entry in self.log if entry["changed"] == changed)

    def test_the_result_records_what_it_was_tracked_with(self):
        record = self.block["tracking"]
        self.assertEqual(record["degree"], self.c["request"].degree)
        self.assertEqual(record["branches"], [[o.record, o.role, o.surrogate_rank] for o in self.c["request"].observations])
        self.assertEqual(self.found["tracking"], record)

    def test_small_perturbations_are_tracked_refits_on_the_same_branches(self):
        small = [e for e in self.log if any(abs(value / getattr(self.c["plate"], name) - 1.0) < 0.011
                                            for name, value in e["changed"].items())]
        self.assertEqual(len(small), 6)  # length, width and nu12 by -/+ 1 %
        for e in small:
            self.assertEqual(e["status"], "ASSESSED", e)
            self.assertEqual(e["reference_ranks_moved"], {})
            self.assertGreater(e["lowest_reference_mac"], 0.99)
            self.assertEqual(e["branch_verdict"], rre.BRANCHES_TRACKED)
        rows = {row["input"]: row for row in self.found["sensitivity"] if row["method"].startswith("the same fit")}
        for name in ("length", "width", "nu12"):
            self.assertEqual(rows[name]["status"], "ASSESSED")
            self.assertTrue(all(np.isfinite(value) for value in rows[name]["exponents"].values()))
        self.assertTrue(all(tracking is self.c["tracking"] for _plate, _request, tracking in self.asked))

    def test_a_reference_mode_crossing_under_a_perturbation_is_followed_by_shape_not_by_rank(self):
        e = self.entry(width_mm=300.0)
        moved = {int(record): ranks for record, ranks in e["reference_ranks_moved"].items()}
        self.assertTrue(moved, e)  # on the wider plate the fixed reference modes have other ranks
        self.assertGreaterEqual(e["lowest_reference_mac"], rre.TRACKING_MINIMUM_MAC)
        plate, request, _tracking = next(item for item in self.asked if item[0].width_mm == 300.0)
        ranks = {o.record: o.surrogate_rank for o in request.observations}
        nominal = {o.record: o.surrogate_rank for o in self.c["request"].observations}
        for record, (before, after) in moved.items():
            self.assertEqual((nominal[record], ranks[record]), (before, after))
        self.assertEqual({r: k for r, k in ranks.items() if r not in moved}, {r: k for r, k in nominal.items() if r not in moved})
        # the mode asked for on the wider plate has the shape of the nominal reference mode, on the same relative grid
        xy = self.c["xy"]
        _hz, before_shapes = ritz_at(self.c["plate"], xy, self.c["plate"].reference, count=12)
        _hz, after_shapes = ritz_at(plate, xy * np.array([1.0, 300.0 / 250.0]), plate.reference, count=12)
        for record, (before, after) in moved.items():
            self.assertGreater(modal_assurance_criterion(before_shapes[:, before - 1], after_shapes[:, after - 1]), 0.85)
            self.assertLess(modal_assurance_criterion(before_shapes[:, before - 1], after_shapes[:, before - 1]), 0.3)

    def test_a_reference_branch_that_cannot_be_recognised_is_not_assessed_and_says_why(self):
        e = self.entry(length_mm=440.0)
        self.assertEqual(e["status"], "NOT_ASSESSED")
        self.assertIn("is not recognised on the changed plate", e["reason"])
        self.assertIn("not compared with whatever mode has its old rank", e["reason"])
        self.assertFalse(any(plate.length_mm == 440.0 for plate, _request, _tracking in self.asked))  # no fit at all
        row = next(row for row in self.found["ranges"] if row["input"] == "length" and row["value"] == 440.0)
        self.assertEqual(row["status"], "NOT_ASSESSED")
        self.assertIn("is not recognised on the changed plate", row["reason"])
        self.assertIsNone(row["values"])

    def test_a_refit_that_lost_a_fit_branch_is_not_assessed(self):
        """The refit ends with a FIT branch that was not followed (made so here): its numbers are not used."""
        c, original = self.c, spe.run_estimation

        def lossy(*args, **kwargs):
            part = copy.deepcopy(self.block)
            part["branch"]["rows"][2].update(status=rre.LOST, role=rft.FIT)
            part["branch"]["verdict"] = rre.BRANCH_NOT_IDENTIFIABLE
            return self.result, part

        spe.run_estimation = lossy
        try:
            found = spe.run_uncertainty(c["pset"], c["plate"], c["request"], self.result, {"nu12": (0.29, 0.31)},
                                        tracking=c["tracking"], block=self.block)
        finally:
            spe.run_estimation = original
        self.assertTrue(found["tracked_refits"])
        for e in found["tracked_refits"]:
            self.assertEqual(e["status"], "NOT_ASSESSED")
            self.assertIn("was not followed from the reference to the fitted values", e["reason"])
        self.assertTrue(all(row["status"] == "NOT_ASSESSED" and row["reason"] for row in found["sensitivity"]
                            if row["method"].startswith("the same fit")))
        self.assertTrue(all(row["status"] == "NOT_ASSESSED" for row in found["ranges"] if row["input"] == "nu12"))


class SavedTrackedResultTests(_Recovered):
    def exported(self) -> dict:
        return json.loads(json.dumps(spe.export_document(self.ortho_result, self.ortho_block), default=str))

    def opened(self, saved: dict) -> dict:
        return spe.block_from_export(saved, rft.result_from_export(saved))

    def test_a_tracked_result_opens_as_it_was_saved(self):
        saved = self.exported()
        self.assertIn(spe.LABEL_TRACKED, saved["statement"])
        block = self.opened(saved)
        live = self.ortho_block
        for key in ("presentation", "stiffness", "constants", "branch", "mac_change", "minima", "statements", "identities"):
            self.assertEqual(json.loads(json.dumps(block[key])), json.loads(json.dumps(live[key])), key)
        self.assertTrue(block["shape_review"]["mapping"]["conditional"])
        self.assertEqual(block["correspondence"]["statement"], spe.TRACKED_STATEMENT)

    def test_a_file_cannot_raise_its_status_or_drop_its_conditions(self):
        saved = self.exported()
        part = saved[spe.EXPORT_KEY]
        part["presentation"] = {"verdict": rre.SUPPORTED_ESTIMATE, "reasons": [], "numerically_consistent": True}
        part["validity"], part["assumptions"] = "ESTABLISHED", []
        part["shape_review"]["mapping"]["status"] = "VERIFIED"
        part["correspondence"]["statement"] = "identities established"
        block = self.opened(saved)
        self.assertEqual(block["presentation"]["verdict"], spe.SHAPE_TRACKED)
        self.assertTrue(block["presentation"]["reasons"])
        self.assertEqual(block["validity"], spe.TRACKED_VALIDITY)
        self.assertEqual(block["assumptions"], list(spe.TRACKED_ASSUMPTIONS))
        self.assertTrue(block["shape_review"]["mapping"]["conditional"])
        self.assertEqual(block["correspondence"]["statement"], spe.TRACKED_STATEMENT)

    def test_inconsistent_or_incomplete_tracked_parts_are_refused(self):
        def broken(change):
            saved = self.exported()
            change(saved[spe.EXPORT_KEY])
            with self.assertRaises(rft.TuningRefused):
                self.opened(saved)

        broken(lambda part: part.update(label=spe.LABEL))  # the frequency-only label on a tracked fit
        broken(lambda part: part.update(shape_review=None))
        broken(lambda part: part["correspondence"].update(fitted=None))
        broken(lambda part: part["branch"].update(verdict="FINE"))
        broken(lambda part: part["branch"]["rows"][0].update(status=rre.LOST, role=rft.FIT))  # rows against the verdict
        broken(lambda part: part["correspondence"].update(kind="OTHER"))
        saved = self.exported()
        saved[spe.EXPORT_KEY]["correspondence"]["kind"] = rre.RANK_HYPOTHESIS  # a tracked label on a rank-only fit
        with self.assertRaises(rft.TuningRefused):
            self.opened(saved)


class PageTests(AbaqusForbiddenMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from new_gui.theme import create_application

        cls.app = QApplication.instance() or create_application([])
        cls.folder = Path(tempfile.mkdtemp())
        cls.truth, cls.reference = (30000.0, 20000.0, 9000.0), (36000.0, 17000.0, 11000.0)
        cls.plate = plate_of(400.0, 250.0, cls.reference)
        cls.ids, cls.xy = grid(cls.plate)
        cls.hz, cls.shapes = ritz_at(cls.plate, cls.xy, cls.truth, count=8)
        cls.unv = shapes_support.write_modal_file(cls.folder / "plate.unv", cls.hz, cls.shapes, cls.ids)
        cls.points = cls.folder / "points.json"
        cls.points.write_text(json.dumps({"point_ids": cls.ids, "xy_mm": cls.xy.tolist()}), encoding="utf-8")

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

    def reviewed(self, panel):
        self.assertTrue(panel.choose_plate_file(str(self.unv)))
        self.wait(panel)
        panel.set_plate(length=400, width=250, thickness=2, mass=320, nu12=0.3, source="synthetic sheet",
                        categories=dict(zip(rre.INPUT_NAMES, CATEGORIES)), E1=self.reference[0], E2=self.reference[1],
                        G12=self.reference[2])
        self.assertTrue(panel.choose_points_file(str(self.points)))
        panel.set_mapping(evidence="scan reconstruction of session A", frame=True, normal=True, session=False,
                          carryover="the owner's statement that the same points were scanned")
        panel.parameterization.setCurrentIndex(panel.parameterization.findData(rft.FREE))
        self.app.processEvents()
        self.assertTrue(panel.review_shapes(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.review, panel.message.text())
        return panel

    def declared_after_review(self, panel) -> dict:
        """The user's part: each record's Ritz mode at the reference, read from the review table."""
        best = {row["record"]: row["best_rank"] for row in panel.review["records_review"]}
        panel.declared.setText(", ".join(f"{record}:{rank}" for record, rank in best.items() if record != rank))
        self.app.processEvents()
        return best

    def test_the_tracked_workflow_recovers_the_plate_and_is_saved_and_reopened(self):
        panel = self.reviewed(self.panel())
        self.assertFalse(panel.track_check.isChecked())  # never ticked by the program
        self.assertTrue(panel.track_check.isEnabled())
        best = self.declared_after_review(panel)
        self.assertNotEqual(best, {record: record for record in best})  # the order crosses at the reference
        panel.track_check.setChecked(True)
        self.assertFalse(panel.reg_fixed.isChecked())
        self.assertFalse(panel.run())  # tracking was chosen; nothing is fixed yet
        self.assertIn("is not fixed", panel.message.text())
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.result, panel.message.text())
        for part in ("follows the Ritz branches you fixed", "a MAC is not part of the objective",
                     "CONDITIONAL CARRYOVER from another session, NOT VERIFIED", "not an established identity",
                     "Ritz mode 4 at the reference"):
            self.assertIn(part, self.asked[0])
        block = panel.block
        self.assertTrue(spe.is_tracked(block))
        self.assertEqual(block["presentation"]["verdict"], spe.SHAPE_TRACKED)
        self.assertLess(off(panel.result.fitted, self.truth), 1.0e-5)
        self.assertIn("SHAPE-TRACKED DIAGNOSTIC HYPOTHESIS", panel.presentation.text())
        self.assertIn(spe.LABEL_TRACKED, panel.presentation.text())
        change = panel.table_cells("plate_mac_change")
        self.assertEqual(len(change), 8)
        self.assertTrue(all(cells[10].startswith("TRACKED") for cells in change))
        self.assertEqual(len(panel.table_cells("reg_branch")), 8)
        self.assertEqual(len(panel.table_cells("reg_fitted")), 8)
        self.assertEqual(len(panel.table_cells("reg_reference")), 8)
        self.assertTrue(panel.shown(panel.mac_change_title))
        identities = panel.table_cells("plate_identities")
        self.assertTrue(all(cells[6].startswith("NOT ESTABLISHED") for cells in identities))
        self.assertIn("NO MODE IDENTITY IS ESTABLISHED", panel.identity_statement.text())
        self.assertEqual(len(panel.table_cells("plate_minima")[0]), 9)
        summary = panel.summary_document()
        for part in ("followed the Ritz branches fixed after that review", "CONDITIONAL CARRYOVER",
                     "before and after the fit", "Mode identities: none established"):
            self.assertIn(part, summary)
        self.assertTrue(panel.run_stability(), panel.message.text())  # refits on the same branches
        self.wait(panel)
        self.assertIsNotNone(panel.stability, panel.message.text())
        target = self.folder / "tracked.json"
        self.assertTrue(panel.export(str(target)))
        live = [panel.table_cells(key) for key in ("plate_mac_change", "reg_branch", "reg_stiffness", "plate_identities")]
        self.assertTrue(panel.open_result(str(target)), panel.message.text())
        self.assertTrue(spe.is_tracked(panel.block))
        self.assertEqual([panel.table_cells(key) for key in ("plate_mac_change", "reg_branch", "reg_stiffness",
                                                             "plate_identities")], live)
        self.assertIn("SHAPE-TRACKED DIAGNOSTIC HYPOTHESIS", panel.presentation.text())

    def test_a_stale_review_withdraws_tracking_and_nothing_is_fitted_by_rank_instead(self):
        panel = self.reviewed(self.panel())
        self.declared_after_review(panel)
        panel.track_check.setChecked(True)
        panel.reg_fixed.setChecked(True)
        panel.set_mapping(carryover="another basis")  # a statement about the document changed
        self.app.processEvents()
        self.assertIsNone(panel.review)
        self.assertFalse(panel.track_check.isChecked())
        self.assertFalse(panel.reg_fixed.isChecked())
        self.assertFalse(panel.track_check.isEnabled())
        self.assertFalse(panel.run())
        self.assertIn("is not fixed", panel.message.text())
        self.assertIsNone(panel.result)
        panel.track_check.setChecked(True)  # forced without a review: still no rank-only fit in its place
        panel.reg_fixed.setChecked(True)
        self.assertFalse(panel.run())
        self.assertIn("Nothing was fitted by frequency rank instead", panel.message.text())
        self.assertEqual(self.asked, [])
        self.assertIsNone(panel.result)

    def test_the_frequency_only_route_is_unchanged_and_its_stability_check_runs_beside_a_review(self):
        panel = self.reviewed(self.panel())
        panel.reg_fixed.setChecked(True)  # tracking not chosen: the ranks of section 2 are plain frequency ranks
        self.assertTrue(panel.run(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.result, panel.message.text())
        self.assertFalse(spe.is_tracked(panel.block))
        self.assertIn(panel.block["presentation"]["verdict"], (spe.FREQUENCY_ONLY, spe.COMPETING))
        self.assertIn("frequencies only", self.asked[0])
        self.assertFalse(panel.mac_change_title.isVisible())
        self.assertNotIn("plate_mac_change", panel._tables)
        self.assertTrue(panel.run_stability(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.stability, panel.message.text())
        panel.track_check.setChecked(True)  # choosing tracking afterwards clears the result of the other kind of fit
        self.assertIsNone(panel.result)
        self.assertFalse(panel.reg_fixed.isChecked())


if __name__ == "__main__":
    unittest.main()
