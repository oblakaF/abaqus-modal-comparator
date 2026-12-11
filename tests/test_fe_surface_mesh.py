"""MAC-MAPPING-02: shell connectivity from a supplied INP and its check against extracted FE data. Synthetic text only;
no Abaqus. One temporary file is written to test reading from disk."""

from __future__ import annotations

import hashlib
import itertools
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from services import fe_surface_mesh as fsm  # noqa: E402

PARTS_INP = """*Heading
** a two-part model: a 2 x 1 S4R plate, an S8R patch, a solid left out, and a reference point
*Part, name=Plate
*Node
      1,           0.,           0.,           0.
      2,          10.,           0.,           0.
      3,          20.,           0.,           0.
      4,           0.,          10.,           0.
      5,          10.,          10.,           0.
      6,          20.,          10.,           0.
*Element, type=S4R, elset=plate
1, 1, 2, 5, 4
2, 2, 3, 6, 5
*End Part
*Part, name=Patch
*Node
1, 0., 0., 0.
2, 2., 0., 0.
3, 2., 2., 0.
4, 0., 2., 0.
5, 1., 0., 0.
6, 2., 1., 0.
7, 1., 2., 0.
8, 0., 1., 0.
9, 0., 0., 1.
10, 2., 0., 1.
11, 2., 2., 1.
12, 0., 2., 1.
13, 1., 0., 1.
14, 2., 1., 1.
15, 1., 2., 1.
16, 0., 1., 1.
17, 0., 0., 2.
18, 2., 0., 2.
19, 2., 2., 2.
20, 0., 2., 2.
*Element, type=S8R5
7, 1, 2, 3, 4,
   5, 6, 7, 8
*Element, type=C3D20R
8, 1, 2, 3, 4, 17, 18, 19, 20, 5, 6, 7, 8, 13, 14, 15, 16,
  9, 10, 11, 12
*End Part
*Assembly, name=Assembly
*Instance, name=Plate-1, part=Plate
*End Instance
*Instance, name=Patch-1, part=Patch
          30.,           5.,           0.
*End Instance
*Node
1, 100., 100., 100.
*End Assembly
"""


def package(model: fsm.ShellModel, lower: bool = False):
    """Node ids and coordinates as an extraction writes them, in capitals (or not) and in a shuffled order."""
    keys = list(model.nodes)[::-1]
    ids = [f"{(name.lower() if lower else name)}:{label}" for name, label in keys]
    return ids, np.array([model.nodes[key] for key in keys])


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.model = fsm.parse_inp(PARTS_INP, "two_parts.inp")

    def test_parts_instances_translation_and_types(self):
        self.assertEqual(self.model.instances, ("PLATE-1", "PATCH-1"))
        self.assertEqual(self.model.shell_types, {"S4R": 2, "S8R5": 1})
        self.assertEqual(self.model.other_types, {"C3D20R": 1})
        self.assertEqual([e.id for e in self.model.elements], ["PLATE-1:1", "PLATE-1:2", "PATCH-1:7"])
        self.assertEqual(self.model.elements[2].nodes, (1, 2, 3, 4, 5, 6, 7, 8))
        self.assertEqual(self.model.nodes[("PATCH-1", 3)], (32.0, 7.0, 0.0))
        self.assertEqual(self.model.nodes[("PLATE-1", 6)], (20.0, 10.0, 0.0))
        self.assertNotIn(("ASSEMBLY", 1), self.model.nodes)
        self.assertEqual(self.model.sha256, hashlib.sha256(PARTS_INP.encode("utf-8")).hexdigest())

    def test_a_flat_input_is_the_instance_abaqus_names_part_1_1(self):
        model = fsm.parse_inp("*Node\n1,0,0\n2,1,0\n3,1,1\n4,0,1\n*Element, type=S4\n5,1,2,3,4\n")
        self.assertEqual(model.instances, ("PART-1-1",))
        self.assertEqual(model.elements[0].id, "PART-1-1:5")
        self.assertEqual(model.nodes[("PART-1-1", 3)], (1.0, 1.0, 0.0))

    def test_unsupported_input_is_refused(self):
        flat = "*Node\n1,0,0\n2,1,0\n3,1,1\n4,0,1\n*Element, type=S4R\n1,1,2,3,4\n"
        cases = {
            "rotation": PARTS_INP.replace("30.,           5.,           0.\n",
                                          "30., 5., 0.\n0., 0., 0., 0., 0., 1., 90.\n"),
            "include": flat + "*Include, input=more.inp\n",
            "generation": flat + "*Ngen, nset=a\n1, 4\n",
            "system": "*System\n0,0,0,1,0,0\n" + flat,
            "input file": flat.replace("*Node\n", "*Node, input=nodes.inp\n"),
            "node system": flat.replace("*Node\n", "*Node, system=C\n"),
            "missing node": flat.replace("1,1,2,3,4", "1,1,2,3,9"),
            "missing part": PARTS_INP.replace("part=Patch\n", "part=Nothing\n"),
            "twice": flat.replace("2,1,0\n", "2,1,0\n2,1,0\n"),
            "no shell": "*Node\n1,0,0\n*Element, type=MASS\n1,1\n",
            "wrong count": flat.replace("1,1,2,3,4", "1,1,2,3"),
            "open line": flat.replace("1,1,2,3,4\n", "1,1,2,\n"),
            "part without instance": "*Part, name=P\n" + flat + "*End Part\n",
        }
        for name, text in cases.items():
            with self.subTest(name), self.assertRaises(fsm.InpRefused):
                fsm.parse_inp(text)

    def test_reading_a_file_hashes_its_bytes_and_leaves_it_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "plate.inp"
            path.write_bytes(PARTS_INP.encode("utf-8"))
            before = path.read_bytes()
            model = fsm.read_inp(path)
            self.assertEqual(path.read_bytes(), before)
        self.assertEqual(model.source, "plate.inp")
        self.assertEqual(model.sha256, hashlib.sha256(before).hexdigest())
        self.assertEqual(len(model.elements), 3)


class MatchTests(unittest.TestCase):
    def setUp(self):
        self.model = fsm.parse_inp(PARTS_INP, "two_parts.inp")

    def test_the_shell_nodes_become_rows_of_the_fe_data_whatever_the_case_and_order(self):
        ids, xyz = package(self.model, lower=True)
        matched = fsm.match_package(self.model, ids, xyz)
        self.assertEqual(matched.element_ids, ("PLATE-1:1", "PLATE-1:2", "PATCH-1:7"))
        self.assertEqual(matched.types, ("S4R", "S4R", "S8R5"))
        for element, rows in zip(self.model.elements, matched.rows):
            self.assertEqual([ids[r].upper() for r in rows], [f"{element.instance}:{n}" for n in element.nodes])
        self.assertEqual(matched.info["inp_sha256"], self.model.sha256)
        self.assertEqual(matched.info["other_types_left_out"], {"C3D20R": 1})
        self.assertIn("does not prove", matched.info["limitation"])

    def test_single_precision_round_off_is_accepted(self):
        ids, xyz = package(self.model)
        matched = fsm.match_package(self.model, ids, xyz.astype(np.float32).astype(float) + 2e-6)
        self.assertLessEqual(matched.info["largest_coordinate_difference"], matched.info["coordinate_allowance"])

    def test_a_different_model_is_refused(self):
        ids, xyz = package(self.model)
        moved = xyz.copy()
        moved[0, 0] += 0.01
        extra_ids, extra_xyz = ids + ["PLATE-1:99"], np.vstack([xyz, [[5.0, 5.0, 0.0]]])
        keep = [k for k, i in enumerate(ids) if i != "PLATE-1:3"]
        cases = {"moved node": (ids, moved), "extra label": (extra_ids, extra_xyz),
                 "missing label": ([ids[k] for k in keep], xyz[keep]),
                 "missing instance": ([i for i in ids if not i.startswith("PATCH-1")],
                                      xyz[[k for k, i in enumerate(ids) if not i.startswith("PATCH-1")]]),
                 "case clash": (ids + [ids[0].lower()], np.vstack([xyz, xyz[:1]])),
                 "bad id": (["PLATE-1-3"] + ids[1:], xyz)}
        for name, (node_ids, coordinates) in cases.items():
            with self.subTest(name), self.assertRaises(fsm.InpRefused):
                fsm.match_package(self.model, node_ids, coordinates)


NATURAL = np.array([(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1), (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)])
FACE_NORMALS = {"S1": (0, 0, -1), "S2": (0, 0, 1), "S3": (0, -1, 0), "S4": (1, 0, 0), "S5": (0, 1, 0), "S6": (-1, 0, 0)}


def proper_rotations():
    """The 24 rotations of the cube (signed permutation matrices of determinant +1), in a fixed order."""
    out = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            matrix = np.zeros((3, 3), dtype=int)
            for row, (column, sign) in enumerate(zip(perm, signs)):
                matrix[row, column] = sign
            if round(np.linalg.det(matrix)) == 1:
                out.append(matrix)
    return out


ROTATIONS = proper_rotations()


def top_face(rotation) -> str:
    """The Abaqus face of an element turned by ``rotation`` whose outward normal is +Z."""
    return next(name for name, n in FACE_NORMALS.items() if tuple(rotation @ np.array(n)) == (0, 0, 1))


def solid_plate_inp(nx, ny, nz, hx, hy, hz, types=("C3D8I",), turn=lambda i, j, k: 0, instance_part=False,
                    matrix=None, extra=""):
    """INP text of a structured nx x ny x nz brick plate and the (label -> x, y, z) of its nodes.

    Each element's local numbering is turned by ROTATIONS[turn(i, j, k)] (or by ``matrix``, which may be a reflection),
    so that any Abaqus face can be the measured one. Layer k has element type types[k % len(types)]."""
    def label(i, j, k):
        return 1 + i + (nx + 1) * (j + (ny + 1) * k)

    coordinates = {label(i, j, k): (i * hx, j * hy, k * hz)
                   for k in range(nz + 1) for j in range(ny + 1) for i in range(nx + 1)}
    blocks, number = {}, 1
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                rotation = ROTATIONS[turn(i, j, k)] if matrix is None else matrix
                corners = []
                for natural in NATURAL:
                    d = (rotation @ natural + 1) // 2
                    corners.append(label(i + d[0], j + d[1], k + d[2]))
                blocks.setdefault(types[k % len(types)], []).append(f"{number}, " + ", ".join(map(str, corners)))
                number += 1
    lines = ["*Node"] + [f"{n}, {x!r}, {y!r}, {z!r}" for n, (x, y, z) in coordinates.items()]
    for kind, rows in blocks.items():
        lines += [f"*Element, type={kind}"] + rows
    text = "\n".join(lines) + "\n" + extra
    if instance_part:
        text = ("*Part, name=Plate\n" + text + "*End Part\n*Assembly, name=Assembly\n*Instance, name=Plate-1, part=Plate\n"
                "*End Instance\n*End Assembly\n")
    return text, coordinates


def solid_package(coordinates, instance="PART-1-1"):
    labels = list(coordinates)[::-1]  # an extraction's order is not the INP's
    return [f"{instance}:{n}" for n in labels], np.array([coordinates[n] for n in labels], dtype=float)


class SolidPlateTests(unittest.TestCase):
    """MAC-MAPPING-05: external faces of single C3D8, C3D8R and C3D8I plates."""

    NX, NY, NZ, HX, HY, HZ = 6, 4, 3, 2.0, 1.5, 0.4

    def build(self, **options):
        text, coordinates = solid_plate_inp(self.NX, self.NY, self.NZ, self.HX, self.HY, self.HZ, **options)
        model = fsm.parse_inp(text, "plate.inp", solids=True)
        ids, xyz = solid_package(coordinates, "PLATE-1" if options.get("instance_part") else "PART-1-1")
        return model, ids, xyz, fsm.match_package(model, ids, xyz)

    def test_the_solid_reader_takes_one_plate_of_bricks_and_the_shell_reader_still_refuses_it(self):
        text, _c = solid_plate_inp(2, 2, 2, 1.0, 1.0, 0.5, types=("C3D8", "C3D8R"), instance_part=True)
        model = fsm.parse_inp(text, "p.inp", solids=True)
        self.assertEqual((model.kind, model.solid_types, model.shell_types), ("solid", {"C3D8": 4, "C3D8R": 4}, {}))
        self.assertEqual(model.instances, ("PLATE-1",))
        with self.assertRaisesRegex(fsm.InpRefused, "no S4, S4R, S8R or S8R5"):
            fsm.parse_inp(text)
        self.assertEqual(fsm.parse_inp(PARTS_INP).kind, "shell")

    def test_unsupported_solid_input_is_refused(self):
        flat, _c = solid_plate_inp(2, 1, 1, 1.0, 1.0, 0.5)
        cases = {
            "shell element": flat + "*Element, type=S4R\n99, 1, 2, 5, 4\n",
            "twenty nodes": PARTS_INP,
            "no solid": "*Node\n1,0,0\n2,1,0\n3,1,1\n4,0,1\n*Element, type=S4\n5,1,2,3,4\n",
            "sandwich": ("*Part, name=Skin\n" + flat + "*End Part\n*Assembly, name=A\n*Instance, name=Bot, part=Skin\n"
                         "*End Instance\n*Instance, name=Top, part=Skin\n0., 0., 0.5\n*End Instance\n*End Assembly\n"),
            "wrong count": flat.replace("*Element, type=C3D8I\n1, ", "*Element, type=C3D8I\n1, 99, "),
        }
        for name, text in cases.items():
            with self.subTest(name), self.assertRaises(fsm.InpRefused):
                fsm.parse_inp(text, solids=True)

    def test_every_local_face_orientation_and_only_external_faces(self):
        turn = lambda i, j, k: (i + self.NX * j + 5 * k) % 24  # noqa: E731
        model, ids, xyz, matched = self.build(types=("C3D8", "C3D8R", "C3D8I"), turn=turn)
        self.assertEqual(matched.info["solid_types"], {"C3D8": 24, "C3D8R": 24, "C3D8I": 24})
        self.assertIn("incompatible", matched.info["incompatible_modes"])
        self.assertIn("does not prove", matched.info["limitation"])
        self.assertNotIn("shell_types", matched.info)
        flat = 1e-8 * 12.0
        for z, outward, layer in ((self.NZ * self.HZ, 1.0, self.NZ - 1), (0.0, -1.0, 0)):
            faces = fsm.external_faces(matched, xyz, z, flat, outward)
            self.assertEqual(len(faces.rows), self.NX * self.NY)  # one face per column: no internal face
            expected = []
            for j in range(self.NY):
                for i in range(self.NX):
                    name = top_face(ROTATIONS[turn(i, j, layer)])
                    if outward < 0:
                        name = {"S1": "S2", "S2": "S1", "S3": "S5", "S5": "S3", "S4": "S6", "S6": "S4"}[name]
                    expected.append(name)
            self.assertEqual(sorted(faces.face_ids), sorted(expected))
            self.assertEqual(set(faces.face_ids), {"S1", "S2", "S3", "S4", "S5", "S6"})  # all six orientations
            first = 1 + layer * self.NX * self.NY
            self.assertEqual({int(e.split(":")[1]) for e in faces.element_ids},
                             set(range(first, first + self.NX * self.NY)))
            self.assertEqual(set(faces.types), {("C3D8", "C3D8R", "C3D8I")[layer % 3]})
            for quad in faces.rows:
                np.testing.assert_allclose(xyz[list(quad), 2], z)
                self.assertEqual(len(set(quad)), 4)
        with self.assertRaisesRegex(fsm.InpRefused, "internal face"):
            fsm.external_faces(matched, xyz, self.HZ, flat, 1.0)  # a plane between two layers

    def test_an_affine_complex_field_is_reproduced_exactly_on_the_faces(self):
        from services import element_interpolation as ei
        _model, _ids, xyz, matched = self.build(turn=lambda i, j, k: (3 * i + j) % 24)
        field = ((1.0 + 2.0j) + (0.3 - 0.1j) * xyz[:, 0] - 0.7j * xyz[:, 1] + (0.4 + 0.5j) * xyz[:, 2])
        points = np.random.default_rng(5).uniform((0.01, 0.01), (self.NX * self.HX - 0.01, self.NY * self.HY - 0.01),
                                                  (50, 2))
        for z, outward in ((self.NZ * self.HZ, 1.0), (0.0, -1.0)):
            faces = fsm.external_faces(matched, xyz, z, 1e-7, outward)
            mesh = ei.QuadShellMesh(xyz[:, :2], faces.rows, faces.element_ids)
            located = mesh.locate(points)
            self.assertTrue(all(item.status == ei.INSIDE for item in located))
            exact = (1.0 + 2.0j) + (0.3 - 0.1j) * points[:, 0] - 0.7j * points[:, 1] + (0.4 + 0.5j) * z
            np.testing.assert_allclose(mesh.sample(field, located), exact, rtol=0, atol=1e-12)

    def test_invalid_topology_is_refused(self):
        reflection = np.diag([1, 1, -1])
        with self.assertRaisesRegex(fsm.InpRefused, "inverted"):
            self.build(matrix=reflection)
        text, coordinates = solid_plate_inp(2, 2, 1, 1.0, 1.0, 0.5)
        model = fsm.parse_inp(text, solids=True)
        ids, xyz = solid_package(coordinates)
        squashed = text.replace("\n10, 0.0, 0.0, 0.5\n", "\n10, 0.0, 0.0, -0.5\n")  # a top corner pushed through
        self.assertNotEqual(squashed, text)                                            # its element: the Jacobian flips
        ids_s, xyz_s = solid_package({**coordinates, 10: (0.0, 0.0, -0.5)})
        with self.assertRaisesRegex(fsm.InpRefused, "distorted or degenerate"):
            fsm.match_package(fsm.parse_inp(squashed, solids=True), ids_s, xyz_s)
        collapsed = text.replace("*Element, type=C3D8I\n1, 1, 2, 5, 4,", "*Element, type=C3D8I\n1, 1, 1, 5, 4,")
        self.assertNotEqual(collapsed, text)
        with self.assertRaisesRegex(fsm.InpRefused, "repeats a node"):
            fsm.match_package(fsm.parse_inp(collapsed, solids=True), ids, xyz)

    def test_a_surface_that_is_not_planar_complete_or_outward_is_refused(self):
        _model, ids, xyz, matched = self.build()
        top = self.NZ * self.HZ
        warped = xyz.copy()
        warped[ids.index("PART-1-1:%d" % (1 + 3 + 7 * 2 + 35 * 3)), 2] = top - 0.05  # one top node below the plane
        with self.assertRaisesRegex(fsm.InpRefused, "not planar"):
            fsm.external_faces(matched, warped, top, 1e-7, 1.0)
        with self.assertRaisesRegex(fsm.InpRefused, "inner side"):
            fsm.external_faces(matched, xyz, top, 1e-7, -1.0)  # the top plane taken as a lower face
        text, coordinates = solid_plate_inp(2, 2, 1, 1.0, 1.0, 0.5, extra="*Node\n500, 0.5, 0.5, 0.5\n")
        loose = fsm.parse_inp(text, solids=True)
        coordinates = {**coordinates, 500: (0.5, 0.5, 0.5)}
        ids2, xyz2 = solid_package(coordinates)
        with self.assertRaisesRegex(fsm.InpRefused, "not completely covered"):
            fsm.external_faces(fsm.match_package(loose, ids2, xyz2), xyz2, 0.5, 1e-7, 1.0)

    def test_a_mismatched_package_is_refused(self):
        model, ids, xyz, _matched = self.build()
        moved = xyz.copy()
        moved[0, 0] += 0.01
        cases = {"moved node": (ids, moved),
                 "missing label": (ids[1:], xyz[1:]),
                 "other instance": (ids + ["CORE-1:1"], np.vstack([xyz, [[1.0, 1.0, 0.5]]])),
                 "renamed instance": ([i.replace("PART-1-1", "PLATE-1") for i in ids], xyz)}
        for name, (node_ids, coordinates) in cases.items():
            with self.subTest(name), self.assertRaises(fsm.InpRefused):
                fsm.match_package(model, node_ids, coordinates)


class SourceGuards(unittest.TestCase):
    def test_the_reader_writes_nothing_and_starts_nothing(self):
        text = (ROOT / "src" / "services" / "fe_surface_mesh.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "write_", "install_", "open(", "import research", "from research", "os.system"):
            self.assertNotIn(forbidden, text, forbidden)


if __name__ == "__main__":
    unittest.main()
