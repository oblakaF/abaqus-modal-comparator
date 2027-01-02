"""ABM-PLATE-H-01-F1: the corrections of the thickness comparison, each by what it must do (A01 to A12).

Everything is synthetic: made here from known constants or from small orthonormal bases. No Abaqus, no measured data."""

from __future__ import annotations

import copy
from dataclasses import replace
import json
import math
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np

import test_plate_thickness as base
from test_plate_thickness import CONSTANTS, DEGREE, PLANE, Shared, hertz, plate, profile, rft, rm, rre, spe, td, tm, ts
from test_plate_direct_estimation import measured, request
from test_plate_direct_shape_review import SAME_SESSION, document as points_document, grid, modal_set, mode, ritz_at
from services import mode_continuation as mc
from services import mode_count_stability as mcs
from services import orthotropic_nu_profile as onp
from services import plate_ritz_forward as prf

FREE_TRUTH = (60000.0, 20000.0, 4000.0)


def toy(vectors, clusters=(), cut=False):
    return SimpleNamespace(coefficients=np.asarray(vectors, float), clusters=tuple(clusters), window_cuts_cluster=cut)


def exported(study) -> dict:
    return json.loads(json.dumps(ts.export_document(study, lambda method: rm.study_export_part(study, method)), allow_nan=False))


def reopened(document) -> dict:
    path = Path(tempfile.mkdtemp()) / "study.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with mock.patch.object(prf, "solve_ritz", side_effect=AssertionError("solved")):
        return rm.open_study(path)


class Free:
    """One fit with E1, E2 and G12 free, read by several tests."""

    _found = None

    @classmethod
    def get(cls):
        if cls._found is None:
            pset = measured(hertz(plate(), 10, constants=FREE_TRUTH))
            chosen = request(pset, rft.FREE, degree=DEGREE)
            cls._found = pset, chosen, *spe.run_estimation(pset, plate(), chosen)
        return cls._found


class Continuation(unittest.TestCase):
    def follow(self, solve, ranks=(1, 2, 3)):
        return mc.follow(solve, np.eye(6), 3, ranks)["ranks"]

    def test_a01_modes_are_followed_by_shape_through_crossings_clusters_and_cut_windows(self):
        unit = np.eye(6)
        crossing = self.follow(lambda t: toy(unit if t < 0.5 else unit[:, [0, 2, 1, 3, 4, 5]]))
        self.assertEqual([(crossing[r]["status"], crossing[r]["rank"]) for r in (1, 2, 3)],
                         [(mc.FOLLOWED, 1), (mc.FOLLOWED, 3), (mc.FOLLOWED, 2)])

        def turned(angle):
            out, c, s = unit.copy(), math.cos(angle), math.sin(angle)
            out[1:3, 1:3] = [[c, -s], [s, c]]
            return out

        # equal frequencies at the start, on the way and at the end: the pair is one group and has no single partner
        for name, solve in (("start", lambda t: toy(unit if t == 0.0 else turned(0.7), ((1, 2),) if t == 0.0 else ())),
                            ("on the way", lambda t: toy(unit if t < 0.4 else turned(0.7), ((1, 2),) if 0.35 < t < 0.45 else ())),
                            ("end", lambda t: toy(unit if t < 1.0 else turned(0.7), ((1, 2),) if t == 1.0 else ()))):
            found = self.follow(solve)
            self.assertEqual(found[1]["status"], mc.FOLLOWED, name)
            for rank in (2, 3):
                self.assertEqual((found[rank]["status"], found[rank]["rank"], found[rank]["group"]), (mc.GROUP, None, [2, 3]), name)
        cut = self.follow(lambda t: toy(unit[:, :3], ((1, 2),), cut=True))
        self.assertEqual([cut[r]["status"] for r in (1, 2, 3)], [mc.FOLLOWED, mc.AMBIGUOUS, mc.AMBIGUOUS])
        gone = self.follow(lambda t: toy(unit[:, :4] if t == 0.0 else unit[:, [0, 1, 4, 3]]))
        self.assertEqual((gone[3]["status"], gone[3]["rank"], gone[2]["status"]), (mc.LOST, None, mc.FOLLOWED))

    def test_a02_an_unresolved_mode_has_no_frequency_difference_anywhere(self):
        square = plate(length_mm=300.0, width_mm=300.0)
        terms = ((0, 0, 0.85), (1, 0, 0.05))
        wide = td.plate_of_terms(square, terms)
        plates = {ts.UNIFORM: square, ts.CONTROL: replace(square, thickness_mm=0.85), ts.VARIABLE: wide}
        observations = [rft.Observation(r, 10.0 * r, rft.FIT, r) for r in range(1, 9)]
        found = ts.direct(plates, terms, {"E": 52000.0, "G12": 4200.0, "nu12": 0.05}, {r: r for r in range(1, 9)}, observations, 8,
                          "square", ts.UNIFORM)
        rows = {row["record"]: row for row in found["rows"]}
        self.assertEqual({row["link"] for row in rows.values()}, {ts.FOLLOWED, ts.CLUSTERED})
        for record, cells in zip(rows, tm.direct_rows(found)):
            if rows[record]["link"] == ts.FOLLOWED:
                continue
            self.assertIsNone(rows[record]["v_hz"])
            self.assertNotIn("%", "".join(cells))
            self.assertFalse([c for c in cells if c.startswith(("+", "-"))], cells)
        # the same in a saved file: a difference written beside an unresolved link is refused
        _pset, _chosen, study = Shared.get()
        document = exported(study)
        document["direct"][0]["rows"][3]["link"] = ts.AMBIGUOUS
        with self.assertRaises(rft.TuningRefused):
            reopened(document)


class Candidates(unittest.TestCase):
    def test_a03_the_poisson_ratio_of_a_turned_solution_follows_its_own_moduli(self):
        pset, chosen, result, _block = Free.get()
        minimum = dict(result.minima[0], orientation=rft.TURNED)
        minimum["nu12"] = 0.05 * minimum["values"]["E1"] / minimum["values"]["E2"]
        ranges = [(n, *result.initialization["bounds"][n]) for n in ("E1", "E2", "G12")]
        found = rft.refine_from(rre.plate_inputs(replace(plate(), mass_g=121.0)), chosen, minimum, 0.05, ranges)
        self.assertTrue(found["success"], found["message"])
        self.assertEqual((found["orientation"], found["nu12_material"]), (rft.TURNED, 0.05))
        self.assertAlmostEqual(found["nu12"] / (0.05 * found["values"]["E1"] / found["values"]["E2"]), 1.0, delta=1e-12)
        self.assertGreater(abs(found["nu12"] / minimum["nu12"] - 1.0), 1e-4)  # not the one it started with
        self.assertEqual((result.minima[0]["orientation"], result.minima[0]["nu12_material"]), (rft.AS_STATED, 0.05))

    def test_a04_stated_ranges_stay_and_partial_ones_give_both_methods_one_search(self):
        pset, chosen, study = Shared.get()
        minimum = study["results"][ts.UNIFORM][0].minima[0]
        ranges = [("E", 46000.0, 48000.0), ("G12", 3500.0, 4300.0)]
        thin = rre.plate_inputs(plate(thickness_mm=0.80))  # its E lies about 30 % higher, outside the range
        held = rft.refine_from(thin, chosen, minimum, 0.05, ranges, None, ("E",))
        np.testing.assert_allclose(held["range"]["E"], [46000.0, 48000.0], rtol=1e-12)
        self.assertLessEqual(held["values"]["E"], 48000.0 * (1 + 1e-9))
        self.assertIn("E", " ".join(held["at_bound"]))
        self.assertGreater(held["range"]["G12"][1], 4300.0)  # this one came from the data and may give way
        partial = replace(chosen, bounds=(("E", 45000.0, 60000.0),))
        found = base.study(pset, partial)
        self.assertTrue(found["search_range_common"])
        used = [found["results"][m][0].initialization["bounds"] for m in (ts.UNIFORM, ts.VARIABLE)]
        self.assertEqual(used[0], used[1])
        np.testing.assert_allclose(used[0]["E"], [45000.0, 60000.0], rtol=1e-12)
        self.assertEqual(found["stated"], ["E"])
        for method in (ts.UNIFORM, ts.VARIABLE):  # the common range of G12 is the program's, not the user's
            self.assertEqual(found["results"][method][0].initialization["domain"]["stated"], ["E"])
            self.assertEqual(study["results"][method][0].initialization["domain"]["stated"], [])

    def test_a05_each_candidate_has_the_diagnostics_of_its_own_point(self):
        _pset, chosen, result, _block = Free.get()
        self.assertGreater(len(result.minima), 1)
        for minimum in result.minima:
            own, x = minimum["diagnostics"], np.log([minimum["values"][n] for n in ("E1", "E2", "G12")])
            problem = rft._Problem(rre.plate_inputs(plate()), ("E1", "E2", "G12"), chosen.fit_rows(), DEGREE, None, None)
            problem = problem.turned() if minimum["orientation"] == rft.TURNED else problem
            central = np.column_stack([(problem.residual(x + 1e-5 * e) - problem.residual(x - 1e-5 * e)) / 2e-5 for e in np.eye(3)])
            written = np.array([[row[n] for n in ("E1", "E2", "G12")] for row in own["jacobian"]])
            np.testing.assert_allclose(written, central, atol=1e-6)
            singular = np.linalg.svd(central, compute_uv=False)
            self.assertAlmostEqual(own["condition_number"] / (singular[0] / singular[-1]), 1.0, delta=1e-3)
            fit = [row["ln"] for row in own["rows"] if row["role"] == rft.FIT]
            self.assertAlmostEqual(0.5 * sum(v * v for v in fit), minimum["cost"], delta=1e-12)
        self.assertNotAlmostEqual(*(m["diagnostics"]["condition_number"] for m in result.minima[:2]), places=6)
        self.assertNotEqual(tm.diagnostic_rows(result.minima[0], result.parameter_names),
                            tm.diagnostic_rows(result.minima[1], result.parameter_names))

    def test_a06_the_coverage_of_both_orientations_is_stated_and_every_attempt_kept(self):
        _pset, _chosen, result, _block = Free.get()
        coverage = result.initialization["orientation_search"]
        self.assertTrue(coverage["comparable"])
        self.assertEqual(coverage["stated"]["starts"] + coverage["turned"]["starts"], len(result.starts))
        self.assertGreater(coverage["turned"]["starts"], 0)
        for attempt in result.starts:
            self.assertTrue({"source", "start", "values", "cost", "success", "message", "rotated"} <= set(attempt))


class Comparison(unittest.TestCase):
    def test_a07_both_methods_are_measured_over_the_same_records(self):
        def row(record, role, u, v):
            return {"record": record, "role": role, "exp_hz": 100.0, "u_hz": u, "v_hz": v}

        found = ts.summary([row(1, rft.FIT, 101.0, 100.0), row(2, rft.FIT, 150.0, None), row(3, rft.FIT, None, 100.0),
                            row(4, rft.FIT, 101.0, 100.0), row(5, rft.HOLDOUT, 120.0, None)])
        fit, held = found[rft.FIT], found[rft.HOLDOUT]
        self.assertEqual((fit["count_u"], fit["count_v"], fit["count_common"]), (3, 3, 2))
        self.assertAlmostEqual(fit["u_rms"], math.log(1.01), places=12)  # record 2 has no V frequency: in neither number
        self.assertEqual((held["count_u"], held["count_v"], held["count_common"], held["u_rms"], held["v_max"]), (1, 0, 0, None, None))

    def test_a08_the_control_of_the_area_mean_is_the_exact_scaling_within_the_ranges(self):
        pset, chosen, study = Shared.get()
        own = ts.control(study, 1)
        self.assertTrue(own["available"])
        fitted, _block = spe.run_estimation(pset, study["plates"][ts.CONTROL], chosen)  # an independent search on U_A
        self.assertAlmostEqual(own["values"]["E"] / fitted.fitted["E1"], 1.0, delta=1e-6)
        self.assertAlmostEqual(own["values"]["G12"] / fitted.fitted["G12"], 1.0, delta=1e-6)
        scaled = hertz(study["plates"][ts.CONTROL], constants=(own["values"]["E"],) * 2 + (own["values"]["G12"],))
        u = study["results"][ts.UNIFORM][0].fitted
        np.testing.assert_allclose(scaled, hertz(plate(), constants=(u["E1"], u["E2"], u["G12"])), rtol=1e-9)
        tight = dict(study, ranges=[["E", 45000.0, 50000.0], ["G12", 2000.0, 9000.0]])
        refused = ts.controls(tight)[0]
        self.assertEqual((refused["available"], refused["values"]), (False, None))
        self.assertIn("outside its range", refused["reason"])
        self.assertTrue(all(row["u_a"] is None for row in ts.parameter_rows(dict(tight, controls=[refused]))))

    def test_a09_basis_and_material_axes(self):
        _pset, _chosen, study = Shared.get()
        found = ts.convergence(study, ts.VARIABLE, 1)
        self.assertIn("not fitted again", tm.basis_text(found))
        self.assertTrue(tm.basis_rows(found))
        nu, at, step = 0.05, np.array([20000.0, 60000.0, 4000.0]), 1e-4

        def logs(E1, E2, G12, along_x):
            return np.log(hertz(plate(nu12=along_x), 6, 8, (E1, E2, G12)))

        def slope(move):
            return (move(step) - move(-step)) / (2 * step)

        x = nu * at[0] / at[1]
        plain = {n: slope(lambda d, k=k: logs(*(at * np.exp(d * np.eye(3)[k])), x)) for k, n in enumerate(("E1", "E2", "G12"))}
        plain["nu12"] = slope(lambda d: logs(*at, x + d))
        along = spe.material_sensitivity(plain, {"E1": at[0], "E2": at[1], "nu12": x})
        for k, name in enumerate(("E1", "E2", "G12")):  # the material holds ITS nu12, so the one along x moves with the moduli
            def turned(d, k=k):
                E = at * np.exp(d * np.eye(3)[k])
                return logs(*E, nu * E[0] / E[1])

            np.testing.assert_allclose(along[name], slope(turned), atol=1e-6)
        np.testing.assert_allclose(along["nu12"], slope(lambda d: logs(*at, (nu + d) * at[0] / at[1])), atol=1e-6)


class Records(unittest.TestCase):
    def test_a10_doubtful_records_are_named_and_peaks_are_refused(self):
        def record(number, **facts):
            return SimpleNamespace(number=number, metadata=facts)

        pairs, sha = [(1, 50.0), (2, 80.0)], "0" * 64
        doubtful = spe.modal_set(experimental_file="a.unv", experimental_sha256=sha, records=pairs, modes=[
            record(1, record_classification="MODE", dataset_55_record_id="55-1"),
            record(2, record_classification=spe.AMBIGUOUS_RECORD, dataset_55_record_id="55-2", record_classification_reason="no damping")])
        self.assertEqual(doubtful.ambiguous, {2: "no damping"})
        self.assertEqual([row[2] for row in doubtful.source["records_read"]], ["55-1", "55-2"])
        for facts in ({"source": "FRF peak"}, {"provisional": True}):
            with self.assertRaisesRegex(rre.EstimationRefused, "unconfirmed FRF peak"):
                spe.modal_set(experimental_file="a.unv", experimental_sha256=sha, records=pairs, modes=[record(1, **facts), record(2)])


class Saved(unittest.TestCase):
    def test_a11_a_saved_comparison_is_checked_in_every_part_and_opens_without_a_solve(self):
        _pset, _chosen, study = Shared.get()
        document = exported(study)
        again = reopened(document)
        self.assertEqual(ts.parameter_rows(again), ts.parameter_rows(study))
        self.assertEqual(ts.summary(ts.method_rows(again)), ts.summary(ts.method_rows(study)))

        def plates(d):
            d["plates"]["V"]["thickness_mm"] *= 1.01

        def mass(d):
            d["plates"]["U"]["mass_g"] = 120.0

        def role(d):
            d["assignments"][0][2] = rft.HOLDOUT

        def hz(d):
            d["assignments_v"][0][1] *= 1.1

        def control(d):
            d["controls"][0]["values"]["E"] *= 1.01

        def ranges(d):
            d["ranges"][0][1] = -1.0

        def missing(d):
            del d["results"]["V"]

        def stiffness(d):
            d["results"]["V"][spe.COMPARISON_KEY]["solutions"][0]["stiffness"]["D11"] *= 1.01

        def swapped(d):
            d["results"]["V"], d["results"]["U"] = d["results"]["U"], d["results"]["V"]

        def infinite(d):
            d["influence"]["1"][0]["frequency_change"] = "many"

        for change in (plates, mass, role, hz, control, ranges, missing, stiffness, swapped, infinite):
            damaged = copy.deepcopy(document)
            change(damaged)
            with self.subTest(change=change.__name__), self.assertRaises(rft.TuningRefused):
                reopened(damaged)


class Workflow(unittest.TestCase):
    def test_a12_reviewed_branches_are_carried_to_the_measured_plate_and_cancellation_leaves_nothing(self):
        true = td.variable_plate(plate(), profile())
        ids, xy = grid(true, 9, 7)
        hz, shapes = ritz_at(true, xy, CONSTANTS, count=12, degree=DEGREE)
        uniform = plate(reference=(50000.0, 50000.0, 4500.0))
        pset = modal_set([mode(k + 1, hz[k], ids, shapes[:, k] * np.exp(0.4j * k)) for k in range(9)])
        tracking = points_document(ids, xy, uniform), SAME_SESSION
        review = spe.shape_review(pset, *tracking, uniform, DEGREE)
        declared = {row["record"]: row["best_rank"] for row in review["records_review"]}
        chosen = rft.TuningRequest(rft.observations_by_rank(pset.records, holdout=(8, 9), declared=declared), rft.TIED, rft.DECLARED,
                                   degree=DEGREE)

        def run(**more):
            return ts.run(pset, uniform, profile(), ts.FIXED_FORM, chosen, None, *tracking, review=review, tracking=tracking, **more)

        found = run()
        self.assertEqual(found["incomplete"], "")
        result, block = found["results"][ts.VARIABLE]
        self.assertTrue(spe.is_tracked(block))
        self.assertAlmostEqual(result.fitted["E1"] / CONSTANTS[0], 1.0, delta=1e-4)
        self.assertEqual(ts.correspondence_text(found), ts.BRANCH_COMPARISON)
        self.assertEqual(found["influence"][1][0]["status"], ts.NOT_TRACKED_REFIT)  # said, not replaced by a rank refit
        with self.assertRaises(rre.EstimationRefused):
            mcs.run_fixed(found["plates"][ts.VARIABLE], replace(chosen, tracked_spectrum=object()), result.minima[0], found["ranges"])
        real = ts.follow_modes

        def lost(*args, **more):
            out = real(*args, **more)
            out["ranks"][next(iter(out["ranks"]))].update(status=ts.LOST, rank=None)
            return out

        with mock.patch.object(ts, "follow_modes", lost):
            with self.assertRaisesRegex(rre.EstimationRefused, "not compared with whatever mode has its old rank"):
                ts._carried(found["plates"], found["facts"]["terms"], chosen, None, None)
        stop = threading.Event()
        calls = []

        def counted(_count):
            calls.append(1)
            if len(calls) == 3:
                stop.set()

        self.assertIsNone(run(cancel=stop, progress=counted))
        _pset, _chosen, study = Shared.get()
        self.assertIsNone(ts.influence(study, 1, stop))
        self.assertIsNone(ts.convergence(study, ts.VARIABLE, 1, stop))

    def test_a12_the_mode_count_check_estimates_the_poisson_ratio_too(self):
        pset = measured(hertz(plate(nu12=0.1), 8, 8))
        asked = onp.ProfileRequest(plate(), tuple(rft.observations_by_rank(pset.records, holdout=(7, 8))), 0.1, 4200.0 / 52000.0, 8,
                                   nu_step=0.1, ln_ratio_step=0.1)
        found = mcs.run_nu(asked, {"E": 52000.0, "G12": 4200.0, "nu": 0.1})
        self.assertEqual(found["parameters"], ["E", "G12", "nu12"])
        done = [row for row in found["rows"] if row["status"] == mcs.ASSESSED]
        self.assertTrue(done, found["rows"])
        self.assertAlmostEqual(done[-1]["candidate"]["values"]["nu12"], 0.1, delta=1e-3)
        self.assertEqual(found["holdout_records"], [7, 8])
        self.assertEqual(mcs.from_document(json.loads(json.dumps(found)))["parameters"], found["parameters"])


if __name__ == "__main__":
    unittest.main()
