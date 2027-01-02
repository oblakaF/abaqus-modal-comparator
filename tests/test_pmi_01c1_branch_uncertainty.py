"""PMI-01C1 (audit D-14): the sensitivities and ranges of a plate estimate belong to ONE minimum of the fit.

Synthetic only. The plate is nearly square (300 x 301.5 mm) with E1 = 60, E2 = 40, G12 = 6 GPa and nu12 = 0.05; its
frequencies come from the program's Ritz model at a low degree, which is enough here: the subject is the identity of the
minima, not the model. The fit declares nu12 = 0.04. It then has two minima, A (stiff along x) and B (stiff along y), of
almost equal cost, and nu12 - 0.003 makes B the lower one, while A still exists. What A does is known without any search:
its derivatives follow from the implicit function theorem at the minimum.
"""

from __future__ import annotations

from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from new_gui import research_tuning_model as rm  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import registered_ritz_uncertainty as rru  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from services import standalone_plate_estimation as spe  # noqa: E402

TRUTH, DEGREE = (60000.0, 40000.0, 6000.0), 8
PLATE = rre.Plate(300.0, 301.5, 1.0, 150.0, 0.04, (rre.DECLARED,) * 5, "synthetic", reference=(50000.0, 50000.0, 6000.0))
RANGES = {"nu12": (0.035, 0.05), "mass": (149.0, 151.0)}
SHA = "0" * 64


def spectrum(plate, moduli, count=10):
    return rft.Surrogate(rre.plate_inputs(plate), DEGREE, 16).frequencies(*moduli)[:count]


def request_of(records, form=rft.FREE):
    return rft.TuningRequest(rft.observations_by_rank(records, holdout=(9, 10)), form, degree=DEGREE, search_factor=4.0)


def modal_set(frequencies):
    records = [(k + 1, float(hz)) for k, hz in enumerate(frequencies)]
    return spe.modal_set(experimental_file="synthetic.unv", experimental_sha256=SHA, records=records)


def sensitivity(part, name):
    return next(row for row in part["sensitivity"] if row["input"] == name)


class _Two(unittest.TestCase):
    """The nominal fit and its assessment by the standalone route and by the registered route; made once."""

    _made: dict = {}

    @classmethod
    def setUpClass(cls):
        made = _Two._made
        if not made:
            hz = spectrum(replace(PLATE, nu12=0.05), TRUTH)
            pset = modal_set(hz)
            request = request_of(pset.records)
            result, block = spe.run_estimation(pset, PLATE, request)
            made.update(pset=pset, request=request, result=result, block=block,
                        found=spe.run_uncertainty(pset, PLATE, request, result, RANGES, block=block))
        for name, value in made.items():
            setattr(cls, name, value)
        cls.other = cls.found["alternatives"][0]

    def notes(self, label, name="nu12", found=None):
        return {round(note["value"], 6): note for note in (found or self.found)["minimum_tracking"]["continuations"]
                if note["hypothesis"] == label and note["input"] == name}

    def service(self, changed_result=None, ranges=None, result=None, request=None, **kw):
        """The service with the fit of the standalone route, whose result ``changed_result(plate, result)`` may alter."""
        def estimate(plate, same, cancel, progress):
            found, block = spe.run_estimation(self.pset, plate, same, cancel, progress)
            return (found if changed_result is None else changed_result(plate, found)), block

        return rru.run_uncertainty(self.pset, PLATE, request or self.request, None, result or self.result, ranges or {},
                                   estimate=estimate, **kw)


class SwitchTests(_Two):
    def test_the_nominal_result_has_two_minima_with_different_costs(self):
        self.assertEqual(self.result.status, rft.MIRROR)
        a, b = self.result.minima
        self.assertLess(a["cost"], b["cost"])
        self.assertGreater(a["values"]["E1"], a["values"]["E2"])
        self.assertLess(b["values"]["E1"], b["values"]["E2"])
        recorded = self.found["minimum_tracking"]["hypotheses"]
        self.assertEqual([(h["hypothesis"], h["cost"]) for h in recorded], [("A", a["cost"]), ("B", b["cost"])])

    def test_the_search_itself_switches_from_a_to_b(self):
        """The defect: the lowest minimum of the refit at nu12 - 0.010 is B, and the old difference mixed A and B. (With the nu12
        of a turned material, ABM-PLATE-H-01, B is the lower one from 0.030 down; at 0.037 the lowest is the turned twin of A.)"""
        values = {}
        for nu in (0.030, 0.043):
            result, _block = spe.run_estimation(self.pset, replace(PLATE, nu12=nu), self.request)
            values[nu] = result.fitted["E1"]
        self.assertLess(values[0.030], 45000.0)
        self.assertGreater(values[0.043], 55000.0)
        self.assertGreater(math.log(values[0.043] / values[0.030]) / 0.013, 30.0)  # the true derivative is -0.1

    def test_a_is_continued_although_b_became_the_lower_one(self):
        low, high = self.notes("A")[0.037], self.notes("A")[0.043]
        self.assertEqual((low["status"], low["place_in_refit"]), (rru.ASSESSED, None))  # the refit lists A only with the axes turned
        self.assertEqual((high["status"], high["place_in_refit"]), (rru.ASSESSED, 1))
        changed, _block = spe.run_estimation(self.pset, replace(PLATE, nu12=0.037), self.request)
        self.assertEqual(changed.minima[0]["orientation"], rft.TURNED)  # the other orientation became the lower one ...
        self.assertGreater(low["cost"], 2.0 * changed.minima[0]["cost"])  # ... and its values are not taken for A

    def test_the_derivatives_of_each_minimum_agree_with_the_implicit_function_theorem(self):
        """At a minimum g(x, nu) = J^T r = 0, so dx / d nu = - (dg / dx)^-1 dg / d nu, by differences of g alone: no fit."""
        rows = tuple(o for o in self.request.observations if o.role == rft.FIT)

        def gradient(x, nu):
            problem = rft._Problem(rre.plate_inputs(replace(PLATE, nu12=nu)), ("E1", "E2", "G12"), rows, DEGREE, None, None)
            problem = problem.turned() if minimum["orientation"] == rft.TURNED else problem
            return problem.jacobian(x).T @ problem.residual(x)

        for part, minimum in ((self.found, self.result.minima[0]), (self.other, self.result.minima[1])):
            x, h = np.log([minimum["values"][n] for n in ("E1", "E2", "G12")]), 1.0e-3
            hessian = np.column_stack([(gradient(x + h * e, 0.04) - gradient(x - h * e, 0.04)) / (2 * h) for e in np.eye(3)])
            expected = -np.linalg.solve(hessian, (gradient(x, 0.04 + h) - gradient(x, 0.04 - h)) / (2 * h))
            row = sensitivity(part, "nu12")
            for name, value in zip(("E_x", "E_y", "G12"), expected):
                self.assertAlmostEqual(row["derivatives"][name], value, delta=2.0e-3, msg=name)

    def test_every_value_and_envelope_stays_on_its_own_minimum(self):
        for part, stiff, soft in ((self.found, "E_x", "E_y"), (self.other, "E_y", "E_x")):
            self.assertTrue(all(row["status"] == rru.ASSESSED for row in part["sensitivity"] + part["ranges"]))
            for row in part["ranges"]:
                self.assertGreater(row["values"][stiff], 1.4 * row["values"][soft])
            envelope = next(e for e in part["envelope"] if e["input"] == "nu12")
            self.assertLess(envelope["largest_change"], 0.01)  # the two minima differ by a factor of 1.5
            self.assertGreater(envelope["low"][stiff], envelope["high"][soft])
            length, width = (sensitivity(part, name)["exponents"] for name in ("length", "width"))
            for q in rru.QUANTITIES:  # the similar-plate law holds for each minimum by itself
                self.assertAlmostEqual(length[q] + width[q], 2.0, delta=0.02, msg=q)

    def test_one_complete_refit_serves_both_hypotheses(self):
        self.assertEqual(self.found["refits"], 8)
        self.assertEqual(len(self.found["minimum_tracking"]["continuations"]), 16)

    def test_roles_correspondence_and_status_are_those_of_the_result(self):
        self.assertEqual(self.found["status"], rft.MIRROR)
        self.assertIsNone(self.result.candidate)
        self.assertEqual([o.role for o in self.request.observations].count(rft.HOLDOUT), 2)
        self.assertIn("neither is chosen", self.found["axis_note"])
        with self.assertRaises(rre.EstimationRefused):  # competing minima without an estimate are refused as before
            rru.run_uncertainty(self.pset, PLATE, self.request, None, replace(self.result, status=rft.STARTS_DISAGREE), {})


class LostTests(_Two):
    def test_a_lost_minimum_gives_no_difference_and_no_envelope(self):
        """The way to nu12 = 0.037 is made to end in B: the way back then ends in B too, never in A."""
        a, b = (np.log([m["values"][n] for n in ("E1", "E2", "G12")]) for m in self.result.minima)
        original = rru._Follower.local

        def jump(case, x, lower, upper):
            return original(case, b if case.problem.inputs.nu12 < 0.04 else x, lower, upper)

        with mock.patch.object(rru._Follower, "local", staticmethod(jump)):
            found = self.service(ranges={"nu12": (0.035, 0.05)})
        row = sensitivity(found, "nu12")
        self.assertEqual((row["status"], row["derivatives"]), (rru.NOT_ASSESSED, {}))
        self.assertIn("could not be followed", row["reason"])
        self.assertEqual([r["status"] for r in found["ranges"]], [rru.NOT_ASSESSED, rru.ASSESSED])
        self.assertEqual(found["envelope"], [])
        self.assertEqual(sensitivity(found["alternatives"][0], "nu12")["status"], rru.ASSESSED)  # B is itself unharmed
        self.assertIn("NOT_ASSESSED at", rm.minimum_tracking_text(found))

    def test_two_listed_minima_at_one_point_are_ambiguous(self):
        def doubled(_plate, found):
            return replace(found, minima=found.minima + [dict(m) for m in found.minima])

        row = sensitivity(self.service(doubled), "nu12")
        self.assertEqual((row["status"], row["derivatives"]), (rru.NOT_ASSESSED, {}))
        self.assertIn("not told apart", row["reason"])

    def test_a_point_that_is_no_minimum_is_not_followed(self):
        minima = [self.result.minima[0], dict(self.result.minima[1], values={"E1": 45000.0, "E2": 55000.0, "G12": 6000.0})]
        found = self.service(result=replace(self.result, minima=minima))
        self.assertEqual(sensitivity(found, "nu12")["status"], rru.ASSESSED)
        row = sensitivity(found["alternatives"][0], "nu12")
        self.assertEqual(row["status"], rru.NOT_ASSESSED)
        self.assertIn("not reproduced by a local fit", row["reason"])

    def test_a_minimum_the_refit_did_not_list_is_still_the_followed_one(self):
        """The starts of the refit reach only B: A is followed by its own local fit, and B's values are not taken."""
        def only_b(_plate, found):
            kept = [m for m in found.minima if m["values"]["E1"] < m["values"]["E2"]]
            return replace(found, status=rft.SUPPORTED, minima=kept, fitted=dict(kept[0]["values"], nu12=0.0))

        found = self.service(only_b)
        for q, value in sensitivity(self.found, "nu12")["derivatives"].items():
            self.assertAlmostEqual(sensitivity(found, "nu12")["derivatives"][q], value, delta=1.0e-4, msg=q)
        self.assertEqual({note["place_in_refit"] for note in self.notes("A", found=found).values()}, {None})

    def test_a_refit_without_an_estimate_keeps_its_reason(self):
        for status in (rft.AT_BOUND, rft.NOT_IDENTIFIABLE, rft.NOT_CONVERGED):
            row = sensitivity(self.service(lambda _p, found: replace(found, status=status)), "nu12")
            self.assertEqual(row["status"], rru.NOT_ASSESSED)
            self.assertIn(f"optimizer status {status}", row["reason"])

    def test_a_followed_minimum_at_the_end_of_the_range_gives_no_estimate(self):
        def cut(_plate, found):
            bounds = dict(found.initialization["bounds"], E1=[1000.0, 50000.0])
            return replace(found, initialization=dict(found.initialization, bounds=bounds))

        found = self.service(cut)
        self.assertIn("end of the search range", sensitivity(found, "nu12")["reason"])
        self.assertEqual(sensitivity(found["alternatives"][0], "nu12")["status"], rru.ASSESSED)


class UniqueTests(unittest.TestCase):
    def test_a_unique_minimum_keeps_the_numbers_of_the_plain_refits(self):
        plate = replace(PLATE, nu12=0.05)
        pset = modal_set(spectrum(plate, (50000.0, 50000.0, 7000.0)))
        request = request_of(pset.records, rft.TIED)
        result, block = spe.run_estimation(pset, plate, request)
        self.assertEqual((result.status, len(result.minima)), (rft.SUPPORTED, 1))
        found = spe.run_uncertainty(pset, plate, request, result, {"length": (299.0, 301.0)}, block=block)
        self.assertEqual(found["alternatives"], [])
        self.assertEqual({n["place_in_refit"] for n in found["minimum_tracking"]["continuations"]}, {1})
        for row in found["ranges"]:
            changed = replace(plate, length_mm=row["value"])
            refit, _block = spe.run_estimation(pset, changed, request)
            for q, value in rru.quantities(refit, changed).items():
                self.assertAlmostEqual(row["values"][q] / value, 1.0, delta=1.0e-12, msg=q)
        self.assertFalse(rm.uncertainty_sensitivity_rows(found)[0][0].startswith("Minimum"))


class RegisteredRouteTests(_Two):
    """The registered route (no ``estimate`` hook), as a rank hypothesis and with followed modal branches."""

    def assess(self, tracked):
        rset = SimpleNamespace(records=self.pset.records, identity="synthetic registered")

        def estimation(_rset, plate, request, review, cancel, progress):
            if tracked:
                case = rru._Follower(plate, request, self.result, True, False, cancel).nominal
                request = replace(request, tracked_spectrum=case.tracker)
            result = rft.run_tuning(rre.plate_inputs(plate), request, (), cancel, progress)
            return result, {"presentation": {"verdict": rre.DIAGNOSTIC_ONLY}, "branch": {"verdict": rre.BRANCHES_TRACKED}}

        # only the registration-bound parts (measured DOFs, frame, shape tables) are replaced; the fits are the real ones
        with mock.patch.object(rre, "run_estimation", estimation), \
                mock.patch.object(rre, "shape_review", return_value={"stand-in": True}):
            result, _block = estimation(rset, PLATE, self.request, None, None, None)
            # the followed shapes tell the two directions apart, so the tracked fit has one minimum; the rank fit has two
            self.assertEqual(result.status, rft.SUPPORTED if tracked else rft.MIRROR, result.reasons)
            return result, rru.run_uncertainty(rset, PLATE, self.request, {"stand-in": True} if tracked else None, result,
                                               {})

    def test_the_rank_hypothesis_follows_each_minimum(self):
        _result, found = self.assess(tracked=False)
        for name in ("length", "width", "nu12"):
            for part, same in ((found, self.found), (found["alternatives"][0], self.other)):
                key = "derivatives" if name == "nu12" else "exponents"
                self.assertEqual(sensitivity(part, name), sensitivity(same, name), (name, key))

    def test_lost_modal_branches_are_recorded_and_do_not_decide_the_minimum(self):
        report = rre.branch_report

        def lost(tracker, fitted, observations, *nu):
            found, solution, compared = report(tracker, fitted, observations, *nu)
            row = next(row for row in found["rows"] if row["role"] == rft.FIT)
            row["status"] = rre.LOST
            return dict(found, verdict=rre.BRANCH_NOT_IDENTIFIABLE), solution, compared

        with mock.patch.object(rre, "branch_report", lost):
            _result, found = self.assess(tracked=True)
        row = sensitivity(found, "nu12")
        self.assertEqual(row["status"], rru.ASSESSED, row["reason"])
        notes = self.notes("A", found=found)
        self.assertEqual(len(notes), 2)
        for note in notes.values():
            self.assertEqual(note["modal_branches"]["verdict"], rre.BRANCH_NOT_IDENTIFIABLE)
            self.assertEqual(note["reason"], "")
        self.assertIn("Modal branches (a separate diagnostic, not the identity of a minimum)", rm.minimum_tracking_text(found))

    def test_a_reference_mode_that_is_not_the_same_on_the_changed_plate_refuses_the_input(self):
        """Longer than wide, the reference modes 4 and 5 change places and others mix. The refit keeps the old ranks, so it compares
        two records with each other's mode: d ln E_x / d ln length was given as -13 and E_y as +15, as ASSESSED."""
        _result, found = self.assess(tracked=True)
        for name, side in (("length", 303.0), ("width", 298.485)):
            row = sensitivity(found, name)
            self.assertEqual((row["status"], row["exponents"]), (rru.NOT_ASSESSED, {}), name)
            self.assertIn("is not recognised on the changed plate at the reference constants", row["reason"])
            status = {value: note["status"] for value, note in self.notes("A", name, found).items()}
            self.assertEqual(status.pop(side), rru.NOT_ASSESSED)
            self.assertEqual(list(status.values()), [rru.ASSESSED])
        self.assertEqual(sensitivity(found, "nu12")["status"], rru.ASSESSED)

    def test_a_recognised_reference_mode_with_another_rank_is_named(self):
        follower = rru._Follower(PLATE, self.request, self.result, True, False, None)
        follower.refuse_moved_reference(replace(PLATE, length_mm=299.0))
        with self.assertRaises(rru._Lost) as caught:
            follower.refuse_moved_reference(replace(PLATE, length_mm=302.0))
        self.assertIn("REFERENCE MODE, not the minimum", str(caught.exception))
        self.assertIn("4 (rank 4 -> 5), 5 (rank 5 -> 4)", str(caught.exception))

    def test_the_standalone_tracked_rule_names_the_modal_branch_as_the_reason(self):
        follower = rru._Follower(PLATE, self.request, self.result, False, True, None)
        with self.assertRaises(rru._Lost) as caught:
            follower.refuse_lost_branches({"verdict": rre.BRANCH_NOT_IDENTIFIABLE, "failed_fit_records": [3]}, "there")
        self.assertIn("MODAL BRANCH, not the minimum", str(caught.exception))


class SavedTests(_Two):
    def document(self, uncertainty):
        return json.loads(json.dumps(spe.export_document(self.result, dict(self.block, uncertainty=uncertainty))))

    def test_the_new_parts_are_saved_and_reopened(self):
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "estimate.json"
            rft.write_export(spe.export_document(self.result, dict(self.block, uncertainty=self.found)), path)
            with mock.patch.object(spe, "run_estimation", side_effect=AssertionError("refitted")):
                result, _stability, block = rm.open_saved_registered(path)
        self.assertEqual(block["uncertainty"], self.found)
        text = rm.summary_text(result, block, None, block["uncertainty"])
        for words in ("Minimum A: nu12", "Minimum B: nu12", "another minimum had the lower cost", "none is chosen"):
            self.assertIn(words, text)
        rows = [row[0] for row in rm.uncertainty_range_rows(block["uncertainty"])]
        for label in ("A", "B"):  # two ends and one aggregate for each of nu12 and the mass
            self.assertEqual(sum(head.startswith(f"Minimum {label}: ") for head in rows), 6)

    def test_an_earlier_part_opens_with_its_numbers_and_says_what_was_not_checked(self):
        for schema in (rru.SCHEMA, rru.EARLIER_SCHEMA):
            saved = json.loads(json.dumps(self.found))
            del saved["alternatives"], saved["minimum_tracking"]
            saved["schema"] = schema
            opened = rru.check(saved)
            self.assertEqual(opened["sensitivity"], self.found["sensitivity"])
            self.assertIn(rm.EARLIER_MINIMA, rm.uncertainty_text(opened))
            self.assertEqual(len(rm.uncertainty_sensitivity_rows(opened)), 6)

    def test_a_damaged_new_part_is_refused(self):
        for damage in (lambda d: d.pop("alternatives"), lambda d: d["alternatives"][0].pop("envelope"),
                       lambda d: d["minimum_tracking"]["continuations"][0].pop("reason")):
            saved = json.loads(json.dumps(self.found))
            damage(saved)
            with self.assertRaises(rft.TuningRefused):
                rru.check(saved)


if __name__ == "__main__":
    unittest.main()
