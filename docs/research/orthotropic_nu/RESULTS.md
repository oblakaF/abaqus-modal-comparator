# ORTHOTROPIC-NU-01: E1 = E2, G12 and an unknown nu12 of a free orthotropic plate from frequencies

Research result. Synthetic plates only: no real experimental data, no Abaqus run, no GUI change. M8 GATE NOT_MET,
D-077 NO_GLOBAL_PARAMETER_VALUE and Production Auto-ID BLOCKED are unchanged. No SPEC, DECISIONS, STATUS, gate or
threshold was changed. Base: `feature/materials-offline-v1` at `e8243bd59ab7213777e369182154821dae54aa13`.

Service: `src/services/orthotropic_nu_profile.py` (`run_profile(ProfileRequest)`). Tests:
`tests/test_orthotropic_nu_profile.py` (30 tests).

## 1. Question and model

The question: given the measured natural frequencies of a thin, free, rectangular plate with E1 = E2 and its axes along
the edges, together with its length, width, thickness and mass, what do the frequencies determine about E, G12 and
nu12? When nu12 is not determined, the service must say so and why.

The model is a Kirchhoff-Ritz free plate, homogeneous, with D16 = D26 = 0:

    D11 = D22 = E h^3 / (12 (1 - nu12^2)),   D12 = nu12 D11,   D66 = G12 h^3 / 12,   H = D12 + 2 D66.

## 2. Method

### What is reused (nothing new is solved or optimized)

| Part | Existing code |
|---|---|
| Forward model (frequencies, shapes) | `plate_ritz_forward` through `research_frequency_tuning.Surrogate` and `registered_ritz_estimation._solve` |
| Branch recognition by Ritz shape | `registered_ritz_estimation.BranchTracker.assign` at the Ritz service's `TRACKING_MINIMUM_MAC` |
| Frequency sensitivities | `plate_ritz_forward.ritz_sensitivities` (analytic, with cluster derivatives) |
| Order convergence | `plate_ritz_forward.ritz_order_convergence` and its nested-basis embedding |
| Close-mode rule | `registered_ritz_estimation._close_groups` (the comparator's own rule) |
| Levels | `research_frequency_tuning.MISFIT_RMS`, `PRACTICAL_RANK_RATIO`, `CONDITION_LIMIT`, `HOLDOUT_WARNING`, `assess_fit_quality` |
| Inner refit check | `research_frequency_tuning.run_tuning` (E1 = E2, nu12 held) on the same fixed branches |
| Profile approach | `standalone_isotropic_plate`: closed-form scale, grid profile, every local minimum refined in its own bracket |

### Profile

At a fixed nu12 and a fixed ratio r = G12 / E, every frequency goes exactly as sqrt(E). E therefore follows in closed
form from the FIT records (ln E = 2 mean ln(f_measured / f_unit)), and the FIT cost is a function of (nu12, ln r) only.

1. **Grid.** The cost is computed on a grid over the whole numerical range: nu12 from -0.95 to 0.95 in steps of 0.025,
   and G12 / E from 1e-3 to 10 in steps of 0.1 in ln r (7,000 to 9,500 Ritz solves; about 30 s at degree 12 with one
   BLAS thread).
2. **Branches.** Every record is compared with the Ritz branch that had its fixed rank at a declared reference point.
   That branch is followed by Ritz shape over the grid, one spacing per step. A branch inside a Ritz cluster of equal
   frequencies (the symmetric pairs of a square plate with E1 = E2) is followed as a subspace: its smallest principal
   cosine squared must reach the tracking level, as in the Ritz convergence report. A cluster that splits into
   separate frequencies is not followed this way.
3. **Minima.** Every local minimum of the grid is kept and refined in its own bracket by nested bounded
   one-dimensional searches. A minimum at an end of the range is a BOUNDARY solution.
4. **Profile over nu12.** At every nu12 of the grid, E and G12 are refitted (the lowest grid ratio of the row, refined).
5. **HOLDOUT.** HOLDOUT records are evaluated at every point. They take no part in any ordering, choice or verdict.

### Bounds and priors

| Kind | nu12 | Where it comes from | Effect |
|---|---|---|---|
| Mathematical (constitutive) | -1 < nu12 < 1 (and E > 0, G12 > 0) | positive-definite in-plane compliance with E1 = E2: 1 - nu12^2 > 0 | defines the admissible set |
| Numerical | [-0.95, 0.95] | grid range, short of D11 D22 - D12^2 -> 0 | an estimate at its end is a BOUNDARY solution |
| Material-specific prior | user-declared (low, high, source) | for example a literature range for woven fabric | **compared with the result only**; never limits the profile, never selects a minimum, never changes the verdict |

Unlike the isotropic solid (-1 < nu < 0.5), there is no upper bound of 0.5 here, because G12 is independent.

### Verdict (FIT records only)

`NU12_RESOLVED_CONDITIONAL` is returned only when none of the following holds; otherwise the verdict is
`NU12_NOT_RESOLVED` and every reason is listed:

- the best FIT RMS is above `MISFIT_RMS` (2 %);
- the best point is at an end of the range;
- the practical rank of the FIT Jacobian in (ln E, ln G12, nu12) is below 3, or its condition number is above
  `CONDITION_LIMIT` (1000);
- another minimum fits within the diagnostic level (`max(MISFIT_RMS, best RMS)`);
- the FIT records fit over the whole nu12 range at that level;
- a FIT branch was lost on the way from the reference point;
- the estimate moves when the Ritz basis is refined by four degrees (numerical policy: |Δnu12| ≤ 0.005,
  |Δln E|, |Δln G12| ≤ 0.002).

When nu12 is not resolved, the following are still reported: no E, G12 or nu12 number; the effective bending
stiffnesses; and the diagnostic ranges.

### Two kinds of range, kept apart

- **Diagnostic range.** The nu12 values whose refitted FIT RMS stays within the diagnostic level (2 %), with the ranges
  of E, G12, D11, D12, D66 and H over them. It shows what the frequencies do not tell apart at that level. It is NOT a
  confidence interval.
- **Statistical intervals (95 %).** Profile likelihood, with each end found by a root search on the refitted profile:
  - with a declared standard uncertainty of ln f: Δcost ≤ sd² χ²₁(0.95), plus a χ² check that the residuals agree with
    the declared SD;
  - without one: an F(1, n-3) form on the residual SD.

  Each interval is marked `justified` only when all of the following hold: nu12 is resolved, the minimum is interior,
  the interval is closed inside the range, no other region lies within the level, the residuals agree with the declared
  SD, there are at least 3 degrees of freedom (residual form), and the residuals are larger than 10 × the Ritz
  discretization change (residual form; numerical policy). Both kinds assume a correct model and a correct
  correspondence.

### Sensitivities

- **Frequency Jacobian.** d ln f / d(ln E, ln G12, nu12) of every FIT record, analytic, with the energy fractions J11,
  J22, J12, J66 and the Jacobian in (ln D11, ln D66, u = D12/D22). Exactly, d ln f/d ln E + d ln f/d ln G12 = 0.5 for
  every mode. Also reported: the SVD, practical rank, condition number, weakest direction and correlations.
- **Inputs:**
  - thickness and mass: exact;
  - length and width: numerical (±1 %, a local re-identification with the branches recognised by Ritz shape);
  - frequency: the influence matrix d p / d ln f of each FIT record.
  - Declared input SDs are propagated linearly.

### Numerical checks at the best point

- convergence: degree d → d+4, the change of the FIT frequencies and of the re-identified estimate;
- close modes;
- Ritz clusters;
- rank permutations since the reference point;
- Ritz modes inside the measured band that no record is compared with (possible missed modes);
- the cross-check with `run_tuning`.

## 3. Results (synthetic, degree 12)

The "measured" frequencies are Ritz frequencies at degree 14 of plates with E = 50,000 MPa and G12 = 4,000 MPa
(G12/E = 0.08). Plates: 300 × 200 × 2 mm (180 g), 250 × 250 × 2 mm (180 g) and 400 × 50 × 2 mm (90 g). Noise, where
present, is independent and normal on ln f.

| Scenario | true ν12 | best ν12 | E MPa | G12 MPa | FIT RMS | HOLDOUT RMS | minima | verdict | presentation | s |
|---|---|---|---|---|---|---|---|---|---|---|
| A rectangular 300×200, 10 FIT, exact | 0.3 | 0.3000 | 50000 | 4000 | 0.000 % | 0.000 % | 6 | NU12_RESOLVED_CONDITIONAL | CONDITIONAL_RESEARCH_ESTIMATE | 32 |
| B square 250×250, 10 FIT, exact | 0.05 | 0.0500 | 50000 | 4000 | 0.000 % | 0.000 % | 3 | NU12_RESOLVED_CONDITIONAL | CONDITIONAL_RESEARCH_ESTIMATE | 30 |
| C rectangular, 10 FIT, 0.3 % noise | 0.3 | 0.3025 | 50057 | 3979 | 0.249 % | 0.351 % | 6 | NU12_RESOLVED_CONDITIONAL | CONDITIONAL_RESEARCH_ESTIMATE | 31 |
| I rectangular, ν=0.05, 10 FIT, 0.3 % noise | 0.05 | 0.0552 | 50063 | 3978 | 0.250 % | 0.328 % | 9 | NU12_RESOLVED_CONDITIONAL | CONDITIONAL_RESEARCH_ESTIMATE | 37 |
| D strip 400×50, 6 FIT, exact | 0.3 | 0.5750 | 49755 | 3986 | 0.140 % | 0.479 % | 2 | NU12_NOT_RESOLVED | DIAGNOSTIC_ONLY | 29 |
| E rectangular, 4 FIT, exact | 0.3 | 0.3000 | 50000 | 4000 | 0.000 % | 0.000 % | 4 | NU12_NOT_RESOLVED | DIAGNOSTIC_ONLY | 31 |
| F rectangular, ν=0.97, 10 FIT | 0.97 | 0.9500 | 50158 | 4013 | 0.205 % | 9.457 % | 9 | NU12_NOT_RESOLVED | DIAGNOSTIC_ONLY | 35 |
| G rectangular, ranks 2↔3 exchanged | 0.3 | -0.1550 | 56129 | 3270 | 14.208 % | 6.343 % | 3 | NU12_NOT_RESOLVED | DIAGNOSTIC_ONLY | 30 |
| H rectangular, 3 FIT | 0.3 | — | — | — | — | — | — | refused before any solve: "E, G12 and nu12 together need at least 4" | — | 0 |

The reasons the service gave:

- **D:**
  - a competing minimum at ν12 = -0.400 (FIT RMS 0.23 %);
  - the FIT records fit over the WHOLE ν12 range at the 2 % level;
  - the estimate moves by 0.050 in ν12 from degree 12 to 16.
- **E:** a competing minimum at ν12 = -0.239 (FIT RMS 0.74 %).
- **F:** a boundary solution at the upper end of the numerical range.
- **G:** FIT RMS 14.2 % is above the diagnostic level. HOLDOUT also disagrees (6.3 %).
- **B:** a note says that FIT records 4, 5, 7 and 8 lie in symmetric pairs and use the cluster derivative.

### Intervals of ν12

| Scenario | diagnostic range (2 % level) | declared-SD 95 % | justified | residual-SD 95 % | justified | linearized SD(ν12) |
|---|---|---|---|---|---|---|
| A | [0.125, 0.425] | [0.2905, 0.3093] (sd 0.002) | yes | [0.3000, 0.3000] | no: residuals are the Ritz discretization | 0.0048 |
| B | [-0.100, 0.150] | [0.0433, 0.0567] (sd 0.002) | yes | [0.0500, 0.0500] | no: residuals are the Ritz discretization | 0.0034 |
| C | [0.125, 0.425] | [0.2883, 0.3163] (sd 0.003) | yes | [0.2854, 0.3190] | yes | 0.0071 |
| I | [-0.200, 0.250] | [0.0209, 0.0855] (sd 0.003) | yes | [0.0135, 0.0912] | yes | 0.0167 |
| D | [-0.950, 0.950] | [-0.345, 0.688] | no: not resolved | [-0.528, 0.797] | no | 0.134 |
| E | [-0.400, 0.500] | [0.2736, 0.3244] | no: not resolved | — | no | 0.0129 |
| F | [0.800, 0.950] | — | — | [0.9433, 0.9500] | no: boundary | 0.0074 |
| G | — | — | — | [-0.872, 0.824] | no: not resolved | 0.627 |

What the interval table shows:

- The diagnostic range is 10 to 20 times wider than the statistical interval.
- The statistical intervals contain the true value in every resolved case.
- At the same noise, the true ν12 = 0.05 (I) is about 2.3 times less precise than ν12 = 0.3 (C). The condition number
  is 7.4 against 3.4.

### Frequency Jacobian, scenario A (best point)

| record | d ln f / d ln E | d ln f / d ln G12 | d ln f / d ν12 | J11 | J22 | J12 | J66 |
|---|---|---|---|---|---|---|---|
| 1 | 0.0162 | 0.4838 | +0.0046 | 0.027 | 0.009 | -0.004 | 0.968 |
| 2 | 0.4976 | 0.0024 | -0.0050 | 1.088 | 0.107 | -0.200 | 0.005 |
| 3 | 0.2795 | 0.2205 | +0.0374 | 0.601 | 0.046 | -0.088 | 0.441 |
| 4 | 0.4945 | 0.0055 | +0.2117 | 0.042 | 1.015 | -0.069 | 0.011 |
| 5 | 0.4417 | 0.0583 | -0.1081 | 0.308 | 0.815 | -0.240 | 0.117 |
| 6 | 0.4810 | 0.0190 | +0.3198 | 0.808 | 0.153 | +0.002 | 0.038 |
| 7 | 0.4007 | 0.0993 | +0.0476 | 0.865 | 0.066 | -0.130 | 0.199 |
| 8 | 0.3428 | 0.1572 | +0.2221 | 0.141 | 0.547 | -0.002 | 0.314 |
| 9 | 0.3409 | 0.1591 | +0.2970 | 0.380 | 0.259 | +0.043 | 0.318 |
| 10 | 0.4906 | 0.0094 | +0.1691 | 1.032 | 0.042 | -0.093 | 0.019 |

- Singular values: 1.361, 0.544, 0.399.
- Practical rank 3 of 3; condition number 3.41.
- Weakest direction (ln E, ln G12, ν12) = (-0.307, -0.078, +0.948).
- Correlations: ρ(E,G12) = -0.21, ρ(E,ν12) = -0.65, ρ(G12,ν12) = -0.09.

### Frequency Jacobian, scenario D (strip, best point)

| record | d ln f / d ln E | d ln f / d ln G12 | d ln f / d ν12 | J11 | J22 | J12 | J66 |
|---|---|---|---|---|---|---|---|
| 1 | 0.4992 | 0.0008 | +0.0028 | 1.491 | 0.490 | -0.983 | 0.002 |
| 2 | 0.0118 | 0.4882 | +0.0017 | 0.035 | 0.010 | -0.021 | 0.976 |
| 3 | 0.4971 | 0.0029 | +0.0102 | 1.485 | 0.480 | -0.970 | 0.006 |
| 4 | 0.0438 | 0.4562 | +0.0064 | 0.130 | 0.037 | -0.079 | 0.912 |
| 5 | 0.4942 | 0.0058 | +0.0208 | 1.476 | 0.465 | -0.952 | 0.012 |
| 6 | 0.0888 | 0.4112 | +0.0131 | 0.263 | 0.075 | -0.160 | 0.822 |

- Singular values: 0.882, 0.767, 0.0149.
- Condition number 59.3.
- Weakest direction = (+0.023, +0.013, -1.000): ν12 itself.
- Correlation ρ(E,ν12) = -0.80.

The modes of a narrow strip are beam-like. The D12 term cancels against the D11 and D22 terms of the same mode
(J11 + J22 + J12 ≈ 1 with J12 ≈ -0.97), so |d ln f/d ν12| ≤ 0.021. For the rectangular plate it reaches 0.32.

Largest |d ln f / d ν12| by scenario:

| Scenario | largest \|d ln f / d ν12\| | spread over the FIT modes | condition number |
|---|---|---|---|
| A | 0.320 | 0.428 | 3.4 |
| B | 0.362 | 0.685 | 2.6 |
| E | 0.212 | 0.217 | 5.2 |
| I | 0.178 | 0.190 | 7.4 |
| D | 0.021 | 0.019 | 59.3 |

### Input sensitivities d(quantity) / d ln(input), scenario C

| input | ν12 | ln E | ln G12 | ln D11 | ln D66 | ln H | method |
|---|---|---|---|---|---|---|---|
| thickness | 0 | -3 | -3 | 0 | 0 | 0 | exact |
| mass | 0 | +1 | +1 | +1 | +1 | +1 | exact |
| length | -0.443 | +1.720 | +1.033 | +1.424 | +1.033 | +0.308 | ±1 %, branches by Ritz shape |
| width | +0.442 | +0.280 | +0.967 | +0.575 | +0.967 | +1.689 | ±1 %, branches by Ritz shape |

Physical checks hold to 0.02:

- the length and width rows of ν12 add to zero, because a plate scaled as a whole keeps its shape;
- the rows of ln D11 and of ln D66 each add to 2.

Declared SDs: length 0.1 %, width 0.1 %, thickness 1 %, mass 0.2 %, frequency 0.3 %. The combined SD of ν12 from the
inputs is 0.0006, and from the frequencies 0.0071. For E and G12 the combined input SD is 3.0 %, almost all of it from
the thickness.

Scenario I (ν12 = 0.05) has the length and width ν12 rows -0.268 and +0.259.

In scenarios B and E the length and width rows are NOT_ASSESSED, each with its reason:

- **B:** records 9 and 10 are a close pair that a changed side exchanges, so the fixed ranks do not say which record
  belongs to which mode.
- **E:** ν12 moves by more than 5 per unit ln length, or to another basin.

### Profile excerpt, scenario C (E and G12 refitted at each ν12)

| ν12 | G12/E | E MPa | G12 MPa | D11 N m | D66 N m | FIT RMS | HOLDOUT RMS |
|---|---|---|---|---|---|---|---|
| -0.90 | 0.1209 | 35082 | 4243 | 123.095 | 2.8284 | 16.673 % | 34.832 % |
| -0.60 | 0.1125 | 44708 | 5032 | 46.571 | 3.3546 | 9.027 % | 10.069 % |
| -0.30 | 0.0847 | 51632 | 4374 | 37.826 | 2.9162 | 3.536 % | 1.557 % |
| +0.00 | 0.0772 | 52863 | 4081 | 35.242 | 2.7208 | 2.570 % | 2.108 % |
| +0.15 | 0.0774 | 51911 | 4019 | 35.404 | 2.6794 | 1.700 % | 1.551 % |
| +0.30 | 0.0794 | 50094 | 3980 | 36.699 | 2.6532 | 0.251 % | 0.324 % |
| +0.45 | 0.0828 | 47483 | 3933 | 39.693 | 2.6220 | 2.310 % | 2.783 % |
| +0.60 | 0.0884 | 43878 | 3881 | 45.706 | 2.5871 | 5.621 % | 5.660 % |
| +0.90 | 0.2015 | 25241 | 5085 | 88.565 | 3.3900 | 23.528 % | 16.781 % |

### Profile excerpt, scenario D (strip: flat profile)

| ν12 | G12/E | E MPa | G12 MPa | D11 N m | D66 N m | FIT RMS | HOLDOUT RMS |
|---|---|---|---|---|---|---|---|
| -0.90 | 0.0826 | 49240 | 4067 | 172.771 | 2.7116 | 0.570 % | 1.928 % |
| -0.45 | 0.0810 | 49903 | 4041 | 41.716 | 2.6938 | 0.255 % | 0.314 % |
| +0.00 | 0.0802 | 50100 | 4016 | 33.400 | 2.6771 | 0.105 % | 0.159 % |
| +0.30 | 0.0800 | 50000 | 4000 | 36.630 | 2.6666 | 0.000 % | 0.013 % |
| +0.60 | 0.0801 | 49726 | 3985 | 51.798 | 2.6565 | 0.155 % | 0.535 % |
| +0.90 | 0.0805 | 49281 | 3970 | 172.916 | 2.6464 | 0.377 % | 1.407 % |

In this strip, E and D66 are almost independent of ν12: E varies by 1.8 % and D66 by 2.6 % over the whole range. ν12
and D11 are not determined.

### Minima, all kept

- **E:** ν12 +0.300 (FIT 0.00 %); -0.239 (0.74 %); -0.950 (8.0 %, boundary); -0.950 (82 %, boundary).
- **D:** ν12 +0.575 (0.14 %); -0.400 (0.23 %).
- **F:** ν12 +0.950 (0.20 %, boundary); -0.636 (2.28 %); and seven more between 4 % and 55 %.

### Numerical checks

Convergence from degree 12 to 16:

- all cases are CONVERGED (|Δν12| ≤ 3.4e-5), except D: NOT_CONVERGED, Δν12 = -0.050;
- in B the order changes only inside the symmetric pairs; this is reported and is not a failure.

Other checks:

- **Cross-check with `run_tuning` at the best ν12:** NUMERICALLY_SUPPORTED in every case. E and G12 agree to 1e-8 or
  better.
- **Close groups:** reported in A, B, C, E, G and I.
- **Rank permutations since the reference point:** B (inside pairs) and G.
- **Ritz modes without a record:** none in these scenarios. In a separate test that drops the measured mode 3 and keeps
  the ranks right, the service names Ritz rank 3.

## 4. Identification limitations

1. **ν12 is a weak, second-order quantity of a frequency fit.** With E and G12 free:
   - in a rectangular plate with ten modes it is seen only through |d ln f/d ν12| ≤ 0.3;
   - in a narrow strip, through ≤ 0.02;
   - the diagnostic 2 % level spans ±0.15 of ν12 even for exact data (A, C).
   A frequency noise of 0.3 % gives SD(ν12) ≈ 0.007 at ν12 = 0.3, and 0.017 at ν12 = 0.05, which is a third of the
   value.
2. **Model-form error moves ν12 much more than E or G12.** In the strip, the difference between Ritz degrees 14 and 10
   (0.14 % RMS) moves ν12 from 0.3 to 0.575. Any unmodelled effect of that order will do the same, including:
   - transverse shear;
   - suspension;
   - added mass;
   - thickness variation;
   - a small D16/D26 from layup misalignment.
   The statistical intervals do not cover such errors.
3. **Few modes give competing minima.** With four FIT modes of the rectangular plate, a second minimum at ν12 = -0.24
   fits to 0.74 %. Ten well-spread modes were needed in these examples.
4. **The correspondence is a rank hypothesis at a declared reference point.** If the modes change order between the
   reference point and the true plate, ranks taken from the measured frequency order compare records with other modes.
   The fit is then high-misfit (test `test_a_far_reference_point_changes_the_order_and_the_misfit_shows_it`). An
   exchanged pair of ranks (G) gave a 14 % misfit, but a smaller error could still fit within 2 %. No measured shape is
   compared in this service.
5. **Square plates with E1 = E2.**
   - Symmetric pairs are handled as subspaces in the profile.
   - The length and width sensitivity cannot be assessed when a close pair exchanges under a 1 % change of a side.
   - A real "square" plate is never exactly square: which record belongs to which mode of a split pair is not defined
     by the fixed ranks.
6. **Orientation.** The axes are DECLARED along the edges. Nothing selects or checks them; there is no orientation
   selection by MAC. A plate turned by an angle gives D12 and D66 of other directions.
7. **E and G12 inherit the thickness to the power -3.** A 1 % thickness error is 3 % in E and G12, and nothing in ν12 or
   in D. The bending stiffnesses D11, D66 and H are the primary results. E, G12 and ν12 are conditional engineering
   constants, given as numbers only when ν12 is resolved.
8. **Runtime.** About 30 s per identification at degree 12 (one BLAS thread). A GUI must run it in a worker; cancellation
   and progress are supported.
9. **No real-data validation.** Every result above is synthetic. Fitting real data is a separate, HUMAN-gated task.

## 5. Readiness for GUI integration

**Not ready for integration as a user-facing estimate. The service is ready as a backend for a research-only GUI step
once the following exist:**

1. **Save and reopen.** The block has no saved form yet, and no `complete()` function that recomputes the verdict from
   saved facts, as the other estimation routes have.
2. **Reference point.** The GUI must explain and collect the reference ν12 and G12/E (where the ranks name the modes),
   or derive them in a way the owner accepts.
3. **Owner review of the new numerical policies:**
   - the grid (Δν12 0.025, Δln r 0.1);
   - `CONVERGENCE_NU` 0.005 and `CONVERGENCE_LN` 0.002;
   - `DISCRETIZATION_FACTOR` 10;
   - the root-searched profile-likelihood interval.
4. **Presentation.**
   - Show ν12 only with its intervals and the diagnostic range.
   - Show D11, D66 and H first.
   - Show E and G12 only when resolved.
5. **Optional, separate.** A shape-diagnostic route (documented point coordinates, as in the isotropic route) to check
   the correspondence. It is not part of this task.

## 6. Tests (`tests/test_orthotropic_nu_profile.py`, 30 tests, about 165 s)

| Class | What it proves |
|---|---|
| RectangularRecoveryTests | exact recovery and verdict; bending stiffnesses apart from the constants; all minima kept; analytic Jacobian = finite differences, column sum 0.5; SVD, rank, condition, correlations, energy fractions; exact and numerical input sensitivities (scaling identities); convergence, close modes, the `run_tuning` cross-check; bounds; noise-free residual interval not justified |
| SquareRecoveryTests | recovery on a square plate; every FIT branch followed, pairs as subspaces; a split pair is not followed as one; an order change inside a pair is not a convergence failure; length and width NOT_ASSESSED with the reason |
| NoisyObservationTests | intervals cover the truth and are justified; the profile and linearized half-widths agree; the diagnostic range is wider and is not a confidence interval; residuals above the declared SD make the interval unjustified; propagation of the declared input SDs |
| WeakSensitivityTests | the strip: not resolved, no engineering constant, bending ranges reported |
| CompetingMinimaTests | four FIT modes: the competing minimum is listed, none is chosen |
| BoundaryMinimumTests | ν12 = 0.97: boundary solution refused; length and width sensitivity NOT_ASSESSED |
| CorrespondenceTests | exchanged ranks → HIGH_MISFIT; a missed mode is named; a far reference point → permutations reported, not resolved |
| HoldoutAndPriorTests | changed HOLDOUT frequencies change no minimum and no verdict; a declared prior changes nothing and is compared |
| RefusalTests, CancelTests | 3 FIT refused; invalid requests refused before any solve; cancellation returns nothing |

The scenario table above was produced with the same synthetic generators as the tests (`plate`, `observations`,
`by_rank` in the test module), at degree 12.
