"""PMI-01C3 (audit D-15): what was evaluated at the two ends of a stated input range is no bound over the whole range.

Synthetic only. Most tests give the service a fit with known closed-form values, so the response inside a range is known
exactly and nothing is searched; the hypotheses A and B are those of the PMI-01C1 fixture.
"""

from __future__ import annotations

import copy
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

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
for folder in ("src", "tests"):
    if str(ROOT / folder) not in sys.path:
        sys.path.insert(0, str(ROOT / folder))

from new_gui import research_tuning_model as rm  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import registered_ritz_uncertainty as rru  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from services import standalone_plate_estimation as spe  # noqa: E402
import test_pmi_01c1_branch_uncertainty as two  # noqa: E402

PLATE = rre.Plate(300.0, 200.0, 2.0, 300.0, 0.3, (rre.DECLARED,) * 5, "synthetic", reference=(5.0e4, 5.0e4, 6.0e3))
RANGES = {"length": (295.0, 306.0), "width": (195.0, 206.0), "nu12": (0.25, 0.36), "thickness": (1.9, 2.1),
          "mass": (297.0, 306.0)}
REFITTED, SCALED = ("length", "width", "nu12"), ("mass", "thickness")
PEAK = {"length": 303.0, "width": 203.0, "nu12": 0.33}  # inside each range, neither its middle nor an end
CLAIM = "estimates move by up to"


def bumped(plate) -> dict:
    """E1 has a maximum of + 35 % inside each range and its nominal value, almost exactly, at both ends and in between."""
    away = (plate.length_mm - 303.0) / 0.8, (plate.width_mm - 203.0) / 0.8, (plate.nu12 - 0.33) / 0.008
    return {"E1": 5.0e4 * math.exp(sum(0.3 * math.exp(-u * u) for u in away)), "E2": 4.0e4, "G12": 6.0e3}


def assess(ranges, values=bumped, lost=None, plate=PLATE):
    """(the uncertainty part, the changed inputs whose fit was asked for). ``lost(plate)``: that fit is refused."""
    asked = []

    def result(at):
        return SimpleNamespace(status=rft.SUPPORTED, fitted=values(at), rms_fit_after=0.0, minima=[])

    def estimate(at, *_args):
        asked.append((at.length_mm, at.width_mm, at.nu12))
        if lost is not None and lost(at):
            raise rft.TuningRefused("synthetic refusal")
        return result(at), {"presentation": {"verdict": rre.SUPPORTED_ESTIMATE}}

    return rru.run_uncertainty(SimpleNamespace(identity="synthetic"), plate, None, None, result(plate), ranges,
                               estimate=estimate), asked


def entry(part, name, assumption=None) -> dict:
    return next(e for e in part["envelope"] if e["input"] == name and assumption in (None, e["assumption"]))


def aggregates(part, name) -> list:
    return [row for row in rm.uncertainty_range_rows(part) if f"{rm.INPUT_CAPTIONS[name]}, " in row[0]]


def sentence(part, name, before="") -> str:
    """The part of the summary paragraph on one input."""
    return next(s for s in rm.uncertainty_text(part).split("; ") if s.startswith(before + rm.INPUT_CAPTIONS[name] + " "))


class InteriorExtremumTests(unittest.TestCase):
    """D-15: the endpoint changes are almost zero while the response inside the range reaches + 35 %."""

    @classmethod
    def setUpClass(cls):
        cls.found, cls.asked = assess(RANGES)

    def test_an_interior_extremum_exceeds_both_ends_and_no_bound_is_claimed(self):
        for name in REFITTED:
            with self.subTest(name):
                item = entry(self.found, name)
                attribute = next(a for n, a, _u in rru.INPUTS if n == name)
                inside = bumped(replace(PLATE, **{attribute: PEAK[name]}))["E1"]
                self.assertGreater(inside, 1.3 * item["high"]["E_x"])
                self.assertGreater(inside / self.found["nominal"]["E_x"] - 1.0, 5.0 * item["largest_change"])
                self.assertEqual((item["scope"], item["basis"]), (rru.ENDPOINTS_ONLY, rru.SCOPES[rru.ENDPOINTS_ONLY]))
                words = sentence(self.found, name)
                self.assertIn(f"largest evaluated endpoint change {item['largest_change']:.2%}", words)
                self.assertNotIn(CLAIM, words)
                self.assertNotIn("over its stated range", words)
        self.assertIn(rm.ENDPOINTS_NOTE, rm.uncertainty_text(self.found))
        self.assertIn("no bound over", rm.ENDPOINTS_NOTE)
        self.assertIn("nothing between the ends was evaluated", rru.SCOPES[rru.ENDPOINTS_ONLY])
        self.assertIn("Only the exact mass and thickness scalings bound the values between the ends", self.found["statement"])

    def test_the_endpoint_extrema_are_those_of_the_two_ends(self):
        for name in REFITTED:
            rows = [r for r in self.found["ranges"] if r["input"] == name]
            item, (shown,) = entry(self.found, name), aggregates(self.found, name)
            self.assertTrue(shown[0].endswith(", endpoint extrema"))
            self.assertEqual(shown[2], rru.SCOPES[rru.ENDPOINTS_ONLY])
            for q, cell in zip(rru.QUANTITIES, shown[3:]):
                self.assertEqual([item["low"][q], item["high"][q]], sorted(r["values"][q] for r in rows))
                self.assertEqual(cell, "{:+.2%} to {:+.2%}".format(*sorted(r["change"][q] for r in rows)))

    def test_the_nominal_estimate_may_lie_outside_the_endpoint_extrema(self):
        found, _asked = assess({"length": (295.0, 310.0)}, plate=replace(PLATE, length_mm=303.0))
        self.assertGreater(found["nominal"]["E_x"], 1.3 * entry(found, "length")["high"]["E_x"])
        self.assertIn("largest evaluated endpoint change 2", sentence(found, "length"))

    def test_nothing_is_refitted_beyond_the_ends_and_the_sensitivity_steps(self):
        expected = {("length", v) for v in (295.0, 306.0, 297.0, 303.0)} | {("width", v) for v in (195.0, 206.0, 198.0, 202.0)}
        nominal = (300.0, 200.0, 0.3)
        changed = [next((n, v) for n, v, was in zip(REFITTED, at, nominal) if v != was) for at in self.asked]
        self.assertEqual({(n, round(v, 9)) for n, v in changed if n != "nu12"}, expected)
        self.assertEqual({round(v, 9) for n, v in changed if n == "nu12"}, {0.25, 0.36, 0.297, 0.303})
        self.assertEqual((len(self.asked), self.found["refits"]), (12, 12))
        before = list(self.asked)
        rm.uncertainty_text(self.found), rm.uncertainty_range_rows(self.found)
        self.assertEqual(self.asked, before)
        self.assertEqual(assess({k: RANGES[k] for k in SCALED})[1], assess({})[1])  # the scalings are no fits


class ScalingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.found, _asked = assess(RANGES)

    def test_the_exact_scalings_hold_every_value_inside_the_range(self):
        nominal = self.found["nominal"]
        powers = {(row["input"], row["assumption"]): row["exponents"] for row in rru.exact_rows(nominal)}
        self.assertEqual(len(powers), 3)
        for (name, assumption), power in powers.items():
            item = entry(self.found, name, assumption)
            self.assertEqual((item["scope"], item["basis"]), (rru.MONOTONIC_SCALING, rru.SCOPES[rru.MONOTONIC_SCALING]))
            low, high = RANGES[name]
            x0 = {"mass": PLATE.mass_g, "thickness": PLATE.thickness_mm}[name]
            for q in rru.QUANTITIES:
                inside = [nominal[q] * ((low + (high - low) * k / 50) / x0) ** power[q] for k in range(51)]
                self.assertAlmostEqual(min(inside) / item["low"][q], 1.0, places=12)
                self.assertAlmostEqual(max(inside) / item["high"][q], 1.0, places=12)
                self.assertLessEqual(max(abs(v / nominal[q] - 1.0) for v in inside), item["largest_change"] + 1.0e-12)
                self.assertIn(inside, (sorted(inside), sorted(inside, reverse=True)))

    def test_only_the_scalings_speak_of_the_stated_range(self):
        for name in SCALED:
            words = sentence(self.found, name)
            self.assertIn("over its stated range", words)
            self.assertIn("exact monotonic scaling, " + CLAIM, words)
            for row in aggregates(self.found, name):
                self.assertTrue(row[0].endswith(", extrema over the stated range"))
        only, _asked = assess({k: RANGES[k] for k in SCALED})
        self.assertNotIn(rm.ENDPOINTS_NOTE, rm.uncertainty_text(only))
        self.assertEqual({name: rru.envelope_scope(name) for name, _a, _u in rru.INPUTS}, {
            **dict.fromkeys(REFITTED, rru.ENDPOINTS_ONLY), **dict.fromkeys(SCALED, rru.MONOTONIC_SCALING)})

    def test_the_thickness_assumptions_have_their_own_aggregates(self):
        held, density = (entry(self.found, "thickness", a) for a in (rru.MASS_HELD, rru.DENSITY_HELD))
        self.assertAlmostEqual(held["largest_change"], (1.9 / 2.0) ** -3 - 1.0, places=12)
        self.assertAlmostEqual(density["largest_change"], (1.9 / 2.0) ** -2 - 1.0, places=12)
        rows = aggregates(self.found, "thickness")
        self.assertEqual([row[1] for row in rows], [rru.MASS_HELD, rru.DENSITY_HELD])
        self.assertEqual([row[3] for row in rows], ["+0.00% to +0.00%", "-5.00% to +5.00%"])
        text = rm.uncertainty_text(self.found)
        for assumption, item in ((rru.MASS_HELD, held), (rru.DENSITY_HELD, density)):
            self.assertIn(f"Thickness over its stated range ({assumption}): exact monotonic scaling, {CLAIM} "
                          f"{item['largest_change']:.2%}", text)


class MissingEndTests(unittest.TestCase):
    def test_one_failed_end_gives_no_aggregate_and_is_named(self):
        for name in REFITTED:
            attribute = next(a for n, a, _u in rru.INPUTS if n == name)
            for k, end in enumerate(("low", "high")):
                with self.subTest(name, end=end):
                    found, _asked = assess(RANGES, lost=lambda at: getattr(at, attribute) == RANGES[name][k])
                    self.assertNotIn(name, [e["input"] for e in found["envelope"]])
                    self.assertEqual(len(found["envelope"]), 5)  # the other ranges keep theirs
                    (row,) = aggregates(found, name)
                    self.assertEqual(row[3:], (f"NOT_ASSESSED: the {end} end is not assessed",) + ("—",) * 5)
                    words = sentence(found, name)
                    self.assertIn(f"no endpoint extrema, the {end} end is NOT_ASSESSED", words)
                    self.assertNotIn("%", words)

    def test_both_failed_ends_are_named(self):
        found, _asked = assess({"length": RANGES["length"]}, lost=lambda at: at.length_mm in RANGES["length"])
        self.assertEqual(found["envelope"], [])
        self.assertIn("no endpoint extrema, both ends are NOT_ASSESSED", sentence(found, "length"))
        self.assertNotIn(rm.ENDPOINTS_NOTE, rm.uncertainty_text(found))

    def test_two_records_of_one_end_or_an_undefined_value_are_no_pair(self):
        rows = [r for r in assess(RANGES)[0]["ranges"] if r["input"] == "length"]
        self.assertTrue(rru.both_ends(rows))
        self.assertFalse(rru.both_ends([rows[0], rows[0]]))
        self.assertFalse(rru.both_ends(rows[:1]))
        broken = copy.deepcopy(rows)
        broken[1]["values"]["G12"] = math.nan
        self.assertFalse(rru.both_ends(broken))
        self.assertEqual(rru._envelope(broken), [])


class HypothesisAndFileTests(two._Two):
    """The two minima of the PMI-01C1 fixture: nu12 is refitted, the mass is scaled."""

    def saved(self, change=None) -> dict:
        document = json.loads(json.dumps(spe.export_document(self.result, dict(self.block, uncertainty=self.found))))
        if change is not None:
            change(next(part for part in document.values() if isinstance(part, dict) and "uncertainty" in part)["uncertainty"])
        return document

    def opened(self, document) -> tuple:
        """(result, block) of a file, opened without a fit and without changing the file."""
        stop = AssertionError("a saved result is not calculated again")
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "estimate.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            before = path.read_bytes()
            with mock.patch.object(spe, "run_estimation", side_effect=stop), mock.patch.object(rft, "run_tuning", side_effect=stop), \
                    mock.patch.object(rru, "run_uncertainty", side_effect=stop):
                result, _stability, block = rm.open_saved_registered(path)
            self.assertEqual(path.read_bytes(), before)
        return result, block

    @staticmethod
    def earlier(part) -> None:
        """The part as it was saved before PMI-01C3."""
        for item in part["envelope"] + [e for other in part["alternatives"] for e in other["envelope"]]:
            del item["scope"], item["basis"]
        part["statement"] = "Deterministic one-input-at-a-time ranges and local sensitivities of a research estimate."

    def test_each_hypothesis_has_its_own_aggregates(self):
        rows = aggregates(self.found, "nu12")
        self.assertEqual([row[0] for row in rows], [f"Minimum {k}: nu12, endpoint extrema" for k in "AB"])
        for label, part, row in zip("AB", (self.found, self.other), rows):
            ends = [r for r in part["ranges"] if r["input"] == "nu12"]
            for q, cell in zip(rru.QUANTITIES, row[3:]):
                self.assertEqual(cell, "{:+.2%} to {:+.2%}".format(*sorted(r["change"][q] for r in ends)))
            item = entry(part, "nu12")
            self.assertEqual(item["scope"], rru.ENDPOINTS_ONLY)
            self.assertEqual(entry(part, "mass")["scope"], rru.MONOTONIC_SCALING)
            self.assertIn(f"largest evaluated endpoint change {item['largest_change']:.2%}",
                          sentence(self.found, "nu12", f"Minimum {label}: "))

    def test_a_new_file_opens_as_it_was_saved_and_the_export_says_what_the_page_says(self):
        result, block = self.opened(self.saved())
        part = block["uncertainty"]
        self.assertEqual(part, self.found)
        report = " ".join(rm.summary_text(result, block, None, part).split())
        self.assertIn(" ".join(rm.uncertainty_text(part).split()), report)
        for row in rm.uncertainty_range_rows(part):
            self.assertIn(" ".join(" ".join(row).split()), report)
        self.assertIn(rm.ENDPOINTS_NOTE, report)

    def test_an_earlier_file_keeps_its_values_and_loses_the_claim(self):
        result, block = self.opened(self.saved(self.earlier))
        part, expected = block["uncertainty"], json.loads(json.dumps(self.found))
        self.earlier(expected)
        self.assertEqual(part, expected)  # nothing is added to the saved part and no value is changed
        self.assertEqual(rm.uncertainty_range_rows(part), rm.uncertainty_range_rows(self.found))
        for label in "AB":
            words = sentence(part, "nu12", f"Minimum {label}: ")
            self.assertIn("largest evaluated endpoint change", words)
            self.assertNotIn(CLAIM, words)
        self.assertIn(rm.ENDPOINTS_NOTE, rm.summary_text(result, block, None, part))

    def test_a_part_that_calls_an_endpoint_aggregate_a_bound_is_refused(self):
        def forged(part):
            entry(part["alternatives"][0], "nu12")["scope"] = rru.MONOTONIC_SCALING

        with self.assertRaisesRegex(rft.TuningRefused, "contradicts itself"):
            self.opened(self.saved(forged))

    def test_the_notes_of_the_page_say_the_same(self):
        self.assertIn("only the two ends are evaluated: they are no bound over the range", rm.UNCERTAINTY_NOTE)
        self.assertIn("only its two ends are evaluated", rm.RANGES_NOTE)


if __name__ == "__main__":
    unittest.main()
