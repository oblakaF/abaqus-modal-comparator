"""PMI-01A (audit D-03, D-08, D-09): one search domain, one selected solution, honest words about competing minima.

Synthetic frequencies only: the surrogate's own, at known values. The counterexamples are deterministic."""

from __future__ import annotations

import copy
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "src", Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from new_gui import research_tuning_model as rm  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_stability as rfs  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from test_real_fit_r1_tuning import _files  # noqa: E402  (the same test plate INP)

TRUE = (60000.0, 44000.0, 4800.0)
EXCHANGED = (44582.0, 59038.0, 4794.0)  # near the worse, exchanged minimum of the spectrum of TRUE on this plate
FREE_NAMES = ("E1", "E2", "G12")


class _Case(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = _files()
        cls.inputs = rft.read_inp(cls.folder / "plate.inp")
        cls.surrogate = rft.Surrogate(cls.inputs, 10, 16)

    def records(self, moduli=TRUE, scale=None):
        spectrum = self.surrogate.frequencies(*moduli)
        return [(k + 1, float(spectrum[k]) * (scale or {}).get(k + 1, 1.0)) for k in range(9)]

    def request(self, records=None, form=rft.FREE, holdout=(8, 9), **kw):
        return rft.TuningRequest(rft.observations_by_rank(records or self.records(), holdout=holdout), form, degree=10, **kw)

    def assert_inside(self, values, bounds):
        for name, (low, high) in bounds.items():
            self.assertGreaterEqual(values[name], low * (1.0 - 1e-12), name)
            self.assertLessEqual(values[name], high * (1.0 + 1e-12), name)

    def assert_one_solution(self, result, request):
        """Everything reported is evaluated at the lowest-cost minimum."""
        names, best = result.parameter_names, result.minima[0]
        self.assertEqual(best["cost"], min(m["cost"] for m in result.minima))
        moduli = rft._moduli(names, [best["values"][n] for n in names], self.inputs)
        for name in FREE_NAMES:
            self.assertAlmostEqual(result.fitted[name] / moduli[name], 1.0, places=12)
        x = np.log([best["values"][n] for n in names])
        top = max(o.surrogate_rank for o in request.fit_rows())
        spectrum = rft.Surrogate(self.inputs, 10, max(top + 4, 12)).frequencies(*(moduli[n] for n in FREE_NAMES))
        for row in result.rows:
            self.assertAlmostEqual(row["ritz_after_hz"] / float(spectrum[row["rank"] - 1]), 1.0, places=9)
            self.assertAlmostEqual(row["ln_after"], math.log(row["ritz_after_hz"] / row["exp_hz"]), places=12)
        residual = np.array([r["ln_after"] for r in result.rows if r["role"] == rft.FIT])
        self.assertAlmostEqual(0.5 * float(residual @ residual), best["cost"], delta=1e-9 * best["cost"] + 1e-20)
        self.assertAlmostEqual(result.rms_fit_after, float(np.sqrt(np.mean(residual ** 2))), places=14)
        J = rft._Problem(self.inputs, names, request.fit_rows(), 10, None, None).jacobian(x)
        reported = np.array([[row[n] for n in names] for row in result.sensitivity])
        np.testing.assert_allclose(reported, J, atol=1e-7)
        singular = np.linalg.svd(reported, compute_uv=False)
        np.testing.assert_allclose(result.singular_values, singular, rtol=1e-9)
        self.assertAlmostEqual(result.condition_number / (singular[0] / singular[-1]), 1.0, places=9)
        self.assertEqual(result.practical_rank, int(np.sum(singular > rft.PRACTICAL_RANK_RATIO * singular[0])))
        if result.log_sd:
            variance = np.diag(np.linalg.inv(J.T @ J)) * float(residual @ residual) / (len(residual) - len(names))
            for name, value in zip(names, np.sqrt(variance)):
                self.assertAlmostEqual(result.log_sd[name], value, delta=1e-4 * value + 1e-12)
        bounds = result.initialization["bounds"]
        self.assertEqual(result.active_bounds, [n for n, v in zip(names, x) if v - math.log(bounds[n][0]) < 1e-6
                                                or math.log(bounds[n][1]) - v < 1e-6])


def start_at(moduli):
    """The data-scaled start replaced by a known point, so that the declared range is known too."""
    return mock.patch.object(rft._Problem, "data_scaled_start", lambda _self: (np.log(moduli), 1.0, "test start"))


class OneDomain(_Case):
    def test_the_exchanged_search_never_leaves_the_declared_range(self):
        """Before PMI-01A the exchanged search had its own range: here it reached cost 4e-30 outside the declared one, was
        listed as minimum 0, and the fitted values stayed those of a point with cost 8e-3."""
        request = self.request(holdout=(9,), search_factor=1.3)
        result = rft.run_tuning(self.inputs, request)
        bounds = result.initialization["bounds"]
        for item in result.starts + result.minima:
            self.assert_inside(item["values"], bounds)
        self.assertGreater(len(result.starts), 6)  # the exchanged search was made, and its starts are kept
        self.assertEqual(result.status, rft.AT_BOUND)
        self.assertIsNone(result.candidate)
        self.assertIsNone(result.estimates)
        self.assert_one_solution(result, request)

    def test_an_exchanged_assignment_outside_the_range_still_withholds_the_candidate(self):
        """The fit is interior and exact, the exchanged minimum lies outside the range. Not finding it there is no evidence
        for an axis: no oriented candidate may follow."""
        with start_at(TRUE):
            # ORTHOTROPIC-ESTIMATION-R2: the default range is common to E1 and E2 and never cuts the exchange off; a stated one can
            request = self.request(bounds=(("E1", 50000.0, 72000.0), ("E2", 36667.0, 52800.0)))
            result = rft.run_tuning(self.inputs, request)
        self.assertAlmostEqual(result.fitted["E1"] / TRUE[0], 1.0, places=5)
        self.assertEqual(result.active_bounds, [])
        for item in result.starts + result.minima:
            self.assert_inside(item["values"], result.initialization["bounds"])
        self.assertNotIn(result.status, (rft.SUPPORTED, rft.MIRROR))
        self.assertIsNone(result.candidate)
        self.assertIsNone(result.estimates)
        self.assertEqual(rm.abaqus_candidates(result), ())
        self.assertTrue(any("cuts off the assignment with E1 and E2 exchanged" in r for r in result.reasons), result.reasons)
        self.assert_one_solution(result, request)

    def test_every_search_of_a_tuning_and_of_its_stability_check_has_the_same_range(self):
        seen, real = [], rft.least_squares

        def recording(*args, **kwargs):
            seen.append(kwargs["bounds"])
            return real(*args, **kwargs)

        request = self.request()
        with mock.patch.object(rft, "least_squares", side_effect=recording):
            result = rft.run_tuning(self.inputs, request)
            tuning = len(seen)
            left_out = request.fit_rows()[0]
            low, high = seen[0]
            rfs._refit(self.inputs, request, FREE_NAMES, np.log([result.minima[0]["values"][n] for n in FREE_NAMES]),
                       (low, high), left_out, None, None)
        self.assertGreater(tuning, 6)
        self.assertGreater(len(seen), tuning)
        for lower, upper in seen:
            np.testing.assert_array_equal(lower, low)
            np.testing.assert_array_equal(upper, high)


class OneSolution(_Case):
    def trapped(self, count=6):
        """least_squares whose first ``count`` calls start (and so end) at the worse, exchanged minimum."""
        real, calls = rft.least_squares, []

        def solve(residual, start, **kwargs):
            calls.append(1)
            return real(residual, np.log(EXCHANGED) if len(calls) <= count else start, **kwargs)

        return mock.patch.object(rft, "least_squares", side_effect=solve)

    def test_a_better_minimum_of_the_exchanged_search_becomes_the_reported_solution(self):
        request = self.request()
        with self.trapped():
            result = rft.run_tuning(self.inputs, request)
        costs = [start["cost"] for start in result.starts]
        self.assertLess(min(costs[6:]), 1e-3 * min(costs[:6]))  # the exchanged search found the far better one
        for name, value in zip(FREE_NAMES, TRUE):
            self.assertAlmostEqual(result.fitted[name] / value, 1.0, places=5)
        self.assert_one_solution(result, request)
        self.assertEqual(result.status, rft.MIRROR)  # still no oriented candidate
        self.assertIsNone(result.candidate)
        self.assertEqual(result.axis_assignments[0]["cost"], result.minima[0]["cost"])
        self.assertLess(result.first_mode_check["largest_change"], 1e-4)  # measured from the selected solution

    def test_an_ordinary_fit_is_consistent_in_both_forms(self):
        for form, scale in ((rft.FREE, {2: 1.004, 5: 0.997}), (rft.TIED, {2: 1.004, 5: 0.997})):
            with self.subTest(form):
                request = self.request(self.records(scale=scale), form)
                self.assert_one_solution(rft.run_tuning(self.inputs, request), request)

    def test_equal_end_points_keep_the_lowest_cost_and_a_failed_start_is_no_minimum(self):
        def start(value, cost, success=True):
            return {"x": np.array([value, 1.0]), "cost": cost, "success": success, "message": "", "values": {}}

        near = 0.5 * rft.START_AGREEMENT
        starts = [start(0.0, 3.0), start(near, 2.0), start(1.0, 2.5), start(2.0, 0.1, success=False)]
        found = rft._collect(starts, np.zeros(2), np.ones(2))
        self.assertEqual([m["cost"] for m in found["minima"]], [2.0, 2.5])
        self.assertEqual(found["x"][0], near)
        self.assertEqual(len(found["starts"]), 4)  # the diagnostics of every start stay
        failed = rft._collect([start(0.0, 3.0, False), start(1.0, 2.0, False)], np.zeros(2), np.ones(2))
        self.assertEqual(failed["minima"], [])  # ABM-PLATE-H-01: an end point of a failed start is never listed as a minimum
        self.assertEqual(failed["x"][0], 1.0)  # the lowest end point, for diagnosis only

    def test_a_failed_start_with_a_lower_cost_is_not_selected_and_withholds_the_candidate(self):
        real, calls = rft.least_squares, []

        def second_fails(*args, **kwargs):
            solution = real(*args, **kwargs)
            calls.append(1)
            if len(calls) == 2:
                solution.x, solution.cost = solution.x + 0.3, -1.0
                solution.success, solution.status, solution.message = False, 0, "test: evaluation limit"
            return solution

        request = self.request(self.records((42000, 42000, 6500)), rft.TIED)
        with mock.patch.object(rft, "least_squares", side_effect=second_fails):
            result = rft.run_tuning(self.inputs, request)
        self.assertEqual(result.status, rft.NOT_CONVERGED)
        self.assertIsNone(result.candidate)
        self.assertIsNone(result.estimates)
        self.assertAlmostEqual(result.fitted["E1"] / 42000, 1.0, places=5)
        self.assertEqual([s["message"] for s in result.starts if not s["success"]], ["test: evaluation limit"])
        self.assertTrue(any("test: evaluation limit" in reason for reason in result.reasons))

    def test_a_cancel_during_the_exchanged_search_gives_no_result(self):
        cancel, real, calls = threading.Event(), rft.least_squares, []

        def cancelling(*args, **kwargs):
            calls.append(1)
            if len(calls) == 7:  # the first start of the exchanged search
                cancel.set()
            return real(*args, **kwargs)

        with self.trapped(), mock.patch.object(rft, "least_squares", side_effect=cancelling):
            with start_at(EXCHANGED):
                result = rft.run_tuning(self.inputs, self.request(search_factor=1.05), cancel=cancel)
        self.assertEqual(len(calls), 7)
        self.assertEqual(result.status, rft.CANCELLED)
        self.assertIsNone(result.fitted)
        self.assertIsNone(result.candidate)


class FirstModeRefit(_Case):
    def test_the_refit_keeps_the_baseline_range_ranks_and_roles(self):
        records = self.records((42000, 42000, 6500), {1: 1.15})
        request = self.request(records, rft.TIED, holdout=(9,), search_factor=1.1)
        seen, real = [], rft._solve

        def recording(problem, x0, factor, bounds=None):
            found = real(problem, x0, factor, bounds)
            seen.append((tuple(problem.rows), found["lower"], found["upper"]))
            return found

        with mock.patch.object(rft, "_solve", side_effect=recording):
            result = rft.run_tuning(self.inputs, request)
        check = result.first_mode_check
        self.assertEqual(check["left_out_record"], 1)
        self.assert_inside(check["values"], result.initialization["bounds"])  # was G12 8013 against a lower bound of 8814
        self.assertEqual(check["active_bounds"], ["G12"])
        self.assertTrue(check["converged"])
        self.assertIn("At a bound without it", [row[0] for row in rm.first_mode_rows(result)])
        (base_rows, low, high), (refit_rows, refit_low, refit_high) = seen
        np.testing.assert_array_equal(refit_low, low)
        np.testing.assert_array_equal(refit_high, high)
        self.assertEqual(refit_rows, tuple(o for o in base_rows if o.record != 1))  # same records, ranks and roles
        self.assertEqual(check["ranks_kept"], {k: k for k in range(2, 9)})
        self.assertEqual({r["record"]: (r["role"], r["rank"]) for r in result.rows},
                         {k: (rft.HOLDOUT if k == 9 else rft.FIT, k) for k in range(1, 10)})  # record 1 stays in the fit

    def test_a_tracked_spectrum_is_used_by_every_search(self):
        calls = []

        def tracked(surrogate, E1, E2, G12):
            calls.append(1)
            return surrogate.frequencies(E1, E2, G12)

        records = self.records((42000, 42000, 6500))
        plain = rft.run_tuning(self.inputs, self.request(records, rft.TIED))
        with mock.patch.object(rft.Surrogate, "frequencies", autospec=True, side_effect=rft.Surrogate.frequencies) as direct:
            followed = rft.run_tuning(self.inputs, self.request(records, rft.TIED, tracked_spectrum=tracked))
        self.assertEqual(direct.call_count, len(calls))  # no spectrum was solved past the tracked one
        self.assertEqual((followed.fitted, followed.first_mode_check), (plain.fitted, plain.first_mode_check))

    def test_changed_holdout_frequencies_leave_the_fit_unchanged(self):
        first = rft.run_tuning(self.inputs, self.request())
        second = rft.run_tuning(self.inputs, self.request(self.records(scale={8: 1.02, 9: 1.3})))
        for name in ("status", "fitted", "minima", "starts", "sensitivity", "singular_values", "log_sd", "initialization",
                     "first_mode_check", "rms_fit_after"):
            self.assertEqual(getattr(first, name), getattr(second, name), name)
        self.assertNotEqual(first.rms_holdout_after, second.rms_holdout_after)


class HonestWords(_Case):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        spectrum = cls.surrogate.frequencies(*TRUE)
        records = tuple((k + 1, float(spectrum[k])) for k in range(9))
        cls.result = rft.run_tuning(cls.inputs, rft.TuningRequest(rft.observations_by_rank(records, holdout=(8, 9)),
                                                                  rft.FREE, degree=10))
        unv = cls.folder / "exp.unv"
        unv.write_bytes(b"synthetic")
        cls.sources = rm.Sources(cls.inputs, None, (), (), "unavailable (test)", str(unv), rm._file_sha256(unv), "Set", records)

    def test_exchanged_minima_with_different_costs_are_not_called_equal(self):
        self.assertEqual(self.result.status, rft.MIRROR)
        first, second = (m["cost"] for m in self.result.minima)
        self.assertGreater(second, 1e6 * first)  # alike in their parameters, not in their fit
        reason = next(r for r in self.result.reasons if "exchanged" in r)
        for text in (f"{first:.6g}", f"{second:.6g}", "similarity of the parameters, not of the fit",
                     "a lower cost does not establish it"):
            self.assertIn(text, reason)
        documents = rm.abaqus_documents(self.result, self.sources)
        self.assertEqual(len(documents), 2)
        shown = [reason, rm.STATUS_TEXT[rft.MIRROR], rm.ABAQUS_MIRROR,
                 json.dumps(rft.export_document(self.result, self.inputs, {}))] + [d["txt"] for d in documents]
        for text in shown:
            self.assertNotIn("equally", text)
        for document, cost in zip(documents, (first, second)):  # each file gives the actual cost of its own minimum
            self.assertIn(rm.full(cost), document["txt"])
        self.assertIsNone(self.result.candidate)

    def test_no_plate_page_text_claims_an_equal_fit(self):
        from new_gui import research_tuning_panel as rtp

        for text in (rtp.MIRROR_TEXT, rtp.FORMS_TEXT):
            for claim in ("equally", "same frequencies", "as likely"):
                self.assertNotIn(claim, text)
        self.assertIn("its own cost", rtp.MIRROR_TEXT)
        self.assertIn("cannot tell which plate axis is stiff", rtp.MIRROR_TEXT)

    def test_the_shared_note_gives_the_numbers_without_a_verdict(self):
        minima = [{"cost": 0.5}, {"cost": 2.0}]
        self.assertIn("A has cost 0.5, FIT RMS 0.5 in ln f; B has cost 2, FIT RMS 1 in ln f",
                      rre.exchanged_minima_note(minima, 4, "Ex and Ey"))
        self.assertNotIn("RMS", rre.exchanged_minima_note(minima, 0, "Ex and Ey"))  # no FIT count: no invented RMS

    def test_the_result_is_exported_and_reopened_as_before(self):
        document = rft.export_document(self.result, self.inputs, {"inp": "plate.inp"})
        target = rft.write_export(document, Path(tempfile.mkdtemp()) / "proposal.json")
        self.assertEqual(document["schema"], "research-frequency-tuning/1")
        reopened = rft.result_from_export(rft.read_export(target))
        self.assertEqual((reopened.status, reopened.minima, reopened.fitted, reopened.reasons),
                         (self.result.status, self.result.minima, self.result.fitted, self.result.reasons))
        self.assertEqual(rm.first_mode_rows(reopened), rm.first_mode_rows(self.result))

    def test_an_export_of_before_is_opened_with_its_own_words(self):
        document = json.loads(json.dumps(rft.export_document(self.result, self.inputs, {})))
        old = copy.deepcopy(document)
        for key in ("converged", "active_bounds"):
            del old["first_mode_check"][key]
        old["reasons"] = ["Two minima with E1 and E2 exchanged fit almost equally (costs 1, 2)"]
        reopened = rft.result_from_export(old)
        self.assertEqual(reopened.reasons, old["reasons"])  # nothing saved is rewritten
        self.assertEqual(rm.first_mode_rows(reopened), rm.first_mode_rows(rft.result_from_export(document)))


if __name__ == "__main__":
    unittest.main()
