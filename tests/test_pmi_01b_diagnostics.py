"""PMI-01B (audit D-04, D-06, D-11): the statistics of an exact fit, log against relative errors, absolute nu12 sensitivity.

Synthetic data only: the surrogate's own frequencies at known values, or closed-form functions."""

from __future__ import annotations

from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock
import warnings

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "src", Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from new_gui import research_tuning_model as rm  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import registered_ritz_uncertainty as rru  # noqa: E402
from services import research_export_safety as safety  # noqa: E402
from services import research_frequency_stability as rfs  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from test_real_fit_r1_tuning import _files  # noqa: E402  (the same test plate INP)

TRUE = (42000.0, 6500.0)


def strict(path):
    """The file as a strict JSON reader sees it: NaN and Infinity are refused."""
    def refuse(token):
        raise AssertionError(f"{token} is not JSON")

    return json.loads(Path(path).read_text(encoding="utf-8"), parse_constant=refuse)


def target(name="proposal.json"):
    return Path(tempfile.mkdtemp()) / name


class _Fit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = rft.read_inp(_files() / "plate.inp")
        cls.spectrum = rft.Surrogate(cls.inputs, 10, 12).frequencies(TRUE[0], TRUE[0], TRUE[1])
        with cls.exactly():
            cls.exact_request = cls.request()
            with warnings.catch_warnings():
                warnings.simplefilter("error")  # no 0 / 0 on the way
                cls.exact = rft.run_tuning(cls.inputs, cls.exact_request)

    @classmethod
    def request(cls, factors=(1.0,) * 9):
        records = [(k + 1, float(cls.spectrum[k]) * factors[k]) for k in range(9)]
        return rft.TuningRequest(rft.observations_by_rank(records, holdout=(8, 9)), degree=10)

    @staticmethod
    def exactly():
        """The optimizer ends exactly at TRUE and rounding (below 1e-12) is removed: every residual there is 0.0."""
        solve, residuals = rft.least_squares, rft._residuals

        def ended(*args, **kwargs):
            solution = solve(*args, **kwargs)
            solution.x, solution.cost = np.log(TRUE), 0.0
            return solution

        def rounded(frequencies, rows):
            values = residuals(frequencies, rows)
            return np.where(np.abs(values) < 1e-12, 0.0, values)

        return mock.patch.multiple(rft, least_squares=ended, _residuals=rounded)


class CovarianceTests(unittest.TestCase):
    J = np.array([[0.30, 0.20], [0.45, 0.05], [0.10, 0.40], [0.25, 0.26]])

    def test_the_closed_form_of_two_parameters(self):
        residual = np.array([1e-3, -2e-3, 5e-4, 1.5e-3])
        sd, correlation = rft._covariance_parts(self.J, residual)
        (a, b), (_b, d) = self.J.T @ self.J
        det, variance = a * d - b * b, float(residual @ residual) / 2
        np.testing.assert_allclose(sd, np.sqrt([d * variance / det, a * variance / det]), rtol=1e-12)
        self.assertAlmostEqual(correlation[0, 1], -b / math.sqrt(a * d), places=12)
        np.testing.assert_array_equal(np.diag(correlation), [1.0, 1.0])

    def test_the_correlation_does_not_depend_on_the_size_of_the_residual(self):
        residual = np.array([1.0, -2.0, 0.5, 1.5])
        reference = rft._covariance_parts(self.J, residual)[1]
        for size in (1e-3, 1e-12, 1e-170, 0.0):  # 1e-170 squared is zero in double precision
            sd, correlation = rft._covariance_parts(self.J, size * residual)
            np.testing.assert_array_equal(correlation, reference)
            self.assertTrue(np.all(np.isfinite(sd)))
            self.assertEqual(bool(np.all(sd > 0.0)), size > 0.0)

    def test_a_badly_scaled_jacobian_keeps_its_digits(self):
        """Columns (1, 0, ..) and (1, e, ..): the correlation is -1 / sqrt(1 + e^2). J^T J loses e^2 below 1e-16."""
        for e in (1e-3, 1e-6, 1e-9):
            J = np.array([[1.0, 1.0], [0.0, e], [0.0, 0.0]])
            sd, correlation = rft._covariance_parts(J, np.array([0.0, 0.0, 1.0]))
            self.assertAlmostEqual(correlation[0, 1], -1.0 / math.hypot(1.0, e), places=12)
            np.testing.assert_allclose(sd, [math.hypot(1.0, 1.0 / e), 1.0 / e], rtol=1e-6)


class ExactFitTests(_Fit):
    def test_an_exact_fit_has_a_finite_correlation(self):
        result = self.exact
        self.assertEqual(result.status, rft.SUPPORTED)
        self.assertLess(result.rms_fit_after, 1e-14)
        self.assertEqual(result.log_sd, {"E": 0.0, "G12": 0.0})
        J = np.array([[row["E"], row["G12"]] for row in result.sensitivity])
        (a, b), (_b, d) = J.T @ J
        self.assertAlmostEqual(result.correlation[0][1], -b / math.sqrt(a * d), places=6)
        self.assertEqual(result.statistics["correlation"], rft.AVAILABLE)

    def test_a_zero_sd_is_never_shown_as_a_zero_uncertainty(self):
        self.assertTrue(all("not a zero uncertainty" in row[2] for row in rm.estimate_rows(self.exact)))
        self.assertIn(rft.SD_NOTE, self.exact.accuracy_statement)
        self.assertIn(rft.SD_NOTE, self.exact.statistics["sd_meaning"])
        other = replace(self.exact, accuracy_statement="Another route's own words.")
        self.assertEqual(rm.accuracy_text(other), "Another route's own words. " + rft.SD_NOTE)
        self.assertEqual(rm.accuracy_text(self.exact).count(rft.SD_NOTE), 1)

    def test_a_near_zero_residual_gives_the_same_correlation(self):
        near = rft.run_tuning(self.inputs, self.request([1.0 + 1e-10 * (-1) ** k for k in range(9)]))
        self.assertTrue(0.0 < near.rms_fit_after < 1e-9)
        self.assertTrue(all(0.0 < v < 1e-8 for v in near.log_sd.values()))
        np.testing.assert_allclose(near.correlation, self.exact.correlation, atol=2e-6)

    def test_a_rank_deficient_jacobian_has_no_statistics_and_says_why(self):
        def flat(problem, x, rows=None, step=1e-5):  # both parameters move every record alike, exactly
            return np.full((len(rows or problem.rows), x.size), 0.25)

        with self.exactly(), mock.patch.object(rft._Problem, "jacobian", flat):
            result = rft.run_tuning(self.inputs, self.request())
        self.assertEqual((result.status, result.practical_rank), (rft.NOT_IDENTIFIABLE, 1))
        self.assertIsNone(result.correlation)
        self.assertIsNone(result.log_sd)
        self.assertEqual(result.statistics["correlation"], rft.NOT_AVAILABLE)
        self.assertIn("Practical rank 1 of 2", rm.correlation_text(result))
        strict(rft.write_export(rft.export_document(result, self.inputs, {}), target()))


class StrictExportTests(_Fit):
    def test_an_exact_fit_is_exported_and_reopened(self):
        with self.exactly():
            stability = rfs.run_stability(self.inputs, self.exact_request, self.exact)
        path = rft.write_export(rft.export_document(self.exact, self.inputs, {}, stability), target())
        document = strict(path)
        self.assertNotIn(safety.NON_FINITE, document)  # nothing in it is undefined any more
        reopened, checked = rm.open_saved(path)
        self.assertEqual(reopened.correlation, self.exact.correlation)
        self.assertEqual(reopened.statistics, self.exact.statistics)
        self.assertEqual(rm.stability_rows(checked), rm.stability_rows(stability))

    def test_an_infinite_condition_number_is_marked_and_comes_back(self):
        result = replace(self.exact, condition_number=math.inf,
                         first_mode_check=dict(self.exact.first_mode_check, condition_number=math.inf))
        path = rft.write_export(rft.export_document(result, self.inputs, {}), target())
        document = strict(path)
        self.assertIsNone(document["condition_number"])
        self.assertEqual({tuple(i["path"]): i["value"] for i in document[safety.NON_FINITE]},
                         {("condition_number",): "Infinity", ("first_mode_check", "condition_number"): "Infinity"})
        reopened, _stability = rm.open_saved(path)
        self.assertEqual(reopened.condition_number, math.inf)
        shown = dict(rm.diagnostic_rows(reopened))
        self.assertEqual(shown["Condition number"], "infinite (a singular value is zero)")
        self.assertEqual(rm.first_mode_rows(reopened), rm.first_mode_rows(result))

    def test_every_undefined_number_keeps_its_place_and_kind(self):
        original = {"a": [1.0, math.inf, {"b": -math.inf}], 7: {"E1 / E2": math.nan}, "none": None}
        path = safety.write_json(original, target())
        self.assertIsNone(strict(path)["7"]["E1 / E2"])
        back = rft.read_export(path)
        self.assertEqual((back["a"][1], back["a"][2]["b"], back["none"]), (math.inf, -math.inf, None))
        self.assertTrue(math.isnan(back["7"]["E1 / E2"]))
        self.assertNotIn(safety.NON_FINITE, back)
        self.assertEqual(original["a"][1], math.inf)  # the caller's document is not changed

    def test_a_finite_record_is_written_byte_for_byte_as_before(self):
        document = {"a": [1.0, 2, None, True], 3: ("x", 1e-300), "path": Path("p"), "ü": {}}
        self.assertEqual(safety._json_text(document), json.dumps(document, indent=1, default=str, ensure_ascii=False))

    def test_a_list_that_does_not_fit_the_record_is_refused(self):
        for item in ({"path": ["a"], "value": "Infinity"}, {"path": ["none"], "value": "7"}, {"path": [], "value": "NaN"},
                     {"path": ["x", 1], "value": "NaN"}, "none"):
            path = target()
            path.write_text(json.dumps({"a": 1.0, "none": None, safety.NON_FINITE: [item]}), encoding="utf-8")
            with self.subTest(item), self.assertRaises(rft.TuningRefused):
                rft.read_export(path)

    def test_an_earlier_export_with_nan_tokens_still_opens_and_says_undefined(self):
        document = json.loads(json.dumps(rft.export_document(self.exact, self.inputs, {}), default=str))
        document["correlation"] = [[math.nan] * 2] * 2
        del document["statistics"]
        path = target()
        path.write_text(json.dumps(document), encoding="utf-8")
        self.assertIn("NaN", path.read_text(encoding="utf-8"))
        result, _stability = rm.open_saved(path)
        self.assertEqual(result.statistics, {})
        self.assertIn("undefined", rm.correlation_text(result))
        self.assertNotIn("nan", rm.correlation_text(result))
        self.assertEqual(result.fitted, self.exact.fitted)

    def test_a_competing_minimum_beside_a_zero_cost_is_shown(self):
        item = {"record": 1, "rank": 1, "hz": 1.0, "done": True, "mirror": False, "change": {"G12": 0.0}, "fit_rms_ln": 0.0,
                "left_out_residual_ln": 0.05, "holdout_rms_ln": None, "practical_rank": 2, "condition_number": math.inf,
                "converged": True, "active_bounds": [], "lowest_cost": 0.0,
                "competing_minima": [{"cost": 1e-3, "cost_ratio_to_lowest": None}]}
        row, = rm.stability_rows({"baseline": {"estimates": {"G12": 1.0}}, "leave_one_out": [item]})
        self.assertIn("cost 0.001 (the lowest is 0)", row[-1])
        self.assertIn("+0.0500", row)  # a log residual is printed as one, not as a per cent


class ErrorTermTests(unittest.TestCase):
    def quality(self, ln):
        return rft.assess_fit_quality([{"record": 1, "role": rft.FIT, "ln_after": 0.0},
                                       {"record": 2, "role": rft.HOLDOUT, "ln_after": ln}])

    def test_the_level_is_one_of_the_log_residual_on_both_sides(self):
        self.assertEqual((rft.HOLDOUT_WARNING, rft.MISFIT_RMS), (0.05, 0.02))
        above, below = math.nextafter(0.05, 1.0), math.nextafter(0.05, 0.0)
        for ln, verdict in ((0.05, rft.HOLDOUT_WITHIN), (-0.05, rft.HOLDOUT_WITHIN), (below, rft.HOLDOUT_WITHIN),
                            (-below, rft.HOLDOUT_WITHIN), (above, rft.HOLDOUT_DISAGREES), (-above, rft.HOLDOUT_DISAGREES),
                            (math.log(1.0505), rft.HOLDOUT_WITHIN),  # +5.05 % is not above the level
                            (math.log(0.9505), rft.HOLDOUT_DISAGREES)):  # -4.95 % is
            with self.subTest(ln):
                self.assertEqual(self.quality(ln)["holdout_verdict"], verdict)

    def test_the_words_name_the_log_residual_and_its_relative_errors(self):
        text = self.quality(-0.0505)["statement"]
        self.assertIn("|ln(f_model / f_exp)| above 0.05", text)
        self.assertIn("above +5.13% or below -4.88%", text)
        self.assertNotIn("5% off", text)
        for part in ("Log residual: ln(Ritz / EXP)", "Relative error: Ritz / EXP − 1", "RMS:", "+5.13% or -4.88%"):
            self.assertIn(part, rm.ERROR_TERMS)

    def test_the_page_and_the_warning_do_not_call_it_five_per_cent(self):
        inputs = rft.read_inp(_files() / "plate.inp")
        spectrum = rft.Surrogate(inputs, 10, 12).frequencies(TRUE[0], TRUE[0], TRUE[1])
        records = [(k + 1, float(spectrum[k]) * (math.exp(0.0505) if k == 8 else 1.0)) for k in range(9)]
        result = rft.run_tuning(inputs, rft.TuningRequest(rft.observations_by_rank(records, holdout=(8, 9)), degree=10))
        warning = next(w for w in result.warnings if "HOLDOUT" in w)
        headline = rm.headline(result)["fit"]
        for text in (warning, headline, result.fit_quality["statement"]):
            self.assertIn("above 0.05", text)
            self.assertNotRegex(text, r"5 ?% off")
        rows = dict(rm.fit_quality_rows(result))
        self.assertEqual(rows["Largest HOLDOUT residual"], "record 9: ln(Ritz / EXP) -0.0505, relative error -4.92 %")
        self.assertEqual(rows["How the errors are given"], rm.ERROR_TERMS)


class _Routes(unittest.TestCase):
    SET = SimpleNamespace(identity="synthetic")
    REFERENCE = (42000.0, 42000.0, 6500.0)

    def plate(self, nu12, reference=REFERENCE):
        return rre.Plate(300.0, 300.0, 0.875, 120.0, nu12, (rre.DECLARED,) * 5, "synthetic", reference=reference)

    def nu_row(self, outcome):
        return next(row for row in outcome["sensitivity"] if row["input"] == "nu12")


class ClosedFormNuTests(_Routes):
    """The service with a fit replaced by known functions of nu12: ln q = c + a nu + b nu^2, so d ln q / d nu = a + 2 b nu."""

    A, B = {"E1": 0.7, "E2": -0.4, "G12": 0.2}, {"E1": 0.5, "E2": 0.3, "G12": -0.6}

    def result(self, plate, change=lambda values, nu: values):
        values = {k: v * math.exp(self.A[k] * plate.nu12 + self.B[k] * plate.nu12 ** 2)
                  for k, v in zip(("E1", "E2", "G12"), self.REFERENCE)}
        return SimpleNamespace(status=rft.SUPPORTED, fitted=change(values, plate.nu12), rms_fit_after=0.0, minima=[])

    def assess(self, nu12, ranges=None, reference=_Routes.REFERENCE, **kw):
        self.asked = []

        def estimate(changed, _request, _cancel, _progress):
            self.asked.append(changed.nu12)
            return self.result(changed, **kw), {"presentation": {"verdict": "x"}, "branch": {"verdict": "x"}}

        plate = self.plate(nu12, reference)
        return rru.run_uncertainty(self.SET, plate, None, None, self.result(plate, **kw), ranges or {}, estimate=estimate)

    def test_zero_positive_and_negative_nu12(self):
        for nu in (0.0, 1e-9, 0.05, 0.3, -0.05, -0.3):
            with self.subTest(nu):
                row = self.nu_row(self.assess(nu, {"nu12": (nu - 0.02, nu + 0.02)}))
                self.assertEqual((row["status"], row["measure"], row["exponents"]), (rru.ASSESSED, rru.ABSOLUTE, {}))
                self.assertAlmostEqual((row["high"] - row["low"]) / (2 * rru.NU12_STEP), 1.0, places=9)
                for q, name in (("E_x", "E1"), ("E_y", "E2"), ("G12", "G12"), ("D66", "G12")):
                    self.assertAlmostEqual(row["derivatives"][q], self.A[name] + 2 * self.B[name] * nu, places=9, msg=q)
                # D11 = E1 / (1 - nu^2 E2 / E1) h^3 / 12, differentiated by hand
                r = math.exp((self.A["E2"] - self.A["E1"]) * nu + (self.B["E2"] - self.B["E1"]) * nu * nu)
                dr = r * ((self.A["E2"] - self.A["E1"]) + 2 * (self.B["E2"] - self.B["E1"]) * nu)
                expected = self.A["E1"] + 2 * self.B["E1"] * nu + (2 * nu * r + nu * nu * dr) / (1 - nu * nu * r)
                self.assertAlmostEqual(row["derivatives"]["D11"], expected, delta=1e-4)

    def test_near_the_end_of_the_admissible_range_the_step_shrinks_and_the_span_follows(self):
        for nu in (0.997, -0.997):
            with self.subTest(nu):
                row = self.nu_row(self.assess(nu, change=lambda v, _nu: dict(v, E1=42000.0 * math.exp(0.7 * _nu), E2=42000.0
                                                                              * math.exp(0.7 * _nu))))
                self.assertEqual(row["status"], rru.ASSESSED, row["reason"])
                self.assertTrue(all(abs(value) < 1.0 for value in self.asked[-2:]))
                self.assertLess(row["high"] - row["low"], 2 * rru.NU12_STEP)
                self.assertAlmostEqual(row["derivatives"]["E_x"], 0.7, places=9)

    def test_the_step_respects_the_reference_and_the_fitted_moduli(self):
        self.assertEqual(rru.nu12_step(0.1, (4.0, 1.0)), rru.NU12_STEP)
        self.assertAlmostEqual(rru.nu12_step(-0.499, (1.0, 4.0)), 0.0005)
        self.assertAlmostEqual(rru.nu12_step(0.499, (4.0, 1.0), (1.0, 4.0)), 0.0005)
        self.assertLessEqual(rru.nu12_step(0.6, (4.0, 1.0), (1.0, 4.0)), 0.0)

    def test_no_valid_difference_is_not_assessed(self):
        near = self.nu_row(self.assess(1.0 - 1e-6, change=lambda v, _nu: dict(v, E1=42000.0, E2=42000.0)))
        self.assertEqual((near["status"], near["derivatives"]), (rru.NOT_ASSESSED, {}))
        self.assertIn("admissible range", near["reason"])

        def lost(plate, *_args):
            if plate.nu12 > 0.05:
                raise rft.TuningRefused("the refit is refused")
            return self.result(plate), {"presentation": {"verdict": "x"}, "branch": {"verdict": "x"}}

        plate = self.plate(0.05)
        refused = self.nu_row(rru.run_uncertainty(self.SET, plate, None, None, self.result(plate), {}, estimate=lost))
        self.assertEqual((refused["status"], refused["derivatives"], refused["reason"]),
                         (rru.NOT_ASSESSED, {}, "the refit is refused"))
        done = {"done": True, "values": dict.fromkeys(rru.QUANTITIES, 1.0)}
        for bad in (math.nan, math.inf, 0.0, -1.0):
            found, why = rru._difference(done, {"done": True, "values": dict(done["values"], D11=bad)}, 0.006)
            self.assertEqual((found, bool(why)), ({}, True))

    def test_the_table_tells_the_two_measures_apart_and_keeps_an_earlier_one(self):
        outcome = self.assess(0.05)
        rows = {row[0]: row for row in rm.uncertainty_sensitivity_rows(outcome)}
        self.assertTrue(rows["nu12"][2].startswith("d ln q / d nu12 (absolute): "))
        self.assertTrue(rows["Length a"][2].startswith("d ln q / d ln input: "))
        self.assertNotIn("d ln input", " ".join(rm.SENSITIVITY_HEADERS))
        saved = json.loads(json.dumps(outcome))  # the form of before PMI-01B: relative exponents, no measure
        saved["schema"] = "registered-ritz-uncertainty/1"
        for row in saved["sensitivity"]:
            del row["measure"]
            if row["input"] == "nu12":
                del row["derivatives"], row["low"], row["high"]
                row["exponents"] = {q: 0.0375 for q in rru.QUANTITIES}
        earlier = {row[0]: row for row in rm.uncertainty_sensitivity_rows(rru.check(saved))}
        self.assertEqual(earlier["nu12"][3:], ("+0.037",) * 6)  # the saved number, neither converted nor recomputed
        self.assertTrue(earlier["nu12"][2].startswith("d ln q / d ln nu12 (relative exponent, as saved"))
        self.assertEqual(earlier["Length a"], rows["Length a"])
        with self.assertRaises(rft.TuningRefused):
            rru.check(dict(saved, schema="registered-ritz-uncertainty/3"))


class RitzNuTests(_Routes):
    def test_the_refits_agree_with_the_implicit_derivative(self):
        """An independent route without any refit: at an exact fit J dp + (d ln f / d nu) dnu = 0, so d ln p / d nu is
        - J^+ (d ln f / d nu), with both derivatives taken from the forward solution at fixed moduli."""
        for nu in (0.05, 0.0, -0.05):
            with self.subTest(nu):
                plate = self.plate(nu)
                inputs = rre.plate_inputs(plate)
                spectrum = rft.Surrogate(inputs, 8, 12).frequencies(*self.REFERENCE)
                records = [(k + 1, float(spectrum[k])) for k in range(9)]
                request = rft.TuningRequest(rft.observations_by_rank(records, holdout=(8, 9)), degree=8, search_factor=2.0)

                def fit(changed, same, cancel, _progress):
                    return (rft.run_tuning(rre.plate_inputs(changed), same, cancel=cancel),
                            {"presentation": {"verdict": "x"}, "branch": {"verdict": "x"}})

                result, _block = fit(plate, request, None, None)
                self.assertEqual(result.status, rft.SUPPORTED, result.reasons)
                row = self.nu_row(rru.run_uncertainty(self.SET, plate, request, None, result, {}, estimate=fit))

                self.assertEqual(row["status"], rru.ASSESSED, row["reason"])

                def ln_f(E, G, value):
                    return np.log(rft.Surrogate(replace(inputs, nu12=value), 8, 12).frequencies(E, E, G)[:7])

                E, _E, G = self.REFERENCE
                h = 1e-4
                J = np.column_stack(((ln_f(E * math.exp(h), G, nu) - ln_f(E * math.exp(-h), G, nu)) / (2 * h),
                                     (ln_f(E, G * math.exp(h), nu) - ln_f(E, G * math.exp(-h), nu)) / (2 * h)))
                by_nu = (ln_f(E, G, nu + h) - ln_f(E, G, nu - h)) / (2 * h)
                dE, dG = -np.linalg.lstsq(J, by_nu, rcond=None)[0]
                self.assertAlmostEqual(row["derivatives"]["E_x"], dE, delta=1e-3)
                self.assertAlmostEqual(row["derivatives"]["G12"], dG, delta=1e-3)
                self.assertAlmostEqual(row["derivatives"]["D11"], dE + 2 * nu / (1 - nu * nu), delta=1e-3)


if __name__ == "__main__":
    unittest.main()
