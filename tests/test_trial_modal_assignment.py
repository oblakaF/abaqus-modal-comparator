"""MODAL-AUTO-MATCH-01: the exploratory one-to-one correspondence of each Trial MAC placement. Synthetic; no Qt."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
import threading
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import quality_control as qc  # noqa: E402
from services import trial_modal_assignment as tma  # noqa: E402

FE = (7, 8, 9, 10)
FE_HZ = (20.0, 40.0, 60.0, 80.0)
EXP = (1, 2, 3, 4)


def assign(mac, exp_hz=(20.5, 40.8, 59.0, 81.0), fe_hz=FE_HZ, fe=FE, exp=EXP):
    return tma.assign(np.asarray(mac, dtype=float), exp, exp_hz, fe, fe_hz)


def fe_of(result) -> dict:
    return {row.experimental_mode: row.fe_mode for row in result.rows}


DIAGONAL = np.diag([0.97, 0.95, 0.96, 0.94]) + 0.02


@dataclass(frozen=True)
class _Trial:
    name: str
    usable: bool
    mac: object = None


@dataclass(frozen=True)
class _Run:
    trials: tuple
    experimental_numbers: tuple = EXP
    experimental_frequencies: tuple = (20.5, 40.8, 59.0, 81.0)
    fe_numbers: tuple = FE
    fe_frequencies: tuple = FE_HZ

    @property
    def usable(self) -> tuple:
        return tuple(t for t in self.trials if t.usable)


class GateTests(unittest.TestCase):
    def test_the_gates_are_the_comparators_own(self):
        self.assertEqual(tma.MAXIMUM_FREQUENCY_ERROR_PERCENT, qc.MAX_ACCEPTED_FREQUENCY_ERROR_PERCENT)
        self.assertEqual(tma.MINIMUM_MAC, qc.MIN_ACCEPTED_MAC)
        self.assertEqual(tma.MAXIMUM_FREQUENCY_ONLY_ERROR_PERCENT, qc.MAX_FREQUENCY_ONLY_ERROR_PERCENT)
        import inspect
        defaults = inspect.signature(qc.compare_modal_datasets_with_quality_control).parameters
        self.assertEqual(tma.MAC_WEIGHT, defaults["mac_weight"].default)
        self.assertEqual(tma.FREQUENCY_WEIGHT, defaults["frequency_weight"].default)

    def test_a_clear_diagonal_gives_unique_candidates(self):
        result = assign(DIAGONAL)
        self.assertEqual(fe_of(result), dict(zip(EXP, FE)))
        self.assertTrue(all(row.verdict == tma.CANDIDATE for row in result.rows))
        row = result.row(2)
        self.assertAlmostEqual(row.error_percent, 100.0 * (40.0 - 40.8) / 40.8)
        self.assertAlmostEqual(row.mac, 0.97)
        self.assertEqual(row.status, "Excellent match")


class CorrespondenceTests(unittest.TestCase):
    def test_swapped_mode_order_follows_the_shapes(self):
        # EXP 2 and EXP 3 are measured in the other order than their shapes: MAC, not the frequency rank, decides
        mac = np.full((4, 4), 0.02)
        mac[0, 0], mac[1, 2], mac[2, 1], mac[3, 3] = 0.95, 0.93, 0.92, 0.96
        result = assign(mac, exp_hz=(20.5, 41.0, 43.5, 81.0), fe_hz=(20.0, 40.0, 45.0, 80.0))
        self.assertEqual(fe_of(result), {1: 7, 2: 9, 3: 8, 4: 10})  # nearest frequency would give 8 and 9

    def test_a_misleading_frequency_neighbour_is_not_taken(self):
        # EXP 2 lies 0.5 % from FE 8, but its shape is FE 9's (12 % away): the nearest frequency is not the match
        mac = np.full((4, 4), 0.02)
        mac[0, 0], mac[1, 2], mac[3, 3] = 0.95, 0.91, 0.96
        result = assign(mac, exp_hz=(20.5, 40.2, 70.0, 81.0), fe_hz=(20.0, 40.0, 45.0, 80.0))
        self.assertEqual(result.row(2).fe_mode, 9)
        self.assertIsNone(result.row(3).fe_mode)  # FE 8 is near EXP 3 in nothing but frequency: no MAC, no pair
        self.assertEqual(result.row(3).verdict, tma.UNMATCHED)

    def test_competing_matches_are_ambiguous(self):
        mac = DIAGONAL.copy()
        mac[1, 2] = 0.80  # EXP 2 is also admissible with FE 9 (within 15 % and MAC >= 0.5)
        result = assign(mac, exp_hz=(20.5, 42.0, 44.0, 81.0), fe_hz=(20.0, 40.0, 45.0, 80.0))
        self.assertEqual(result.row(2).verdict, tma.AMBIGUOUS)
        self.assertIn("FE 9", result.row(2).reason)
        self.assertEqual(result.row(3).verdict, tma.AMBIGUOUS)  # FE 9 is admissible for EXP 2 as well
        self.assertEqual(result.row(1).verdict, tma.CANDIDATE)

    def test_unmatched_modes_stay_unmatched(self):
        mac = DIAGONAL.copy()
        mac[3, :] = 0.05  # EXP 4 resembles no FE mode
        result = assign(mac)
        self.assertIsNone(result.row(4).fe_mode)
        self.assertEqual(result.row(4).verdict, tma.UNMATCHED)
        self.assertEqual(result.matched, 3)
        more = assign(np.vstack([DIAGONAL, [0.9, 0.0, 0.0, 0.0]]), exp=(1, 2, 3, 4, 5),
                      exp_hz=(20.5, 40.8, 59.0, 81.0, 20.1))  # a fifth record competes for FE 7 and loses
        self.assertEqual(len([row for row in more.rows if row.fe_mode is not None]), 4)
        self.assertEqual({row.verdict for row in more.rows if row.experimental_mode in (1, 5)}, {tma.AMBIGUOUS})

    def test_close_modes_are_group_level_only(self):
        result = assign(DIAGONAL, exp_hz=(20.5, 40.8, 42.0, 81.0), fe_hz=(20.0, 40.0, 41.5, 80.0))
        for number in (2, 3):
            self.assertEqual(result.row(number).verdict, tma.GROUP)
            self.assertIn("FE 8 / 9", result.row(number).group)
        self.assertEqual(result.row(1).verdict, tma.CANDIDATE)

    def test_a_weak_status_or_no_mac_is_ambiguous(self):
        mac = DIAGONAL.copy()
        mac[1, 1] = 0.55  # admissible (MAC >= 0.50), but the comparator's status is Poor match
        mac[2, 2] = np.nan  # no MAC: admissible by frequency alone within 10 %
        result = assign(mac)
        self.assertEqual(result.row(2).verdict, tma.AMBIGUOUS)
        self.assertIn("Poor match", result.row(2).reason)
        self.assertEqual(result.row(3).verdict, tma.AMBIGUOUS)
        self.assertIsNone(result.row(3).mac)
        self.assertEqual(result.row(3).fe_mode, 9)

    def test_a_wrong_matrix_shape_is_refused(self):
        with self.assertRaises(tma.AssignmentUnavailable):
            assign(np.eye(3))


class PlacementTests(unittest.TestCase):
    def test_every_usable_placement_keeps_its_own_correspondence_and_none_is_chosen(self):
        swapped = DIAGONAL[:, [1, 0, 2, 3]]
        run = _Run((_Trial("T0_C", True, DIAGONAL), _Trial("T1_C", False), _Trial("B0_C", True, swapped)))
        found = tma.assign_trial(run)
        self.assertEqual(found.names, ("T0_C", "B0_C"))  # the trial's own order, rejected placements left out
        self.assertEqual(found.rejected, ("T1_C",))
        self.assertEqual(found.distinct, 2)
        self.assertEqual(found.agreement[1], tma.PLACEMENT_DEPENDENT)
        self.assertEqual(found.agreement[2], tma.PLACEMENT_DEPENDENT)
        self.assertEqual(found.agreement[3], tma.SAME_EVERYWHERE)
        self.assertFalse(any(hasattr(found, name) for name in ("best", "chosen", "selected", "preferred")))
        self.assertEqual(found.placement("B0_C").row(1).fe_mode, None)  # 40 Hz FE for 20.5 Hz EXP: outside the gate

    def test_no_usable_placement_is_refused(self):
        with self.assertRaises(tma.AssignmentUnavailable):
            tma.assign_trial(_Run((_Trial("T0_C", False),)))

    def test_a_cancelled_assignment_stops(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(tma.AssignmentCancelled):
            tma.assign_trial(_Run((_Trial("T0_C", True, DIAGONAL),)), cancel)


if __name__ == "__main__":
    unittest.main()
