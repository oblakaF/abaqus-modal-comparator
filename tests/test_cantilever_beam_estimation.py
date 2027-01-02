"""CANTILEVER-BEAM-ESTIMATION-01: analytical identification of a cantilever beam's bending stiffness.

Synthetic beams only. The "measured" frequencies and shapes are those of the ideal clamped-free Euler-Bernoulli beam at
a KNOWN modulus, density and geometry that the route is never told; it gets the modal set, the entered free length,
geometry and mass, and the user's assignments. What is checked:

* the analytical solution itself (the eigenvalues, the boundary conditions and the orthogonality of the shapes);
* the unknown Young's modulus, the density and EI are recovered exactly, with no material value entered anywhere;
* HOLDOUT frequencies are predicted and take no part in the estimate;
* a missing mass or an incomplete geometry makes the quantities that need it NOT_AVAILABLE, and nothing is filled in;
* a wrong correspondence is seen in the frequencies and in the shapes, and no record is paired or dropped by the program;
* reversed excitation directions are handled only as the user documents them;
* the exact sensitivity to the free length and the geometry;
* a result is exported and reopened, recomputed from its saved inputs;
* the page runs the workflow in the real window, and the plate route beside it is untouched.
"""

from __future__ import annotations

from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from plate_forward_support import AbaqusForbiddenMixin  # noqa: E402
from services import beam_analytical_estimation as bae  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402

# the hidden truth of the synthetic beam: a material that is no steel, aluminium or CFRP value of any table
E_TRUE, RHO_TRUE = 3.37e9, 1183.0  # Pa, kg/m^3
L, LC, B, H = 180.0, 30.0, 20.0, 1.2  # mm: free length, clamped length, width, thickness
MASS_G = RHO_TRUE * (L + LC) * B * H * 1.0e-9 * 1000.0
EI_PER_MU = E_TRUE * (H * 1.0e-3) ** 2 / (12.0 * RHO_TRUE)
ALL = ("free_length", "clamped_length", "width", "thickness", "mass")
SOURCE = {"experimental_file": "beam.unv", "experimental_sha256": "a" * 64, "modal_set_title": "synthetic"}
POINTS = [str(4 + k) for k in range(10)]  # hammer points, numbered like nodes of a test file
X_MM = np.array([175.0, 160.0, 145.0, 130.0, 115.0, 92.5, 75.0, 60.0, 45.0, 30.0])  # distance from the clamp
SIGNS = tuple((point, 1 if k == 0 else -1) for k, point in enumerate(POINTS))  # the first hit the other way


def beam_of(**changes) -> bae.Beam:
    values = dict(free_length_mm=L, clamped_length_mm=LC, width_mm=B, thickness_mm=H, mass_g=MASS_G,
                  inputs_source="synthetic measurement sheet")
    values.update(changes)
    entered = [name for name, attribute, _unit in bae.INPUTS if values.get(attribute) is not None]
    values.setdefault("categories", tuple((name, bae.MEASURED) for name in entered))
    return bae.Beam(**values)


def records(count=5) -> list:
    return [(n, hz) for n, hz in enumerate(bae.frequencies(EI_PER_MU, L * 1.0e-3, count), start=1)]


def measured_shapes(count=5, with_directions=True) -> np.ndarray:
    """Residues of a roving hammer: the shape at the hammer points, each multiplied by the direction of its hit when
    the file does not carry the directions, with a common complex phase per record."""
    shapes = np.array([bae.mode_shape(n, X_MM / L) for n in range(1, count + 1)])
    if with_directions:
        shapes = shapes * np.array([sign for _point, sign in SIGNS])[np.newaxis, :]
    return shapes * np.exp(1j * (0.2 + 0.4 * np.arange(count)))[:, np.newaxis]


def measurement(**changes) -> bae.Measurement:
    values = dict(kind=bae.ROVING_EXCITATION, positions_mm=tuple(zip(POINTS, X_MM.tolist())), signs=SIGNS,
                  signs_applied_in_file=False, transverse_stated=True, reciprocity_stated=True,
                  response_position_mm=100.0, evidence="synthetic test sheet")
    values.update(changes)
    return bae.Measurement(**values)


DECLARED = {1: (1, "FIT"), 2: (2, "FIT"), 3: (3, "FIT"), 4: (4, "HOLDOUT"), 5: (5, "HOLDOUT")}


def estimate(beam=None, declared=None, shapes=True, **more) -> dict:
    given = (POINTS, measured_shapes()) if shapes else None
    return bae.run_estimation(SOURCE, records(), beam or beam_of(), declared or DECLARED, given,
                              more.pop("measurement", measurement() if shapes else None), **more)


class AnalyticalSolutionTests(unittest.TestCase):
    def test_the_eigenvalues_solve_the_characteristic_equation(self):
        roots = bae.eigenvalues(8)
        for known, value in zip((1.875104068711961, 4.694091132974175, 7.854757438237613, 10.995540734875467), roots):
            self.assertAlmostEqual(value, known, places=12)
        for n, value in enumerate(roots, start=1):
            self.assertLess(abs(math.cos(value) * math.cosh(value) + 1.0), 1.0e-6 * math.cosh(value))
            self.assertAlmostEqual(value, (n - 0.5) * math.pi, delta=0.31)

    def test_the_shapes_satisfy_the_clamped_free_conditions_and_are_orthogonal(self):
        xi = np.linspace(0.0, 1.0, 20001)
        step = xi[1] - xi[0]
        shapes = [bae.mode_shape(n, xi) for n in range(1, 7)]
        for n, shape in enumerate(shapes, start=1):
            self.assertAlmostEqual(shape[0], 0.0, places=12)  # no deflection at the clamp
            self.assertAlmostEqual(shape[-1], 1.0, places=12)  # scaled to the free end
            slope, curvature = np.gradient(shape, step), np.gradient(np.gradient(shape, step), step)
            self.assertLess(abs(slope[0]), 2.0e-3 * n ** 2)  # no slope at the clamp
            self.assertLess(abs(curvature[-3]), 2.0e-2 * n ** 3)  # no moment at the free end
            self.assertEqual(int(np.sum(shape[1:-1][:-1] * shape[1:-1][1:] < 0.0)), n - 1)  # n - 1 nodes
        for i in range(6):
            for j in range(i):
                self.assertLess(abs(np.trapezoid(shapes[i] * shapes[j], dx=step)), 1.0e-6)

    def test_the_frequencies_follow_the_closed_form_and_its_scaling(self):
        hz = bae.frequencies(EI_PER_MU, L * 1.0e-3, 4)
        self.assertAlmostEqual(hz[0], 1.875104068711961 ** 2 / (2 * math.pi * 0.18 ** 2) * math.sqrt(EI_PER_MU), places=9)
        self.assertAlmostEqual(hz[1] / hz[0], 6.2669, places=3)
        self.assertAlmostEqual(hz[2] / hz[0], 17.5475, places=3)
        doubled = bae.frequencies(EI_PER_MU, 2 * L * 1.0e-3, 4)
        self.assertTrue(np.allclose(np.array(hz) / np.array(doubled), 4.0))  # f ~ 1 / L^2


class RecoveryTests(AbaqusForbiddenMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.block = estimate()

    def test_the_unknown_modulus_density_and_stiffness_are_recovered_exactly(self):
        q = self.block["quantities"]
        self.assertAlmostEqual(q["E"]["value"] / E_TRUE, 1.0, places=12)
        self.assertAlmostEqual(q["density"]["value"] / RHO_TRUE, 1.0, places=12)
        self.assertAlmostEqual(q["EI_per_mu"]["value"] / EI_PER_MU, 1.0, places=12)
        inertia = B * 1.0e-3 * (H * 1.0e-3) ** 3 / 12.0
        self.assertAlmostEqual(q["EI"]["value"] / (E_TRUE * inertia), 1.0, places=12)
        self.assertAlmostEqual(q["mu"]["value"] / (RHO_TRUE * B * H * 1.0e-6), 1.0, places=12)
        self.assertAlmostEqual(q["E_per_rho"]["value"] / (E_TRUE / RHO_TRUE), 1.0, places=12)
        self.assertEqual(self.block["presentation"], {"verdict": bae.CONDITIONAL_ESTIMATE, "reasons": []})

    def test_no_material_property_is_entered_or_assumed(self):
        self.assertEqual(set(bae.Beam.__dataclass_fields__), {"free_length_mm", "clamped_length_mm", "width_mm",
                                                              "thickness_mm", "mass_g", "categories", "inputs_source", "note"})
        source = (ROOT / "src" / "services" / "beam_analytical_estimation.py").read_text(encoding="utf-8")
        for constant in ("7850", "7800", "210e9", "2.1e11", "200e9", "2700", "69e9", "70e9"):
            self.assertNotIn(constant, source)  # no steel or aluminium value anywhere in the service
        statements = {row[0]: row for row in self.block["statements"]}
        self.assertEqual(statements["6. Material properties"][1], "NONE ENTERED OR ASSUMED")
        self.assertIn("NO_MATERIAL_PROPERTY_ASSUMED", self.block["label"])
        self.assertIn("NOT_A_MATERIAL_PROPERTY", self.block["label"])
        self.assertEqual(statements["7. Physical validity"][1], rft.NOT_ESTABLISHED)

    def test_another_material_and_geometry_is_recovered_too(self):
        """The same route on a stiff, dense, short beam: nothing in it leans on one material."""
        e, rho, length, clamp, b, h = 1.93e11, 7412.0, 95.0, 12.0, 12.5, 0.48
        c = e * (h * 1.0e-3) ** 2 / (12.0 * rho)
        hz = bae.frequencies(c, length * 1.0e-3, 4)
        beam = beam_of(free_length_mm=length, clamped_length_mm=clamp, width_mm=b, thickness_mm=h,
                       mass_g=rho * (length + clamp) * b * h * 1.0e-6)
        block = bae.run_estimation(SOURCE, list(enumerate(hz, start=1)), beam,
                                   {1: (1, "FIT"), 2: (2, "FIT"), 3: (3, "HOLDOUT"), 4: (4, "HOLDOUT")})
        self.assertAlmostEqual(block["quantities"]["E"]["value"] / e, 1.0, places=11)
        self.assertAlmostEqual(block["quantities"]["density"]["value"] / rho, 1.0, places=11)

    def test_holdout_frequencies_are_predicted_and_take_no_part_in_the_estimate(self):
        rows = {row["record"]: row for row in self.block["rows"]}
        for record in (4, 5):
            self.assertEqual(rows[record]["role"], bae.HOLDOUT)
            self.assertAlmostEqual(rows[record]["relative"], 0.0, places=12)
        quality = self.block["fit_quality"]
        self.assertEqual((quality["fit_count"], quality["holdout_count"]), (3, 2))
        self.assertEqual(quality["holdout_verdict"], rft.HOLDOUT_WITHIN)
        shifted = records()
        shifted[3] = (4, shifted[3][1] * 1.08)  # only a HOLDOUT frequency is changed
        moved = bae.run_estimation(SOURCE, shifted, beam_of(), DECLARED)
        self.assertEqual(moved["estimate"]["EI_per_mu"], self.block["estimate"]["EI_per_mu"])  # the estimate does not move
        self.assertEqual(moved["quantities"]["E"]["value"], self.block["quantities"]["E"]["value"])
        self.assertAlmostEqual({row["record"]: row for row in moved["rows"]}[4]["relative"], 1.0 / 1.08 - 1.0, places=12)
        self.assertEqual(moved["fit_quality"]["holdout_verdict"], rft.HOLDOUT_DISAGREES)
        self.assertEqual(moved["presentation"]["verdict"], bae.DIAGNOSTIC_ONLY)
        self.assertIn("HOLDOUT record(s) 4 are not predicted", " ".join(moved["presentation"]["reasons"]))

    def test_the_estimate_is_the_closed_form_of_the_fit_records(self):
        estimate_ = self.block["estimate"]
        self.assertEqual(estimate_["fit_count"], 3)
        self.assertEqual([row["record"] for row in estimate_["per_record"]], [1, 2, 3])
        for row in estimate_["per_record"]:
            self.assertAlmostEqual(row["relative_to_estimate"], 0.0, places=12)
        noisy = [(n, hz * factor) for (n, hz), factor in zip(records(), (1.01, 0.99, 1.02, 1.0, 1.0))]
        block = bae.run_estimation(SOURCE, noisy, beam_of(), DECLARED)
        expected = EI_PER_MU * math.exp(2.0 * np.mean(np.log([1.01, 0.99, 1.02])))
        self.assertAlmostEqual(block["estimate"]["EI_per_mu"] / expected, 1.0, places=12)
        self.assertGreater(block["estimate"]["ln_sd_of_records"], 0.0)
        self.assertEqual(block["statements"][0][1], "CLOSED_FORM")

    def test_one_fit_record_and_no_holdout_are_said(self):
        block = bae.run_estimation(SOURCE, records(2), beam_of(), {1: (1, "FIT"), 2: (None, "EXCLUDED")})
        self.assertEqual(block["presentation"]["verdict"], bae.DIAGNOSTIC_ONLY)
        reasons = " ".join(block["presentation"]["reasons"])
        self.assertIn("Only one record is in the fit", reasons)
        self.assertIn("There is no HOLDOUT record", reasons)
        self.assertIn("No shape was compared", reasons)
        self.assertIsNone({row["record"]: row for row in block["rows"]}[2]["model_hz"])  # an excluded record is not paired


class IncompleteInputTests(AbaqusForbiddenMixin, unittest.TestCase):
    def available(self, **changes) -> dict:
        block = estimate(beam_of(**changes), shapes=False)
        return {name: block["quantities"][name] for name in bae.QUANTITIES}

    def test_only_the_free_length_gives_ei_per_mu_and_nothing_else(self):
        q = self.available(clamped_length_mm=None, width_mm=None, thickness_mm=None, mass_g=None)
        self.assertAlmostEqual(q["EI_per_mu"]["value"] / EI_PER_MU, 1.0, places=12)
        for name in ("E_per_rho", "mu", "EI", "E", "density"):
            self.assertIsNone(q[name]["value"])
            self.assertEqual(q[name]["status"], bae.NOT_AVAILABLE)
            self.assertTrue(q[name]["missing"])

    def test_a_missing_mass(self):
        q = self.available(mass_g=None)
        self.assertEqual(q["E"]["missing"], ["mass"])
        self.assertEqual(q["EI"]["missing"], ["mass"])
        self.assertEqual(q["density"]["missing"], ["mass"])
        self.assertIsNone(q["E"]["value"])
        self.assertAlmostEqual(q["E_per_rho"]["value"] / (E_TRUE / RHO_TRUE), 1.0, places=12)  # the thickness is enough

    def test_incomplete_geometry(self):
        q = self.available(thickness_mm=None)
        self.assertEqual(q["E"]["missing"], ["thickness"])
        self.assertIsNone(q["E_per_rho"]["value"])
        self.assertIsNotNone(q["EI"]["value"])  # EI needs the mass and the total length, not the section
        q = self.available(width_mm=None)
        self.assertEqual(q["E"]["missing"], ["width"])
        self.assertIsNotNone(q["E_per_rho"]["value"])
        q = self.available(clamped_length_mm=None)
        self.assertEqual(q["mu"]["missing"], ["clamped length"])  # the mass is of the whole beam: its length is needed
        self.assertIsNone(q["E"]["value"])

    def test_invalid_entries_are_refused_before_a_number_is_made(self):
        def refused(code, part, **given):
            with self.assertRaises(bae.BeamRefused) as caught:
                estimate(given.pop("beam", None), given.pop("declared", None), shapes=False, **given)
            self.assertEqual(caught.exception.code, code, str(caught.exception))
            self.assertIn(part, str(caught.exception))

        refused(bae.INVALID_INPUT, "free length must be a positive number", beam=beam_of(free_length_mm=0.0))
        refused(bae.INVALID_INPUT, "width must be a positive number", beam=beam_of(width_mm=-1.0))
        refused(bae.INVALID_INPUT, "measured or a declared assumption", beam=beam_of(categories=(("free_length", bae.MEASURED),)))
        refused(bae.INVALID_INPUT, "where the entered values come from", beam=beam_of(inputs_source=" "))
        refused(bae.INVALID_INPUT, "must be positive and hold the entered value", ranges={"free_length": (181.0, 190.0)})
        refused(bae.INVALID_INPUT, "which is not entered", beam=beam_of(mass_g=None), ranges={"mass": (1.0, 2.0)})
        refused(bae.INVALID_INPUT, "is not an input of the beam", ranges={"density": (1.0, 2.0)})
        with self.assertRaises(bae.BeamRefused):
            bae.run_estimation(SOURCE, [(1, 10.0), (2, -5.0)], beam_of(), {1: (1, "FIT"), 2: (2, "FIT")})


class CorrespondenceTests(AbaqusForbiddenMixin, unittest.TestCase):
    def test_every_record_must_be_assigned_by_the_user(self):
        def refused(part, declared):
            with self.assertRaises(bae.BeamRefused) as caught:
                bae.run_estimation(SOURCE, records(), beam_of(), declared)
            self.assertEqual(caught.exception.code, bae.INVALID_CORRESPONDENCE)
            self.assertIn(part, str(caught.exception))

        refused("have no assignment", {1: (1, "FIT"), 2: (2, "FIT")})
        refused("are not in the modal set", {**DECLARED, 9: (6, "FIT")})
        refused("a mode may match only one record", {**DECLARED, 2: (1, "FIT")})
        refused("is not FIT, HOLDOUT or EXCLUDED", {**DECLARED, 2: (2, "MAYBE")})
        refused("is not a whole number", {**DECLARED, 2: (2.5, "FIT")})
        refused("is not between 1 and", {**DECLARED, 2: (0, "FIT")})
        refused("no record is in the fit", {n: (n, "HOLDOUT") for n in range(1, 6)})
        refused("have no assignment", {})

    def test_exchanged_modes_are_seen_in_frequencies_and_shapes_and_nothing_is_repaired(self):
        wrong = {**DECLARED, 2: (3, "FIT"), 3: (2, "FIT")}
        block = estimate(declared=wrong)
        self.assertEqual(block["presentation"]["verdict"], bae.DIAGNOSTIC_ONLY)
        self.assertEqual(block["fit_quality"]["verdict"], rft.HIGH_MISFIT)
        self.assertEqual(block["shapes"]["contradicting"], [2, 3])
        rows = {row["record"]: row for row in block["shapes"]["rows"]}
        self.assertEqual((rows[2]["mode"], rows[2]["best_mode"], rows[3]["mode"], rows[3]["best_mode"]), (3, 2, 2, 3))
        self.assertLess(rows[2]["mac"], 0.2)
        self.assertEqual([row["mode"] for row in block["rows"]], [1, 3, 2, 4, 5])  # as assigned: not corrected
        # exchanging two FIT records does not move a mean of logarithms: the number alone would hide the mistake,
        # which is why the residuals and the shapes are reported with it
        self.assertAlmostEqual(block["quantities"]["E"]["value"] / E_TRUE, 1.0, places=10)
        self.assertGreater(block["fit_quality"]["fit_rms_ln"], 0.5)
        self.assertIn("resemble another analytical bending mode more", " ".join(block["presentation"]["reasons"]))

    def test_a_shifted_assignment_cannot_be_seen_without_shapes_or_a_holdout_and_that_is_said(self):
        """Records 1 and 2 taken for modes 2 and 3: two frequencies alone fit a softer beam almost as well."""
        shifted = {1: (2, "FIT"), 2: (3, "FIT"), 3: (None, "EXCLUDED"), 4: (None, "EXCLUDED"), 5: (None, "EXCLUDED")}
        block = bae.run_estimation(SOURCE, records(), beam_of(), shifted)
        self.assertLess(block["quantities"]["E"]["value"] / E_TRUE, 0.1)  # far from the truth
        self.assertEqual(block["presentation"]["verdict"], bae.DIAGNOSTIC_ONLY)
        reasons = " ".join(block["presentation"]["reasons"])
        self.assertIn("There is no HOLDOUT record", reasons)
        self.assertIn("No shape was compared", reasons)
        with_shapes = bae.run_estimation(SOURCE, records(), beam_of(), shifted, (POINTS, measured_shapes()), measurement())
        self.assertEqual(with_shapes["shapes"]["contradicting"], [1, 2])  # the shapes show it

    def test_an_excluded_record_is_the_users_act(self):
        block = estimate(declared={**DECLARED, 3: (None, "EXCLUDED")})
        rows = {row["record"]: row for row in block["rows"]}
        self.assertEqual((rows[3]["role"], rows[3]["mode"], rows[3]["model_hz"]), (bae.EXCLUDED, None, None))
        self.assertEqual(block["estimate"]["fit_count"], 2)
        self.assertAlmostEqual(block["quantities"]["E"]["value"] / E_TRUE, 1.0, places=12)
        self.assertEqual({row["record"]: row for row in block["shapes"]["rows"]}[3]["best_mode"], 3)  # still shown


class ShapeTests(AbaqusForbiddenMixin, unittest.TestCase):
    def test_documented_directions_give_the_analytical_shapes(self):
        block = estimate()
        mac = np.array(block["shapes"]["mac"])
        self.assertEqual(mac.shape[0], 5)
        self.assertGreaterEqual(mac.shape[1], 7)  # the full matrix, also for modes nobody assigned
        for n in range(5):
            self.assertAlmostEqual(mac[n, n], 1.0, places=10)
            self.assertEqual(int(np.argmax(mac[n])) + 1, n + 1)
        for row in block["shapes"]["rows"]:
            self.assertTrue(row["agrees"])
            self.assertAlmostEqual(row["real_share"], 1.0, places=9)
        notes = " ".join(block["shapes"]["notes"])
        self.assertIn("Reciprocity (Maxwell-Betti) is assumed", notes)
        self.assertIn("applied to the file's values, as documented: 4: +, 5: -", notes)
        self.assertIn("not a mode identity", block["shapes"]["statement"])

    def test_reversed_directions_that_are_not_documented_spoil_the_shapes_and_are_not_guessed(self):
        """The file does not carry the directions; the user states it does. Nothing is corrected by the program."""
        block = estimate(measurement=measurement(signs_applied_in_file=True))
        rows = {row["record"]: row for row in block["shapes"]["rows"]}
        self.assertLess(rows[1]["mac"], 0.7)  # one point of ten the other way: the fundamental no longer fits
        self.assertTrue(any(row["mac"] < 0.9 for row in rows.values()))
        self.assertIn("stated to be already in the file's values: nothing was changed", " ".join(block["shapes"]["notes"]))
        self.assertEqual(block["quantities"]["E"]["value"], estimate()["quantities"]["E"]["value"])  # frequencies only

    def test_every_direction_reversed_changes_nothing(self):
        flipped = tuple((point, -sign) for point, sign in SIGNS)
        block = estimate(measurement=measurement(signs=flipped))
        self.assertTrue(np.allclose(block["shapes"]["mac"], estimate()["shapes"]["mac"], atol=1.0e-12))  # MAC has no sign

    def test_a_file_that_carries_the_directions_is_used_as_it_is(self):
        block = bae.run_estimation(SOURCE, records(), beam_of(), DECLARED, (POINTS, measured_shapes(with_directions=False)),
                                   measurement(signs_applied_in_file=True))
        self.assertTrue(all(row["mac"] > 0.999999 for row in block["shapes"]["rows"]))

    def test_the_measurement_must_be_documented(self):
        def refused(part, **changes):
            with self.assertRaises(bae.BeamRefused) as caught:
                estimate(measurement=measurement(**changes))
            self.assertEqual(caught.exception.code, bae.MEASUREMENT_REQUIRED)
            self.assertIn(part, str(caught.exception))

        refused("State how the shapes were measured", kind="")
        refused("by reciprocity: state that it is assumed", reciprocity_stated=False)
        refused("transverse bending motion", transverse_stated=False)
        refused("where the point positions and directions come from", evidence="")
        refused("No position along the beam is given for point(s) 13", positions_mm=tuple(zip(POINTS[:-1], X_MM[:-1].tolist())))
        refused("No direction is given for point(s) 4", signs=SIGNS[1:])
        refused("State whether the shape values of the file already carry the directions", signs_applied_in_file=None)
        refused("lie outside the free length", positions_mm=tuple(zip(POINTS, (X_MM + 20.0).tolist())))
        refused("the same position along the beam", positions_mm=tuple(zip(POINTS, [50.0] * 10)))
        refused("The fixed point lies outside the free length", response_position_mm=400.0)
        with self.assertRaises(bae.BeamRefused):
            bae.run_estimation(SOURCE, records(), beam_of(), DECLARED, (POINTS, measured_shapes()), None)
        ok = estimate(measurement=measurement(kind=bae.ROVING_RESPONSE, reciprocity_stated=False))
        self.assertNotIn("Reciprocity", " ".join(ok["shapes"]["notes"]))  # a roving response needs no reciprocity

    def test_positions_from_the_wrong_end_are_seen_and_not_turned(self):
        mirrored = tuple(zip(POINTS, (L - X_MM).tolist()))  # distances taken from the free end by mistake
        block = estimate(measurement=measurement(positions_mm=mirrored))
        self.assertLess(block["shapes"]["rows"][0]["mac"], 0.6)
        self.assertEqual(block["presentation"]["verdict"], bae.DIAGNOSTIC_ONLY)

    def test_a_fixed_point_near_a_node_is_said(self):
        node_of_mode_2 = 0.7834 * L
        block = estimate(measurement=measurement(response_position_mm=node_of_mode_2))
        self.assertIn("Record(s) 2: the fixed point lies near a node of the assigned mode", " ".join(block["shapes"]["notes"]))
        unknown = estimate(measurement=measurement(response_position_mm=None))
        self.assertIn("The position of the fixed point is not given", " ".join(unknown["shapes"]["notes"]))


class SensitivityTests(AbaqusForbiddenMixin, unittest.TestCase):
    def test_the_exponents_are_those_of_a_recomputed_estimate(self):
        block = estimate(shapes=False)
        table = {(row["quantity"], row["input"]): row["exponent"] for row in block["sensitivity"]}
        self.assertEqual(table[("EI_per_mu", "free_length")], 4.0)
        self.assertEqual(table[("E", "thickness")], -3.0)
        self.assertEqual(table[("E", "width")], -1.0)
        self.assertEqual(table[("E", "mass")], 1.0)
        self.assertEqual(table[("E_per_rho", "thickness")], -2.0)
        self.assertAlmostEqual(table[("E", "free_length")], 4.0 - L / (L + LC), places=12)
        self.assertAlmostEqual(table[("E", "clamped_length")], -LC / (L + LC), places=12)
        step = 1.0e-6
        for name, attribute, _unit in bae.INPUTS:
            changed = beam_of(**{attribute: getattr(beam_of(), attribute) * (1.0 + step)})
            other = estimate(changed, shapes=False)
            for quantity in bae.QUANTITIES:
                numeric = math.log(other["quantities"][quantity]["value"] / block["quantities"][quantity]["value"]) / math.log1p(step)
                self.assertAlmostEqual(numeric, table.get((quantity, name), 0.0), places=4, msg=f"{quantity} / {name}")

    def test_one_millimetre_of_free_length_is_two_percent_of_the_stiffness_per_mass(self):
        block = estimate(shapes=False, ranges={"free_length": (179.0, 181.0), "thickness": (1.15, 1.25)})
        rows = {(row["input"], row["bound"]): row for row in block["range_rows"]}
        self.assertAlmostEqual(rows[("free_length", "high")]["change"]["EI_per_mu"], (181.0 / 180.0) ** 4 - 1.0, places=12)
        self.assertAlmostEqual(rows[("free_length", "low")]["change"]["EI_per_mu"], (179.0 / 180.0) ** 4 - 1.0, places=12)
        self.assertAlmostEqual(rows[("thickness", "low")]["change"]["E"], (1.15 / 1.2) ** -3 - 1.0, places=12)
        self.assertAlmostEqual(rows[("thickness", "high")]["change"]["EI_per_mu"], 0.0, places=12)  # EI / mu needs no section
        self.assertAlmostEqual(rows[("thickness", "high")]["change"]["EI"], 0.0, places=12)
        self.assertEqual(block["ranges"], {"free_length": [179.0, 181.0], "thickness": [1.15, 1.25]})

    def test_a_wrong_free_length_gives_a_wrong_modulus_by_the_fourth_power(self):
        block = estimate(beam_of(free_length_mm=200.0, clamped_length_mm=10.0), shapes=False)  # the same total length
        self.assertAlmostEqual(block["quantities"]["E"]["value"] / E_TRUE, (200.0 / 180.0) ** 4, places=10)
        quality = block["fit_quality"]  # frequencies alone cannot see it: every residual is still zero
        self.assertEqual((quality["verdict"], quality["holdout_verdict"]), (rft.FIT_WITHIN, rft.HOLDOUT_WITHIN))
        self.assertLess(quality["holdout_rms_ln"], 1.0e-12)


class SavedResultTests(AbaqusForbiddenMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.block = estimate(ranges={"free_length": (179.0, 181.0)})

    def saved(self) -> dict:
        return json.loads(json.dumps(bae.export_document(self.block)))

    def test_a_saved_result_is_recomputed_identically(self):
        again = bae.block_from_export(self.saved())
        self.assertEqual(json.dumps(again, sort_keys=True), json.dumps(self.block, sort_keys=True))

    def test_a_file_cannot_carry_a_number_or_a_status_its_inputs_do_not_give(self):
        saved = self.saved()
        part = saved[bae.EXPORT_KEY]
        part["quantities"]["E"]["value"] = 2.1e11
        part["presentation"] = {"verdict": "VERIFIED", "reasons": []}
        part["estimate"]["EI_per_mu"] = 1.0
        part["fit_quality"]["verdict"] = "PERFECT"
        part["shapes"]["mac"] = [[1.0] * 7] * 5
        part["statements"] = []
        again = bae.block_from_export(saved)
        self.assertEqual(json.dumps(again, sort_keys=True), json.dumps(self.block, sort_keys=True))

    def test_changed_inputs_in_a_file_give_their_own_result(self):
        saved = self.saved()
        saved[bae.EXPORT_KEY]["beam"]["thickness_mm"] = 2.4
        again = bae.block_from_export(saved)
        self.assertAlmostEqual(again["quantities"]["E"]["value"] / E_TRUE, 0.125, places=10)  # E ~ h^-3
        self.assertAlmostEqual(again["quantities"]["density"]["value"] / RHO_TRUE, 0.5, places=10)

    def test_damaged_or_foreign_files_are_refused(self):
        for change in (lambda d: d.update(schema="other/1"), lambda d: d[bae.EXPORT_KEY].update(label="X"),
                       lambda d: d[bae.EXPORT_KEY].pop("beam"), lambda d: d[bae.EXPORT_KEY].update(assignments=[[1, 1]]),
                       lambda d: d[bae.EXPORT_KEY]["shape_values"]["real"].pop(),
                       lambda d: d[bae.EXPORT_KEY]["beam"].update(density=7850.0),
                       lambda d: d[bae.EXPORT_KEY].update(records=[[1, 10.0]]), lambda d: d.pop(bae.EXPORT_KEY)):
            broken = self.saved()
            change(broken)
            with self.assertRaises(rft.TuningRefused):
                bae.block_from_export(broken)


def write_beam_file(path: Path, hz, shapes) -> Path:
    """A Testlab-like UNV of a roving-hammer test: nodes along the file's y axis in metres from the free end, the
    residues as the x component. The file knows nothing of the clamp or of the directions of the hits."""
    import pyuff

    path = Path(path)
    nodes = np.array([int(point) for point in POINTS])
    n = len(nodes)
    uff = pyuff.UFF(str(path))
    uff.write_sets(pyuff.prepare_15(node_nums=nodes, def_cs=np.zeros(n, dtype=int), disp_cs=np.zeros(n, dtype=int),
                                    color=np.ones(n, dtype=int), x=np.zeros(n), y=(L - X_MM) * 1.0e-3, z=np.zeros(n)), "add")
    for k, f in enumerate(hz):
        w = 2 * np.pi * f
        uff.write_sets(pyuff.prepare_55(id1="PolyMAX", id2="synthetic", id3="x", id4="x", id5="x", model_type=1,
                                        analysis_type=3, data_ch=2, spec_data_type=11, data_type=5, n_data_per_node=3,
                                        load_case=1, mode_n=k + 1, eig=-0.001 * w + 1j * w, modal_a=1 + 0j, modal_b=1 + 0j,
                                        node_nums=nodes, r1=shapes[k], r2=np.zeros(n, complex), r3=np.zeros(n, complex),
                                        return_full_dict=True), "add")
    text = path.read_text()
    path.write_text(text.replace("        11         5         6", "        11         5         3"))
    return path


class PageTests(AbaqusForbiddenMixin, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        from new_gui.theme import create_application

        cls.app = QApplication.instance() or create_application([])
        cls.folder = Path(tempfile.mkdtemp())
        cls.unv = write_beam_file(cls.folder / "beam.unv", [hz for _n, hz in records()], measured_shapes())

    def panel(self):
        from new_gui import production_window as pw

        window = pw.ProductionWindow()
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        window.resize(1366, 768)
        window.show()
        window.show_page(pw.TUNING_PAGE)
        self.app.processEvents()
        panel = window.research_tuning
        self.addCleanup(panel.shutdown)
        self.window = window
        return panel

    def wait(self, panel, limit=120.0):
        end = time.monotonic() + limit
        while panel.busy() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()

    def read(self, panel):
        self.assertTrue(panel.choose_beam_file(str(self.unv)))
        self.wait(panel)
        self.assertIsNotNone(panel.beam, panel.beam_message.text())
        return panel

    def entered(self, panel, **more):
        values = dict(free_length=L, clamped_length=LC, width=B, thickness=H, mass=f"{MASS_G:.12g}",
                      source="synthetic sheet", categories={name: bae.MEASURED for name in ALL},
                      assignments="1:1:FIT, 2:2:FIT, 3:3:FIT, 4:4:HOLDOUT, 5:5:HOLDOUT")
        values.update(more)
        panel.set_beam(**values)
        self.app.processEvents()
        return panel

    def documented(self, panel):
        panel.set_beam(kind=bae.ROVING_EXCITATION, axis="y", clamp_coordinate=f"{L * 1.0e-3}", factor="1000")
        self.assertTrue(panel.take_beam_positions(), panel.beam_message.text())
        panel.set_beam(signs=", ".join(f"{point}:{'+' if sign > 0 else '-'}" for point, sign in SIGNS), applied="raw",
                       transverse=True, reciprocity=True, fixed="100", evidence="synthetic test sheet")
        self.app.processEvents()
        return panel

    def test_the_form_is_empty_and_the_file_alone_estimates_nothing(self):
        panel = self.panel()
        self.assertFalse(panel.beam_form.isVisible())
        self.assertFalse(panel.beam_run_button.isEnabled())
        self.read(panel)
        self.assertTrue(panel.beam_form.isVisible())
        self.assertEqual(panel.paths, {"inp": "", "unv": "", "odb": ""})  # no INP, no ODB
        self.assertFalse(panel.standalone)  # the plate route is not touched
        for field in panel.beam_fields.values():
            self.assertEqual(field.text(), "")
        for choice in (*panel.beam_categories.values(), panel.beam_kind, panel.beam_applied, panel.beam_axis):
            self.assertEqual(choice.value(), "")
        self.assertFalse(panel.beam_transverse.isChecked() or panel.beam_reciprocity.isChecked())
        identity = str(panel.table_cells("beam_identity"))
        self.assertIn("read at 10 points", identity)
        self.assertIn("no material property is entered or assumed", identity)
        self.assertFalse(panel.run_beam())
        self.assertIn("Free length L (mm) is not entered", panel.beam_message.text())
        self.entered(panel, assignments="")
        self.assertFalse(panel.run_beam())
        self.assertIn("No record is assigned", panel.beam_message.text())
        self.entered(panel, assignments="1:1:FIT, 2:2:FIT")
        self.assertFalse(panel.run_beam())
        self.assertIn("have no assignment", panel.beam_message.text())
        self.assertIsNone(panel.beam_block)

    def test_the_workflow_recovers_the_modulus_and_is_exported_and_reopened(self):
        panel = self.documented(self.entered(self.read(self.panel()), ranges="free_length:179:181"))
        positions = dict(part.split(":") for part in panel.beam_fields["positions"].text().split(", "))
        self.assertAlmostEqual(float(positions["4"]), 175.0, places=6)  # taken from the file with the stated clamp line
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        block = panel.beam_block
        self.assertAlmostEqual(block["quantities"]["E"]["value"] / E_TRUE, 1.0, places=4)  # the file keeps six digits
        self.assertAlmostEqual(block["quantities"]["density"]["value"] / RHO_TRUE, 1.0, places=9)
        self.assertIn("CONDITIONAL ANALYTICAL RESEARCH ESTIMATE", panel.beam_presentation.text())
        self.assertIn("NO_MATERIAL_PROPERTY_ASSUMED", panel.beam_presentation.text())
        quantities = {cells[0]: cells for cells in panel.table_cells("beam_quantities")}
        self.assertEqual(quantities["E (Young's modulus)"][1], f"{E_TRUE / 1.0e9:.4f} GPa")
        self.assertEqual(quantities["Density"][1], f"{RHO_TRUE:.1f} kg/m³")
        frequencies = panel.table_cells("beam_frequencies")
        self.assertEqual([cells[1] for cells in frequencies], ["FIT", "FIT", "FIT", "HOLDOUT", "HOLDOUT"])
        self.assertTrue(all(cells[5] in ("+0.00%", "-0.00%") for cells in frequencies))
        mac = panel.table_cells("beam_mac")
        self.assertEqual([mac[n][2 + n] for n in range(5)], ["1.000"] * 5)
        self.assertTrue(all(cells[6] == "resembles its assigned mode most" for cells in panel.table_cells("beam_shapes")))
        self.assertEqual(len(panel.table_cells("beam_ranges")), 2)
        self.assertIn("Reciprocity (Maxwell-Betti) is assumed", panel.beam_notes.text())
        self.app.processEvents()  # the form and the result of the beam route do not widen the page
        self.assertEqual(self.window.stack.currentWidget().horizontalScrollBar().maximum(), 0)
        target = self.folder / "beam_estimate.json"
        self.assertTrue(panel.export_beam(str(target)))
        text = target.with_suffix(".txt").read_text(encoding="utf-8")
        for part in ("RESEARCH SUMMARY - cantilever beam", "E (Young's modulus)", "FIT and HOLDOUT", "Shape check",
                     "releases no material property"):
            self.assertIn(part, text)
        live = [panel.table_cells(key) for key in ("beam_quantities", "beam_frequencies", "beam_mac", "beam_sensitivity")]
        panel.set_beam(thickness=2.0)  # an edit clears the live result
        self.assertIsNone(panel.beam_block)
        self.assertNotIn("beam_quantities", panel._tables)
        self.assertTrue(panel.open_beam_result(str(target)), panel.beam_message.text())
        self.assertEqual([panel.table_cells(key) for key in ("beam_quantities", "beam_frequencies", "beam_mac",
                                                             "beam_sensitivity")], live)
        self.assertIn("Every number was recomputed", panel.beam_state.text())
        self.assertFalse(panel.beam_export_button.isEnabled())  # a saved result is not exported again as a live one
        bad = self.folder / "bad.json"
        bad.write_text(json.dumps({"schema": "other"}), encoding="utf-8")
        self.assertFalse(panel.open_beam_result(str(bad)))
        self.assertIn("Not opened", panel.beam_message.text())

    def test_missing_mass_wrong_directions_and_wrong_modes_are_shown_not_repaired(self):
        panel = self.documented(self.entered(self.read(self.panel()), mass=""))
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        quantities = {cells[0]: cells for cells in panel.table_cells("beam_quantities")}
        self.assertEqual(quantities["E (Young's modulus)"][1], "NOT_AVAILABLE: needs mass")
        self.assertEqual(quantities["Density"][1], "NOT_AVAILABLE: needs mass")
        self.assertNotIn("NOT_AVAILABLE", quantities["E / rho (specific modulus)"][1])
        panel.set_beam(mass=f"{MASS_G:.12g}", applied="applied")  # the user states the file carries the directions
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        self.assertIn("DIAGNOSTIC ONLY", panel.beam_presentation.text())
        self.assertTrue(any(cells[6] == "RESEMBLES ANOTHER MODE MORE" or float(cells[3]) < 0.9
                            for cells in panel.table_cells("beam_shapes")))
        panel.set_beam(applied="raw", assignments="1:1:FIT, 2:3:FIT, 3:2:FIT, 4:4:HOLDOUT, 5:5:HOLDOUT")
        self.assertTrue(panel.run_beam(), panel.beam_message.text())
        self.assertIn("DIAGNOSTIC ONLY", panel.beam_presentation.text())
        self.assertEqual([cells[2] for cells in panel.table_cells("beam_frequencies")], ["1", "3", "2", "4", "5"])
        panel.set_beam(signs="4:+, 5:-")  # a direction missing for a point: no shape comparison is guessed
        self.assertFalse(panel.run_beam())
        self.assertIn("No direction is given for point(s)", panel.beam_message.text())

    def test_the_plate_route_beside_it_is_unchanged(self):
        import test_plate_direct_estimation as plate

        panel = self.panel()
        unv = plate.write_modal_file(self.folder / "plate.unv", plate.spectrum(plate.declared(), plate.ISOTROPIC))
        self.assertTrue(panel.choose_plate_file(str(unv)))
        self.wait(panel)
        self.assertTrue(panel.standalone)
        self.assertIsNone(panel.beam)  # the beam route took nothing
        self.assertFalse(panel.beam_form.isVisible())
        self.assertEqual(len(panel.role_combos), 10)
        self.read(panel)  # and a beam file beside it does not release the plate
        self.assertTrue(panel.standalone)
        self.assertEqual(len(panel.role_combos), 10)
        self.assertIn("10 curve-fitted records", panel.standalone_state.text())


if __name__ == "__main__":
    unittest.main()
