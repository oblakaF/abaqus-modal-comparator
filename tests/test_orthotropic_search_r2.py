"""ORTHOTROPIC-ESTIMATION-R2: the numerical search of E1, E2 and G12 does not prefer a plate direction.

The frequencies are the plate model's own at known moduli (synthetic). SQUARE is the reproduced fault: the old search gave
E1 and E2 separate ranges a factor 25 apart, stopped at the upper limit of E1 and reported a 5.9 % misfit for exact data."""

from __future__ import annotations

from pathlib import Path
import sys
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services import research_frequency_stability as rfs  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402

SQUARE = (300.0, 0.05, (84943.55, 188744.63, 27492.34))
ALMOST_SQUARE = (298.0, 0.3, (60000.0, 20000.0, 4000.0))
DEGREE = 10


def plate(width: float, nu12: float) -> rft.AbaqusPlateInputs:
    return rft.AbaqusPlateInputs("", "", "synthetic", "LAMINA", 1e3, 1e3, None, nu12, None, None, 1e3, None, None, 1.5e-9, 2.0,
                                 300.0, width, False)


def request(inputs, moduli, **more) -> rft.TuningRequest:
    spectrum = rft.Surrogate(inputs, DEGREE, 16).frequencies(*moduli)
    records = [(k + 1, float(spectrum[k])) for k in range(10)]
    return rft.TuningRequest(rft.observations_by_rank(records, holdout=(9, 10)), rft.FREE, degree=DEGREE, **more)


class Search(unittest.TestCase):
    def assert_recovered(self, case):
        width, nu12, moduli = case
        inputs = plate(width, nu12)
        result = rft.run_tuning(inputs, request(inputs, moduli))
        found = result.minima[0]["values"]
        for name, true in zip(("E1", "E2", "G12"), moduli):
            self.assertAlmostEqual(found[name] / true, 1.0, places=4, msg=name)
        self.assertLess(result.rms_fit_after, 1e-5)
        self.assertLess(result.rms_holdout_after, 1e-5)
        self.assertNotEqual(result.status, rft.AT_BOUND)
        bounds = result.initialization["bounds"]
        self.assertEqual(bounds["E1"], bounds["E2"])  # neither direction is preferred
        for minimum in result.minima:
            self.assertLess(minimum["values"]["E2"] / minimum["values"]["E1"], rft.ratio_limit(nu12))
        return result

    def test_the_square_plate_that_used_to_stop_at_the_limit_of_e1(self):
        result = self.assert_recovered(SQUARE)
        # the exchanged direction stays a competing solution: it is listed and nothing is chosen by the lower error
        self.assertGreater(len(result.minima), 1)
        second = result.minima[1]["values"]
        self.assertAlmostEqual(second["E1"] / SQUARE[2][1], 1.0, delta=0.03)
        self.assertAlmostEqual(second["E2"] / SQUARE[2][0], 1.0, delta=0.03)
        self.assertIn(result.status, (rft.STARTS_DISAGREE, rft.MIRROR))

    def test_clearly_different_moduli_of_an_almost_square_plate(self):
        self.assert_recovered(ALMOST_SQUARE)

    def test_a_stated_range_that_excludes_the_solution_is_reported_not_hidden(self):
        width, nu12, moduli = ALMOST_SQUARE
        inputs = plate(width, nu12)
        result = rft.run_tuning(inputs, request(inputs, moduli, bounds=(("E1", 30000.0, 45000.0), ("E2", 15000.0, 30000.0))))
        self.assertEqual(result.status, rft.AT_BOUND)
        self.assertIn("E1", result.active_bounds)
        self.assertEqual(tuple(round(v) for v in result.initialization["bounds"]["E1"]), (30000, 45000))

    def test_unusable_settings_are_refused_before_a_solve(self):
        width, nu12, moduli = ALMOST_SQUARE
        inputs = plate(width, nu12)
        for more, words in ((dict(initial=(("E1", 1000.0), ("E2", 20000.0))), "admissible"),
                            (dict(bounds=(("E1", 1000.0, 1200.0), ("E2", 20000.0, 90000.0))), "admissible"),
                            (dict(bounds=(("E1", 5000.0, 4000.0),)), "lower to a higher"),
                            (dict(initial=(("E1", 9000.0),), bounds=(("E1", 10000.0, 90000.0),)), "not inside"),
                            (dict(initial=(("E", 9000.0),)), "does not fit")):
            with self.subTest(words=words, more=more), self.assertRaises(rft.TuningRefused) as caught:
                rft.run_tuning(inputs, request(inputs, moduli, **more))
            self.assertIn(words, str(caught.exception))

    def test_stated_settings_are_kept_and_a_stability_check_with_others_is_refused(self):
        width, nu12, moduli = ALMOST_SQUARE
        inputs = plate(width, nu12)
        asked = request(inputs, moduli, initial=(("E1", 50000.0),), bounds=(("E1", 30000.0, 90000.0), ("E2", 9000.0, 45000.0)))
        result = rft.run_tuning(inputs, asked)
        self.assertAlmostEqual(result.minima[0]["values"]["E1"] / moduli[0], 1.0, places=4)
        self.assertAlmostEqual(result.initialization["start"]["E1"], 50000.0, delta=1.0)
        self.assertEqual(result.request["initial"], {"E1": 50000.0})
        self.assertEqual([list(v) for v in result.request["bounds"].values()], [[30000.0, 90000.0], [9000.0, 45000.0]])
        with self.assertRaises(rft.TuningRefused):
            rfs.run_stability(inputs, request(inputs, moduli), result)

    def test_cancel_ends_the_search_without_a_result(self):
        width, nu12, moduli = SQUARE
        inputs, stop = plate(width, nu12), threading.Event()
        asked = request(inputs, moduli)
        result = rft.run_tuning(inputs, asked, cancel=stop, progress=lambda count, *_more: count >= 20 and stop.set())
        self.assertEqual(result.status, rft.CANCELLED)
        self.assertEqual((result.minima, result.fitted), ([], None))


if __name__ == "__main__":
    unittest.main()
