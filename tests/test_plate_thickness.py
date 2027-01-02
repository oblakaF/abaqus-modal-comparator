"""ABM-PLATE-H-01: the plate of measured thickness beside the uniform one (T01 to T12 of the specification), and the reading of units,
positions and MAC that the audit asked for.

Everything is synthetic: thickness tables and frequencies are made here from known constants. No Abaqus, no measured data."""

from __future__ import annotations

from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np
from numpy.polynomial import legendre, polynomial
import scipy.linalg

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from domain.plate_thickness import ThicknessShape, area_mean  # noqa: E402
from new_gui import research_tuning_model as rm  # noqa: E402
from new_gui import thickness_model as tm  # noqa: E402
from new_gui_preview.shapes import mac_text  # noqa: E402
from services import mode_count_stability as mcs  # noqa: E402
from services import plate_ritz_forward as prf  # noqa: E402
from services import registered_ritz_estimation as rre  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402
from services import standalone_plate_estimation as spe  # noqa: E402
from services import thickness_distribution as td  # noqa: E402
from services import thickness_study as ts  # noqa: E402
from test_plate_direct_estimation import declared, measured, request  # noqa: E402

A, B, DEGREE = 300.0, 200.0, 10
PLANE = ((0, 0, 0.85), (1, 0, 0.05), (0, 1, 0.03))
TRUE = {"E": 52000.0, "G12": 4200.0, "nu12": 0.05}
CONSTANTS = (52000.0, 52000.0, 4200.0)


def value(terms, x, y):
    return sum(v * (2.0 * x / A - 1.0) ** i * (2.0 * y / B - 1.0) ** j for i, j, v in terms)


def table(terms=PLANE, order=1) -> str:
    """Five synthetic measurements on each side, the corners twice."""
    lines = ["point_id,x_mm,y_mm,thickness_mm"]
    for edge in td.EDGES:
        for k in range(5):
            x, y = {"y=0": (A * k / 4, 0.0), "y=b": (A * k / 4, B), "x=0": (0.0, B * k / 4), "x=a": (A, B * k / 4)}[edge]
            lines.append(f"{edge[0]}{edge[2]}{k + 1},{x!r},{y!r},{value(terms, x, y)!r}")
    return "\n".join([lines[0], *lines[1:][::order]])


def profile(terms=PLANE, basis=td.PLANE, order=1, **more) -> td.Profile:
    rows, problems = td.read_table(table(terms, order))
    assert not problems, problems
    points, problems = td.points_of(rows, A, B)
    assert not problems, problems
    return td.Profile(points, A, B, basis, **more)


def plate(**changes) -> rre.Plate:
    return replace(declared(A, B, 0.875, 118.0, nu12=0.05), **changes)


def hertz(of: rre.Plate, count=12, degree=DEGREE, constants=CONSTANTS) -> np.ndarray:
    return np.asarray(rft.Surrogate(rre.plate_inputs(of), degree, count + 4).frequencies(*constants)[:count])


def study(pset, chosen, **settings) -> dict:
    return ts.run(pset, plate(), profile(), ts.FIXED_FORM, chosen,
                  lambda p, r, told: spe.run_estimation(pset, p, r, None, told), **settings)


class Shared:
    """The one comparison that several tests read."""

    _found = None

    @classmethod
    def get(cls):
        if cls._found is None:
            pset = measured(hertz(td.variable_plate(plate(), profile())))
            chosen = request(pset, rft.TIED, holdout=(11, 12), degree=DEGREE)
            cls._found = pset, chosen, study(pset, chosen)
        return cls._found


class Model(unittest.TestCase):
    def test_t02_twenty_identical_measurements_give_the_uniform_plate(self):
        flat = td.evaluate(profile(((0, 0, 0.875),)), 0.875)
        self.assertEqual((flat["statistics"]["measurements"], flat["statistics"]["places"]), (20, 16))
        reference, shape = ThicknessShape.from_field(((0, 0, 0.875),), general=True)  # the weighted route, not a short cut
        uniform, general = plate(), plate(thickness_mm=reference, thickness_shape=shape)
        u = rft.Surrogate(rre.plate_inputs(uniform), DEGREE, 14).solution(*CONSTANTS)
        v = rft.Surrogate(rre.plate_inputs(general), DEGREE, 14).solution(*CONSTANTS)
        self.assertIsNotNone(v.matrices.projection)
        np.testing.assert_allclose(v.frequencies_hz, u.frequencies_hz, rtol=1e-7)
        overlap = u.coefficients.T @ u.mass @ v.coefficients  # the same subspace: an orthogonal matrix
        np.testing.assert_allclose(overlap @ overlap.T, np.eye(len(overlap)), atol=1e-7)

    def test_t03_an_inclined_plane_is_recovered_whatever_the_order_of_the_rows(self):
        first, turned = td.evaluate(profile()), td.evaluate(profile(order=-1))
        for facts in (first, turned):
            np.testing.assert_allclose([v for _i, _j, v in facts["terms"]], [v for _i, _j, v in PLANE], atol=1e-12)
            self.assertEqual((facts["statistics"]["measurements"], facts["statistics"]["places"]), (20, 16))
            self.assertIn(td.INSIDE_ASSUMED, facts["notes"])
        varied = td.variable_plate(plate(), profile())
        facts = td.physical(varied)
        self.assertEqual(varied.mass_g, 118.0)
        mean = area_mean(PLANE)
        self.assertAlmostEqual(facts["density_kg_m3"] * mean * A * B * 1e-9 * 1e3, 118.0, delta=118.0 * 1e-10)
        solved = rft.Surrogate(rre.plate_inputs(varied), DEGREE, 4).solution(*CONSTANTS)
        one = prf.rigid_coefficients(solved.matrices)[:, 0]  # the translation: 1^T M 1 is the mass in kg
        self.assertAlmostEqual(float(one @ solved.mass @ one), 0.118, delta=0.118 * 1e-10)
        self.assertEqual((varied.nu12, varied.length_mm, varied.width_mm), (0.05, A, B))

    def test_t03_a_table_written_from_another_corner_needs_a_confirmation_and_then_gives_the_same_field(self):
        points = [replace(p, x_mm=A - p.x_mm) for p in profile().points]  # read from the corner (a, 0)
        stated = td.Profile(tuple(points), A, B, td.PLANE, td.Placement("a0", False, False))
        self.assertTrue(td.evaluate(stated)["problems"])
        facts = td.evaluate(replace(stated, placement=td.Placement("a0", False, True)))
        np.testing.assert_allclose([v for _i, _j, v in facts["terms"]], [v for _i, _j, v in PLANE], atol=1e-12)

    def test_t04_the_projected_problem_has_the_positive_spectrum_of_the_full_one(self):
        varied = td.variable_plate(plate(), profile(((0, 0, 0.85), (1, 0, 0.15), (0, 1, 0.1), (2, 0, -0.05), (1, 1, 0.06),
                                                     (0, 2, 0.03)), td.QUADRATIC))
        solved = rft.Surrogate(rre.plate_inputs(varied), 6, 20).solution(*CONSTANTS)
        every = scipy.linalg.eigh(solved.stiffness, solved.mass, eigvals_only=True)  # no coordinate removed
        self.assertLess(np.max(np.abs(every[:3])), 1e-7 * every[3])
        np.testing.assert_allclose(np.sqrt(every[3:23]) / (2 * math.pi), solved.frequencies_hz[:20], rtol=1e-7)
        rigid = prf.rigid_coefficients(solved.matrices)
        self.assertEqual(np.linalg.matrix_rank(rigid), 3)
        self.assertLess(np.max(np.abs(solved.stiffness @ rigid)), 1e-9 * np.max(np.abs(solved.stiffness)))
        coupling = rigid.T @ solved.mass @ solved.coefficients
        self.assertLess(np.max(np.abs(coupling)) / math.sqrt(0.118), 1e-9)

    def test_t05_matrix_entries_equal_the_exact_integrals_of_the_polynomials(self):
        _reference, shape = ThicknessShape.from_field(PLANE)
        a, b, degree = 0.3, 0.2, 5
        weighted = prf._assemble_field(a, b, degree, degree, shape, prf.FIELD_ALGORITHM)
        finer = prf._assemble_field(a, b, degree, degree, shape, prf.FIELD_ALGORITHM, extra_points=4)
        c = {(i, j): v for i, j, v in shape.terms}

        def integral(first, second):  # of a polynomial of X times one of Y over the square
            out = []
            for coefficients in (first, second):
                whole = polynomial.polyint(coefficients)
                out.append(polynomial.polyval(1.0, whole) - polynomial.polyval(-1.0, whole))
            return out[0] * out[1]

        cubic = [(math.factorial(3) / (math.factorial(i) * math.factorial(j) * math.factorial(3 - i - j))
                  * c[1, 0] ** i * c[0, 1] ** j * c[0, 0] ** (3 - i - j), i, j) for i in range(4) for j in range(4 - i)]
        linear = [(c[0, 0] / c[0, 0], 0, 0), (c[1, 0] / c[0, 0], 1, 0), (c[0, 1] / c[0, 0], 0, 1)]  # s / mean(s)

        def poly(p, derivative):
            unit = np.zeros(p + 1)
            unit[p] = 1.0
            return legendre.leg2poly(legendre.legder(unit, derivative) if derivative else unit)

        def exact(r, s, left, right, weight):
            total = 0.0
            for v, i, j in weight:
                x = polynomial.polymul(polynomial.polymul(poly(r[0], left[0]), poly(s[0], right[0])), [0.0] * i + [1.0])
                y = polynomial.polymul(polynomial.polymul(poly(r[1], left[1]), poly(s[1], right[1])), [0.0] * j + [1.0])
                total += v * integral(x, y)
            return total * a * b / 4.0 * (2.0 / a) ** (left[0] + right[0]) * (2.0 / b) ** (left[1] + right[1])

        at = {label: k for k, label in enumerate(weighted.labels)}
        for r, s in (((2, 0), (2, 0)), ((3, 1), (2, 1)), ((2, 2), (3, 2)), ((4, 2), (2, 3)), ((1, 1), (1, 1)), ((5, 5), (4, 5))):
            expected = {"K11": exact(r, s, (2, 0), (2, 0), cubic), "K22": exact(r, s, (0, 2), (0, 2), cubic),
                        "K12": exact(r, s, (2, 0), (0, 2), cubic) + exact(r, s, (0, 2), (2, 0), cubic),
                        "K66": 4.0 * exact(r, s, (1, 1), (1, 1), cubic), "M_area": exact(r, s, (0, 0), (0, 0), linear)}
            for name, number in expected.items():
                scale = np.max(np.abs(getattr(weighted, name)))
                self.assertAlmostEqual(getattr(weighted, name)[at[r], at[s]] / scale, number / scale, delta=1e-12, msg=f"{name} {r} {s}")
        for name in ("K11", "K22", "K12", "K66", "M_area"):
            matrix = getattr(weighted, name)
            np.testing.assert_allclose(getattr(finer, name), matrix, atol=1e-11 * np.max(np.abs(matrix)), rtol=0)
        varied = td.variable_plate(plate(), profile())
        small, large = hertz(varied, 10, 10), hertz(varied, 10, 14)
        self.assertTrue(np.all(large <= small * (1 + 1e-9)))  # a larger basis can only lower the frequencies
        self.assertLess(np.max(np.abs(small / large - 1.0)), 1e-3)

    def test_t06_a_uniform_scale_of_the_profile_follows_the_exact_laws(self):
        varied, scale = td.variable_plate(plate(), profile()), 1.07
        scaled = replace(varied, thickness_mm=varied.thickness_mm * scale)
        np.testing.assert_allclose(hertz(scaled) / hertz(varied), scale ** 1.5, rtol=1e-9)
        np.testing.assert_allclose(hertz(scaled, constants=tuple(v * scale ** -3 for v in CONSTANTS)), hertz(varied), rtol=1e-9)

    def test_t07_points_that_cannot_describe_the_plate_are_refused_in_words(self):
        line = "x_mm,y_mm,thickness_mm\n0,0,0.8\n100,0,0.85\n300,0,0.9"
        for text, said in ((line, "coefficients"), (line.replace("0.85", "-0.85"), "ositive"),
                           (table().replace("0.", "800.").replace("800.0,", "0.0,"), "")):
            rows, problems = td.read_table(text)
            points, more = td.points_of(rows, A, B) if not problems else ((), [])
            problems = problems + more
            if not problems:
                problems = td.evaluate(td.Profile(points, A, B, td.PLANE), 0.875)["problems"]
            self.assertTrue(problems, text[:80])
            self.assertIn(said, " ".join(problems))
        microns = table().replace("thickness_mm", "thickness_cm")  # the column unit is wrong by ten
        points, problems = td.points_of(td.read_table(microns)[0], A, B)
        self.assertIn("unit", " ".join(problems or td.evaluate(td.Profile(points, A, B), 0.875)["problems"]))
        self.assertIn("unit", " ".join(td.read_table("x,y,thickness\n0,0,1")[1]))
        with self.assertRaisesRegex(rre.EstimationRefused, "variable-thickness model is not available"):
            td.variable_plate(plate(length_mm=310.0), profile())


class Estimation(unittest.TestCase):
    def test_t08_the_constants_are_recovered_with_the_profile_and_not_without_it(self):
        higher = measured(hertz(td.variable_plate(plate(), profile()), degree=14))  # made by a larger basis than the estimate uses
        chosen = request(higher, rft.TIED, holdout=(11, 12), degree=DEGREE)
        pset, _request, found = Shared.get()
        for data, tolerance in ((spe.run_estimation(higher, td.variable_plate(plate(), profile()), chosen), 2e-3),
                                (found["results"][ts.VARIABLE], 1e-6)):
            result = data[0]
            self.assertEqual(result.status, rft.SUPPORTED)
            self.assertEqual(result.practical_rank, 2)
            self.assertAlmostEqual(result.fitted["E1"] / TRUE["E"], 1.0, delta=tolerance)
            self.assertAlmostEqual(result.fitted["G12"] / TRUE["G12"], 1.0, delta=tolerance)
            self.assertLess(result.rms_holdout_after, 2e-3)
        rows = ts.summary(ts.method_rows(found))
        self.assertGreater(rows[rft.HOLDOUT]["u_rms"], 0.01)
        self.assertLess(rows[rft.HOLDOUT]["v_rms"], 1e-6)
        self.assertEqual([rows[rft.HOLDOUT][k] for k in ("count_u", "count_v", "count_common")], [2, 2, 2])
        for item in found["direct"]:  # the same constants: a frequency change comes from the thickness only
            self.assertTrue(all(r["link"] == ts.FOLLOWED for r in item["rows"]))
        self.assertIn("No method is selected", ts.NO_WINNER)
        self.assertEqual(len(pset.records), 12)

    def test_t09_every_start_is_kept_and_no_failed_search_gives_a_solution(self):
        pset = measured(hertz(plate(), 10, degree=8))
        chosen = request(pset, rft.TIED, degree=8)
        real, calls = rft.least_squares, []
        refusal = prf.PlateForwardRefusal(prf.RefusalCode.INVALID_INPUT, "synthetic failure")

        def first_fails(*args, **more):
            calls.append(1)
            if len(calls) == 1:
                raise refusal
            return real(*args, **more)

        with mock.patch.object(rft, "least_squares", first_fails):
            result = spe.run_estimation(pset, plate(), chosen)[0]
        failed = [s for s in result.starts if not s.get("success")]
        self.assertEqual(len(failed), 1)
        self.assertIn("synthetic failure", str(failed[0].get("message")))
        self.assertTrue(any("unsuccessful" in row[-1] for row in tm.attempt_rows(result)))
        self.assertAlmostEqual(result.minima[0]["values"]["E"] / 52000.0, 1.0, delta=1e-4)
        with mock.patch.object(rft, "least_squares", side_effect=refusal):
            try:
                result, block = spe.run_estimation(pset, plate(), chosen)
            except rft.TuningRefused:
                return
        self.assertFalse(result.minima)
        self.assertIsNone(result.fitted)
        self.assertFalse(block["minima"])

    def test_t09_modes_are_followed_and_a_pair_is_not_told_apart(self):
        square = plate(length_mm=300.0, width_mm=300.0)
        found = ts.follow_modes(square, ((0, 0, 0.85), (1, 0, 0.05)), {"E": 52000.0, "G12": 4200.0, "nu12": 0.05}, 8, 10)
        states = {m["status"] for m in found["ranks"].values()}
        self.assertIn(ts.FOLLOWED, states)
        self.assertEqual(len({m["rank"] for m in found["ranks"].values() if m["status"] == ts.FOLLOWED}),
                         sum(m["status"] == ts.FOLLOWED for m in found["ranks"].values()))  # no mode is taken twice
        # a mirror pair of a square plate: with the axes exchanged the frequencies are the same, and both stay listed
        true = (60000.0, 20000.0, 4000.0)
        pset = measured(hertz(square, 10, constants=true))
        result, block = spe.run_estimation(pset, square, request(pset, rft.FREE, degree=8))
        self.assertEqual(result.status, rft.MIRROR)
        pair = [(m["E1"] / m["E2"]) for m in block["minima"][:2]]
        self.assertAlmostEqual(pair[0] * pair[1], 1.0, delta=1e-3)
        nu = sorted(rft.minimum_nu(m, 0.05) for m in block["minima"][:2])
        self.assertAlmostEqual(nu[1] / nu[0], 3.0, delta=1e-2)  # nu21 of the other direction: nu12 E2 / E1

    def test_t11_fewer_records_never_take_the_held_out_ones_and_keep_the_ranks(self):
        records = tuple(rft.Observation(r, 10.0 * r, rft.HOLDOUT if r in (6, 9) else rft.FIT, r + (r > 3)) for r in range(1, 10))
        for count, observations in mcs.subsets(records):
            self.assertEqual(sum(o.role == rft.FIT for o in observations), count)
            self.assertEqual({o.record for o in observations if o.role == rft.HOLDOUT}, {6, 9})
            self.assertEqual([o.surrogate_rank for o in observations], [o.surrogate_rank for o in records])  # the gap at 4 stays
        _pset, chosen, found = Shared.get()
        best = found["results"][ts.VARIABLE][0].minima[0]
        few = tuple(replace(o, role=rft.EXCLUDED) if 2 < o.record < 11 else o for o in chosen.observations)
        counts = mcs.run_fixed(found["plates"][ts.VARIABLE], replace(chosen, observations=few), best, found["ranges"])
        self.assertEqual([r["status"] for r in counts["rows"]], [mcs.NOT_ASSESSED])  # two frequencies for two parameters
        self.assertIn("cannot determine", counts["rows"][0]["reason"])
        counts = mcs.run_fixed(found["plates"][ts.VARIABLE], chosen, best, found["ranges"])
        self.assertEqual([r["fit_records"] for r in counts["rows"]], sorted({r["fit_records"] for r in counts["rows"]}))
        for row in counts["rows"]:
            self.assertAlmostEqual(row["candidate"]["values"]["E"] / 52000.0, 1.0, delta=1e-4)

    def test_t12_an_export_opens_again_without_solving_and_a_cancelled_run_has_no_result(self):
        pset, chosen, found = Shared.get()
        document = json.loads(json.dumps(ts.export_document(found, lambda method: rm.study_export_part(found, method))))
        path = Path(tempfile.mkdtemp()) / "study.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        with mock.patch.object(prf, "solve_ritz", side_effect=AssertionError("solved")):
            again = rm.open_study(path)
            self.assertEqual(ts.parameter_rows(again), ts.parameter_rows(found))
            self.assertEqual(tm.method_rows(again), tm.method_rows(found))
        self.assertEqual(again["profile"].points, found["profile"].points)
        stop = threading.Event()
        stop.set()
        self.assertIsNone(ts.run(pset, plate(), profile(), ts.FIXED_FORM, chosen, lambda *_a: None, cancel=stop))

    def test_t01_an_earlier_result_without_a_profile_is_a_uniform_one(self):
        pset, chosen, found = Shared.get()
        result, block = found["results"][ts.UNIFORM]
        document = json.loads(json.dumps(spe.export_document(result, block, None)))
        self.assertNotIn("thickness_shape", json.dumps(document))  # the uniform plate is written as it always was
        path = Path(tempfile.mkdtemp()) / "old.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        opened, _stability, again, _sources = rm.open_saved_fe(path)
        self.assertEqual((opened.status, again["plate"]["thickness_mm"]), (result.status, 0.875))
        self.assertEqual(rm.saved_extras(path, again), (None, None))
        alone = spe.run_estimation(pset, plate(), chosen)[0]  # the uniform part of a comparison is the ordinary estimate
        self.assertEqual(alone.status, result.status)
        self.assertAlmostEqual(alone.fitted["E1"] / result.fitted["E1"], 1.0, delta=1e-6)


class ModalFiles(unittest.TestCase):
    """T10 and the audit findings on units, positions and MAC."""

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp())

    def file(self, name, factor=1.0, description="SI", lost=(), twice=(), shift=0.0):
        """A plate of 500 mm with four records; ``factor``: file units in a metre, as dataset 164 states it."""
        import pyuff

        path = self.folder / name
        xs, ys = np.meshgrid(np.linspace(0.0, 0.5, 6), np.linspace(0.0, 0.3, 5))
        x, y = xs.ravel() * factor, ys.ravel() * factor
        nodes, zero = np.arange(1, x.size + 1), np.zeros(x.size, int)
        uff = pyuff.UFF(str(path))
        uff.write_sets(pyuff.prepare_164(units_code=9, units_description=description, temp_mode=1, length=factor, force=1.0, temp=1.0,
                                         temp_offset=273.15), "add")
        keep = ~np.isin(nodes, lost)
        uff.write_sets(pyuff.prepare_15(node_nums=nodes[keep], def_cs=zero[keep], disp_cs=zero[keep], color=zero[keep] + 1, x=x[keep],
                                        y=y[keep], z=0.0 * x[keep]), "add")
        if twice:
            at = np.isin(nodes, twice)
            uff.write_sets(pyuff.prepare_15(node_nums=nodes[at], def_cs=zero[at], disp_cs=zero[at], color=zero[at] + 1,
                                            x=x[at] + shift, y=y[at], z=0.0 * x[at]), "add")
        for k, f in enumerate((50.0, 50.2, 80.0, 120.0)):
            shape = np.cos((1 if k < 2 else k + 1) * 6.0 * xs.ravel()) * np.exp(0.3j)  # 1 and 2: one shape
            none = np.zeros(x.size, complex)
            uff.write_sets(pyuff.prepare_55(
                id1="PolyMAX", id2="synthetic", id3="x", id4="x", id5="x", model_type=1, analysis_type=3, data_ch=2, spec_data_type=11,
                data_type=5, n_data_per_node=3, load_case=1, mode_n=k + 1, eig=2 * np.pi * f * (-0.003 + 1j), modal_a=1 + 0j,
                modal_b=1 + 0j, node_nums=nodes, r1=none, r2=none, r3=shape, return_full_dict=True), "add")
        text = path.read_text()
        path.write_text(text.replace("        11         5         6", "        11         5         3"))
        return path

    def test_t10_five_hundred_millimetres_are_the_same_length_in_every_unit(self):
        from coordinate_calibration import UNIT_TO_METRES as calibration
        from ui_policy import UNIT_TO_METRES, experimental_unit_from_metadata
        from universal_reader import load_universal_modal_file

        for unit, factor, words in (("m", 1.0, "SI"), ("mm", 1000.0, "millimetres"), ("in", 1.0 / 0.0254, "inches"), ("mm", 1000.0, "x")):
            path = self.file(f"{unit}_{words}.unv", factor, words)
            data = load_universal_modal_file(path)
            named, source = experimental_unit_from_metadata(data.metadata)
            self.assertEqual(named, unit, source)
            widest = np.ptp(np.asarray(data.modes[0].coordinates)[:, 0])
            self.assertAlmostEqual(widest * UNIT_TO_METRES[named], 0.5, places=5)
            self.assertAlmostEqual(widest * calibration[named], 0.5, places=5)
            geometry = rm.read_standalone(path, threading.Event()).geometry  # the plate route of both windows
            self.assertAlmostEqual(np.ptp(geometry.xyz[:, 0]) * geometry.unit_mm, 500.0, places=2)
        _unit, source = experimental_unit_from_metadata({"length_scale": 1000.0, "units_description": "metres"})
        self.assertIn("verify", source)

    def test_t10_records_without_positions_keep_their_frequencies_and_have_no_shape_comparison(self):
        for name, more in (("lost.unv", {"lost": (4, 9)}), ("moved.unv", {"twice": (4,), "shift": 0.05})):
            pset = rm.read_standalone(self.file(name, **more), threading.Event())
            self.assertEqual([round(hz, 1) for _r, hz in pset.records], [50.0, 50.2, 80.0, 120.0], name)
            self.assertIsNone(pset.geometry, name)
            self.assertIn("position", pset.geometry_problem)
        same = rm.read_standalone(self.file("same.unv", twice=(4,)), threading.Event())  # written twice, one position
        self.assertIsNotNone(same.geometry)
        self.assertEqual(len(same.geometry.point_ids), 30)

    def test_t10_a_record_picked_twice_is_named_and_an_undefined_mac_is_not_a_number(self):
        pset = rm.read_standalone(self.file("twice.unv"), threading.Event())
        self.assertEqual([(later, earlier) for later, earlier, _mac in spe.repeated_records(pset)], [(2, 1)])
        nothing = rre.modal_assurance_criterion(np.zeros(5), np.ones(5))
        self.assertTrue(nothing is None or not math.isfinite(nothing))
        self.assertEqual((rm._mac(None), rm._mac(0.0)), ("—", rm._mac(0.0)))
        self.assertNotEqual(rm._mac(0.0), "—")  # a true zero stays a number
        self.assertEqual(mac_text(None), "—")


try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # the core installation has no Qt
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class Window(unittest.TestCase):
    """The same editor and the same comparison in both windows; offscreen."""

    @classmethod
    def setUpClass(cls):
        from new_gui.theme import create_application
        from test_plate_direct_estimation import write_modal_file

        cls.app = QApplication.instance() or create_application([])
        cls.folder = Path(tempfile.mkdtemp())
        cls.modal = write_modal_file(cls.folder / "plate.unv", hertz(td.variable_plate(plate(), profile())))

    def setUp(self):
        from new_gui_preview.window import PreviewWindow

        self.window = PreviewWindow(ask_confirm=lambda _title, _text: True)
        self.window.ask_close = lambda _unsaved: True
        self.window.show()
        self.session, self.engine = self.window.session, self.window.session.engine
        self.setup = self.window.pages["Setup"]
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        for key, text in {"length": "300", "width": "200", "thickness": "0.875", "mass": "118", "nu12": "0.05"}.items():
            self.setup.fields[key].setText(text)
        self.setup.origin.choose("specimen")
        self.setup.nu_kind.choose(rre.DECLARED)
        self.setup.numbers["degree"][1].setText("10")
        self.session.set_mode("tied")
        self.assertTrue(self.session.load(str(self.modal)))
        self.wait()

    def go(self):
        for _ in range(8):
            self.app.processEvents()

    def wait(self):
        end = time.monotonic() + 60.0
        while self.session.busy():
            self.assertLess(time.monotonic(), end)
            self.app.processEvents()
            time.sleep(0.005)
        self.go()

    def compare(self, method=ts.COMPARE):
        self.setup.editor.take_text(table())
        self.setup.editor.method.setCurrentIndex(self.setup.editor.method.findData(method))
        self.go()
        self.assertEqual(self.session.missing(), [])
        self.assertTrue(self.session.calculate(), self.session.message())

    def test_both_methods_are_compared_kept_and_reopened(self):
        self.compare()
        self.wait()
        results = self.window.pages["Results"]
        self.assertEqual(results.view.method, ts.UNIFORM)
        self.assertIn(("Validation", "none"), results.view.status)
        uniform = self.engine.result
        self.assertTrue(self.window.unsaved())
        results.method.buttons[ts.VARIABLE].click()
        self.go()
        self.assertAlmostEqual(self.engine.result.fitted["E1"] / 52000.0, 1.0, delta=1e-4)
        path = self.folder / "both.json"
        self.assertTrue(self.session.export(str(path)), self.session.message())
        self.assertFalse(self.window.unsaved())
        # other thickness points: the measured part goes, the uniform result stays as it was
        self.setup.editor.take_text(table(((0, 0, 0.9), (1, 0, 0.02))))
        self.go()
        self.assertIsNone(self.engine.thickness_study)
        self.assertEqual(self.engine.result.fitted, uniform.fitted)
        with mock.patch.object(prf, "solve_ritz", side_effect=AssertionError("solved")):
            self.assertEqual(self.session.open_saved(str(path)), "")
            self.go()
            self.assertTrue(results.view.saved)
            results.method.buttons[ts.VARIABLE].click()
            self.go()
            self.assertEqual(results.view.parameters[0][1], "52.00 GPa")
        self.assertTrue(self.engine.use_saved_thickness())
        self.assertEqual(len(self.engine.thickness.rows), 20)

    def test_an_unusable_profile_stops_only_what_needs_it(self):
        editor = self.setup.editor
        editor.take_text("x_mm,y_mm,thickness_mm\n0,0,0.8\n100,0,0.85\n300,0,0.9")
        self.go()
        self.assertEqual(self.session.missing(), [])  # the uniform plate does not read the points
        editor.method.setCurrentIndex(editor.method.findData(ts.VARIABLE))
        self.go()
        self.assertIn("thickness profile", self.session.missing()[0][1])
        self.assertFalse(self.session.calculate())
        self.assertFalse(editor.take_text("x,y,thickness\n0,0,1"))
        self.assertEqual(len(self.engine.thickness.rows), 3)  # a refused table changes nothing

    def test_a_cancelled_comparison_and_an_answer_for_other_points(self):
        self.compare()
        self.assertTrue(self.session.cancel())
        self.wait()
        self.assertIsNone(self.engine.thickness_study)
        self.assertFalse(self.session.has_result())
        self.compare()
        self.engine.thickness.rows[0]["thickness_mm"] = "0.91"  # changed while it runs: the editor itself is locked
        self.wait()
        self.assertIsNone(self.engine.thickness_study)
        self.assertEqual(self.engine.result.fitted["E1"] < 50000.0, True)  # the uniform result, which does not depend on them
        self.assertIn("only the uniform result", self.engine.state.text())

    def test_f1_the_checks_of_the_displayed_solution_are_kept_and_an_answer_for_other_entries_is_dropped(self):
        self.compare()
        self.wait()
        results = self.window.pages["Results"]
        results.method.buttons[ts.VARIABLE].click()
        self.go()
        self.assertTrue(self.engine.run_solution_check())
        self.assertTrue(self.session.cancel())  # a check is cancelled; the result stays
        self.wait()
        self.assertEqual(self.engine.basis_checks, {})
        self.assertIsNotNone(self.engine.thickness_study)
        self.assertTrue(self.engine.run_solution_check())
        self.wait()
        self.assertEqual(list(self.engine.basis_checks), [1])
        path = self.folder / "checked.json"
        self.assertTrue(self.session.export(str(path)), self.session.message())
        with mock.patch.object(prf, "solve_ritz", side_effect=AssertionError("solved")):
            self.assertEqual(self.session.open_saved(str(path)), "")
            self.go()
        self.assertEqual(list(self.engine.thickness_study["convergence"][ts.VARIABLE]), [1])

    def test_f1_a_result_of_other_entries_is_never_shown_as_theirs(self):
        self.compare()
        self.engine.search_bounds = {"E": ("40000", "60000")}  # changed while it runs: the fields themselves are locked
        self.wait()
        self.assertIsNone(self.engine.thickness_study)
        self.assertIsNone(self.engine.result)
        self.assertEqual(self.engine.state.text(), rm.STALE_TEXT)


if __name__ == "__main__":
    unittest.main()
