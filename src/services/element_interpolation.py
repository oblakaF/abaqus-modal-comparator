"""MAC-MAPPING-02: interpolation of a nodal field at points of a planar four- or eight-node quadrilateral shell mesh.

A numerical service. It reads arrays it is given, opens no file and starts no process. It knows nothing about
experiments, registrations or MAC.

Elements (Abaqus node order):

  4 nodes  S4, S4R     corners 1-4 counter-clockwise or clockwise; bilinear isoparametric shape functions (the
                       approach of ``research/m11_r65/cmac_research.BilinearQuadMesh``, rewritten here; the research
                       code is not imported and not changed)
  8 nodes  S8R, S8R5   corners 1-4, then mid-side nodes 5 (1-2), 6 (2-3), 7 (3-4), 8 (4-1); quadratic serendipity
                       shape functions

A point is located by the inverse isoparametric map (Newton). A point that lies in no element is OUTSIDE: nothing is
extrapolated. A point inside the closure of several elements is accepted only when it is on the boundary of each of them
and every one of them gives the same nodal weights (a conforming shared edge or corner); the element of smallest label
is then recorded, which changes no value. Any other multiple hit is AMBIGUOUS (overlapping or non-conforming elements)
and is not interpolated. An element whose Jacobian changes sign or nearly vanishes is refused when the mesh is built.

Tolerances are numerical round-off only (documented below); none is a scientific acceptance threshold.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence

import numpy as np
from scipy.spatial import cKDTree

PARAMETRIC_ROUNDOFF = 1.0e-9  # |xi|, |eta| <= 1 + this is inside; >= 1 - this is on the element boundary
WEIGHT_ROUNDOFF = 1.0e-9  # two nodal weights closer than this are equal; a smaller weight is zero
JACOBIAN_ROUNDOFF = 1.0e-9  # a Jacobian below this fraction of the element's box area is degenerate
NEWTON_STEPS = 50
NEWTON_STEP_ROUNDOFF = 1.0e-13  # in parametric units
_FAR = 1.5  # a non-converging inverse map whose last iterate is beyond this is a point outside the element

INSIDE, OUTSIDE, AMBIGUOUS = "inside", "outside", "ambiguous"

_CORNERS = np.array([(-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0)])
_MIDSIDES = np.array([(0.0, -1.0), (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0)])
_GAUSS3 = (-np.sqrt(0.6), 0.0, np.sqrt(0.6))


class MeshRefused(ValueError):
    """The mesh is not one this interpolation is defined for; the text says why."""


def shape_functions(nodes: int, xi: float, eta: float) -> tuple:
    """(N, dN/dxi, dN/deta) of a 4-node bilinear or an 8-node serendipity quadrilateral."""
    if nodes == 4:
        a, b = _CORNERS[:, 0], _CORNERS[:, 1]
        n = 0.25 * (1 + a * xi) * (1 + b * eta)
        return n, 0.25 * a * (1 + b * eta), 0.25 * b * (1 + a * xi)
    if nodes != 8:
        raise MeshRefused(f"An element of {nodes} nodes is not a four- or eight-node quadrilateral.")
    a, b = _CORNERS[:, 0], _CORNERS[:, 1]
    n_c = 0.25 * (1 + a * xi) * (1 + b * eta) * (a * xi + b * eta - 1)
    dxi_c = 0.25 * a * (1 + b * eta) * (2 * a * xi + b * eta)
    deta_c = 0.25 * b * (1 + a * xi) * (a * xi + 2 * b * eta)
    n_m, dxi_m, deta_m = np.empty(4), np.empty(4), np.empty(4)
    for k, (p, q) in enumerate(_MIDSIDES):
        if p == 0.0:  # nodes 5 and 7: xi varies along the side
            n_m[k] = 0.5 * (1 - xi * xi) * (1 + q * eta)
            dxi_m[k] = -xi * (1 + q * eta)
            deta_m[k] = 0.5 * q * (1 - xi * xi)
        else:  # nodes 6 and 8
            n_m[k] = 0.5 * (1 + p * xi) * (1 - eta * eta)
            dxi_m[k] = 0.5 * p * (1 - eta * eta)
            deta_m[k] = -eta * (1 + p * xi)
    return np.concatenate([n_c, n_m]), np.concatenate([dxi_c, dxi_m]), np.concatenate([deta_c, deta_m])


@dataclass(frozen=True)
class Location:
    """Where one point is. ``rows`` and ``weights`` are empty unless the point is INSIDE."""
    status: str  # INSIDE, OUTSIDE or AMBIGUOUS
    element: int = -1  # index into the mesh's elements; -1 unless INSIDE
    xi: float = float("nan")
    eta: float = float("nan")
    rows: tuple = ()  # node rows with a non-zero weight
    weights: tuple = ()
    hits: int = 0  # elements whose closure holds the point


class QuadShellMesh:
    """A planar mesh of 4- and 8-node quadrilaterals over the node coordinates ``node_xy`` (rows x 2).

    ``elements`` is a sequence of node-row tuples of length 4 or 8 in Abaqus order; ``labels`` names each element in the
    caller's terms (for records only). Ties are broken by ``order`` (default: position in the sequence)."""

    def __init__(self, node_xy, elements: Sequence[Sequence[int]], labels: Optional[Sequence[str]] = None,
                 order: Optional[Sequence] = None) -> None:
        self.xy = np.asarray(node_xy, dtype=float)
        if self.xy.ndim != 2 or self.xy.shape[1] != 2 or not np.isfinite(self.xy).all():
            raise MeshRefused("The node coordinates are not finite in-plane pairs.")
        self.elements = tuple(tuple(int(v) for v in element) for element in elements)
        if not self.elements:
            raise MeshRefused("The mesh has no element.")
        self.labels = tuple(str(v) for v in labels) if labels is not None else tuple(str(k) for k in range(len(self.elements)))
        self.order = tuple(order) if order is not None else tuple(range(len(self.elements)))
        if len(self.labels) != len(self.elements) or len(self.order) != len(self.elements):
            raise MeshRefused("Every element needs one label and one order key.")
        for label, element in zip(self.labels, self.elements):
            if len(element) not in (4, 8):
                raise MeshRefused(f"Element {label} has {len(element)} nodes, not 4 or 8.")
            if min(element) < 0 or max(element) >= len(self.xy):
                raise MeshRefused(f"Element {label} names a node that is not in the mesh.")
            if len(set(element)) != len(element):
                raise MeshRefused(f"Element {label} repeats a node (a collapsed element is not supported).")
        self._check_jacobians()
        boxes = [self.xy[list(element)] for element in self.elements]
        self.lo = np.array([b.min(axis=0) for b in boxes])
        self.hi = np.array([b.max(axis=0) for b in boxes])
        centres = (self.lo + self.hi) / 2.0
        self.radius = float(np.max(np.hypot(*(self.hi - self.lo).T)) / 2.0)
        self.span = float(np.max(self.xy.max(axis=0) - self.xy.min(axis=0)))
        self._tree = cKDTree(centres)

    def _check_jacobians(self) -> None:
        """Every element's Jacobian keeps one sign, clear of zero, at the 3 x 3 Gauss points, corners and mid-sides."""
        samples = [(x, y) for x in _GAUSS3 for y in _GAUSS3] + [tuple(v) for v in _CORNERS] + [tuple(v) for v in _MIDSIDES]
        for count in (4, 8):
            which = [k for k, element in enumerate(self.elements) if len(element) == count]
            if not which:
                continue
            c = self.xy[np.array([self.elements[k] for k in which])]  # elements x nodes x 2
            dxi = np.array([shape_functions(count, xi, eta)[1] for xi, eta in samples])  # samples x nodes
            deta = np.array([shape_functions(count, xi, eta)[2] for xi, eta in samples])
            x_xi, y_xi = np.einsum("sn,en->es", dxi, c[:, :, 0]), np.einsum("sn,en->es", dxi, c[:, :, 1])
            x_eta, y_eta = np.einsum("sn,en->es", deta, c[:, :, 0]), np.einsum("sn,en->es", deta, c[:, :, 1])
            dets = x_xi * y_eta - x_eta * y_xi  # elements x samples
            size = c.max(axis=1) - c.min(axis=1)
            area = size[:, 0] * size[:, 1]
            floor = (JACOBIAN_ROUNDOFF * area)[:, None]
            good = (area > 0.0) & ((dets > floor).all(axis=1) | (dets < -floor).all(axis=1))
            if not good.all():
                label = self.labels[which[int(np.flatnonzero(~good)[0])]]
                raise MeshRefused(f"Element {label} is invalid: its Jacobian changes sign or vanishes (distorted, "
                                  "degenerate or wrongly ordered nodes).")

    def _inverse(self, e: int, p: np.ndarray) -> Optional[tuple]:
        element = self.elements[e]
        # MAC-MAPPING-04-F1: solve in coordinates relative to the element's first node. The map is translation-invariant
        # (the shape functions sum to one), so the solution is the same, but the residual no longer carries the
        # round-off of large global coordinates, which kept the step of a small element far from the origin above
        # NEWTON_STEP_ROUNDOFF and raised 'did not converge' for points inside it.
        c = self.xy[list(element)]
        origin = c[0].copy()
        c, q = c - origin, p - origin
        xi = eta = 0.0
        for _ in range(NEWTON_STEPS):
            n, dxi, deta = shape_functions(len(element), xi, eta)
            jac = np.column_stack([dxi @ c, deta @ c])
            try:
                step = np.linalg.solve(jac, n @ c - q)
            except np.linalg.LinAlgError:
                return None
            xi, eta = xi - float(step[0]), eta - float(step[1])
            if not (np.isfinite(xi) and np.isfinite(eta)) or max(abs(xi), abs(eta)) > 10.0:
                return None
            if float(np.hypot(*step)) < NEWTON_STEP_ROUNDOFF:
                return xi, eta
        if max(abs(xi), abs(eta)) > _FAR:
            return None
        raise MeshRefused(f"The inverse map of element {self.labels[e]} did not converge at {p.tolist()}.")

    def _weights(self, e: int, xi: float, eta: float) -> dict:
        element = self.elements[e]
        n, _a, _b = shape_functions(len(element), xi, eta)
        return {row: float(w) for row, w in zip(element, n) if abs(w) > WEIGHT_ROUNDOFF}

    def locate_one(self, point) -> Location:
        p = np.asarray(point, dtype=float)
        slack = self.span * PARAMETRIC_ROUNDOFF
        candidates = self._tree.query_ball_point(p, self.radius * (1.0 + 1.0e-9) + slack)
        hits = []
        for e in candidates:
            if (p < self.lo[e] - slack).any() or (p > self.hi[e] + slack).any():
                continue
            found = self._inverse(int(e), p)
            if found is None:
                continue
            xi, eta = found
            if max(abs(xi), abs(eta)) <= 1.0 + PARAMETRIC_ROUNDOFF:
                hits.append((self.order[e], int(e), xi, eta))
        if not hits:
            return Location(OUTSIDE)
        hits.sort()
        weights = [self._weights(e, xi, eta) for _o, e, xi, eta in hits]
        if len(hits) > 1:
            boundary = all(max(abs(xi), abs(eta)) >= 1.0 - PARAMETRIC_ROUNDOFF for _o, _e, xi, eta in hits)
            same = all(set(w) == set(weights[0]) and all(abs(w[r] - weights[0][r]) <= WEIGHT_ROUNDOFF for r in w)
                       for w in weights[1:])
            if not (boundary and same):
                return Location(AMBIGUOUS, hits=len(hits))
        _o, e, xi, eta = hits[0]
        rows = tuple(sorted(weights[0]))
        return Location(INSIDE, e, xi, eta, rows, tuple(weights[0][r] for r in rows), len(hits))

    def locate(self, points) -> tuple:
        return tuple(self.locate_one(p) for p in np.asarray(points, dtype=float).reshape(-1, 2))

    @staticmethod
    def sample(field, locations: Sequence[Location]) -> np.ndarray:
        """The field (node rows x columns, real or complex) at located points; refuses a point that is not INSIDE."""
        f = np.asarray(field)
        out = np.empty((len(locations),) + f.shape[1:], dtype=np.result_type(f.dtype, float))
        for k, location in enumerate(locations):
            if location.status != INSIDE:
                raise MeshRefused(f"Point {k} is {location.status}: nothing is extrapolated.")
            out[k] = np.tensordot(np.asarray(location.weights), f[list(location.rows)], axes=1)
        return out


__all__ = ["AMBIGUOUS", "INSIDE", "JACOBIAN_ROUNDOFF", "Location", "MeshRefused", "NEWTON_STEPS", "OUTSIDE",
           "PARAMETRIC_ROUNDOFF", "QuadShellMesh", "WEIGHT_ROUNDOFF", "shape_functions"]
