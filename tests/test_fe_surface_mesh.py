"""MAC-MAPPING-02: shell connectivity from a supplied INP and its check against extracted FE data. Synthetic text only;
no Abaqus. One temporary file is written to test reading from disk."""

from __future__ import annotations

import hashlib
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


class SourceGuards(unittest.TestCase):
    def test_the_reader_writes_nothing_and_starts_nothing(self):
        text = (ROOT / "src" / "services" / "fe_surface_mesh.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "write_", "install_", "open(", "import research", "from research", "os.system"):
            self.assertNotIn(forbidden, text, forbidden)


if __name__ == "__main__":
    unittest.main()
