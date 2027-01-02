"""ABM-PLATE-H-01-F1: following modes along a path of plates on one Ritz basis (no Qt).

A mode is a one-dimensional subspace, a group of modes that cannot be told apart a larger one. Both are followed the same way: by the
smallest squared cosine of the principal angles between the subspaces of two neighbouring plates, in ONE constant mass metric for the
whole path. A frequency rank never serves as the identity of a mode. Where modes form a cluster of equal frequencies a single mode is
not defined, so its members are followed as a group, whether that happens at the start, on the way or at the end, and a cluster cut by
the solved window is not resolved at all."""

from __future__ import annotations

from typing import Callable, Optional, Sequence

import numpy as np
from scipy.linalg import cholesky
from scipy.optimize import linear_sum_assignment

from services import registered_ritz_estimation as rre

FOLLOWED, GROUP, AMBIGUOUS, LOST = "FOLLOWED", "CLOSE_GROUP", "AMBIGUOUS", "LOST"
STATUSES = (FOLLOWED, GROUP, AMBIGUOUS, LOST)
SMALLEST_STEP = 1.0 / 64.0  # of the path (numerical)
EXTRA_MODES = 4  # followed above the highest wanted rank, so that an exchange with a mode just above it is seen (numerical)
LARGEST_GROUP = 4  # modes that exchange shapes faster than the smallest step resolves (numerical)


class _Unit:
    """One followed subspace: its modes at the start, its modes now, its basis now and at the start."""

    def __init__(self, members: Sequence[int], basis: np.ndarray):
        self.members, self.columns, self.basis, self.first = tuple(members), tuple(members), basis, basis
        self.lowest, self.why, self.lost, self.open = 1.0, "", False, False


def _orthonormal(vectors: np.ndarray) -> np.ndarray:
    return np.linalg.qr(vectors)[0]


def _closeness(a: np.ndarray, b: np.ndarray) -> float:
    """The smallest squared cosine of the principal angles of two subspaces of one dimension; 0 for different dimensions."""
    if a.shape[1] != b.shape[1]:
        return 0.0
    return float(min(np.min(np.linalg.svd(a.T @ b, compute_uv=False)), 1.0)) ** 2


def _clusters(solution) -> tuple:
    """({mode: its cluster}, the modes of a cluster that the solved window cuts)."""
    found, cut = {}, set()
    count = solution.coefficients.shape[1]
    for cluster in solution.clusters:
        cluster = tuple(int(k) for k in cluster if int(k) < count)
        found.update(dict.fromkeys(cluster, cluster))
        if solution.window_cuts_cluster and count - 1 in cluster:
            cut.update(cluster)
    if solution.window_cuts_cluster and not cut:
        cut.add(count - 1)
    return found, cut


def _advance(units: list, solution, factor: np.ndarray, settle: bool, wanted: set) -> Optional[list]:
    """The units on the next plate as [(unit indexes, columns, basis, closeness, open)], or None when a shorter step is needed.
    ``settle``: no shorter step is left (or this is the end of the path), so modes that cannot be told apart become one group."""
    vectors = factor.T @ solution.coefficients
    vectors = vectors / np.linalg.norm(vectors, axis=0)
    clusters, cut = _clusters(solution)
    rows = [k for k, unit in enumerate(units) for _member in unit.members]
    weight = np.array([np.sum((unit.basis.T @ vectors) ** 2, axis=0) for unit in units])
    place, columns = linear_sum_assignment(-weight[rows])
    own = {k: [] for k in range(len(units))}
    for at, column in zip(place, columns):
        own[rows[at]].append(int(column))
    owner = {column: k for k, found in own.items() for column in found}
    parts = [{k} for k in range(len(units))]
    extra: dict = {}

    def part_of(k: int) -> set:
        return next(p for p in parts if k in p)

    def join(a: int, b: int) -> None:
        first, second = part_of(a), part_of(b)
        if first is not second:
            first |= second
            parts.remove(second)

    for cluster in set(clusters.values()):  # equal frequencies: only the whole cluster is defined
        inside = sorted({owner[c] for c in cluster if c in owner})
        for other in inside[1:]:
            join(inside[0], other)
        if inside and any(c not in owner for c in cluster):
            extra.setdefault(inside[0], set()).update(c for c in cluster if c not in owner)

    def described(part: set) -> tuple:
        modes = sorted(c for k in part for c in own[k])
        before = _orthonormal(np.column_stack([units[k].basis for k in sorted(part)]))
        now = _orthonormal(vectors[:, modes])
        loose = sorted({c for k in part for c in extra.get(k, ())})
        value = _closeness(before, now) if not loose else float(np.min(np.linalg.svd(before.T @ _orthonormal(
            vectors[:, sorted({*modes, *loose})]), compute_uv=False))) ** 2
        return modes, now, value, bool(loose or cut.intersection(modes))

    def relevant(part: set) -> bool:
        return any(wanted.intersection(units[k].members) and not units[k].lost for k in part)

    if not settle and any(relevant(p) and (len(p) > 1 or described(p)[2] < rre.TRACKING_MINIMUM_MAC) for p in parts):
        return None
    for _round in range(len(units)):  # modes that exchange their shapes between two neighbours become one group
        weak = next((p for p in parts if relevant(p) and described(p)[2] < rre.TRACKING_MINIMUM_MAC
                     and sum(len(units[k].members) for k in p) < LARGEST_GROUP), None)
        if weak is None:
            break
        energy = np.sum([weight[k] for k in weak], axis=0)
        outside = [(float(energy[c]), k) for k, found in own.items() if k not in weak for c in found]
        best = max(outside, default=(0.0, None))
        if best[0] <= (1.0 - rre.TRACKING_MINIMUM_MAC) / 2.0:
            break
        join(min(weak), best[1])
    return [(sorted(p), *described(p)) for p in parts]


def follow(solve: Callable, metric: np.ndarray, top: int, ranks: Optional[Sequence[int]] = None, first_step: float = 0.25) -> dict:
    """{"ranks": {rank at the start: link}, "solves"}. ``solve(t)``: the Ritz solution at the place t of the path, 0 to 1, every one
    on one basis; ``metric``: the constant mass matrix of the comparison; ``ranks``: the wanted ranks, all up to ``top`` by default.

    link: "status", "rank" (the mode at the end, only when FOLLOWED), "group" and "end_group" (the ranks of its group at both
    ends), "mac" (closeness of the two ends), "step_mac" (the lowest one of a step) and "why"."""
    wanted = {int(r) - 1 for r in (ranks if ranks is not None else range(1, top + 1))}
    start, solves = solve(0.0), 1
    factor = cholesky(np.asarray(metric, dtype=float), lower=True)
    vectors = factor.T @ start.coefficients
    clusters, cut = _clusters(start)
    tracked = min(top + EXTRA_MODES, vectors.shape[1])
    units, seen = [], set()
    for k in range(tracked):
        if k in seen:
            continue
        members = clusters.get(k, (k,))
        seen.update(members)
        units.append(_Unit(members, _orthonormal(vectors[:, list(members)])))
        units[-1].open = bool(cut.intersection(members))
    place, step = 0.0, float(first_step)
    while place < 1.0:
        step = min(step, 1.0 - place)
        at = place + step
        solution = solve(at)
        solves += 1
        found = _advance(units, solution, factor, step <= SMALLEST_STEP * (1.0 + 1e-9), wanted)
        if found is None and at >= 1.0 - 1e-12:  # a cluster AT the end stays one however short the step is
            last = _advance(units, solution, factor, True, wanted)
            if all(value >= rre.TRACKING_MINIMUM_MAC and (len(part) == 1 or any(set(modes) <= set(c) for c in _clusters(
                    solution)[0].values())) for part, modes, _basis, value, _open in last
                   if any(wanted.intersection(units[k].members) for k in part)):
                found = last
        if found is None:
            step *= 0.5
            continue
        following = []
        for part, modes, basis, value, open_ in found:
            old = [units[k] for k in part]
            unit = old[0] if len(old) == 1 else _Unit(sorted(m for u in old for m in u.members), basis)
            if len(old) > 1:
                unit.first = _orthonormal(np.column_stack([u.first for u in old]))
                unit.lowest = min(u.lowest for u in old)
                unit.lost, unit.open = any(u.lost for u in old), any(u.open for u in old)
                unit.why = f"not told apart at {at:.0%} of the way"
            unit.columns, unit.basis, unit.lowest = tuple(modes), basis, min(unit.lowest, value)
            unit.open = unit.open or open_
            if value < rre.TRACKING_MINIMUM_MAC and not unit.lost:
                unit.lost, unit.why = True, f"its shape was not found again at {at:.0%} of the way"
            following.append(unit)
        units, place = following, at
        step *= 2.0
    vectors = factor.T @ solution.coefficients
    vectors = vectors / np.linalg.norm(vectors, axis=0)
    links = {}
    for unit in units:
        ends = np.sum((unit.first.T @ vectors) ** 2, axis=0)
        alike = set(np.argsort(-ends)[:len(unit.columns)].tolist()) == set(unit.columns)
        status, why = ((LOST, unit.why) if unit.lost else
                       (AMBIGUOUS, "its group is cut by the solved window or has a member that is not followed") if unit.open else
                       (AMBIGUOUS, "at the end another mode resembles it more") if not alike else
                       (GROUP, unit.why or "equal frequencies") if len(unit.members) > 1 else (FOLLOWED, ""))
        for member in unit.members:
            if member in wanted:
                links[member + 1] = {
                    "status": status, "rank": int(unit.columns[0]) + 1 if status == FOLLOWED else None,
                    "group": [m + 1 for m in unit.members], "end_group": [] if status == LOST else [c + 1 for c in unit.columns],
                    "mac": _closeness(unit.first, unit.basis), "step_mac": unit.lowest, "why": why}
    return {"ranks": dict(sorted(links.items())), "solves": solves, "end": solution}


def match(first, second, metric: np.ndarray, ranks: Sequence[int]) -> dict:
    """The same links between two solutions that lie close together (a thickness profile refitted without one side)."""
    return follow(lambda t: first if t < 1.0 else second, metric, max(ranks), ranks, 1.0)["ranks"]


__all__ = ["AMBIGUOUS", "FOLLOWED", "GROUP", "LOST", "STATUSES", "follow", "match"]
