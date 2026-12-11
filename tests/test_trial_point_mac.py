"""ABM-PLATE-POINT-MAC-GUI-1: the exploratory trial service. Synthetic plates only; no file, no Qt, no Abaqus."""

from __future__ import annotations

from pathlib import Path
import sys
import threading
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from modal_core import ModeShape  # noqa: E402
from services import trial_point_mac as tp  # noqa: E402
from services import fe_surface_mesh as fsm  # noqa: E402
from test_fe_surface_mesh import ROTATIONS, solid_package, solid_plate_inp, top_face  # noqa: E402

LX, LY, THICK, MESH = 60.0, 48.0, 1.0, 3.0  # FE plate, millimetres; no measured point falls midway between two nodes
GRID, PITCH, THETA = 5, 0.008, 30.0  # measured grid: 5 x 5, metres, turned in the scan plane
ORDERS = ((2, 0), (0, 2), (1, 1), (2, 1), (1, 2), (3, 0), (0, 3), (2, 2), (3, 1), (1, 3), (4, 0), (0, 4), (3, 2), (2, 3),
          (4, 1), (1, 4), (3, 3), (4, 2), (2, 4))
FACTOR = 0.8 + 0.6j


def fe_nodes():
    """(label, x, y, z): a structured mesh on the faces z = 0 and z = THICK."""
    nodes, label = [], 1
    for z in (0.0, THICK):
        for i in range(int(LX / MESH) + 1):
            for j in range(int(LY / MESH) + 1):
                nodes.append((label, MESH * i, MESH * j, z))
                label += 1
    return nodes


def field(k: int, x, y, parity: bool = True):
    """Out-of-plane shape k at FE (x, y): of definite parity about the plate centre, or of none."""
    p, q = ORDERS[k]
    value = np.cos(p * np.pi * np.asarray(x) / LX) * np.cos(q * np.pi * np.asarray(y) / LY)
    return value if parity else value + 0.5 * np.sin(0.7 * np.asarray(x) / LX + 0.3 * k) * np.cos(1.3 * np.asarray(y) / LY)


def grid_ab():
    """The grid's own coordinates (a, b) in millimetres, centred, in the order of the points."""
    half = (GRID - 1) / 2.0
    return np.array([((i - half) * PITCH * 1000.0, (j - half) * PITCH * 1000.0) for i in range(GRID) for j in range(GRID)])


def experimental_nodes():
    """(label, x, y, z) in metres: the grid turned by THETA and moved anywhere in the scan frame."""
    c, s = np.cos(np.radians(THETA)), np.sin(np.radians(THETA))
    ab = grid_ab() / 1000.0
    return [(100 + n, 0.4 + c * a - s * b, -0.2 + s * a + c * b, -1.15) for n, (a, b) in enumerate(ab)]


def truth_xy(name: str = "T1"):
    """Where the points are on the plate under one centred placement, written out by hand."""
    a, b = grid_ab().T
    x, y = {"T0": (a, b), "T1": (-b, a), "T2": (-a, -b), "T3": (b, -a),
            "B0": (a, -b), "B1": (b, a), "B2": (-a, b), "B3": (-b, -a)}[name]
    return LX / 2.0 + x, LY / 2.0 + y


def fe_modes(count: int = 14, parity: bool = True):
    nodes = fe_nodes()
    ids = [n[0] for n in nodes]
    xyz = np.array([n[1:] for n in nodes])
    modes = []
    for k in range(count):
        vectors = np.zeros((len(nodes), 3))
        vectors[:, 2] = field(k, xyz[:, 0], xyz[:, 1], parity)
        modes.append(ModeShape(7 + k, 20.0 * (k + 1), ids, xyz, vectors))
    return modes


def experimental_shapes(count: int = 4, truth: str = "T1", parity: bool = True):
    x, y = truth_xy(truth)
    return [FACTOR * field(k, x, y, parity) for k in range(count)]


def experimental_modes(count: int = 4, truth: str = "T1", parity: bool = True, nodes=None):
    nodes = nodes or experimental_nodes()
    ids = [n[0] for n in nodes]
    xyz = np.array([n[1:] for n in nodes])
    modes = []
    for k, shape in enumerate(experimental_shapes(count, truth, parity)):
        vectors = np.zeros((len(nodes), 3), dtype=complex)
        vectors[:, 2] = shape[:len(nodes)]
        modes.append(ModeShape(k + 1, 21.0 * (k + 1), ids, xyz, vectors))
    return modes


class HypothesisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fe, cls.experimental = fe_modes(), experimental_modes()
        cls.run_ = tp.run_trials(cls.fe, cls.experimental)

    def test_the_forty_fixed_hypotheses_in_their_fixed_order(self):
        names = [f"{face}{turn}_{shift}" for face in "TB" for turn in range(4) for shift in ("C", "X+5", "X-5", "Y+5", "Y-5")]
        self.assertEqual([t.name for t in self.run_.trials], names)
        self.assertEqual(self.run_.label, "EXPLORATORY MAC — UNCONFIRMED GEOMETRIC MAPPING")

    def test_every_transform_is_a_proper_rotation_and_no_point_is_dropped(self):
        for trial in self.run_.trials:
            self.assertAlmostEqual(trial.determinant, 1.0, places=12)
            self.assertTrue(trial.usable, trial.rejected_because)
            self.assertEqual((trial.points, trial.valid_points, trial.unique_nodes, len(trial.node_ids)), (25, 25, 25, 25))
            self.assertEqual(trial.mac.shape, (4, 14))
            self.assertLessEqual(trial.max_distance, self.run_.half_mesh_diagonal * (1 + 1e-6))
        self.assertEqual(self.run_.point_ids, tuple(str(n[0]) for n in experimental_nodes()))

    def test_each_centred_placement_is_where_it_is_said_to_be(self):
        for name in ("T0", "T1", "T2", "T3", "B0", "B1", "B2", "B3"):
            x, y = truth_xy(name)
            placed = self.run_.trial(f"{name}_C").placed
            np.testing.assert_allclose(placed, np.column_stack([x, y]), atol=1e-9, err_msg=name)

    def test_a_shift_moves_the_centred_placement_by_five_fe_units(self):
        centred = self.run_.trial("B3_C").placed
        for shift, move in (("X+5", (5, 0)), ("X-5", (-5, 0)), ("Y+5", (0, 5)), ("Y-5", (0, -5))):
            np.testing.assert_allclose(self.run_.trial(f"B3_{shift}").placed, centred + np.array(move), atol=1e-12)

    def test_each_point_takes_the_nearest_node_of_the_assumed_face(self):
        nodes = np.array([n[1:] for n in fe_nodes()])
        labels = [str(n[0]) for n in fe_nodes()]
        for name, z in (("T1_C", THICK), ("B2_X+5", 0.0)):
            trial = self.run_.trial(name)
            face = np.where(nodes[:, 2] == z)[0]
            for point, node in zip(trial.placed, trial.node_ids):
                nearest = face[np.argmin(np.hypot(*(nodes[face, :2] - point).T))]
                self.assertEqual(node, labels[nearest])

    def test_the_mac_is_the_complex_mac_of_measured_z_against_fe_u3_at_the_mapped_nodes(self):
        trial = self.run_.trial("T1_C")
        labels = [str(n[0]) for n in fe_nodes()]
        rows = [labels.index(node) for node in trial.node_ids]
        for i, measured in enumerate(self.experimental):
            e = np.asarray(measured.vectors)[:, 2]
            for j, mode in enumerate(self.fe):
                f = np.asarray(mode.vectors)[rows, 2]
                direct = abs(np.vdot(f, e)) ** 2 / (np.vdot(f, f).real * np.vdot(e, e).real)
                self.assertAlmostEqual(trial.mac[i, j], direct, places=12)
        self.assertTrue(np.iscomplexobj(self.run_.experimental_z))
        for k in range(4):  # the shapes were made at this placement: nearest-node error only
            self.assertGreater(trial.mac[k, k], 0.9)

    def test_the_lower_face_takes_fe_displacement_along_scan_z(self):
        labels = [str(n[0]) for n in fe_nodes()]
        trial = self.run_.trial("B0_C")
        rows = [labels.index(node) for node in trial.node_ids]
        np.testing.assert_array_equal(trial.fe_at[:, 0], -np.asarray(self.fe[0].vectors)[rows, 2])

    def test_equal_matrices_are_grouped_in_the_fixed_order_and_nothing_is_ranked(self):
        self.assertEqual(self.run_.families, (("T0_C", "T2_C", "B0_C", "B2_C"), ("T1_C", "T3_C", "B1_C", "B3_C")))
        first, second = (self.run_.trial(f[0]).mac for f in self.run_.families)
        self.assertGreater(float(np.abs(first - second).max()), 0.1)
        for name in ("best", "preferred", "selected", "rank", "score", "recommended"):
            self.assertFalse(hasattr(self.run_, name), name)
            self.assertFalse(hasattr(self.run_.trials[0], name), name)

    def test_shapes_of_no_symmetry_give_no_merged_family(self):
        run = tp.run_trials(fe_modes(parity=False), experimental_modes(parity=False))
        self.assertEqual(run.families, tuple((f"{face}{turn}_C",) for face in "TB" for turn in range(4)))

    def test_the_data_are_not_changed_and_read_only_arrays_are_accepted(self):
        fe, experimental = fe_modes(), experimental_modes()
        before = [(m.coordinates.copy(), m.vectors.copy()) for m in fe + experimental]
        for mode in fe + experimental:
            mode.coordinates.flags.writeable = False
            mode.vectors.flags.writeable = False
        run = tp.run_trials(fe, experimental)
        for mode, (coordinates, vectors) in zip(fe + experimental, before):
            np.testing.assert_array_equal(mode.coordinates, coordinates)
            np.testing.assert_array_equal(mode.vectors, vectors)
        np.testing.assert_array_equal(run.trial("T1_C").mac, self.run_.trial("T1_C").mac)


class RejectionTests(unittest.TestCase):
    def test_a_placement_that_cannot_map_every_point_is_rejected_whole_with_its_reason(self):
        run = tp.run_trials(fe_modes(), experimental_modes(), scale=1600.0)  # the grid is 51.2 units: wider than the 48 side
        rejected = [t for t in run.trials if not t.usable]
        self.assertTrue(rejected)
        for trial in rejected:
            self.assertIsNone(trial.mac)
            self.assertIn("outside the FE outline", trial.rejected_because)
            self.assertEqual(trial.points, 25)
        self.assertTrue(all(t.rejected_because == "" for t in run.usable))

    def test_points_on_a_shared_node_reject_the_placement(self):
        run = tp.run_trials(fe_modes(), experimental_modes(), scale=250.0)  # pitch 2: finer than the mesh
        self.assertEqual(len(run.usable), 0)
        self.assertIn("share an FE node", run.trials[0].rejected_because)
        self.assertEqual(run.families, ())

    def test_another_measured_component_is_refused(self):
        experimental = experimental_modes()
        experimental[1].vectors[:, 0] = 1.0
        with self.assertRaisesRegex(tp.TrialUnavailable, "Z component alone"):
            tp.run_trials(fe_modes(), experimental)

    def test_points_that_are_not_a_full_grid_are_refused(self):
        with self.assertRaisesRegex(tp.TrialUnavailable, "regular rectangular grid"):
            tp.run_trials(fe_modes(), experimental_modes(nodes=experimental_nodes()[:-1]))

    def test_modes_on_different_points_are_refused(self):
        experimental = experimental_modes()
        experimental[2].coordinates = experimental[2].coordinates + 1.0e-3
        with self.assertRaisesRegex(tp.TrialUnavailable, "same points"):
            tp.run_trials(fe_modes(), experimental)

    def test_no_modes_are_refused(self):
        with self.assertRaises(tp.TrialUnavailable):
            tp.run_trials([], experimental_modes())


class CancellationTests(unittest.TestCase):
    def test_a_set_event_stops_before_any_value(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(tp.TrialCancelled):
            tp.run_trials(fe_modes(), experimental_modes(), event)

    def test_cancelling_between_hypotheses_returns_nothing(self):
        event, seen = threading.Event(), []

        def progress(text):
            seen.append(text)
            if len(seen) == 7:
                event.set()

        with self.assertRaises(tp.TrialCancelled):
            tp.run_trials(fe_modes(), experimental_modes(), event, progress)
        self.assertEqual(len(seen), 7)


def shell_inp(nodes_per_element: int, instance_part: bool = False):
    """INP text of a planar S4R or S8R mesh of the FE plate at z = 0, and the (label -> x, y) of its nodes."""
    step = 1 if nodes_per_element == 4 else 2
    nx, ny = int(LX / MESH), int(LY / MESH)
    labels, coordinates, lines = {}, {}, ["*Node"]
    for i in range(step * nx + 1):
        for j in range(step * ny + 1):
            if step == 2 and i % 2 and j % 2:
                continue
            label = len(labels) + 1
            labels[(i, j)] = label
            coordinates[label] = (MESH * i / step, MESH * j / step)
            lines.append(f"{label}, {coordinates[label][0]!r}, {coordinates[label][1]!r}, 0.")
    lines.append(f"*Element, type={'S4R' if step == 1 else 'S8R'}")
    number = 1
    for i in range(nx):
        for j in range(ny):
            a, b = step * i, step * j
            element = [labels[(a, b)], labels[(a + step, b)], labels[(a + step, b + step)], labels[(a, b + step)]]
            if step == 2:
                element += [labels[(a + 1, b)], labels[(a + 2, b + 1)], labels[(a + 1, b + 2)], labels[(a, b + 1)]]
            lines.append(f"{number}, " + ", ".join(str(v) for v in element))
            number += 1
    text = "\n".join(lines) + "\n"
    if instance_part:
        text = ("*Part, name=Plate\n" + text + "*End Part\n*Assembly, name=Assembly\n*Instance, name=Plate-1, part=Plate\n"
                "*End Instance\n*End Assembly\n")
    return text, coordinates


def polynomial(k: int, x, y):
    """A complex field the S8R serendipity functions reproduce exactly on rectangles."""
    x, y = np.asarray(x) / LX, np.asarray(y) / LY
    terms = (1 + 0 * x, x, y, x * x, x * y, y * y, x * x * y, x * y * y)
    rng = np.random.default_rng(11 + k)
    weights = rng.normal(size=8) + 1j * rng.normal(size=8)
    return sum(w * t for w, t in zip(weights, terms))


def shell_fe_modes(coordinates: dict, instance: str = "PART-1-1", count: int = 6, shape=None):
    labels = list(coordinates)[::-1]  # an extraction's order is not the INP's
    ids = [f"{instance}:{label}" for label in labels]
    xyz = np.array([(*coordinates[label], 0.0) for label in labels])
    modes = []
    for k in range(count):
        vectors = np.zeros((len(ids), 3), dtype=complex)
        vectors[:, 2] = (shape or (lambda kk, x, y: field(kk, x, y)))(k, xyz[:, 0], xyz[:, 1])
        modes.append(ModeShape(7 + k, 20.0 * (k + 1), ids, xyz, vectors))
    return modes


class ElementInterpolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text, coordinates = shell_inp(8)
        cls.model = fsm.parse_inp(text, "s8r_plate.inp")
        cls.fe = shell_fe_modes(coordinates, shape=polynomial)
        cls.experimental = experimental_modes()
        cls.nearest = tp.run_trials(cls.fe, cls.experimental)
        cls.element = tp.run_trials(cls.fe, cls.experimental, shell_model=cls.model)

    def test_the_nearest_node_rule_rejects_every_s8r_placement_by_distance_alone(self):
        self.assertEqual(self.nearest.mapping, tp.MAPPING_NEAREST)
        self.assertEqual(len(self.nearest.usable), 0)
        for trial in self.nearest.trials:  # the points are inside the plate: a distance rejection, not a coverage one
            self.assertIn("farther than half a mesh diagonal", trial.rejected_because)
            self.assertNotIn("outside the FE outline", trial.rejected_because)
        self.assertAlmostEqual(self.nearest.half_mesh_diagonal, 0.5 * np.hypot(MESH / 2, MESH / 2))

    def test_element_interpolation_recovers_every_geometrically_valid_placement(self):
        names = [f"{face}{turn}_{shift}" for face in "TB" for turn in range(4) for shift in ("C", "X+5", "X-5", "Y+5", "Y-5")]
        self.assertEqual([t.name for t in self.element.trials], names)
        self.assertEqual(self.element.label, tp.LABEL)
        self.assertEqual(self.element.mapping, tp.MAPPING_ELEMENT)
        self.assertEqual(len(self.element.usable), 40)
        for near, trial in zip(self.nearest.trials, self.element.trials):
            self.assertEqual(trial.mapping, tp.MAPPING_ELEMENT)
            self.assertAlmostEqual(trial.determinant, 1.0, places=12)
            np.testing.assert_array_equal(trial.placed, near.placed)  # the same hypothesis, another mapping
            self.assertEqual((trial.points, trial.valid_points, trial.rejected_because), (25, 25, ""))
            self.assertEqual(trial.mac.shape, (4, 6))

    def test_interpolated_points_are_never_recorded_as_fe_nodes(self):
        node_ids = set(str(v) for v in self.fe[0].node_ids)
        for trial in self.element.trials:
            self.assertEqual(trial.node_ids, ())
            self.assertEqual(trial.unique_nodes, 0)
            self.assertTrue(np.isnan(trial.rms_distance) and np.isnan(trial.max_distance))
            self.assertEqual(len(trial.element_ids), 25)
            self.assertTrue(all(e.startswith("PART-1-1:") for e in trial.element_ids))
            self.assertEqual(trial.parametric.shape, (25, 2))
            self.assertTrue((np.abs(trial.parametric) <= 1 + 1e-9).all())
            for support in trial.support:
                self.assertTrue({node for node, _w in support} <= node_ids)
                self.assertAlmostEqual(sum(w for _n, w in support), 1.0, places=12)
        info = self.element.mapping_info
        self.assertEqual((info["method"], info["inp"]), (tp.MAPPING_ELEMENT, "s8r_plate.inp"))
        self.assertEqual(info["inp_sha256"], self.model.sha256)
        self.assertEqual(info["shell_types"], {"S8R": 320})
        self.assertEqual(info["face_elements"], {"T": 320, "B": 320})
        self.assertIn("does not prove", info["limitation"])
        self.assertIn("no extrapolation", info["acceptance"])

    def test_the_fe_displacement_at_each_point_is_the_exact_field_with_the_face_sign(self):
        for name in ("T1_C", "B2_X+5", "B3_Y-5"):
            trial = self.element.trial(name)
            sign = 1.0 if trial.face == "T" else -1.0
            x, y = trial.placed.T
            for k in range(len(self.fe)):
                np.testing.assert_allclose(trial.fe_at[:, k], sign * polynomial(k, x, y), rtol=0, atol=1e-11)

    def test_the_mac_is_the_complex_mac_of_measured_z_against_the_interpolated_fe_u3(self):
        trial = self.element.trial("T1_C")
        for i, measured in enumerate(self.experimental):
            e = np.asarray(measured.vectors)[:, 2]
            for j in range(len(self.fe)):
                f = trial.fe_at[:, j]
                direct = abs(np.vdot(f, e)) ** 2 / (np.vdot(f, f).real * np.vdot(e, e).real)
                self.assertAlmostEqual(trial.mac[i, j], direct, places=12)

    def test_the_families_are_grouped_the_same_way_and_nothing_is_ranked(self):
        run = tp.run_trials(shell_fe_modes(shell_inp(8)[1]), self.experimental, shell_model=self.model)
        self.assertEqual(run.families, (("T0_C", "T2_C", "B0_C", "B2_C"), ("T1_C", "T3_C", "B1_C", "B3_C")))
        for name in ("best", "preferred", "selected", "rank", "score", "recommended"):
            self.assertFalse(hasattr(run, name), name)

    def test_s4r_interpolation_of_a_bilinear_field_is_exact_and_agrees_with_the_node_at_a_node(self):
        text, coordinates = shell_inp(4, instance_part=True)
        bilinear = lambda k, x, y: (1 + 0.5j * k) * (0.3 + x / LX - (0.7 + 0.2j) * y / LY + 1.4 * x * y / (LX * LY))  # noqa: E731
        fe = shell_fe_modes(coordinates, "PLATE-1", 3, bilinear)
        run = tp.run_trials(fe, experimental_modes(), shell_model=fsm.parse_inp(text, "s4r.inp"))
        self.assertEqual(len(run.usable), 40)
        self.assertEqual(run.mapping_info["shell_types"], {"S4R": 320})
        for trial in run.trials[:5]:
            x, y = trial.placed.T
            for k in range(3):
                np.testing.assert_allclose(trial.fe_at[:, k], bilinear(k, x, y), rtol=0, atol=1e-12)

    def test_a_placement_beyond_the_plate_is_rejected_whole_with_its_reasons(self):
        run = tp.run_trials(self.fe, self.experimental, scale=1600.0, shell_model=self.model)
        rejected = [t for t in run.trials if not t.usable]
        self.assertTrue(rejected)
        for trial in rejected:
            self.assertIsNone(trial.mac)
            self.assertIsNone(trial.fe_at)
            self.assertIn("outside the FE outline", trial.rejected_because)
            self.assertIn("in no shell element of the face (nothing is extrapolated)", trial.rejected_because)
            self.assertEqual(trial.points, 25)
            self.assertIn("", trial.element_ids)

    def test_an_inp_of_another_model_is_refused(self):
        text, coordinates = shell_inp(8)
        moved = text.replace("\n2, 0.0, 1.5, 0.\n", "\n2, 0.0, 1.6, 0.\n")
        self.assertNotEqual(moved, text)
        with self.assertRaisesRegex(tp.TrialUnavailable, "cannot be used for element interpolation"):
            tp.run_trials(self.fe, self.experimental, shell_model=fsm.parse_inp(moved))
        with self.assertRaisesRegex(tp.TrialUnavailable, "cannot be used for element interpolation"):
            tp.run_trials(fe_modes(), self.experimental, shell_model=self.model)

    def test_a_shell_element_off_the_face_plane_is_refused(self):
        text, coordinates = shell_inp(4)
        # node 1 below the plane, with four free nodes beside it so that both faces still exist
        extra = {9001 + k: (10.0 + k, 10.0, -0.5) for k in range(4)}
        tilted = text.replace("\n1, 0.0, 0.0, 0.\n", "\n1, 0.0, 0.0, -0.5\n" + "".join(
            f"{label}, {x}, {y}, {z}\n" for label, (x, y, z) in extra.items()))
        model = fsm.parse_inp(tilted)
        fe = []
        for mode in shell_fe_modes(coordinates):
            ids = list(mode.node_ids) + [f"PART-1-1:{label}" for label in extra]
            xyz = np.vstack([mode.coordinates, list(extra.values())])
            xyz[ids.index("PART-1-1:1"), 2] = -0.5
            fe.append(ModeShape(mode.number, mode.frequency_hz, ids, xyz, np.vstack([mode.vectors, np.zeros((4, 3))])))
        with self.assertRaisesRegex(tp.TrialUnavailable, "planar shell face"):
            tp.run_trials(fe, self.experimental, shell_model=model)

    def test_cancelling_the_element_route_returns_nothing(self):
        event, seen = threading.Event(), []

        def progress(text):
            seen.append(text)
            if len(seen) == 3:
                event.set()

        with self.assertRaises(tp.TrialCancelled):
            tp.run_trials(self.fe, self.experimental, event, progress, shell_model=self.model)
        self.assertEqual(len(seen), 3)


SOLID_LAYERS = 2


def solid_field(k: int, x, y, z):
    """A complex affine U3 that differs on the two faces: the four-node faces reproduce it exactly."""
    rng = np.random.default_rng(31 + k)
    a, b, c, d = rng.normal(size=4) + 1j * rng.normal(size=4)
    return a + b * np.asarray(x) / LX + c * np.asarray(y) / LY + d * np.asarray(z) / THICK


def solid_fe_modes(coordinates: dict, instance: str = "PART-1-1", count: int = 5):
    ids, xyz = solid_package(coordinates, instance)
    modes = []
    for k in range(count):
        vectors = np.zeros((len(ids), 3), dtype=complex)
        vectors[:, 2] = solid_field(k, *xyz.T)
        modes.append(ModeShape(7 + k, 20.0 * (k + 1), ids, xyz, vectors))
    return modes


def solid_plate(types=("C3D8I",), turn=lambda i, j, k: (i + 5 * j + 11 * k) % 24, **options):
    return solid_plate_inp(int(LX / MESH), int(LY / MESH), SOLID_LAYERS, MESH, MESH, THICK / SOLID_LAYERS, types, turn,
                           **options)


class SolidPlateTrialTests(unittest.TestCase):
    """MAC-MAPPING-05: the same 40 hypotheses on the external faces of a single C3D8, C3D8R or C3D8I plate."""

    @classmethod
    def setUpClass(cls):
        text, cls.coordinates = solid_plate()
        cls.model = fsm.parse_inp(text, "c3d8i_plate.inp", solids=True)
        cls.fe = solid_fe_modes(cls.coordinates)
        cls.experimental = experimental_modes()
        cls.solid = tp.run_trials(cls.fe, cls.experimental, shell_model=cls.model)

    def test_every_hypothesis_is_interpolated_on_the_external_faces(self):
        run = self.solid
        self.assertEqual((run.mapping, run.label), (tp.MAPPING_ELEMENT, tp.LABEL))
        self.assertEqual(len(run.usable), 40)
        self.assertEqual(run.faces, {"T": THICK, "B": 0.0})
        per_layer = int(LX / MESH) * int(LY / MESH)
        top = range(1 + per_layer * (SOLID_LAYERS - 1), 1 + per_layer * SOLID_LAYERS)
        node_ids = {str(v) for v in self.fe[0].node_ids}
        for trial in run.trials:
            self.assertEqual((trial.points, trial.valid_points, trial.rejected_because), (25, 25, ""))
            self.assertEqual((trial.node_ids, trial.unique_nodes), ((), 0))
            layer = top if trial.face == "T" else range(1, 1 + per_layer)  # never an inner element
            self.assertTrue(all(int(e.split(":")[1]) in layer for e in trial.element_ids))
            self.assertEqual(len(trial.element_faces), 25)
            self.assertTrue(set(trial.element_faces) <= {"S1", "S2", "S3", "S4", "S5", "S6"})
            self.assertTrue((np.abs(trial.parametric) <= 1 + 1e-9).all())
            for support in trial.support:
                self.assertTrue({node for node, _w in support} <= node_ids)
                self.assertAlmostEqual(sum(w for _n, w in support), 1.0, places=12)
                plane = THICK if trial.face == "T" else 0.0
                for node, _w in support:
                    self.assertEqual(self.coordinates[int(node.split(":")[1])][2], plane)

    def test_the_face_and_element_recorded_for_a_point_are_the_ones_that_hold_it(self):
        trial = self.solid.trial("T1_C")
        for element_id, face, (x, y) in zip(trial.element_ids, trial.element_faces, trial.placed):
            number = int(element_id.split(":")[1]) - 1
            i, j = number % int(LX / MESH), (number // int(LX / MESH)) % int(LY / MESH)
            self.assertTrue(MESH * i - 1e-9 <= x <= MESH * (i + 1) + 1e-9 and MESH * j - 1e-9 <= y <= MESH * (j + 1) + 1e-9)
            self.assertEqual(face, top_face(ROTATIONS[(i + 5 * j + 11 * (SOLID_LAYERS - 1)) % 24]))

    def test_the_affine_complex_field_is_exact_with_the_face_sign_and_the_face_height(self):
        for name in ("T0_C", "T3_Y+5", "B1_C", "B2_X-5"):
            trial = self.solid.trial(name)
            sign, z = (1.0, THICK) if trial.face == "T" else (-1.0, 0.0)
            x, y = trial.placed.T
            for k in range(len(self.fe)):
                np.testing.assert_allclose(trial.fe_at[:, k], sign * solid_field(k, x, y, z), rtol=0, atol=1e-12)
        trial = self.solid.trial("B1_C")
        for i, measured in enumerate(self.experimental):
            e = np.asarray(measured.vectors)[:, 2]
            for j in range(len(self.fe)):
                f = trial.fe_at[:, j]
                direct = abs(np.vdot(f, e)) ** 2 / (np.vdot(f, f).real * np.vdot(e, e).real)
                self.assertAlmostEqual(trial.mac[i, j], direct, places=12)

    def test_the_record_names_the_solid_faces_and_the_limitations(self):
        info = self.solid.mapping_info
        per_layer = int(LX / MESH) * int(LY / MESH)
        self.assertEqual((info["method"], info["inp"], info["inp_sha256"]),
                         (tp.MAPPING_ELEMENT, "c3d8i_plate.inp", self.model.sha256))
        self.assertEqual(info["acceptance"], tp.SOLID_ACCEPTANCE)
        self.assertEqual(info["solid_types"], {"C3D8I": per_layer * SOLID_LAYERS})
        self.assertEqual(info["face_elements"], {"T": per_layer, "B": per_layer})
        self.assertEqual(sum(info["face_ids"]["T"].values()), per_layer)
        self.assertEqual(set(info["face_ids"]["T"]), {"S1", "S2", "S3", "S4", "S5", "S6"})
        self.assertIn("does not prove", info["limitation"])
        self.assertIn("incompatible-mode contribution is not", info["incompatible_modes"])
        self.assertNotIn("shell_types", info)  # the shell export format does not take a solid run

    def test_c3d8_and_c3d8r_plates_and_mixed_layers(self):
        for types in (("C3D8",), ("C3D8R",), ("C3D8", "C3D8I")):
            with self.subTest(types=types):
                text, coordinates = solid_plate(types, instance_part=True)
                run = tp.run_trials(solid_fe_modes(coordinates, "PLATE-1", 2), self.experimental,
                                    shell_model=fsm.parse_inp(text, "p.inp", solids=True))
                self.assertEqual(len(run.usable), 40)
                self.assertEqual(set(run.mapping_info["solid_types"]), set(types))
                self.assertEqual("incompatible_modes" in run.mapping_info, "C3D8I" in types)
                x, y = run.trial("T2_C").placed.T
                np.testing.assert_allclose(run.trial("T2_C").fe_at[:, 1], solid_field(1, x, y, THICK), rtol=0, atol=1e-12)

    def test_a_placement_beyond_the_plate_names_the_solid_faces(self):
        run = tp.run_trials(self.fe, self.experimental, scale=1600.0, shell_model=self.model)
        rejected = [t for t in run.trials if not t.usable]
        self.assertTrue(rejected)
        for trial in rejected:
            self.assertIsNone(trial.mac)
            self.assertIn("in no external solid face of the face (nothing is extrapolated)", trial.rejected_because)
            self.assertIn("", trial.element_faces)

    def test_a_mismatched_package_or_an_invalid_plate_is_refused(self):
        moved = []
        for mode in self.fe:
            xyz = np.array(mode.coordinates, dtype=float)
            xyz[0, 0] += 0.01
            moved.append(ModeShape(mode.number, mode.frequency_hz, mode.node_ids, xyz, mode.vectors))
        with self.assertRaisesRegex(tp.TrialUnavailable, "cannot be used for element interpolation"):
            tp.run_trials(moved, self.experimental, shell_model=self.model)
        with self.assertRaisesRegex(tp.TrialUnavailable, "cannot be used for element interpolation"):
            tp.run_trials(fe_modes(), self.experimental, shell_model=self.model)
        text, coordinates = solid_plate(turn=lambda i, j, k: 0, matrix=np.diag([1, -1, 1]))
        with self.assertRaisesRegex(tp.TrialUnavailable, "inverted"):
            tp.run_trials(solid_fe_modes(coordinates, count=2), self.experimental,
                          shell_model=fsm.parse_inp(text, solids=True))
        # a loose node on the top face: the measured surface is not completely covered by supported faces
        text, coordinates = solid_plate(extra=f"*Node\n9999, {MESH / 2}, {MESH / 2}, {THICK}\n")
        with self.assertRaisesRegex(tp.TrialUnavailable, "solid surface of face T cannot be used: .*not completely"):
            tp.run_trials(solid_fe_modes({**coordinates, 9999: (MESH / 2, MESH / 2, THICK)}, count=2),
                          self.experimental, shell_model=fsm.parse_inp(text, solids=True))

    def test_the_shell_route_records_no_solid_face(self):
        text, coordinates = shell_inp(4)
        run = tp.run_trials(shell_fe_modes(coordinates, count=2), self.experimental,
                            shell_model=fsm.parse_inp(text))
        self.assertEqual(run.mapping_info["acceptance"], tp.ELEMENT_ACCEPTANCE)
        self.assertNotIn("face_ids", run.mapping_info)
        self.assertTrue(all(trial.element_faces == () for trial in run.trials))


class NearestNodeUnchangedTests(unittest.TestCase):
    def test_the_default_mapping_is_the_nearest_node_and_records_nothing_of_elements(self):
        default, explicit = tp.run_trials(fe_modes(), experimental_modes()), tp.run_trials(fe_modes(), experimental_modes(),
                                                                                            shell_model=None)
        for run in (default, explicit):
            self.assertEqual(run.mapping, tp.MAPPING_NEAREST)
            self.assertEqual(run.mapping_info, {"method": tp.MAPPING_NEAREST})
        for a, b in zip(default.trials, explicit.trials):
            self.assertEqual((a.mapping, a.element_ids, a.parametric, a.support), (tp.MAPPING_NEAREST, (), None, ()))
            self.assertEqual((a.node_ids, a.usable, a.rejected_because, a.unique_nodes), (b.node_ids, b.usable,
                                                                                          b.rejected_because, b.unique_nodes))
            self.assertEqual((a.rms_distance, a.max_distance), (b.rms_distance, b.max_distance))
            np.testing.assert_array_equal(a.mac, b.mac)
        self.assertEqual(default.half_mesh_diagonal, 0.5 * np.hypot(MESH, MESH))

    def test_the_nearest_node_tolerances_are_unchanged(self):
        self.assertEqual(tp._EDGE, 1.0e-6)
        self.assertEqual(tp.EXPERIMENTAL_TO_FE, 1000.0)
        self.assertEqual(tp.FAMILY_TOLERANCE, 1.0e-6)
        self.assertEqual(tp.SHIFTS, (("C", 0.0, 0.0), ("X+5", 5.0, 0.0), ("X-5", -5.0, 0.0), ("Y+5", 0.0, 5.0),
                                     ("Y-5", 0.0, -5.0)))


class SourceGuards(unittest.TestCase):
    def test_the_service_starts_nothing_writes_nothing_and_chooses_nothing(self):
        text = (ROOT / "src" / "services" / "trial_point_mac.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "abaqus", "install_", "open(", "write_", "argmax", "argsort", "sorted(", "research/",
                          "ABM_PLATE_POINT_MAC_1", "registration_", "confirmed_registration"):
            self.assertNotIn(forbidden, text, forbidden)
        self.assertIn("modal_assurance_criterion", text)


if __name__ == "__main__":
    unittest.main()
