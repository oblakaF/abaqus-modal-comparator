# PLATE-FREQUENCY-01 — frequency-first study of one rectangular plate

RESEARCH ONLY. M8 GATE NOT_MET · D-077 NO_GLOBAL_PARAMETER_VALUE · production Auto-ID BLOCKED. No value produced here
is a material property.

## What it is

Page **Plate Study → E. Frequency First** (`src/new_gui/plate_frequency_panel.py`), service
`src/services/plate_frequency_study.py`:

    plate (L, W, h, mass or density, four edges, material model, Poisson ratio)
      + measured natural frequencies (curve-fitted records of a UNV / UFF file)
      + the user's declaration (which reference mode each record is; FIT or HOLDOUT)
      → reference frequencies, sensitivities, rank → bounded estimate of the elastic constants

## Reference model

Thin (Kirchhoff) rectangular plate of constant thickness, Rayleigh–Ritz with Legendre polynomials times the edge
factors `ξ^a (1 − ξ)^b` (a, b = 0 free, 1 simply supported, 2 clamped), 12 functions per axis by default:

    U = ½ ∫ [ D11 (w,xx² + w,yy²) + 2 D12 w,xx w,yy + 4 D66 w,xy² ] dA,     T = ½ ω² (m / A) ∫ w² dA
    K = D11 (Kxx + Kyy) + D12 Kxy + D66 Kss                                  (exactly affine in D11, D12, D66)

| Model | Fitted | Fixed | Bending stiffness |
|---|---|---|---|
| ISOTROPIC | E | ν, density | D11 = E h³ / 12 (1 − ν²), D12 = ν D11, D66 = E h³ / 24 (1 + ν) |
| BALANCED_ORTHOTROPIC | E1 = E2, G12 | ν12, density | D11 = E h³ / 12 (1 − ν12²), D12 = ν12 D11, D66 = G12 h³ / 12 |

Checked in `tests/test_plate_frequency_study.py` against Leissa's free and clamped square plates and the closed form
of simply supported plates. Only F / S / C edges have a reference; any other support is refused. Thickness over the
shorter side above 0.05 is refused (thin-plate limit).

## Existing services that do the work

| Step | Service |
|---|---|
| Eigenproblem | `matrix_model_service.solve_generalized_eigenproblem` on a `StageAAffineBasis` of the Ritz model |
| ∂ ln f / ∂ ln p | `sensitivity_service.compute_stage_a_sensitivity` (analytic, with its central-difference check) |
| Rank, condition, sd, q | `practical_identifiability` (rcond 1e-3; rank deficiency is a hard block) |
| Estimate | `identification_step.run_bounded_lm` (no second optimiser); declared modes followed by model-to-model MAC ≥ 0.90 |
| Import | `local_experimental_preview` (the comparator's importer); FRF peaks are PROVISIONAL, never fitted modes |

The existing eigen-solver is exact (dense) up to 64 coordinates, so the Ritz model is passed in the coordinates of its
own 64 lowest modes at the point of the constants; the estimate rebuilds that basis at each new point until the point
stays. Every reported frequency, sensitivity and rank is computed at the point of its basis.

## Rules

- A mode is never named from a frequency. The nearest reference frequency is shown as
  `FREQUENCY_PROXIMITY_ONLY — NOT A MODE PAIR`; the user types the reference mode of each record.
- No record is dropped by the program (EXP1 included). An unassigned record is listed as the user's choice.
- Refused with the reason: fewer FIT records than parameters, rank deficiency, a declared mode inside a group within
  3 % (reference or measured), an FRF peak, a doubled mode, bounds that do not contain the initial value.
- A **measured** record set is diagnosed (frequencies, sensitivities, rank) and **never fitted**:
  `PHYSICAL_FREQUENCY_FIT_BLOCKED`, the same block as the physical offline fit of the single-plate workbench. The
  estimate runs on SYNTHETIC observations only.
- A result is `NUMERICAL_RESEARCH_CANDIDATE / NOT_A_RELEASE_VALUE / NOT_A_MATERIAL_PROPERTY`;
  `release_material_values` always refuses.

## Demonstration

    python research/plate_frequency/make_demo.py [--unv <measured file>]

`SYNTHETIC_RECOVERY.json` (noise-free synthetic observations, start far from the declared constants):

| Plate | Declared | Start | Candidate error |
|---|---|---|---|
| isotropic, free, 300 × 200 × 2 mm | E 4210 MPa | 3000 | < 1e-5 % |
| balanced orthotropic, free, 420 × 260 × 3.2 mm | E 52000, G12 4300 MPa | 40000, 6000 | < 1e-4 % |
| balanced orthotropic, simply supported, 500 × 350 × 4 mm | E 61000, G12 5200 MPa | 25000, 12000 | < 1e-3 % |

`REAL_UNV_IMPORT.json`: read-only import of `300by300_plate_only_1mm_ROTATED_Polytec_261027.unv`
(SHA-256 `76db80ae…`, dataset types 55 / 82 / 151 / 164 / 2411): modal set `Polymax_bravo`, 11 curve-fitted records,
18.631 … 191.602 Hz, no group within 3 %. No plate, reference or fit was involved.

## Still required for a physical material identification

1. An owner decision that opens a physical frequency fit.
2. The identity of every measured mode by its shape (accepted registration, admissible pairs of the comparator).
3. Boundary conditions the reference represents (evidence that a soft suspension does not move the frequencies).
4. Measured geometry and mass with uncertainties; thickness from 9+ points (E ∝ m L⁴ / h³: 1 % in h is 3 % in E and
   is invisible in the residuals).
5. An independent Poisson ratio; traceable material axes for a laminate (E1 ≠ E2 is outside this study).
6. Measured frequency uncertainties and a repeat protocol instead of the provisional σ = 0.3 %.
7. A check of the thin homogeneous plate model for the specimen (bending constants of a laminate are effective).
8. HOLDOUT records declared before the fit and an FE cross-check of the reference.

## Known limits

- Analytical reference only; no FE model is used or verified here.
- The frequency order of the reference is the only handle on mode identity; the drawn reference shapes help the user
  but are not compared with measured shapes.
- This branch starts from `main`; the Ritz plate estimation of `feature/materials-offline-v1` is not on `main`, so
  the two analytical plate models are separate until that branch is merged.
