"""ABM-PLATE-H-01: the relative thickness shape of a rectangular plate (no Qt, no solver).

``h(x, y) = h_ref * s(X, Y)`` with ``X = 2x/a - 1`` and ``Y = 2y/b - 1`` measured from the corner (0, 0), x along the length a
and y along the width b; ``s`` is a polynomial in X and Y. The normalisation is ``mean(s^3) = 1`` over the plate, so
``h_ref`` is the cube root of the mean of h^3, and a bending stiffness written for ``h_ref`` is the AREA MEAN of D(x, y). It is
a defined mean, not an equivalent uniform plate: the frequencies are calculated with the field itself.

The shape is relative, so a uniform scaling of the thickness changes ``h_ref`` only. It carries no material axes: turning the
measurement grid changes ``s``, never the material.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Sequence, Tuple

import numpy as np

FIELD_ALGORITHM = "weighted-gauss-cholesky-qr/1"  # part of every cache key and identity of a variable-thickness model


def evaluate_terms(terms: Sequence[tuple], X, Y) -> np.ndarray:
    X, Y = np.broadcast_arrays(np.asarray(X, dtype=float), np.asarray(Y, dtype=float))
    total = np.zeros(X.shape)
    for i, j, value in terms:
        total = total + value * X ** i * Y ** j
    return total


def _stationary(coefficients: Sequence[float]) -> list:
    """The real stationary points inside (-1, 1) of a one-dimensional polynomial (lowest power first)."""
    roots = np.polynomial.polynomial.polyroots(np.polynomial.polynomial.polyder(np.asarray(coefficients, dtype=float)))
    return [float(r.real) for r in np.atleast_1d(roots) if abs(r.imag) < 1e-12 and -1.0 < r.real < 1.0]


def extrema(terms: Sequence[tuple]) -> tuple:
    """(lowest, highest) value over the closed plate. Exact for terms up to the second order: corners, the stationary
    points of the four edges and the one inside. Higher orders are refused, not sampled."""
    terms = [(int(i), int(j), float(v)) for i, j, v in terms]
    if any(i + j > 2 for i, j, _v in terms):
        raise ValueError("extrema are defined here for a thickness polynomial up to the second order")
    c = {(i, j): 0.0 for i in range(3) for j in range(3)}
    for i, j, v in terms:
        c[i, j] += v
    places = [(x, y) for x in (-1.0, 1.0) for y in (-1.0, 1.0)]
    for y in (-1.0, 1.0):
        places += [(x, y) for x in _stationary([c[0, 0] + c[0, 1] * y + c[0, 2] * y * y, c[1, 0] + c[1, 1] * y, c[2, 0]])]
    for x in (-1.0, 1.0):
        places += [(x, y) for y in _stationary([c[0, 0] + c[1, 0] * x + c[2, 0] * x * x, c[0, 1] + c[1, 1] * x, c[0, 2]])]
    matrix = np.array([[2.0 * c[2, 0], c[1, 1]], [c[1, 1], 2.0 * c[0, 2]]])
    if abs(np.linalg.det(matrix)) > 1e-300:
        x, y = np.linalg.solve(matrix, [-c[1, 0], -c[0, 1]])
        if abs(x) < 1.0 and abs(y) < 1.0:
            places.append((float(x), float(y)))
    values = [float(evaluate_terms(terms, x, y)) for x, y in places]
    return min(values), max(values)


def area_mean(terms: Sequence[tuple], power: int = 1) -> float:
    """The mean of h^power over the plate, by a Gauss rule that is exact for this polynomial."""
    order = max([i for i, _j, _v in terms] + [j for _i, j, _v in terms] + [0])
    nodes, weights = np.polynomial.legendre.leggauss(power * order // 2 + 1)
    return float(weights @ evaluate_terms(terms, nodes[:, None], nodes[None, :]) ** power @ weights) / 4.0


@dataclass(frozen=True)
class ThicknessShape:
    """``terms``: ((i, j, value), ...) of X^i Y^j, normalised. ``general``: a constant shape is solved by the weighted route
    as well, for checking that route against the uniform one; ordinarily a constant shape takes the uniform route."""

    terms: Tuple[Tuple[int, int, float], ...]
    general: bool = False

    def __post_init__(self) -> None:
        try:
            terms = tuple(sorted((int(i), int(j), float(v)) for i, j, v in self.terms))
        except (TypeError, ValueError):
            raise ValueError("the thickness terms must be (power of X, power of Y, value)") from None
        if not terms or len({(i, j) for i, j, _v in terms}) != len(terms) or any(
                i < 0 or j < 0 or not math.isfinite(v) for i, j, v in terms):
            raise ValueError("the thickness terms must be finite, with every pair of powers once")
        object.__setattr__(self, "terms", terms)
        object.__setattr__(self, "general", bool(self.general))
        if not extrema(terms)[0] > 0.0:
            raise ValueError("the thickness is not positive everywhere on the plate")
        if abs(area_mean(terms, 3) - 1.0) > 1e-9:
            raise ValueError("the thickness shape is not normalised to mean(s^3) = 1")

    @classmethod
    def from_field(cls, terms: Sequence[tuple], general: bool = False) -> tuple:
        """(h_ref in the unit of the terms, the shape) of an absolute thickness field."""
        if not extrema(terms)[0] > 0.0:
            raise ValueError("the thickness is not positive everywhere on the plate")
        reference = area_mean(terms, 3) ** (1.0 / 3.0)
        return reference, cls(tuple((i, j, v / reference) for i, j, v in terms), general)

    @property
    def is_constant(self) -> bool:
        return all(v == 0.0 for i, j, v in self.terms if i or j)

    @property
    def order(self) -> int:
        """The highest power of X or Y: what the quadrature has to integrate."""
        return max(max(i, j) for i, j, _v in self.terms)

    @property
    def mean(self) -> float:
        return area_mean(self.terms, 1)

    def values(self, X, Y) -> np.ndarray:
        return evaluate_terms(self.terms, X, Y)

    def exchanged(self) -> "ThicknessShape":
        """The same field with x and y exchanged (a model whose x axis is the plate width)."""
        return ThicknessShape(tuple((j, i, v) for i, j, v in self.terms), self.general)

    def identity(self) -> dict:
        return {"terms": [list(item) for item in self.terms], "algorithm": FIELD_ALGORITHM, "general": self.general}


def shape_from_document(document) -> "ThicknessShape | None":
    if document is None or isinstance(document, ThicknessShape):
        return document
    return ThicknessShape(tuple(tuple(item) for item in document["terms"]), bool(document.get("general", False)))


__all__ = ["FIELD_ALGORITHM", "ThicknessShape", "area_mean", "evaluate_terms", "extrema", "shape_from_document"]
