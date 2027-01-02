"""MAC-MAPPING-02: four- and eight-node shell interpolation. Synthetic meshes only; no file, no Qt, no Abaqus."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services import element_interpolation as ei  # noqa: E402


def rect_mesh(nodes: int, nx: int = 3, ny: int = 2, hx: float = 2.0, hy: float = 1.5, x0: float = -1.0, y0: float = 0.5):
    """A structured mesh of nx x ny rectangles of 4 or 8 nodes in Abaqus order; returns (node_xy, elements)."""
    step = 1 if nodes == 4 else 2
    index, xy = {}, []
    for i in range(step * nx + 1):
        for j in range(step * ny + 1):
            if nodes == 8 and i % 2 and j % 2:
                continue
            index[(i, j)] = len(xy)
            xy.append((x0 + i * hx / step, y0 + j * hy / step))
    elements = []
    for i in range(nx):
        for j in range(ny):
            a, b = step * i, step * j
            corners = [index[(a, b)], index[(a + step, b)], index[(a + step, b + step)], index[(a, b + step)]]
            if nodes == 8:
                corners += [index[(a + 1, b)], index[(a + 2, b + 1)], index[(a + 1, b + 2)], index[(a, b + 1)]]
            elements.append(tuple(corners))
    return np.array(xy), elements


def affine(xy, matrix=((1.0, 0.4), (0.15, 0.9)), shift=(0.3, -0.2)):
    return np.asarray(xy) @ np.asarray(matrix).T + np.asarray(shift)


def interior_points(xy, count=40, seed=3):
    lo, hi = xy.min(axis=0), xy.max(axis=0)
    return lo + (hi - lo) * (0.02 + 0.96 * np.random.default_rng(seed).random((count, 2)))


class ShapeFunctionTests(unittest.TestCase):
    def test_partition_of_unity_and_the_kronecker_property(self):
        nodes8 = [(-1, -1), (1, -1), (1, 1), (-1, 1), (0, -1), (1, 0), (0, 1), (-1, 0)]
        for count in (4, 8):
            for k, (xi, eta) in enumerate(nodes8[:count]):
                n, _a, _b = ei.shape_functions(count, xi, eta)
                np.testing.assert_allclose(n, np.eye(count)[k], atol=1e-15)
            for xi, eta in ((0.3, -0.7), (-0.95, 0.1)):
                n, dxi, deta = ei.shape_functions(count, xi, eta)
                self.assertAlmostEqual(float(n.sum()), 1.0, places=14)
                self.assertAlmostEqual(float(dxi.sum()), 0.0, places=14)
                self.assertAlmostEqual(float(deta.sum()), 0.0, places=14)

    def test_the_derivatives_are_those_of_the_shape_functions(self):
        for count in (4, 8):
            xi, eta, h = 0.21, -0.43, 1e-6
            _n, dxi, deta = ei.shape_functions(count, xi, eta)
            fd_xi = (ei.shape_functions(count, xi + h, eta)[0] - ei.shape_functions(count, xi - h, eta)[0]) / (2 * h)
            fd_eta = (ei.shape_functions(count, xi, eta + h)[0] - ei.shape_functions(count, xi, eta - h)[0]) / (2 * h)
            np.testing.assert_allclose(dxi, fd_xi, atol=1e-9)
            np.testing.assert_allclose(deta, fd_eta, atol=1e-9)


class ExactFieldTests(unittest.TestCase):
    def check(self, xy, elements, fieldf, points=None):
        mesh = ei.QuadShellMesh(xy, elements)
        points = interior_points(xy) if points is None else points
        located = mesh.locate(points)
        self.assertTrue(all(item.status == ei.INSIDE for item in located))
        np.testing.assert_allclose(mesh.sample(fieldf(*xy.T), located), fieldf(*points.T), rtol=0, atol=1e-11)

    def test_four_nodes_reproduce_a_bilinear_field_on_rectangles(self):
        xy, elements = rect_mesh(4)
        self.check(xy, elements, lambda x, y: 0.7 - 1.3 * x + 2.1 * y + 0.9 * x * y)

    def test_four_nodes_reproduce_a_linear_field_on_distorted_quadrilaterals(self):
        xy, elements = rect_mesh(4)
        xy = xy + 0.18 * np.column_stack([np.sin(3.1 * xy[:, 1]), np.cos(2.3 * xy[:, 0])])
        lo, hi = xy.min(axis=0) + 0.4, xy.max(axis=0) - 0.4
        points = lo + (hi - lo) * np.random.default_rng(5).random((40, 2))
        self.check(xy, elements, lambda x, y: 0.2 + 3.0 * x - 1.7 * y, points)

    def test_eight_nodes_reproduce_the_serendipity_field_on_rectangles(self):
        xy, elements = rect_mesh(8)
        self.check(xy, elements, lambda x, y: (0.4 - x + 0.5 * y + 1.1 * x * x - 0.8 * x * y + 0.6 * y * y
                                              + 0.3 * x * x * y - 0.7 * x * y * y))

    def test_eight_nodes_reproduce_a_quadratic_field_on_parallelograms(self):
        xy, elements = rect_mesh(8)
        points = affine(interior_points(xy))  # inside the parallelogram mesh: the image of points inside the rectangles
        self.check(affine(xy), elements, lambda x, y: 1.0 + 0.5 * x - 2.0 * y + 0.9 * x * x - 0.4 * x * y + 1.3 * y * y,
                   points)

    def test_eight_nodes_reproduce_a_linear_field_on_straight_sided_distorted_elements(self):
        xy, elements = rect_mesh(8)
        corners = sorted({c for e in elements for c in e[:4]})
        moved = xy.copy()
        moved[corners] += 0.2 * np.column_stack([np.sin(2.9 * xy[corners, 1]), np.cos(1.7 * xy[corners, 0])])
        for e in elements:  # mid-side nodes at the middle of the straight sides
            for m, (a, b) in zip(e[4:], ((0, 1), (1, 2), (2, 3), (3, 0))):
                moved[m] = 0.5 * (moved[e[a]] + moved[e[b]])
        lo, hi = moved.min(axis=0) + 0.4, moved.max(axis=0) - 0.4
        points = lo + (hi - lo) * np.random.default_rng(9).random((40, 2))
        self.check(moved, elements, lambda x, y: -0.5 + 2.2 * x + 0.8 * y, points)

    def test_nodes_and_element_orientation_do_not_matter(self):
        xy, elements = rect_mesh(8)
        clockwise = [(e[0], e[3], e[2], e[1], e[7], e[6], e[5], e[4]) for e in elements]
        f = lambda x, y: 1 + x * y + y * y  # noqa: E731
        self.check(xy, clockwise, f, xy[:7] + 0.0)  # at nodes too

    def test_a_complex_field_of_several_columns(self):
        xy, elements = rect_mesh(8)
        mesh = ei.QuadShellMesh(xy, elements)
        points = interior_points(xy, 25)
        located = mesh.locate(points)
        x, y = xy.T
        field = np.column_stack([(1 + 2j) * x * x + (0.5 - 1j) * y, (0.3j) * x * y - 2.0 + 1j * y * y])
        out = mesh.sample(field, located)
        self.assertTrue(np.iscomplexobj(out))
        px, py = points.T
        np.testing.assert_allclose(out[:, 0], (1 + 2j) * px * px + (0.5 - 1j) * py, atol=1e-11)
        np.testing.assert_allclose(out[:, 1], 0.3j * px * py - 2.0 + 1j * py * py, atol=1e-11)
        np.testing.assert_allclose(out.real, mesh.sample(field.real, located), atol=1e-14)
        np.testing.assert_allclose(out.imag, mesh.sample(field.imag, located), atol=1e-14)


class EdgeAndCornerTests(unittest.TestCase):
    def setUp(self):
        self.xy, self.elements = rect_mesh(8, nx=2, ny=2, hx=2.0, hy=2.0, x0=0.0, y0=0.0)
        self.mesh = ei.QuadShellMesh(self.xy, self.elements, labels=[f"E{k}" for k in range(4)])

    def test_a_point_on_a_shared_edge_takes_the_first_element_and_only_the_edge_nodes(self):
        location = self.mesh.locate_one((2.0, 0.7))
        self.assertEqual((location.status, location.hits, location.element), (ei.INSIDE, 2, 0))
        on_edge = {k for k, (x, _y) in enumerate(self.xy) if abs(x - 2.0) < 1e-12 and self.xy[k, 1] <= 2.0}
        self.assertTrue(set(location.rows) <= on_edge)
        f = lambda x, y: 3 * x * x - y + x * y * y  # noqa: E731
        self.assertAlmostEqual(float(self.mesh.sample(f(*self.xy.T), [location])[0]), f(2.0, 0.7), places=12)

    def test_a_shared_corner_is_the_node_itself(self):
        location = self.mesh.locate_one((2.0, 2.0))
        self.assertEqual((location.status, location.hits, location.element), (ei.INSIDE, 4, 0))
        node = int(np.flatnonzero((np.abs(self.xy - 2.0) < 1e-12).all(axis=1))[0])
        self.assertEqual(location.rows, (node,))
        self.assertAlmostEqual(location.weights[0], 1.0, places=12)

    def test_the_tie_break_follows_the_order_keys_not_the_sequence(self):
        reversed_mesh = ei.QuadShellMesh(self.xy, self.elements[::-1], labels=["E3", "E2", "E1", "E0"],
                                         order=[3, 2, 1, 0])
        for point in ((2.0, 0.7), (2.0, 2.0), (1.0, 2.0)):
            a, b = self.mesh.locate_one(point), reversed_mesh.locate_one(point)
            self.assertEqual(self.mesh.labels[a.element], reversed_mesh.labels[b.element])
            self.assertEqual(a.rows, b.rows)

    def test_the_outer_boundary_is_inside_and_nothing_beyond_it(self):
        self.assertEqual(self.mesh.locate_one((0.0, 1.3)).status, ei.INSIDE)
        self.assertEqual(self.mesh.locate_one((4.0, 4.0)).status, ei.INSIDE)
        for point in ((-1e-6, 1.0), (4.0 + 1e-6, 2.0), (2.0, -0.01), (9.0, 9.0)):
            self.assertEqual(self.mesh.locate_one(point).status, ei.OUTSIDE, point)


class RefusalTests(unittest.TestCase):
    def test_a_point_outside_every_element_is_not_extrapolated(self):
        xy, elements = rect_mesh(4)
        mesh = ei.QuadShellMesh(xy, elements)
        located = mesh.locate([[100.0, 100.0], [0.0, 1.0]])
        self.assertEqual([item.status for item in located], [ei.OUTSIDE, ei.INSIDE])
        self.assertEqual(located[0].rows, ())
        with self.assertRaisesRegex(ei.MeshRefused, "outside: nothing is extrapolated"):
            mesh.sample(np.ones(len(xy)), located)

    def test_overlapping_elements_are_ambiguous(self):
        xy = np.array([(0, 0), (2, 0), (2, 2), (0, 2), (1, 1), (3, 1), (3, 3), (1, 3)], dtype=float)
        mesh = ei.QuadShellMesh(xy, [(0, 1, 2, 3), (4, 5, 6, 7)])
        self.assertEqual(mesh.locate_one((1.5, 1.5)).status, ei.AMBIGUOUS)
        self.assertEqual(mesh.locate_one((0.5, 0.5)).status, ei.INSIDE)

    def test_a_hanging_node_edge_is_ambiguous(self):
        xy = np.array([(0, 0), (1, 0), (1, 1), (0, 1), (2, 0), (2, 0.5), (1, 0.5), (2, 1)], dtype=float)
        mesh = ei.QuadShellMesh(xy, [(0, 1, 2, 3), (1, 4, 5, 6), (6, 5, 7, 2)])
        self.assertEqual(mesh.locate_one((1.0, 0.25)).status, ei.AMBIGUOUS)
        self.assertEqual(mesh.locate_one((1.0, 0.5)).status, ei.AMBIGUOUS)  # weights 1/2, 1/2 against 1 at the hanging node
        self.assertEqual(mesh.locate_one((1.5, 0.25)).status, ei.INSIDE)

    def test_invalid_elements_are_refused(self):
        square = np.array([(0, 0), (1, 0), (1, 1), (0, 1)], dtype=float)
        cases = {"bow tie": (square, [(0, 1, 3, 2)]), "repeated node": (square, [(0, 1, 2, 2)]),
                 "three nodes": (square, [(0, 1, 2)]), "missing node": (square, [(0, 1, 2, 9)]),
                 "no area": (np.array([(0, 0), (1, 0), (2, 0), (3, 0)], dtype=float), [(0, 1, 2, 3)])}
        for name, (xy, elements) in cases.items():
            with self.subTest(name), self.assertRaises(ei.MeshRefused):
                ei.QuadShellMesh(xy, elements)
        xy, elements = rect_mesh(8, nx=1, ny=1, hx=2.0, hy=2.0, x0=0.0, y0=0.0)
        bad = xy.copy()
        bad[elements[0][4]] = (0.3, 0.0)  # the mid-side node of side 1-2 moved past the quarter point: the Jacobian flips
        with self.assertRaisesRegex(ei.MeshRefused, "Jacobian"):
            ei.QuadShellMesh(bad, elements)
        with self.assertRaises(ei.MeshRefused):
            ei.QuadShellMesh(xy, [])
        with self.assertRaises(ei.MeshRefused):
            ei.QuadShellMesh(np.array([[0.0, np.nan]] * 4), [(0, 1, 2, 3)])

    def test_the_inputs_are_not_changed(self):
        xy, elements = rect_mesh(8)
        before = xy.copy()
        field = np.arange(len(xy), dtype=float)
        mesh = ei.QuadShellMesh(xy, elements)
        mesh.sample(field, mesh.locate(interior_points(xy, 5)))
        np.testing.assert_array_equal(xy, before)
        np.testing.assert_array_equal(field, np.arange(len(xy), dtype=float))


REFERENCE8 = np.array([(-1, -1), (1, -1), (1, 1), (-1, 1), (0, -1), (1, 0), (0, 1), (-1, 0)], dtype=float)
SIZES = (1.0, 3.0, 5.0)  # mm
OFFSETS = (0.0, 268.0, 400.0, 600.0, 1000.0)  # mm, along both axes


def skewed_element(nodes: int, size: float):
    """One parallelogram of ``size`` about the origin, 4 or 8 nodes in Abaqus order (mid-side nodes at mid-sides)."""
    return 0.5 * size * REFERENCE8[:nodes] @ np.array([[1.0, 0.3], [0.1, 0.9]]).T


class TranslationInvarianceTests(unittest.TestCase):
    """MAC-MAPPING-04-F1: a small element far from the origin is located as well as the same element at the origin.

    Before the fix the inverse map worked in global coordinates; its step could not fall below the round-off of the
    coordinates and a point inside a 1 mm element at 268 mm raised 'did not converge'."""

    def test_points_of_known_natural_coordinates_in_small_far_elements(self):
        natural = np.random.default_rng(0).uniform(-0.98, 0.98, (300, 2))
        slope = np.array([0.7, -1.1])
        for nodes in (4, 8):
            for size in SIZES:
                local = skewed_element(nodes, size)
                field = local @ slope + 2.0  # affine in the element: reproduced exactly by both element kinds
                for offset in OFFSETS:
                    with self.subTest(nodes=nodes, size=size, offset=offset):
                        mesh = ei.QuadShellMesh(local + offset, [tuple(range(nodes))])
                        points = np.array([ei.shape_functions(nodes, xi, eta)[0] @ local for xi, eta in natural])
                        located = mesh.locate(points + offset)  # raised MeshRefused before the fix
                        self.assertTrue(all(item.status == ei.INSIDE for item in located))
                        got = np.array([(item.xi, item.eta) for item in located])
                        # the only error left is the round-off of the point's global coordinates themselves
                        allowance = 1e-12 * max(1.0, offset / size)
                        np.testing.assert_allclose(got, natural, rtol=0, atol=allowance)
                        np.testing.assert_allclose(mesh.sample(field, located), points @ slope + 2.0, rtol=0,
                                                   atol=1e-12 * max(1.0, offset))

    def test_a_translated_mesh_gives_the_same_locations(self):
        for nodes in (4, 8):
            for size in SIZES:
                xy, elements = rect_mesh(nodes, nx=3, ny=2, hx=size, hy=0.8 * size, x0=0.0, y0=0.0)
                xy = affine(xy, shift=(0.0, 0.0))
                points = interior_points(xy, 80)
                base = ei.QuadShellMesh(xy, elements).locate(points)
                inside = [k for k, item in enumerate(base) if item.status == ei.INSIDE]
                self.assertGreater(len(inside), 30)
                points, base = points[inside], [base[k] for k in inside]
                field = 0.4 - 0.9 * xy[:, 0] + 1.7 * xy[:, 1]
                for offset in OFFSETS[1:]:
                    with self.subTest(nodes=nodes, size=size, offset=offset):
                        mesh = ei.QuadShellMesh(xy + offset, elements)
                        moved = mesh.locate(points + offset)
                        for a, b in zip(base, moved):
                            self.assertEqual((a.status, a.element, a.rows), (b.status, b.element, b.rows))
                            self.assertAlmostEqual(a.xi, b.xi, delta=1e-12 * offset / size)
                            self.assertAlmostEqual(a.eta, b.eta, delta=1e-12 * offset / size)
                            np.testing.assert_allclose(b.weights, a.weights, rtol=0, atol=1e-12 * offset / size)
                        np.testing.assert_allclose(mesh.sample(field, moved), ei.QuadShellMesh(xy, elements).sample(
                            field, base), rtol=0, atol=1e-11 * offset)

    def test_shared_edges_and_corners_far_from_the_origin(self):
        offset = 600.0
        xy, elements = rect_mesh(8, nx=2, ny=2, hx=1.0, hy=1.0, x0=offset, y0=offset)
        mesh = ei.QuadShellMesh(xy, elements)
        edge = mesh.locate_one((offset + 1.0, offset + 0.3))
        self.assertEqual((edge.status, edge.element, edge.hits), (ei.INSIDE, 0, 2))
        self.assertEqual(len(edge.rows), 3)  # the three nodes of the shared side only
        self.assertAlmostEqual(sum(edge.weights), 1.0, places=12)
        corner = mesh.locate_one((offset + 1.0, offset + 1.0))
        self.assertEqual((corner.status, corner.hits, len(corner.rows)), (ei.INSIDE, 4, 1))
        self.assertAlmostEqual(corner.weights[0], 1.0, places=12)

    def test_refusals_are_unchanged_far_from_the_origin(self):
        offset = 600.0
        xy, elements = rect_mesh(4, hx=1.0, hy=1.0, x0=offset, y0=offset)
        mesh = ei.QuadShellMesh(xy, elements)
        self.assertEqual(mesh.locate_one((offset - 1e-3, offset + 0.5)).status, ei.OUTSIDE)
        self.assertEqual(mesh.locate_one((offset + 9.0, offset + 9.0)).status, ei.OUTSIDE)
        overlap = np.array([(0, 0), (2, 0), (2, 2), (0, 2), (1, 1), (3, 1), (3, 3), (1, 3)], dtype=float) + offset
        self.assertEqual(ei.QuadShellMesh(overlap, [(0, 1, 2, 3), (4, 5, 6, 7)]).locate_one(
            (offset + 1.5, offset + 1.5)).status, ei.AMBIGUOUS)
        hanging = np.array([(0, 0), (1, 0), (1, 1), (0, 1), (2, 0), (2, 0.5), (1, 0.5), (2, 1)], dtype=float) + offset
        self.assertEqual(ei.QuadShellMesh(hanging, [(0, 1, 2, 3), (1, 4, 5, 6), (6, 5, 7, 2)]).locate_one(
            (offset + 1.0, offset + 0.25)).status, ei.AMBIGUOUS)
        square = np.array([(0, 0), (1, 0), (1, 1), (0, 1)], dtype=float) + offset
        for name, element in {"bow tie": (0, 1, 3, 2), "repeated node": (0, 1, 2, 2)}.items():
            with self.subTest(name), self.assertRaises(ei.MeshRefused):
                ei.QuadShellMesh(square, [element])
        xy8, elements8 = rect_mesh(8, nx=1, ny=1, hx=1.0, hy=1.0, x0=offset, y0=offset)
        bad = xy8.copy()
        bad[elements8[0][4]] = (offset + 0.15, offset)  # mid-side node past the quarter point: the Jacobian flips
        with self.assertRaisesRegex(ei.MeshRefused, "Jacobian"):
            ei.QuadShellMesh(bad, elements8)

    def test_a_genuine_non_convergence_is_still_reported(self):
        offset = 600.0
        local = skewed_element(8, 1.0)
        local[4] += (0.0, -0.1)  # a curved side: Newton needs several steps
        mesh = ei.QuadShellMesh(local + offset, [tuple(range(8))])
        point = ei.shape_functions(8, 0.6, -0.7)[0] @ local + offset
        self.assertEqual(mesh.locate_one(point).status, ei.INSIDE)
        with mock.patch.object(ei, "NEWTON_STEPS", 1), self.assertRaisesRegex(ei.MeshRefused, "did not converge"):
            mesh.locate_one(point)


class SourceGuards(unittest.TestCase):
    def test_the_service_reads_no_file_and_starts_nothing(self):
        text = (ROOT / "src" / "services" / "element_interpolation.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "open(", "install_", "import research", "from research", "modal_assurance"):
            self.assertNotIn(forbidden, text, forbidden)


if __name__ == "__main__":
    unittest.main()
