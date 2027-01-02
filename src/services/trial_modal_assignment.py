"""MODAL-AUTO-MATCH-01: exploratory one-to-one mode correspondence from a Trial MAC result.

For EVERY usable placement of a ``services.trial_point_mac.TrialRun`` this forms the one-to-one correspondence of the
experimental modes and the elastic FE modes that the project's comparator would form from that placement's interpolated
MAC and the frequencies. Nothing here is new science:

- the admissibility gates are the comparator's own (``quality_control``: |error| <= 15 %, MAC >= 0.50, and a
  frequency-only candidate within 10 % where a MAC is not available), applied before the assignment;
- the cost and the assignment are the comparator's (``reviewed_core``: 0.75 (1 - MAC) + 0.25 min(|error| / 20, 5), the
  admissible Hungarian assignment with the same cost of leaving a mode unmatched);
- the status words are the comparator's (``reviewed_core._status``); Excellent and Good are the sound ones, as on the
  Review page (``comparison_model.SOUND_STATUSES``);
- the close-mode groups are the comparator's (``quality_control._close_mode_groups``: 3 Hz or 3 %).

A row's verdict mirrors the comparator's verdict words (``comparison_model.mode_verdicts``) under an exploratory name:
a unique sound candidate, ambiguous (another admissible candidate, a weaker status, or no MAC), group level only (inside a
close-mode group), or unmatched. A mode may stay unmatched; nothing is forced.

No placement is chosen, ranked or preferred here: each usable placement keeps its own correspondence, and a record whose
FE mode differs between usable placements is marked placement-dependent. Which placement is physical is not known from
MAC or frequency agreement and is never decided by them. The result is EXPLORATORY: it is not a registration, not a
verified mode pair and not evidence for identification.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from types import SimpleNamespace
from typing import Optional, Sequence

import numpy as np

import quality_control as qc
from reviewed_core import _admissible_assignment, _status, frequency_error_percent

LABEL = "EXPLORATORY CORRESPONDENCE — UNCONFIRMED PLACEMENT, NOT A VERIFIED MODE PAIR"
MAC_WEIGHT, FREQUENCY_WEIGHT = 0.75, 0.25  # the comparator's default weights (quality_control)
MAXIMUM_FREQUENCY_ERROR_PERCENT = qc.MAX_ACCEPTED_FREQUENCY_ERROR_PERCENT
MINIMUM_MAC = qc.MIN_ACCEPTED_MAC
MAXIMUM_FREQUENCY_ONLY_ERROR_PERCENT = qc.MAX_FREQUENCY_ONLY_ERROR_PERCENT
SOUND_STATUSES = ("Excellent match", "Good match")
CANDIDATE = "TRIAL_CANDIDATE"
AMBIGUOUS = "TRIAL_AMBIGUOUS"
GROUP = "TRIAL_GROUP_LEVEL_ONLY"
UNMATCHED = "TRIAL_UNMATCHED"
VERDICT_TEXT = {
    CANDIDATE: "one admissible FE mode, assigned, sound status, outside every close-mode group",
    AMBIGUOUS: "another admissible candidate, a weaker status or no MAC: not a unique correspondence",
    GROUP: "inside a group of close modes: the individual mode is not identified",
    UNMATCHED: "no FE mode is assigned to this record",
}
SAME_EVERYWHERE = "SAME_IN_EVERY_USABLE_PLACEMENT"
PLACEMENT_DEPENDENT = "PLACEMENT_DEPENDENT"


class AssignmentUnavailable(ValueError):
    """The trial has no usable placement, or its data do not have the expected form."""


@dataclass(frozen=True)
class RowAssignment:
    experimental_mode: int
    experimental_hz: float
    fe_mode: Optional[int]  # None: unmatched
    fe_hz: Optional[float]
    error_percent: Optional[float]  # 100 (f_FE - f_EXP) / f_EXP
    mac: Optional[float]  # None where the MAC is not available
    status: str  # the comparator's status word, or "" when unmatched
    verdict: str
    reason: str
    admissible_fe: tuple  # every admissible FE mode of this record
    group: str  # the close-mode group text, or ""


@dataclass(frozen=True)
class PlacementAssignment:
    placement: str
    rows: tuple  # RowAssignment per experimental mode, in the trial's experimental order

    def row(self, experimental_mode: int) -> Optional[RowAssignment]:
        return next((row for row in self.rows if row.experimental_mode == int(experimental_mode)), None)

    @property
    def matched(self) -> int:
        return sum(row.fe_mode is not None for row in self.rows)

    def fe_of(self) -> dict:
        return {row.experimental_mode: row.fe_mode for row in self.rows}


@dataclass(frozen=True)
class TrialAssignments:
    label: str
    placements: tuple  # PlacementAssignment per usable placement, in the trial's predefined order (never ranked)
    rejected: tuple  # names of placements that are not usable
    agreement: dict  # experimental mode -> SAME_EVERYWHERE or PLACEMENT_DEPENDENT
    fe_close_groups: tuple
    experimental_close_groups: tuple
    gates: dict

    def placement(self, name: str) -> PlacementAssignment:
        return next(item for item in self.placements if item.placement == name)

    @property
    def names(self) -> tuple:
        return tuple(item.placement for item in self.placements)

    @property
    def distinct(self) -> int:
        """How many different correspondences the usable placements give."""
        return len({tuple(sorted(item.fe_of().items())) for item in self.placements})


def _groups(numbers: Sequence[int], frequencies: Sequence[float]) -> tuple:
    dataset = SimpleNamespace(modes=[SimpleNamespace(number=int(n), frequency_hz=float(f))
                                     for n, f in zip(numbers, frequencies)])
    return tuple(tuple(int(item["mode"]) for item in group) for group in qc._close_mode_groups(dataset))


def _group_text(fe_mode, experimental_mode, fe_groups, experimental_groups) -> str:
    parts = []
    for name, groups, mode in (("FE", fe_groups, fe_mode), ("EXP", experimental_groups, experimental_mode)):
        group = next((g for g in groups if mode is not None and int(mode) in g), None)
        if group is not None:
            parts.append(f"{name} {' / '.join(map(str, group))}")
    return "; ".join(parts)


def assign(mac: np.ndarray, experimental_numbers: Sequence[int], experimental_hz: Sequence[float],
           fe_numbers: Sequence[int], fe_hz: Sequence[float], fe_groups: tuple = None,
           experimental_groups: tuple = None, placement: str = "") -> PlacementAssignment:
    """The comparator's admissible one-to-one assignment for one MAC matrix (experimental x FE), worded per record."""
    mac = np.asarray(mac, dtype=float)
    if mac.shape != (len(experimental_numbers), len(fe_numbers)):
        raise AssignmentUnavailable(f"The MAC matrix {mac.shape} does not match {len(experimental_numbers)} experimental "
                                    f"and {len(fe_numbers)} FE modes.")
    if fe_groups is None:
        fe_groups = _groups(fe_numbers, fe_hz)
    if experimental_groups is None:
        experimental_groups = _groups(experimental_numbers, experimental_hz)
    signed = np.array([[frequency_error_percent(float(f), float(e)) for f in fe_hz] for e in experimental_hz], dtype=float)
    absolute = np.abs(signed)
    available = np.isfinite(mac)
    admissible = absolute <= MAXIMUM_FREQUENCY_ERROR_PERCENT
    admissible &= np.where(available, np.nan_to_num(mac, nan=0.0) >= MINIMUM_MAC,
                           absolute <= MAXIMUM_FREQUENCY_ONLY_ERROR_PERCENT)
    # the comparator's cost (reviewed_core._assign_for_geometry), on the comparator's orientation (FE rows)
    cost = MAC_WEIGHT * (1.0 - np.nan_to_num(mac, nan=0.0)) + FREQUENCY_WEIGHT * np.minimum(absolute / 20.0, 5.0)
    fe_rows, exp_columns, _ = _admissible_assignment(cost.T, admissible.T)
    chosen = {int(column): int(row) for row, column in zip(fe_rows, exp_columns)}
    rows = []
    for i, number in enumerate(experimental_numbers):
        options = tuple(int(fe_numbers[j]) for j in np.nonzero(admissible[i])[0])
        j = chosen.get(i)
        if j is None:
            group = _group_text(None, number, fe_groups, experimental_groups)
            if options:
                verdict = AMBIGUOUS
                reason = (f"admissible with {', '.join(f'FE {n}' for n in options)}, but the one-to-one assignment gave "
                          "that mode to another record")
            else:
                verdict, reason = UNMATCHED, "no FE mode passes the comparator's frequency and MAC limits"
            rows.append(RowAssignment(int(number), float(experimental_hz[i]), None, None, None, None, "", verdict, reason,
                                      options, group))
            continue
        value = float(mac[i, j]) if available[i, j] else None
        status = _status(value, float(signed[i, j]))
        rivals = [f"FE {n}" for n in options if n != int(fe_numbers[j])]
        rivals += [f"EXP {experimental_numbers[k]} for FE {fe_numbers[j]}" for k in np.nonzero(admissible[:, j])[0]
                   if k != i]
        group = _group_text(fe_numbers[j], number, fe_groups, experimental_groups)
        if rivals:
            verdict, reason = AMBIGUOUS, f"also admissible: {', '.join(rivals)}"
        elif value is None:
            verdict, reason = AMBIGUOUS, "assigned by frequency only: the MAC is not available"
        elif status not in SOUND_STATUSES:
            verdict, reason = AMBIGUOUS, f"the only admissible FE mode, but the comparator's status is {status}"
        elif group:
            verdict, reason = GROUP, f"inside the close-mode group {group}"
        else:
            verdict, reason = CANDIDATE, VERDICT_TEXT[CANDIDATE]
        rows.append(RowAssignment(int(number), float(experimental_hz[i]), int(fe_numbers[j]), float(fe_hz[j]),
                                  float(signed[i, j]), value, status, verdict, reason, options, group))
    return PlacementAssignment(placement, tuple(rows))


def assign_trial(run, cancel_event=None) -> TrialAssignments:
    """The correspondence of every usable placement of a Trial MAC result. Reads only; nothing is chosen."""
    usable = tuple(run.usable)
    if not usable:
        raise AssignmentUnavailable("The Trial MAC result has no usable placement, so no correspondence is formed.")
    fe_groups = _groups(run.fe_numbers, run.fe_frequencies)
    experimental_groups = _groups(run.experimental_numbers, run.experimental_frequencies)
    placements = []
    for trial in usable:
        if cancel_event is not None and cancel_event.is_set():
            raise AssignmentCancelled()
        placements.append(assign(trial.mac, run.experimental_numbers, run.experimental_frequencies, run.fe_numbers,
                                 run.fe_frequencies, fe_groups, experimental_groups, trial.name))
    agreement = {}
    for number in run.experimental_numbers:
        modes = {item.row(number).fe_mode for item in placements}
        agreement[int(number)] = SAME_EVERYWHERE if len(modes) == 1 else PLACEMENT_DEPENDENT
    gates = {"maximum_frequency_error_percent": MAXIMUM_FREQUENCY_ERROR_PERCENT, "minimum_mac": MINIMUM_MAC,
             "maximum_frequency_only_error_percent": MAXIMUM_FREQUENCY_ONLY_ERROR_PERCENT, "mac_weight": MAC_WEIGHT,
             "frequency_weight": FREQUENCY_WEIGHT, "close_mode_absolute_gap_hz": qc.CLOSE_MODE_ABSOLUTE_GAP_HZ,
             "close_mode_relative_gap": qc.CLOSE_MODE_RELATIVE_GAP}
    return TrialAssignments(LABEL, tuple(placements), tuple(t.name for t in run.trials if not t.usable), agreement,
                            fe_groups, experimental_groups, gates)


class AssignmentCancelled(RuntimeError):
    pass


def mac_text(value: Optional[float]) -> str:
    return "—" if value is None or not math.isfinite(value) else f"{value:.3f}"


__all__ = ["AMBIGUOUS", "AssignmentCancelled", "AssignmentUnavailable", "CANDIDATE", "GROUP", "LABEL",
           "PLACEMENT_DEPENDENT", "PlacementAssignment", "RowAssignment", "SAME_EVERYWHERE", "TrialAssignments", "UNMATCHED",
           "VERDICT_TEXT", "assign", "assign_trial", "mac_text"]
