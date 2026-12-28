"""ISOTROPIC-PLATE-ESTIMATION-01: Young's modulus and Poisson ratio of a standalone isotropic plate.

Synthetic plates only. The "measured" frequencies and shapes are those of the Kirchhoff-Ritz free plate at a KNOWN E
and nu that the route is never told; it gets the modal set, the entered plate and the fixed correspondence. What is
checked:

* E is recovered with the true nu declared, and E and nu together are recovered on the profile, also when the order of
  the Ritz modes at the reference nu is not the measured order;
* the isotropic relations are enforced, and no material value is entered or assumed;
* a nu the FIT records do not resolve is not reported: a boundary solution, a profile that fits over the whole range
  and lost branches of close modes each give NU_NOT_RESOLVED with ranges instead of a number;
* HOLDOUT frequencies are predicted and take no part in the estimate;
* a MAC is a diagnostic only; a result is exported and reopened, and a file cannot report what its profile does not give;
* the page runs the option in the real window, and the CFRP plate and beam routes beside it are untouched.
"""

from __future__ import annotations

import copy
import json
import math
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

from plate_forward_support import AbaqusForbiddenMixin  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from services import standalone_isotropic_plate as sip  # noqa: E402
from services import standalone_plate_estimation as spe  # noqa: E402
import test_plate_direct_shape_review as support  # noqa: E402

SAME_SESSION, CARRIED = support.SAME_SESSION, support.CARRIED
REFERENCE_NU = 0.3  # the nu the user declares as the reference of the correspondence; never the hidden truth below


def case(size, E, nu, count=10, holdout=(9, 10), reference_nu=REFERENCE_NU, by_shape=True) -> dict:
    """An isotropic plate measured at a hidden (E, nu). The user's part: the ranks of the records at the reference nu,
    read from a shape review there (``by_shape``) or left as plain frequency ranks."""
    plate = support.plate_of(size[0], size[1], spe.NEUTRAL_REFERENCE, nu12=reference_nu)
    truth = sip.isotropic_plate(plate, nu)
    ids, xy = support.grid(plate, 9, 7)
    hz, shapes = support.ritz_at(truth, xy, (E, E, sip.shear(E, nu)), count=count + 2)
    modes = [support.mode(k + 1, hz[k], ids, shapes[:, k] * np.exp(0.3j * k)) for k in range(count)]
    pset, mapping = support.modal_set(modes), support.document(ids, xy, plate)
    declared = None
    if by_shape:
        review = spe.shape_review(pset, mapping, SAME_SESSION, sip.isotropic_plate(plate, reference_nu))
        declared = {row["record"]: row["best_rank"] for row in review["records_review"]}
    observations = rft.observations_by_rank(pset.records, holdout=holdout, declared=declared)
    return dict(plate=plate, pset=pset, mapping=mapping, observations=observations, E=E, nu=nu, hz=hz, declared=declared,
                D=sip.flexural_rigidity(E, nu, plate.thickness_mm))


def estimate(c: dict, mode=sip.NU_ESTIMATED, nu=REFERENCE_NU, shapes=True, **more) -> dict:
    return sip.run_estimation(c["pset"], c["plate"], more.pop("observations", c["observations"]), mode, nu,
                              mapping=c["mapping"] if shapes else None, statement=more.pop("statement", SAME_SESSION)
                              if shapes else None, **more)


class _Solved(AbaqusForbiddenMixin, unittest.TestCase):
    """Estimations shared by the tests that only read them."""

    _shared: dict = {}

    @classmethod
    def setUpClass(cls):
        shared = _Solved._shared
        if not shared:
            shared["plain"] = case((300.0, 200.0), 4.21e4, 0.31)  # the measured order is the order at the reference
            shared["plain_block"] = estimate(shared["plain"])
            shared["crossed"] = case((400.0, 250.0), 3.3e3, 0.42)  # two modes change their order before the truth
            shared["crossed_block"] = estimate(shared["crossed"], statement=CARRIED)
        for name, value in shared.items():
            setattr(cls, name, value)


class RecoveryTests(_Solved):
    def test_e_and_nu_are_recovered_together(self):
        c, block = self.plain, self.plain_block
        best = block["best"]
        self.assertAlmostEqual(best["nu"], c["nu"], places=5)
        self.assertAlmostEqual(best["E"] / c["E"], 1.0, places=5)
        self.assertAlmostEqual(best["D"] / c["D"], 1.0, places=5)
        self.assertEqual(block["nu_resolution"]["verdict"], sip.NU_RESOLVED)
        self.assertEqual(block["presentation"]["verdict"], sip.CONDITIONAL_ESTIMATE)
        self.assertEqual(len(block["minima"]), 1)
        self.assertIsNone(best["boundary"])
        values = {row["quantity"]: row for row in block["quantities"]}
        self.assertAlmostEqual(values["nu"]["value"], c["nu"], places=5)
        self.assertAlmostEqual(values["E"]["value"] / c["E"], 1.0, places=5)
        self.assertAlmostEqual(values["G"]["value"], values["E"]["value"] / (2.0 * (1.0 + values["nu"]["value"])), places=6)

    def test_recovery_across_a_mode_order_crossing_in_nu(self):
        """At the reference nu two Ritz modes stand in the other order; the fixed branches are followed by shape."""
        c, block = self.crossed, self.crossed_block
        self.assertNotEqual(c["declared"], {n: n for n in range(1, 11)})
        self.assertAlmostEqual(block["best"]["nu"], c["nu"], places=5)
        self.assertAlmostEqual(block["best"]["E"] / c["E"], 1.0, places=5)
        rows = {row["record"]: row for row in block["rows"]}
        crossed = [record for record, row in rows.items() if row["rank"] != row["rank_now"]]
        self.assertTrue(crossed)
        for record, row in rows.items():
            self.assertEqual(row["rank_now"], record)  # at the truth the branches stand in the measured order
            self.assertEqual(row["branch"], rre.TRACKED)
            self.assertGreaterEqual(row["lowest_step_mac"], rre.TRACKING_MINIMUM_MAC)
        self.assertEqual(block["nu_resolution"]["verdict"], sip.NU_RESOLVED)

    def test_plain_frequency_ranks_across_that_crossing_do_not_recover_and_are_not_called_verified(self):
        c = case((400.0, 250.0), 3.3e3, 0.42, by_shape=False)
        block = estimate(c, shapes=False)
        self.assertGreater(abs(block["best"]["nu"] - 0.42), 1.0e-3)  # the rank hypothesis at the reference is wrong here
        self.assertEqual(block["correspondence"]["kind"], rre.RANK_HYPOTHESIS)
        self.assertEqual(block["presentation"]["verdict"], sip.DIAGNOSTIC_ONLY)
        self.assertIn("unverified frequency-rank hypothesis", " ".join(block["presentation"]["reasons"]))

    def test_e_with_the_true_nu_declared_and_held(self):
        c = self.plain
        block = estimate(c, sip.NU_FIXED, c["nu"])
        self.assertAlmostEqual(block["best"]["E"] / c["E"], 1.0, places=10)
        self.assertEqual(block["nu_resolution"]["verdict"], sip.NU_HELD)
        self.assertEqual(block["solves"], 1)  # one Ritz solve gives the estimate: E is in closed form
        self.assertEqual(len(block["profile"]), 1)
        self.assertIsNone(block["identifiability"])
        values = {row["quantity"]: row for row in block["quantities"]}
        self.assertEqual(values["nu"]["status"], "DECLARED, HELD, NOT IDENTIFIED")
        self.assertIn("is declared and held", " ".join(block["presentation"]["conditions"]))

    def test_a_declared_nu_that_is_not_the_plates_gives_another_e_and_d_and_larger_residuals(self):
        c = self.crossed
        block = estimate(c, sip.NU_FIXED, 0.30)
        self.assertGreater(block["best"]["fit_rms_ln"], 0.01)
        self.assertGreater(abs(block["best"]["D"] / c["D"] - 1.0), 0.05)
        self.assertEqual(block["nu_resolution"]["verdict"], sip.NU_HELD)  # held, never "identified"

    def test_every_frequency_scales_as_the_root_of_e(self):
        c = self.plain
        sweep = sip.Sweep(c["plate"], 0.31, 10, 14, range(1, 9))
        unit = sweep.at(0.31)["branch_hz"]
        self.assertTrue(np.allclose(np.array(c["hz"][:10]) / unit, math.sqrt(c["E"] / sip.UNIT_MPA), rtol=1.0e-10))

    def test_the_isotropic_relations_are_what_the_solver_is_given(self):
        plate = sip.isotropic_plate(self.plain["plate"], 0.27)
        self.assertEqual(plate.nu12, 0.27)
        self.assertEqual(plate.reference[0], plate.reference[1])
        self.assertAlmostEqual(plate.reference[2], plate.reference[0] / (2.0 * 1.27), places=9)
        self.assertEqual(plate.material_axis, "")
        d = rft.bending_stiffness(7.0e4, 7.0e4, 0.27, sip.shear(7.0e4, 0.27), 2.0)
        self.assertAlmostEqual(d.D11, sip.flexural_rigidity(7.0e4, 0.27, 2.0), places=9)
        self.assertAlmostEqual(d.D66, d.D11 * (1.0 - 0.27) / 2.0, places=9)  # the isotropic twisting stiffness

    def test_no_material_property_is_entered_or_assumed(self):
        source = (ROOT / "src" / "services" / "standalone_isotropic_plate.py").read_text(encoding="utf-8")
        for constant in ("7850", "7800", "210e9", "2.1e11", "2.1e5", "210000", "200000", "2700", "69000", "70000"):
            self.assertNotIn(constant, source)
        self.assertEqual((sip.NU_LOW, sip.NU_HIGH), (-0.9, 0.49))  # the whole admissible range, no material prior
        statements = {row[0]: row for row in self.plain_block["statements"]}
        self.assertIn("No density, modulus, Poisson ratio or material name was taken from a table or a prior",
                      statements["7. Material properties and validity"][2])
        self.assertIn("NO_MATERIAL_PROPERTY_ASSUMED", self.plain_block["label"])
        self.assertAlmostEqual({r["quantity"]: r for r in self.plain_block["quantities"]}["density"]["value"],
                               320.0e-3 / (0.3 * 0.2 * 0.002), places=6)


class HoldoutTests(_Solved):
    def test_holdout_records_are_predicted_and_take_no_part(self):
        c, block = self.plain, self.plain_block
        rows = {row["record"]: row for row in block["rows"]}
        for record in (9, 10):
            self.assertEqual(rows[record]["role"], rft.HOLDOUT)
            self.assertLess(abs(rows[record]["relative"]), 1.0e-6)
        self.assertEqual((block["fit_quality"]["fit_count"], block["fit_quality"]["holdout_count"]), (8, 2))
        shifted = [rft.Observation(o.record, o.hz * (1.09 if o.record == 10 else 1.0), o.role, o.surrogate_rank)
                   for o in c["observations"]]
        pset = spe.modal_set(experimental_file="s", experimental_sha256="a" * 64, records=[(o.record, o.hz) for o in shifted])
        moved = sip.run_estimation(pset, c["plate"], shifted, sip.NU_ESTIMATED, REFERENCE_NU)
        self.assertAlmostEqual(moved["best"]["nu"], block["best"]["nu"], places=9)  # only a HOLDOUT frequency changed
        self.assertAlmostEqual(moved["best"]["E"], block["best"]["E"], places=6)
        self.assertEqual(moved["fit_quality"]["holdout_verdict"], rft.HOLDOUT_DISAGREES)
        self.assertEqual(moved["presentation"]["verdict"], sip.DIAGNOSTIC_ONLY)
        self.assertIn("HOLDOUT record(s) 10 are not predicted", " ".join(moved["presentation"]["reasons"]))

    def test_without_a_holdout_that_is_said(self):
        c = self.plain
        every = [rft.Observation(o.record, o.hz, rft.FIT, o.surrogate_rank) for o in c["observations"]]
        block = estimate(c, observations=every)
        self.assertEqual(block["presentation"]["verdict"], sip.DIAGNOSTIC_ONLY)
        self.assertIn("There is no HOLDOUT record", " ".join(block["presentation"]["reasons"]))


class IdentifiabilityTests(_Solved):
    def test_the_profile_is_the_whole_admissible_range_and_lists_every_minimum(self):
        block = self.plain_block
        nus = [p["nu"] for p in block["profile"]]
        self.assertEqual((nus[0], nus[-1], len(nus)), (sip.NU_LOW, sip.NU_HIGH, 140))
        self.assertEqual(block["minima"][0]["nu"], block["best"]["nu"])
        self.assertLessEqual(block["best"]["cost"], min(p["cost"] for p in block["profile"]))
        rank = block["identifiability"]
        self.assertEqual((rank["practical_rank"], rank["of"]), (2, 2))
        self.assertGreater(rank["spread_of_d_ln_f_d_nu"], 0.3)
        span = block["nu_resolution"]["interval"]
        self.assertLess(span["nu"][0], block["best"]["nu"])
        self.assertGreater(span["nu"][1], block["best"]["nu"])
        self.assertIn("Not a confidence interval", span["meaning"])

    def test_noisy_records_that_react_to_nu_alike_give_no_unique_nu(self):
        """Three FIT records whose frequencies react to nu almost alike, measured up to 3 % off: the lowest residual
        runs to an end of the range. No nu is reported; E and D are given as ranges."""
        c = self.plain
        slopes = self.plain_block["identifiability"]["d_ln_f_d_nu"]
        alike = sorted(sorted(slopes, key=lambda record: slopes[record])[:3])
        noise = dict(zip(alike, (0.97, 1.0, 1.03)))  # ordered like their small differences in sensitivity
        observations = [rft.Observation(o.record, o.hz * noise.get(o.record, 1.0), rft.FIT if o.record in alike else rft.HOLDOUT,
                                        o.surrogate_rank) for o in c["observations"]]
        pset = spe.modal_set(experimental_file="s", experimental_sha256="a" * 64, records=[(o.record, o.hz) for o in observations])
        block = sip.run_estimation(pset, c["plate"], observations, sip.NU_ESTIMATED, REFERENCE_NU)
        resolved = block["nu_resolution"]
        self.assertEqual(resolved["verdict"], sip.NU_NOT_RESOLVED, resolved)
        self.assertTrue(block["best"]["boundary"] or len(resolved["interval"]["touches"]) == 2, resolved)
        values = {row["quantity"]: row for row in block["quantities"]}
        self.assertIsNone(values["nu"]["value"])
        self.assertIsNone(values["E"]["value"])
        self.assertNotIn("G", values)
        self.assertEqual(len(values["nu"]["range"]), 2)
        self.assertLess(values["D"]["range"][0], values["D"]["range"][1])
        self.assertEqual(block["presentation"]["verdict"], sip.DIAGNOSTIC_ONLY)
        self.assertIn("no unique nu, and no unique E, is reported", " ".join(block["presentation"]["reasons"]))
        self.assertEqual({row[0]: row for row in block["statements"]}["2. Identifiability of nu"][1], sip.NU_NOT_RESOLVED)

    def test_a_boundary_solution_is_named_and_is_not_a_result(self):
        """Frequencies that ask for a nu beyond the admissible range (a plate that is not isotropic)."""
        c = self.plain
        bent = [rft.Observation(o.record, o.hz * math.exp(0.25 * self.plain_block["identifiability"]["d_ln_f_d_nu"].get(o.record, 0.0)),
                                o.role, o.surrogate_rank) for o in c["observations"]]
        pset = spe.modal_set(experimental_file="s", experimental_sha256="a" * 64, records=[(o.record, o.hz) for o in bent])
        block = sip.run_estimation(pset, c["plate"], bent, sip.NU_ESTIMATED, REFERENCE_NU)
        self.assertEqual(block["best"]["boundary"], "UPPER")
        self.assertEqual(block["best"]["nu"], sip.NU_HIGH)
        self.assertEqual(block["nu_resolution"]["verdict"], sip.NU_NOT_RESOLVED)
        self.assertIn("a boundary solution, not a minimum of the profile", " ".join(block["nu_resolution"]["reasons"]))

    def test_close_modes_of_a_square_plate_lose_their_branches_and_that_is_said(self):
        """A square isotropic plate has pairs of modes that exchange and mix as nu changes."""
        c = case((250.0, 250.0), 1.9e5, 0.22, by_shape=False)
        block = estimate(c, shapes=False)
        self.assertTrue(block["best"]["lost_branches"])
        self.assertTrue(block["best"]["lost_fit_records"])
        self.assertEqual(block["nu_resolution"]["verdict"], sip.NU_NOT_RESOLVED)
        self.assertIn("was not followed from the reference nu", " ".join(block["nu_resolution"]["reasons"]))
        lost = [row for row in block["rows"] if row["branch"] == rre.LOST]
        self.assertTrue(lost)
        self.assertIn("Lost branch(es)", {row[0]: row for row in block["statements"]}["5. Modal correspondence and branches"][2])
        self.assertEqual(sorted(row["record"] for row in block["rows"]), list(range(1, 11)))  # nothing is excluded

    def test_competing_minima_within_the_diagnostic_level_are_listed_and_none_is_chosen(self):
        points = [{"nu": nu, "E": 1.0, "D": 1.0, "fit_rms_ln": rms} for nu, rms in ((0.1, 0.03), (0.2, 0.004), (0.3, 0.03))]
        minima = [{"nu": 0.2, "E": 1.0, "G": 1.0, "D": 1.0, "fit_rms_ln": 0.004, "holdout_rms_ln": None, "boundary": None,
                   "lost_fit_records": []},
                  {"nu": -0.4, "E": 1.3, "G": 1.0, "D": 1.1, "fit_rms_ln": 0.012, "holdout_rms_ln": None, "boundary": None,
                   "lost_fit_records": []}]
        found = sip.resolution(sip.NU_ESTIMATED, minima, points, {"practical_rank": 2})
        self.assertEqual(found["verdict"], sip.NU_NOT_RESOLVED)
        self.assertEqual([m["nu"] for m in found["competing"]], [-0.4])
        self.assertIn("competing hypotheses, none is chosen", " ".join(found["reasons"]))
        alone = sip.resolution(sip.NU_ESTIMATED, minima[:1] + [dict(minima[1], fit_rms_ln=0.09)], points, {"practical_rank": 2})
        self.assertEqual(alone["verdict"], sip.NU_RESOLVED)  # a far worse minimum is listed, not competing
        deficient = sip.resolution(sip.NU_ESTIMATED, minima[:1], points, {"practical_rank": 1})
        self.assertIn("not numerically distinguishable", " ".join(deficient["reasons"]))

    def test_invalid_requests_are_refused_before_anything_is_solved(self):
        c = self.plain

        def refused(part, **given):
            solves = []
            with self.assertRaises(rft.TuningRefused) as caught:
                estimate(c, given.pop("mode", sip.NU_ESTIMATED), given.pop("nu", REFERENCE_NU), progress=solves.append, **given)
            self.assertIn(part, str(caught.exception))
            self.assertEqual(solves, [])

        refused("outside the range", nu=0.6)
        refused("outside the range", mode=sip.NU_FIXED, nu=-0.95)
        refused("State whether nu is declared and held, or estimated", mode="")
        few = [rft.Observation(o.record, o.hz, rft.FIT if o.record < 3 else rft.HOLDOUT, o.surrogate_rank) for o in c["observations"]]
        refused("E and nu together need at least three", observations=few)
        twice = [rft.Observation(o.record, o.hz, o.role, 1 if o.record == 2 else o.surrogate_rank) for o in c["observations"]]
        refused("each surrogate rank may match only one experimental record", observations=twice)
        refused("does not name exactly the records", observations=c["observations"][:-1])
        refused("Ritz basis degree", degree=30)
        with self.assertRaises(rre.EstimationRefused):
            sip.run_estimation(c["pset"], c["plate"], c["observations"], sip.NU_ESTIMATED, REFERENCE_NU, mapping=c["mapping"])


class ShapeAndSensitivityTests(_Solved):
    def test_mac_is_a_diagnostic_and_never_part_of_the_estimate(self):
        c, block = self.plain, self.plain_block
        without = estimate(c, shapes=False)
        self.assertEqual(without["best"]["nu"], block["best"]["nu"])  # the same numbers with and without the shapes
        self.assertEqual(without["best"]["E"], block["best"]["E"])
        self.assertIsNone(without["shapes"])
        self.assertEqual(block["correspondence"]["kind"], rre.SHAPE_REVIEWED)
        self.assertEqual(len(block["shapes"]["mac_change"]), 10)
        for row in block["shapes"]["mac_change"]:
            self.assertGreater(row["fitted_mac"], 0.9999)
        self.assertIn("no MAC entered the estimate", block["shapes"]["statement"])
        self.assertIn(spe.NOT_AN_IDENTITY, " ".join(block["presentation"]["conditions"]))

    def test_shapes_that_contradict_the_fixed_ranks_are_said_and_change_no_number(self):
        c = self.plain
        ids = c["pset"].shapes.point_ids
        scrambled = [support.mode(k + 1, c["hz"][k], [int(i) for i in ids],
                                  np.cos(0.02 * (k + 2) * np.arange(len(ids))) + 0.3) for k in range(10)]
        c2 = dict(c, pset=support.modal_set(scrambled))
        block = estimate(c2)
        self.assertEqual(block["best"]["nu"], self.plain_block["best"]["nu"])
        self.assertEqual(block["presentation"]["verdict"], sip.DIAGNOSTIC_ONLY)
        self.assertIn("do not resemble their fixed Ritz mode most", " ".join(block["presentation"]["reasons"]))

    def test_a_conditional_coordinate_carryover_stays_conditional(self):
        block = self.crossed_block
        self.assertTrue(block["shapes"]["review"]["mapping"]["conditional"])
        self.assertIn("CONDITIONAL carryover from another session", " ".join(block["presentation"]["conditions"]))

    def test_dimensional_sensitivity(self):
        rows = {row["input"]: row for row in self.plain_block["sensitivity"]}
        self.assertEqual((rows["thickness"]["E"], rows["thickness"]["D"], rows["mass"]["E"]), (-3.0, 0.0, 1.0))
        self.assertAlmostEqual(rows["length"]["E"] + rows["width"]["E"], 2.0, places=3)  # D ~ M a^2 at a fixed aspect
        c = self.plain
        thick = dict(c, plate=support.plate_of(300.0, 200.0, spe.NEUTRAL_REFERENCE, nu12=REFERENCE_NU, thickness_mm=2.2))
        block = estimate(thick, sip.NU_FIXED, c["nu"], shapes=False)
        self.assertAlmostEqual(block["best"]["E"] / c["E"], (2.2 / 2.0) ** -3, places=9)
        self.assertAlmostEqual(block["best"]["D"] / c["D"], 1.0, places=9)
        heavy = dict(c, plate=support.plate_of(300.0, 200.0, spe.NEUTRAL_REFERENCE, nu12=REFERENCE_NU, mass_g=352.0))
        self.assertAlmostEqual(estimate(heavy, sip.NU_FIXED, c["nu"], shapes=False)["best"]["E"] / c["E"], 1.1, places=9)
        longer = dict(c, plate=support.plate_of(303.0, 200.0, spe.NEUTRAL_REFERENCE, nu12=REFERENCE_NU))
        measured = math.log(estimate(longer, sip.NU_FIXED, c["nu"], shapes=False)["best"]["E"] / c["E"]) / math.log(1.01)
        self.assertAlmostEqual(measured, rows["length"]["E"], places=2)


class SensitivityBranchTests(AbaqusForbiddenMixin, unittest.TestCase):
    """ISOTROPIC-PLATE-SENSITIVITY-FIX-01: the dimensional sensitivity is computed on the reference branches of the
    result, recognised again by Ritz shape on the changed plate; never on whatever mode has the old rank there."""

    @classmethod
    def setUpClass(cls):
        # modes 7 and 8 are 0.2 % apart and change their order with 1 % of a dimension; record 7 is FIT, record 8 HOLDOUT
        cls.crossing = case((300.0, 250.0), 4.21e4, REFERENCE_NU, holdout=(8, 10), by_shape=False)
        cls.crossing_block = estimate(cls.crossing, sip.NU_FIXED, REFERENCE_NU, shapes=False)
        # ISOTROPIC-PLATE-CI-DETERMINISM-FIX-01: a square plate has exactly degenerate pairs (ranks 4, 5 and 6, 7), and
        # inside such a pair EVERY orthonormal basis is an eigenbasis: which one a run gets is decided by the linear
        # algebra library, not by the plate. Whether a branch of the pair is "recognised" on a plate changed by 1 %
        # (where the pair splits into two definite modes) depends on that basis, so a test must not read the outcome
        # off whatever basis its machine returned. The basis of each pair is therefore stated here: aligned with the
        # split modes (every branch recognised), or, for the pair 6, 7, turned by 45 degrees (both branches lost).
        cls.square = case((250.0, 250.0), 4.21e4, REFERENCE_NU, by_shape=False)
        cls.square_block = cls.estimated(cls.square, cls.reference_with(cls.square, lost=((6, 7),)))

    @staticmethod
    def solver_reference(c):
        """The Ritz solution of the plate at the reference nu, in whatever basis the solver returned."""
        included = [o for o in c["observations"] if o.role in (rft.FIT, rft.HOLDOUT)]
        return sip.Sweep(c["plate"], REFERENCE_NU, max(o.surrogate_rank for o in included), 14,
                         [o.surrogate_rank for o in included if o.role == rft.FIT]).tracker.reference

    @staticmethod
    def degenerate_pairs(reference, top=10) -> list:
        hz = [float(v) for v in reference.frequencies_hz]
        return [(i + 1, i + 2) for i in range(top - 1) if abs(hz[i + 1] / hz[i] - 1.0) < 1.0e-9]

    @classmethod
    def reference_with(cls, c, lost=()):
        """The same Ritz solution with a STATED basis in every degenerate pair: the two vectors of the pair's own
        subspace that are the split modes of the plate made 1 % longer (so every branch is recognised there), or, for
        a pair named in ``lost``, those two turned by 45 degrees (so each is half of either split mode). Only the basis
        inside a degenerate pair is chosen; the subspace, the frequencies and every other mode are the solver's."""
        from dataclasses import replace

        reference = cls.solver_reference(c)
        mass = reference.mass
        longer = sip.isotropic_plate(replace(c["plate"], length_mm=c["plate"].length_mm * 1.01), REFERENCE_NU)
        split = rre._solve(rre.plate_inputs(longer), 14, reference.coefficients.shape[1], longer.reference).coefficients
        coefficients = np.array(reference.coefficients, dtype=float, copy=True)
        for first, second in cls.degenerate_pairs(reference):
            i, j = first - 1, second - 1
            span = coefficients[:, [i, j]]
            span = span @ np.linalg.inv(np.linalg.cholesky(span.T @ mass @ span)).T  # M-orthonormal
            mode = split[:, i] / math.sqrt(float(split[:, i] @ mass @ split[:, i]))
            part = span.T @ mass @ mode
            assert float(part @ part) > 0.99, (first, second, float(part @ part))  # the split mode lies in the pair
            part = part / math.sqrt(float(part @ part))
            a, b = span @ part, span @ np.array([-part[1], part[0]])
            if (first, second) in lost:
                a, b = (a + b) / math.sqrt(2.0), (a - b) / math.sqrt(2.0)
            coefficients[:, i], coefficients[:, j] = a, b
        return replace(reference, coefficients=coefficients)

    @staticmethod
    def estimated(c, reference, **more) -> dict:
        """The estimation of the service itself, with the dimensional sensitivity made on ``reference``."""
        from unittest import mock

        real = sip.sensitivity
        with mock.patch.object(sip, "sensitivity", lambda plate, observations, best, nu, degree, _solver=None: real(
                plate, observations, best, nu, degree, reference)):
            return estimate(c, sip.NU_FIXED, REFERENCE_NU, shapes=False, **more)

    def test_the_stated_bases_are_bases_of_the_same_degenerate_pairs(self):
        """The fixture changes nothing but the basis inside a degenerate pair, and both stated bases are as valid as
        the solver's own."""
        solver = self.solver_reference(self.square)
        self.assertEqual(self.degenerate_pairs(solver), [(4, 5), (6, 7)])
        mass = solver.mass
        for lost in ((), ((6, 7),)):
            stated = self.reference_with(self.square, lost=lost)
            self.assertEqual(list(stated.frequencies_hz), list(solver.frequencies_hz))
            gram = stated.coefficients.T @ mass @ stated.coefficients
            own = solver.coefficients.T @ mass @ solver.coefficients
            np.testing.assert_allclose(gram / own[0, 0], np.eye(gram.shape[0]), atol=1.0e-8)  # M-orthonormal, as the solver's
            for first, second in ((4, 5), (6, 7)):
                pair = [first - 1, second - 1]
                inside = solver.coefficients[:, pair].T @ mass @ stated.coefficients[:, pair] / own[0, 0]
                np.testing.assert_allclose(inside @ inside.T, np.eye(2), atol=1.0e-8)  # the same two-dimensional subspace
            others = [k for k in range(solver.coefficients.shape[1]) if k not in (3, 4, 5, 6)]
            np.testing.assert_array_equal(stated.coefficients[:, others], solver.coefficients[:, others])

    def test_recognised_branches_of_a_degenerate_pair_are_assessed(self):
        """With the basis of every pair aligned with the split modes, every branch is recognised and the exponents are
        assessed; the same plate with the pair 6, 7 turned by 45 degrees is the NOT_ASSESSED case below."""
        block = self.estimated(self.square, self.reference_with(self.square))
        rows = {row["input"]: row for row in block["sensitivity"]}
        for name in ("length", "width"):
            self.assertEqual((rows[name]["status"], rows[name]["holdout_flags"], rows[name]["reason"]), (sip.ASSESSED, [], ""))
        self.assertAlmostEqual(rows["length"]["E"] + rows["width"]["E"], 2.0, places=4)  # D ~ a^2 at a fixed aspect and mass
        self.assertAlmostEqual(rows["length"]["E"], rows["width"]["E"], places=4)  # and a square has no preferred edge

    def blind(self, c, attribute) -> float:
        """What reusing the frequency ranks on the changed plate would give (the defect this task removes)."""
        values = []
        for factor in (0.99, 1.01):
            changed = support.plate_of(300.0, 250.0, spe.NEUTRAL_REFERENCE, nu12=REFERENCE_NU)
            changed = type(changed)(**{**{k: getattr(changed, k) for k in changed.__dataclass_fields__},
                                       attribute: getattr(changed, attribute) * factor})
            sweep = sip.Sweep(changed, REFERENCE_NU, 10, 14, [o.surrogate_rank for o in c["observations"] if o.role == rft.FIT])
            values.append(sip.point(sweep, c["observations"], REFERENCE_NU)["E"])
        return math.log(values[1] / values[0]) / math.log(1.01 / 0.99)

    def test_a_reference_mode_crossing_under_a_changed_dimension_is_followed_by_shape(self):
        rows = {row["input"]: row for row in self.crossing_block["sensitivity"]}
        length, width = rows["length"], rows["width"]
        self.assertEqual((length["status"], width["status"]), (sip.ASSESSED, sip.ASSESSED))
        self.assertEqual(length["reference_ranks_moved"], {"1.01": {7: [7, 8], 8: [8, 7]}})  # on the longer plate
        self.assertEqual(width["reference_ranks_moved"], {"0.99": {7: [7, 8], 8: [8, 7]}})  # and on the narrower one
        # an exact law of the plate at a fixed aspect and mass: D ~ a^2, so the two exponents add up to 2
        self.assertAlmostEqual(length["E"] + width["E"], 2.0, places=4)
        blind_length, blind_width = self.blind(self.crossing, "length_mm"), self.blind(self.crossing, "width_mm")
        # the ranks reused blindly read FIT record 7 on the mode of HOLDOUT record 8 and give another number
        # (two FIT records exchanged would not show: a mean of logarithms does not see a permutation of its terms)
        self.assertGreater(abs(blind_length - length["E"]), 0.01)
        self.assertGreater(abs(blind_length + blind_width - 2.0), 2.0e-4)  # and numbers that do not keep that law
        self.assertEqual(length["holdout_flags"], [])
        self.assertAlmostEqual(self.crossing_block["best"]["E"] / self.crossing["E"], 1.0, places=10)  # the estimate itself

    def test_the_carried_exponent_is_the_slope_of_the_exact_estimate(self):
        """Independent of the code under test: the plate really made 1 % longer and narrower, measured there, estimated."""
        c = self.crossing
        truth = {}
        for factor in (0.99, 1.01):
            longer = case((300.0 * factor, 250.0), 4.21e4, REFERENCE_NU, by_shape=False)
            # the frequencies measured on the nominal plate, read on a plate entered 1 % longer: by shape, the modes are
            # those of the nominal plate, whose ranks on the changed plate come from the nominal reference shapes
            reference = sip.Sweep(c["plate"], REFERENCE_NU, 10, 14, [1, 2, 3, 4, 5, 6, 7, 9]).tracker.reference
            truth[factor] = sip.changed_point(reference, c["plate"], longer["plate"], c["observations"], REFERENCE_NU,
                                              REFERENCE_NU, 14)["E"]
        slope = math.log(truth[1.01] / truth[0.99]) / math.log(1.01 / 0.99)
        self.assertAlmostEqual(slope, {row["input"]: row for row in self.crossing_block["sensitivity"]}["length"]["E"], places=9)
        self.assertAlmostEqual(truth[1.01] / truth[0.99], (1.01 / 0.99) ** slope, places=9)

    def test_lost_fit_branches_are_not_assessed_and_say_why(self):
        block = self.square_block
        self.assertAlmostEqual(block["best"]["E"] / self.square["E"], 1.0, places=10)  # the nominal estimate is untouched
        rows = {row["input"]: row for row in block["sensitivity"]}
        for name in ("length", "width"):
            row = rows[name]
            self.assertEqual(row["status"], sip.NOT_ASSESSED)
            self.assertIsNone(row["E"])
            self.assertIsNone(row["D"])
            self.assertIn("is not recognised on the changed plate", row["reason"])
            self.assertIn("not compared with whatever mode has its old rank", row["reason"])
            self.assertIn("record(s) 6 (MAC 0.5", row["reason"])  # the two FIT branches of the pair that was turned:
            self.assertIn(", 7 (MAC 0.5", row["reason"])  # each is half of either split mode
        self.assertEqual((rows["thickness"]["status"], rows["thickness"]["E"], rows["mass"]["E"]), (sip.ASSESSED, -3.0, 1.0))
        from new_gui import research_tuning_model as rm

        shown = {cells[0]: cells for cells in rm.isotropic_sensitivity_rows(block)}
        self.assertEqual(shown["length"][1:3], ("NOT_ASSESSED", "NOT_ASSESSED"))
        self.assertIn("No number is given in its place", shown["length"][4])
        self.assertIn("NOT_ASSESSED", rm.isotropic_summary_text(block))

    def test_a_lost_holdout_branch_is_flagged_and_the_exponent_is_still_assessed(self):
        """The mixing pair of the square plate (records 6 and 7) as HOLDOUT: E does not rest on them."""
        c = self.square
        observations = [rft.Observation(o.record, o.hz, rft.HOLDOUT if o.record in (6, 7) else rft.FIT, o.surrogate_rank)
                        for o in c["observations"]]
        block = self.estimated(c, self.reference_with(c, lost=((6, 7),)), observations=observations)
        rows = {row["input"]: row for row in block["sensitivity"]}
        for name in ("length", "width"):
            self.assertEqual(rows[name]["status"], sip.ASSESSED, rows[name])
            self.assertTrue(rows[name]["holdout_flags"])
            self.assertIn("HOLDOUT branch(es) not recognised on the changed plate", rows[name]["holdout_flags"][0])
        self.assertAlmostEqual(rows["length"]["E"] + rows["width"]["E"], 2.0, places=4)
        from new_gui import research_tuning_model as rm

        self.assertIn("HOLDOUT FLAG", {cells[0]: cells for cells in rm.isotropic_sensitivity_rows(block)}["length"][4])

    def test_an_ordinary_plate_is_assessed_as_before(self):
        c = case((300.0, 200.0), 4.21e4, 0.31)
        block = estimate(c, sip.NU_FIXED, 0.31, shapes=False)
        rows = {row["input"]: row for row in block["sensitivity"]}
        for name in ("length", "width"):
            self.assertEqual((rows[name]["status"], rows[name]["reference_ranks_moved"], rows[name]["holdout_flags"]),
                             (sip.ASSESSED, {}, []))
        self.assertAlmostEqual(rows["length"]["E"], 1.254, places=3)  # the values of the route before this task
        self.assertAlmostEqual(rows["width"]["E"], 0.746, places=3)

    def test_export_and_reopen_keep_what_was_not_assessed(self):
        for block in (self.square_block, self.crossing_block):
            saved = json.loads(json.dumps(sip.export_document(block)))
            opened = sip.block_from_export(saved)
            self.assertEqual(json.loads(json.dumps(opened["sensitivity"])), json.loads(json.dumps(block["sensitivity"])))
        saved = json.loads(json.dumps(sip.export_document(self.square_block)))
        for row in saved[sip.EXPORT_KEY]["sensitivity"]:
            row["status"] = sip.ASSESSED  # a file calls a missing number assessed
        opened = sip.block_from_export(saved)
        rows = {row["input"]: row for row in opened["sensitivity"]}
        self.assertEqual(rows["length"]["status"], sip.NOT_ASSESSED)
        self.assertTrue(rows["length"]["reason"])
        earlier = json.loads(json.dumps(sip.export_document(self.crossing_block)))
        for row in earlier[sip.EXPORT_KEY]["sensitivity"]:  # a file of the version before this task: numbers only
            for key in ("status", "reason", "holdout_flags", "reference_ranks_moved"):
                row.pop(key)
        rows = {row["input"]: row for row in sip.block_from_export(earlier)["sensitivity"]}
        self.assertEqual((rows["length"]["status"], rows["length"]["holdout_flags"]), (sip.ASSESSED, []))


class SavedResultTests(_Solved):
    def saved(self) -> dict:
        return json.loads(json.dumps(sip.export_document(self.crossed_block)))

    def test_a_saved_result_opens_as_it_was_saved(self):
        opened = sip.block_from_export(self.saved())
        for key in ("best", "minima", "profile", "rows", "quantities", "nu_resolution", "presentation", "statements",
                    "sensitivity", "fit_quality"):
            self.assertEqual(json.loads(json.dumps(opened[key])), json.loads(json.dumps(self.crossed_block[key])), key)
        self.assertTrue(opened["shapes"]["review"]["mapping"]["conditional"])

    def test_a_file_cannot_report_a_nu_or_a_status_its_profile_does_not_give(self):
        saved = self.saved()
        part = saved[sip.EXPORT_KEY]
        part["nu_resolution"] = {"verdict": sip.NU_RESOLVED, "reasons": [], "notes": [], "competing": [], "interval": None}
        part["presentation"] = {"verdict": "VERIFIED", "reasons": [], "conditions": []}
        part["quantities"] = [{"quantity": "nu", "value": 0.3, "range": None, "status": "KNOWN", "note": ""}]
        part["minima"][0]["boundary"] = "UPPER"  # the saved facts say: a boundary solution
        part["best"]["boundary"] = "UPPER"
        opened = sip.block_from_export(saved)
        self.assertEqual(opened["nu_resolution"]["verdict"], sip.NU_NOT_RESOLVED)
        self.assertEqual(opened["presentation"]["verdict"], sip.DIAGNOSTIC_ONLY)
        self.assertIsNone({row["quantity"]: row for row in opened["quantities"]}["nu"]["value"])
        self.assertEqual(opened["validity"], sip.VALIDITY_TEXT)

    def test_damaged_or_inconsistent_files_are_refused(self):
        def broken(change):
            saved = self.saved()
            change(saved)
            with self.assertRaises(rft.TuningRefused):
                sip.block_from_export(saved)

        broken(lambda d: d.update(schema="other/1"))
        broken(lambda d: d[sip.EXPORT_KEY].update(label="X"))
        broken(lambda d: d[sip.EXPORT_KEY].pop("profile"))
        broken(lambda d: d[sip.EXPORT_KEY]["best"].update(nu=0.1))  # not the lowest minimum of its own profile
        broken(lambda d: d[sip.EXPORT_KEY]["profile"][5].update(cost=-1.0))
        broken(lambda d: d[sip.EXPORT_KEY]["minima"][0].update(nu=0.7))
        broken(lambda d: d[sip.EXPORT_KEY].update(shapes=None))  # a reviewed correspondence without its shape part
        broken(lambda d: d[sip.EXPORT_KEY].update(nu_mode="GUESSED"))
        broken(lambda d: d[sip.EXPORT_KEY]["plate"].update(thickness_mm=-1.0))
        broken(lambda d: d.pop(sip.EXPORT_KEY))


class PageTests(AbaqusForbiddenMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from new_gui.theme import create_application

        cls.app = QApplication.instance() or create_application([])
        cls.folder = Path(tempfile.mkdtemp())
        cls.E, cls.nu = 4.21e4, 0.31
        cls.plate = support.plate_of(300.0, 200.0, spe.NEUTRAL_REFERENCE, nu12=REFERENCE_NU)
        cls.ids, cls.xy = support.grid(cls.plate)
        cls.hz, cls.shapes = support.ritz_at(sip.isotropic_plate(cls.plate, cls.nu), cls.xy,
                                             (cls.E, cls.E, sip.shear(cls.E, cls.nu)), count=10)
        cls.unv = support.write_modal_file(cls.folder / "plate.unv", cls.hz, cls.shapes, cls.ids)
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

    def entered(self, panel, nu=REFERENCE_NU):
        self.assertTrue(panel.choose_plate_file(str(self.unv)))
        self.wait(panel)
        panel.set_plate(length=300, width=200, thickness=2, mass=320, nu12=nu, source="synthetic sheet",
                        categories=dict(zip(rre.INPUT_NAMES, support.CATEGORIES)))
        self.app.processEvents()
        return panel

    def test_the_option_estimates_e_and_nu_and_is_exported_and_reopened(self):
        from new_gui import research_tuning_model as rm

        panel = self.entered(self.panel())
        # WINDOWS-PREVIEW-02: the isotropic controls belong to the isotropic sample type; the file and the plate that
        # were entered for the orthotropic type are kept when the type is changed
        self.assertEqual(panel.workflow, rm.WORKFLOW_ORTHOTROPIC)
        self.assertFalse(panel.shown(panel.iso_run_button))
        panel.set_workflow(rm.WORKFLOW_ISOTROPIC)
        # THIN-PLATE-QUICK-ESTIMATION-01: the isotropic type opens with the quick form; this is the detailed workflow
        self.assertEqual(panel.iso_view, rm.ISO_VIEW_QUICK)
        self.assertFalse(panel.shown(panel.iso_run_button))
        panel.set_isotropic_view(rm.ISO_VIEW_DETAILED)
        self.assertTrue(panel.shown(panel.iso_run_button))
        self.assertFalse(panel.shown(panel.run_button))  # one primary action per sample type
        self.assertTrue(panel.standalone and panel.reg_fields["length"].text() == "300")
        self.assertEqual(panel.iso_mode.value(), "")  # nothing is chosen by the program
        self.assertEqual(panel.reg_fields["E1"].text(), "")  # and no modulus is entered
        self.assertFalse(panel.run_isotropic())
        self.assertIn("state whether nu is declared and held", panel.message.text())
        panel.iso_mode.set_value(sip.NU_ESTIMATED)
        self.assertFalse(panel.run_isotropic())
        self.assertIn("is not fixed", panel.message.text())
        self.assertTrue(panel.choose_points_file(str(self.points)))
        panel.set_mapping(evidence="grid sheet", frame=True, normal=True, session=True)
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run_isotropic(), panel.message.text())
        self.wait(panel)
        block = panel.iso_block
        self.assertIsNotNone(block, panel.message.text())
        for part in ("ISOTROPIC Kirchhoff-Ritz plate", "Material properties: none entered or assumed", "nu is ESTIMATED",
                     "No MAC enters the estimate", "compared at the documented points as a diagnostic"):
            self.assertIn(part, self.asked[0])
        self.assertAlmostEqual(block["best"]["nu"], self.nu, places=3)  # the file keeps six digits of the frequencies
        self.assertAlmostEqual(block["best"]["E"] / self.E, 1.0, places=3)
        self.assertIn("CONDITIONAL ISOTROPIC RESEARCH ESTIMATE", panel.iso_presentation.text())
        self.assertIn(sip.NU_RESOLVED, panel.iso_presentation.text())
        quantities = {cells[0]: cells for cells in panel.table_cells("iso_quantities")}
        self.assertEqual(quantities["nu (Poisson ratio)"][1][:4], "0.31")
        self.assertIn("GPa", quantities["E (Young's modulus)"][1])
        self.assertEqual(len(panel.table_cells("iso_frequencies")), 10)
        self.assertEqual(len(panel.table_cells("iso_mac")), 10)
        self.assertEqual(panel.table_cells("iso_minima")[0][7], "lowest minimum")
        self.assertTrue(panel.iso_plot_data.startswith(b"\x89PNG"))
        self.assertIn("This is not a confidence interval", panel.iso_notes.text())
        self.assertIsNone(panel.result)  # the orthotropic fit of the page was not run and is not shown
        self.app.processEvents()
        self.assertEqual(self.window.stack.currentWidget().horizontalScrollBar().maximum(), 0)
        target = self.folder / "isotropic.json"
        self.assertTrue(panel.export_isotropic(str(target)))
        text = target.with_suffix(".txt").read_text(encoding="utf-8")
        for part in ("RESEARCH SUMMARY - standalone isotropic plate", "Minima of the profile", "FIT and HOLDOUT",
                     "Dimensional sensitivity", "releases no material property"):
            self.assertIn(part, text)
        live = [panel.table_cells(key) for key in ("iso_quantities", "iso_minima", "iso_frequencies", "iso_profile")]
        panel.set_plate(mass=321)  # an edit clears the live result
        self.assertIsNone(panel.iso_block)
        self.assertFalse(panel.shown(panel.iso_results))
        self.assertTrue(panel.open_isotropic_result(str(target)), panel.message.text())
        self.assertEqual([panel.table_cells(key) for key in ("iso_quantities", "iso_minima", "iso_frequencies",
                                                             "iso_profile")], live)
        self.assertIn("No calculation was run", panel.iso_state.text())
        self.assertFalse(panel.iso_export_button.isEnabled())
        bad = self.folder / "bad.json"
        bad.write_text(json.dumps({"schema": "other"}), encoding="utf-8")
        self.assertFalse(panel.open_isotropic_result(str(bad)))
        self.assertIn("Not opened", panel.message.text())

    def test_a_declared_nu_is_held_and_frequency_only_is_said(self):
        panel = self.entered(self.panel(), nu=self.nu)
        panel.iso_mode.set_value(sip.NU_FIXED)
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run_isotropic(), panel.message.text())
        self.wait(panel)
        block = panel.iso_block
        self.assertIn("is DECLARED AND HELD", self.asked[0])
        self.assertIn("not compared: the ranks are an UNVERIFIED frequency-rank hypothesis", self.asked[0])
        self.assertAlmostEqual(block["best"]["E"] / self.E, 1.0, places=4)
        self.assertIn(sip.NU_HELD, panel.iso_presentation.text())
        self.assertIn("DIAGNOSTIC ONLY", panel.iso_presentation.text())  # no shape was compared
        self.assertNotIn("iso_profile", panel._tables)
        self.assertNotIn("iso_mac", panel._tables)
        self.assertEqual({cells[0]: cells for cells in panel.table_cells("iso_quantities")}["nu (Poisson ratio)"][2],
                         "DECLARED, HELD, NOT IDENTIFIED")
        panel.iso_mode.set_value(sip.NU_ESTIMATED)  # another treatment of nu clears the result
        self.assertIsNone(panel.iso_block)

    def test_the_cfrp_plate_route_and_the_beam_route_are_unchanged(self):
        panel = self.entered(self.panel())
        self.assertTrue(panel.standalone)
        self.assertTrue(panel.run_button.isEnabled())
        self.assertTrue(panel.shown(panel.review_button))
        self.assertTrue(panel.shown(panel.track_check))
        self.assertEqual(len(panel.role_combos), 10)
        self.assertIsNone(panel.beam)
        self.assertFalse(panel.shown(panel.iso_results))
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run(), panel.message.text())  # the orthotropic frequency-only fit, as before
        self.wait(panel)
        self.assertIsNotNone(panel.result, panel.message.text())
        self.assertIn(panel.block["presentation"]["verdict"], (spe.FREQUENCY_ONLY, spe.COMPETING))
        self.assertIsNone(panel.iso_block)
        panel.release_registered()
        self.assertFalse(panel.shown(panel.iso_run_button))  # the option belongs to the standalone plate only


if __name__ == "__main__":
    unittest.main()
