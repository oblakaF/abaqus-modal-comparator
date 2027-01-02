# ORTHOTROPIC-NU-01: E1 = E2, G12 and an unknown nu12 of a free orthotropic plate from frequencies

Research result. Synthetic plates only: no real experimental data, no Abaqus run, no GUI change. M8 GATE NOT_MET,
D-077 NO_GLOBAL_PARAMETER_VALUE and Production Auto-ID BLOCKED are unchanged. No SPEC, DECISIONS, STATUS, gate or
threshold was changed.

- **NU-01:** `45a46b0a29103a94d1bbd92e949cb877151139a7` (parent `e8243bd`).
- **F1 (numerical robustness and persistence):** the commit that changes this file.

Service: `src/services/orthotropic_nu_profile.py`:
- `run_profile(ProfileRequest)`;
- `export_document(block)` and `block_from_export(document)` to save and reopen.

Tests: `tests/test_orthotropic_nu_profile.py`, 52 tests.

**Status of the numbers in this note.** Every numerical policy of this service is a PROVISIONAL research policy, not an
accepted scientific threshold. Each result lists its policies under `numerical_policies` with the status
`PROVISIONAL_RESEARCH_POLICY_NOT_AN_ACCEPTED_THRESHOLD`; the levels taken from the existing tuning service are marked
`EXISTING_LEVEL_OF_research_frequency_tuning`.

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
| Close-mode rule | `registered_ritz_estimation._close_groups` |
| Levels | `research_frequency_tuning.MISFIT_RMS`, `PRACTICAL_RANK_RATIO`, `CONDITION_LIMIT`, `assess_fit_quality` |
| Inner refit check | `research_frequency_tuning.run_tuning` (E1 = E2, nu12 held) on the same fixed branches |
| Profile approach and saved-result pattern | `standalone_isotropic_plate` (`complete`, `block_from_export`) |

The only searches are `scipy.optimize.minimize_scalar` (bounded) and `brentq`.

### Profile

At a fixed nu12 and a fixed ratio r = G12 / E, every frequency goes exactly as sqrt(E). E therefore follows in closed
form from the FIT records, and the FIT cost is a function of (nu12, ln r) only.

1. **Grid.** The grid covers the whole numerical range: nu12 from -0.95 to 0.95, and G12 / E from 1e-3 to 10.
   - **Exact ends (F1).** Both ends of each range are grid nodes for every spacing. The spacing used is the largest
     one not above the requested one that divides the range.
   - **Reported (F1).** The result records the requested and the actual spacing, the number of nodes and the
     searched ends (`search`).
   - **What was wrong before.** The default step of 0.1 in ln r does not divide ln(10 / 0.001) = 9.21, so NU-01
     searched G12 / E only up to 9.93. A nu12 step that does not divide 1.9 (for example 0.07) would have ended at
     0.93.
2. **Branches.** Every record is compared with the Ritz branch that had its fixed rank at a declared reference point.
   That branch is followed by Ritz shape, one grid spacing per step.
   - **Pairs (NU-01).** A symmetric pair of equal frequencies (square plate, E1 = E2) is followed as a subspace.
   - **Exact degeneracies (F1).** A branch that enters a cluster of equal frequencies it was not in before (an exact
     crossing that falls on a grid node) is followed as that subspace when its shape lies in it at the tracking
     level. Beyond the degeneracy, which mode it continues as is recognised from the last ordinary node of the walk.
3. **Inadmissible nodes (F1).** A grid node is **inadmissible** when either of these holds:
   - a FIT branch was not followed to it at the tracking level (`FIT_BRANCH_NOT_FOLLOWED`);
   - a second tracking path (the other axis first) follows a FIT branch there to another Ritz mode or cluster, or does
     not follow it at all (`TRACKING_PATHS_DISAGREE`).

   An inadmissible node keeps its residual in the result, but it is not evidence. Specifically:
   - the profile refits each nu12 over admissible nodes only;
   - minima at inadmissible nodes are listed apart (`inadmissible_minima`) and never chosen;
   - a minimum next to an inadmissible node is marked (`next_to_inadmissible`);
   - no diagnostic range or interval crosses an inadmissible point.

   `tracking` counts the lost, disagreeing, degenerate and inadmissible nodes.
4. **Minima.** Every local minimum of the admissible grid is kept and refined in its own bracket by nested bounded
   one-dimensional searches.
   - **Re-centring (F1).** A refined point that ends on the edge of its bracket has the bracket centred on it again,
     at most 12 times. `refinement` records whether it settled.
   - A minimum at an end of the range is a BOUNDARY solution.
5. **HOLDOUT.** HOLDOUT records are evaluated at every point. They take no part in any ordering, choice or verdict.

### Bounds, references, assumptions and estimates (kept apart: `parameter_kinds`)

| Kind | Content | Effect |
|---|---|---|
| Mathematical (constitutive) bounds | -1 < nu12 < 1, E > 0, G12 > 0 (`null` in JSON: no bound) | define the admissible set |
| Numerical range | nu12 in [-0.95, 0.95], G12 / E in [1e-3, 10] | an estimate at an end is a BOUNDARY solution |
| Numerical reference (`NUMERICAL_REFERENCE_NOT_A_MATERIAL_VALUE`) | reference nu12 and G12/E, Ritz degree | where the fixed ranks name the modes; not a material value and not a starting guess |
| Entered inputs (`ENTERED_PLATE_INPUTS`) | length, width, thickness, mass, their categories and source | held fixed; the nu12 field of a plate declaration is not an input and is not saved |
| Model assumptions (`DECLARED_MODEL_ASSUMPTIONS_NOT_VERIFIED`) | Kirchhoff, free edges, E1 = E2, axes along the edges, rank correspondence | stated, not checked |
| Material-specific prior (`MATERIAL_SPECIFIC_PRIOR_NOT_USED_IN_THE_ESTIMATE`) | optional (low, high, source) | compared with the result only |
| Estimated (`ESTIMATED_CONDITIONAL` or `NOT_REPORTED`) | E, G12, nu12 (only when nu12 is resolved); D11, D12, D66, H | conditional on all of the above |

### Verdict (FIT records only)

`NU12_RESOLVED_CONDITIONAL` is returned only when none of the following holds; otherwise the verdict is
`NU12_NOT_RESOLVED` and every reason is listed:

- the best FIT RMS is above 2 %;
- the best point is at an end of the range;
- **(F1)** no admissible minimum exists;
- **(F1)** the best minimum lies next to an inadmissible region;
- **(F1)** the refinement of the best minimum did not settle;
- the practical rank of the FIT Jacobian is below 3, or its condition number is above 1000;
- another admissible minimum fits within the diagnostic level;
- **(F1)** an inadmissible minimum fits within that level: the data neither support nor exclude it;
- the FIT records fit over the whole nu12 range;
- a FIT branch was lost at the best point;
- the estimate moves when the Ritz basis is refined by four degrees.

### Two kinds of range, kept apart

- **Diagnostic range** (`DIAGNOSTIC_RANGE_NOT_A_CONFIDENCE_INTERVAL`).
  - It holds the admissible nu12 of the profile whose refitted FIT RMS is within the diagnostic level, with the ranges
    of E, G12, D11, D12, D66 and H over them.
  - **(F1)** It names the inadmissible nu12, and whether the range meets them.
- **Statistical intervals** (`CONDITIONAL_STATISTICAL_INTERVAL`, 95 %, profile likelihood): one with a declared SD
  (chi2 with 1 dof) and one from the residual SD (F(1, n-3)).
  - **(F1)** The refined best point is added to the profile points, so an interval around an off-grid minimum, or
    narrower than the grid spacing, is found.
  - **(F1)** Each end is a root of the refitted profile between the last point inside and the first point outside.
    It is **verified**: the inner point is inside, the outer point outside, and three points between the inner point
    and the end stay inside (`crossings`).
  - **(F1)** An interval is marked `justified` only when all of these hold:
    - nu12 is resolved;
    - the minimum is interior;
    - both ends are verified crossings;
    - neither end reaches the range end or an inadmissible region;
    - no other region lies within the level;
    - the residuals agree with the declared SD, or, for the residual-SD interval, there are at least 3 degrees of
      freedom and the residuals exceed 10 × the Ritz discretization change.

### Saved results (F1)

`export_document` writes strict JSON. `json.dumps(..., allow_nan=False)` succeeds: non-finite numbers are `null`.

The saved block holds the **evidence**:
- the plate inputs, assignments and request;
- the searched grid and the tracking summary;
- the profile, the minima, the inadmissible minima and the best point;
- the Jacobian, the convergence facts, the interval evidence and the sensitivity rows;
- the mode checks and the cross-check.

`block_from_export` refuses a file when any of these checks fails:
- schema, label and keys: any missing or unknown field is refused;
- no NaN or infinity anywhere;
- the plate inputs and the request are admissible;
- the saved grid is the one the request gives;
- one profile point per grid nu12;
- every point's cost equals the sum of its FIT residuals squared, and those residuals have zero mean;
- every point's RMS values, G12, ratio and D11 / D12 / D66 / H follow from E, nu12 and the thickness;
- the lost FIT records follow from the lost branches, and the admissibility follows from both;
- the minima are sorted, and the best point is the first;
- no admissible profile point lies below the best;
- the Jacobian is one row per FIT record;
- the interval levels follow from the best cost and the SD, each end lies in its bracket, and each interval contains
  the best point;
- the exact thickness and mass rows are unchanged.

`complete` then computes every verdict again from the evidence: identifiability, convergence status, resolution of nu12,
statistical judgements, sensitivity summary, frequency rows, fit quality, constants, bounds, parameter kinds and
presentation. The same function makes the live result, so a live block and a reopened one are identical. A file that
claims a verdict its evidence does not give is shown with the verdict of its evidence.

## 3. Results (synthetic, degree 12)

### How the evidence was made

- **Data.** The "measured" frequencies are Ritz frequencies at degree 14 of plates with E = 50,000 MPa and
  G12 = 4,000 MPa. Noise, where present, is independent and normal on ln f.
- **Plates.** 300 × 200 × 2 mm (180 g), 250 × 250 × 2 mm (180 g) and 400 × 50 × 2 mm (90 g).
- **Grid.** The default grid: 77 × 94 nodes, actual spacings 0.025 and 0.0990.
- **Save and reopen.** Every case below was saved and reopened, and the reopened block equals the live one.

| Case | true ν12 | best ν12 | FIT RMS | verdict | adm. minima | inadm. minima (within level) | FIT-lost nodes | path-disagreement nodes | degenerate nodes | inadm. % | inadmissible profile ν12 | s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A rectangle, 10 FIT, exact | 0.3 | 0.3000 | 0.000 % | RESOLVED | 4 | 5 (0) | 3182 | 296 | 0 | 48 | [-0.95,-0.75], [0.925,0.95] | 103 |
| B square, 10 FIT, exact | 0.05 | 0.0500 | 0.000 % | RESOLVED | 3 | 0 (0) | 1791 | 76 | 94 | 26 | — | 92 |
| C rectangle, 0.3 % noise | 0.3 | 0.3025 | 0.249 % | RESOLVED | 4 | 5 (0) | 3182 | 296 | 0 | 48 | [-0.95,-0.75], [0.925,0.95] | 104 |
| I rectangle, ν12 = 0.05, 0.3 % noise | 0.05 | 0.0552 | 0.250 % | RESOLVED | 3 | 3 (0) | 3182 | 296 | 0 | 48 | [-0.95,-0.75], [0.925,0.95] | 98 |
| D strip 400×50, 6 FIT, exact | 0.3 | 0.2993 | 0.000 % | NOT_RESOLVED | 2 | 0 (0) | 0 | 0 | 0 | 0 | — | 56 |
| E rectangle, 4 FIT, exact | 0.3 | 0.3000 | 0.000 % | NOT_RESOLVED | 3 | 1 (0) | 664 | 234 | 0 | 12 | — | 51 |
| F rectangle, ν12 = 0.97 | 0.97 | 0.9500 | 0.205 % | NOT_RESOLVED | 1 | 10 (0) | 4516 | 2547 | 0 | 98 | [-0.95, 0.90] | 49 |
| G rectangle, ranks 2↔3 exchanged | 0.3 | -0.1550 | 14.2 % | NOT_RESOLVED | 2 | 1 (0) | 2989 | 327 | 0 | 46 | [-0.95,-0.75], [0.925,0.95] | 72 |
| N rectangle, off-grid ν12 = 0.3125, SD 0.0002 | 0.3125 | 0.3125 | 0.000 % | RESOLVED | 4 | 5 (0) | 3182 | 296 | 0 | 48 | [-0.95,-0.75], [0.925,0.95] | 104 |
| K as F, ν12 step 0.07, ln step 0.15 | 0.97 | 0.9500 | 0.205 % | NOT_RESOLVED | 2 | 6 (0) | 1307 | 171 | 0 | 81 | [-0.95,-0.611] | 19 |

The reasons the service gave:

- **D:**
  - a competing minimum at ν12 = -0.625 (0.35 %), which did not settle: a point of a flat valley;
  - the WHOLE ν12 range fits at the 2 % level.
- **E:** a competing minimum at ν12 = -0.239 (0.74 %).
- **F and K:** a boundary solution at the upper end. Their diagnostic range meets an inadmissible region.
- **G:** FIT RMS 14.2 %, above the diagnostic level.
- **H (3 FIT):** refused before any solve, as in NU-01.

### What F1 changed in the evidence

1. **Lost branches were silently counted as evidence in NU-01.** On the rectangular plate a FIT branch is not followed
   at 44 % of the grid nodes; with the second-path check, 48 % of nodes are inadmissible. These nodes lie at very small
   and very large G12 / E and at |ν12| near 1, where modes cross and veer within one grid step. NU-01 evaluated their
   residuals as if the correspondence held there.
   - In the resolved cases none of these regions changes the verdict: their minima (12 % to 64 % RMS) lie outside
     the diagnostic level.
   - In case F, 98 % of the nodes are inadmissible (reference point ν12 = 0.94, near the end). The
     diagnostic range there is bounded by the tracking, not by the data, and the result says so.
2. **An exact mode crossing on a grid node is now passed through.** For the square plate with E1 = E2, the 2nd and 3rd
   modes are equal at exactly ν12 = 0, a grid node. There a single mode is undefined and the step MAC is 0.5.
   - With the cumulative tracking rule, this broke every branch beyond it: the whole half-plane ν12 ≤ 0 became
     inadmissible, and the square case would have been refused.
   - With the degenerate-node rule, the 94 nodes of that row are recognised and passed. Both tracking paths agree
     (0 disagreeing nodes in a 5 × 3 test grid), and the case is resolved again.
3. **Strip (D): the NU-01 statement was wrong and is withdrawn.** NU-01 reported the strip's best point at
   ν12 = 0.575 (0.14 % RMS, NOT_CONVERGED) and concluded that a 0.14 % discretization difference moves ν12 by 0.27.
   - That was a refinement artefact. D66 is fixed far better than the grid spacing of G12/E (10 %). A grid minimum
     therefore sits where the narrow valley passes a node, and the refinement in one bracket stopped short of the true
     minimum.
   - With exact grid ends and re-centred refinement, the strip's best point is ν12 = 0.2993 at degree 12 (0.2954 at
     degree 10), 0.000 % RMS, CONVERGED, and the same on the coarse, default and fine grids.
   - The verdict is unchanged: NOT_RESOLVED, because the whole ν12 range fits at the 2 % level.
4. **Upper ratio end.** The searched G12 / E now reaches 10.000 exactly (NU-01: 9.93).

### Intervals of ν12

| Case | diagnostic range (2 %) | declared-SD 95 % | ends verified | justified | residual-SD 95 % | justified | linearized SD(ν12) |
|---|---|---|---|---|---|---|---|
| A | [0.125, 0.425] | [0.2905, 0.3093] (SD 0.002) | yes | yes | point | no: residuals are the Ritz discretization | 0.0048 |
| B | [-0.050, 0.150] | [0.0433, 0.0567] (SD 0.002) | yes | yes | point | no: as A | 0.0034 |
| C | [0.125, 0.425] | [0.2883, 0.3163] (SD 0.003) | yes | yes | [0.2854, 0.3190] | yes | 0.0071 |
| I | [-0.200, 0.250] | [0.0209, 0.0855] (SD 0.003) | yes | yes | [0.0135, 0.0912] | yes | 0.0167 |
| N | [0.150, 0.425] | **[0.31160, 0.31338]** (SD 0.0002) | yes | yes | point | no: as A | 0.00047 |
| D | [-0.950, 0.950] | [-0.187, 0.608] | yes | no: not resolved | [0.2982, 0.3004] | no | 0.195 |
| E | [-0.400, 0.500] | [0.2736, 0.3244] | yes | no: not resolved | point | no: 1 dof | 0.0129 |
| F | [0.925, 0.950] | — | — | — | [0.9433, 0.9500] | no: boundary, range end | — |
| G | — | — | — | — | [-0.725, 0.824] | no: not resolved, reaches an inadmissible region | — |

**Narrow off-grid interval (N).**
- The 95 % interval is 0.0018 wide, 1/14 of the grid spacing, and contains no grid node.
- Both ends are found from the refined minimum (ν12 = 0.31249):
  - lower: between it and the grid point 0.300;
  - upper: between it and 0.325.
- Both ends are verified: the refitted profile minus the level is -1.5e-7 inside and +2.8e-5 outside, and the root
  residuals are below 1e-11.
- The half-width agrees with 1.96 × the linearized SD to within 1 %.
- Built from the grid points alone, as in NU-01, the profile gives **no** interval here: no grid point lies within the
  level.

### Grid refinement and tracking paths (case C, noise 0.3 %)

| Grid (ν12 step / ln step) | nodes | paths | best ν12 | E MPa | G12 MPa | declared-SD 95 % | residual-SD 95 % | s |
|---|---|---|---|---|---|---|---|---|
| coarse 0.05 / 0.196 | 39 × 48 | two | 0.3025 | 50057 | 3979 | [0.2883, 0.3163] | [0.2854, 0.3190] | 35 |
| default 0.025 / 0.099 | 77 × 94 | two | 0.3025 | 50057 | 3979 | [0.2883, 0.3163] | [0.2854, 0.3190] | 104 |
| default, one path | 77 × 94 | one | 0.3025 | 50057 | 3979 | [0.2883, 0.3163] | [0.2854, 0.3190] | 58 |
| fine 0.0125 / 0.050 | 153 × 186 | two | 0.3025 | 50057 | 3979 | [0.2883, 0.3163] | [0.2854, 0.3190] | 200 |

What changes and what does not:

- **The same on every grid:**
  - the best point, the constants and both intervals (all 4 decimals shown);
  - the verdict;
  - the convergence (Δν12 = 8e-6 from degree 12 to 16).
- **Grid-dependent, and diagnostic only:**
  - the diagnostic range: [0.150, 0.400] coarse, [0.125, 0.425] default, [0.113, 0.425] fine;
  - the inadmissible regions;
  - the number of minima of distant basins.
- **The second path.** It changes no number of C. It adds 296 inadmissible nodes in the far regions.
- **The strip (D)** gives the same best ν12 on all three grids (0.2954 at degree 10; 0.2993 at degree 12).

### Frequency Jacobian, scenario A (best point; unchanged from NU-01)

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

- Singular values: 1.361, 0.544, 0.399; condition number 3.41.
- Weakest direction (ln E, ln G12, ν12) = (-0.307, -0.078, +0.948).
- Correlations: ρ(E,G12) = -0.21, ρ(E,ν12) = -0.64, ρ(G12,ν12) = -0.09.

### Frequency Jacobian, scenario D (strip, corrected best point ν12 = 0.2993)

| record | d ln f / d ln E | d ln f / d ln G12 | d ln f / d ν12 | J11 | J22 | J12 | J66 |
|---|---|---|---|---|---|---|---|
| 1 | 0.4998 | 0.0002 | +0.0015 | 1.098 | 0.097 | -0.196 | 0.000 |
| 2 | 0.0120 | 0.4880 | +0.0016 | 0.026 | 0.002 | -0.004 | 0.976 |
| 3 | 0.4992 | 0.0008 | +0.0054 | 1.097 | 0.095 | -0.193 | 0.002 |
| 4 | 0.0445 | 0.4555 | +0.0061 | 0.097 | 0.006 | -0.014 | 0.911 |
| 5 | 0.4984 | 0.0016 | +0.0110 | 1.095 | 0.092 | -0.190 | 0.003 |
| 6 | 0.0904 | 0.4096 | +0.0125 | 0.196 | 0.013 | -0.028 | 0.819 |

- Singular values: 0.885, 0.767, 0.0103; condition number 86.
- Weakest direction = (+0.013, +0.013, -1.000): ν12 itself.
- Correlations: ρ(E,ν12) = -0.73, ρ(G12,ν12) = -0.70.

The strip's modes are beam bending modes (J11 ≈ 1.1) and torsion modes (J66 ≈ 0.9). In both, the D12 term nearly
balances the transverse curvature term (J22 ≈ 0.1, J12 ≈ -0.19), so |d ln f / d ν12| ≤ 0.013.

Largest |d ln f / d ν12| over the FIT modes:

| Case | largest | spread | condition number |
|---|---|---|---|
| A | 0.320 | 0.428 | 3.4 |
| B | 0.362 | 0.685 | 2.6 |
| E | 0.212 | 0.217 | 5.2 |
| I | 0.178 | 0.190 | 7.4 |
| D | 0.012 | 0.011 | 86 |

### Input sensitivities d(quantity) / d ln(input), scenario C

| input | ν12 | ln E | ln G12 | ln D11 | ln D66 | ln H | method |
|---|---|---|---|---|---|---|---|
| thickness | 0 | -3 | -3 | 0 | 0 | 0 | exact |
| mass | 0 | +1 | +1 | +1 | +1 | +1 | exact |
| length | -0.443 | +1.720 | +1.033 | +1.424 | +1.033 | +0.308 | ±1 %, branches by Ritz shape |
| width | +0.442 | +0.280 | +0.967 | +0.575 | +0.967 | +1.689 | ±1 %, branches by Ritz shape |

Checks and propagated uncertainties:
- The length and width rows of ν12 add to zero, and the rows of ln D11 and of ln D66 each add to 2.
- Declared SDs: length 0.1 %, width 0.1 %, thickness 1 %, mass 0.2 %, frequency 0.3 %.
  - ν12: combined input SD 0.0006, frequency SD 0.0071.
  - ln E: input SD 0.030 (almost all from the thickness), frequency SD 0.0033.

Other cases:

| Case | length row of ν12 | width row of ν12 | Note |
|---|---|---|---|
| I | -0.268 | +0.259 | |
| N | -0.452 | +0.451 | |
| D | +0.352 | -0.352 | |
| B | NOT_ASSESSED | NOT_ASSESSED | close pair 9/10 exchanged by a changed side |
| E | NOT_ASSESSED | NOT_ASSESSED | the estimate leaves its local bracket |
| F, K | NOT_ASSESSED | NOT_ASSESSED | boundary |

### Profile excerpt, scenario C (E and G12 refitted at each ν12, admissible nodes only)

| ν12 | G12/E | E MPa | G12 MPa | D11 N m | D66 N m | FIT RMS | HOLDOUT RMS | admissible |
|---|---|---|---|---|---|---|---|---|
| -0.90 | 0.1209 | 35082 | 4243 | 123.095 | 2.8284 | 16.673 % | 34.832 % | no |
| -0.60 | 0.1125 | 44708 | 5032 | 46.571 | 3.3546 | 9.027 % | 10.069 % | yes |
| -0.30 | 0.0847 | 51632 | 4374 | 37.826 | 2.9162 | 3.536 % | 1.557 % | yes |
| +0.00 | 0.0772 | 52863 | 4081 | 35.242 | 2.7208 | 2.570 % | 2.108 % | yes |
| +0.15 | 0.0774 | 51911 | 4019 | 35.404 | 2.6794 | 1.700 % | 1.551 % | yes |
| +0.30 | 0.0794 | 50094 | 3980 | 36.699 | 2.6532 | 0.251 % | 0.324 % | yes |
| +0.45 | 0.0828 | 47483 | 3933 | 39.693 | 2.6220 | 2.310 % | 2.783 % | yes |
| +0.60 | 0.0884 | 43878 | 3881 | 45.706 | 2.5871 | 5.621 % | 5.660 % | yes |
| +0.90 | 0.2015 | 25241 | 5085 | 88.565 | 3.3900 | 23.528 % | 16.781 % | yes |

### Profile excerpt, scenario D (strip: flat profile; all admissible)

| ν12 | G12/E | E MPa | G12 MPa | D11 N m | D66 N m | FIT RMS | HOLDOUT RMS |
|---|---|---|---|---|---|---|---|
| -0.90 | 0.0826 | 49240 | 4067 | 172.771 | 2.7116 | 0.570 % | 1.928 % |
| -0.45 | 0.0810 | 49903 | 4041 | 41.716 | 2.6938 | 0.255 % | 0.314 % |
| +0.00 | 0.0802 | 50100 | 4016 | 33.400 | 2.6771 | 0.105 % | 0.159 % |
| +0.30 | 0.0800 | 50000 | 4000 | 36.630 | 2.6666 | 0.000 % | 0.013 % |
| +0.60 | 0.0801 | 49726 | 3985 | 51.798 | 2.6565 | 0.155 % | 0.535 % |
| +0.90 | 0.0805 | 49281 | 3970 | 172.916 | 2.6464 | 0.377 % | 1.407 % |

Over the whole range E varies by 1.8 % and D66 by 2.6 %. ν12 and D11 are not determined by these six modes.

### Other numerical checks

- **Convergence, degree 12 → 16:** CONVERGED in every case. |Δν12| ≤ 3.4e-5, except the strip D at 1.3e-3; that is
  still within the provisional policy of 0.005.
- **Cross-check with `run_tuning`:** NUMERICALLY_SUPPORTED in every case; E and G12 agree to 1e-7 or better.
- **Rank permutations:** G (2) and N (1).
- **Ritz mode without a record:** N, rank 12, above the last FIT record.
- **Missed mode:** in the separate missed-mode test, Ritz rank 3 is named.

## 4. Identification limitations (as of F1)

1. **ν12 is a weak, second-order quantity of a frequency fit.** With E and G12 free:
   - in a rectangular plate with ten modes it is seen through |d ln f / d ν12| ≤ 0.32;
   - in a narrow strip, through ≤ 0.013;
   - the 2 % diagnostic level spans ±0.15 of ν12 even for exact data;
   - a frequency noise of 0.3 % gives SD(ν12) ≈ 0.007 at ν12 = 0.3, and 0.017 at ν12 = 0.05.
2. **Model-form error is not covered by the intervals.** The statistical intervals assume a correct model and a correct
   correspondence. ν12 moves more than E or G12 for any unmodelled effect, such as:
   - transverse shear;
   - suspension;
   - added mass;
   - thickness variation;
   - D16/D26.

   The NU-01 example given for this (the strip moving 0.27 for a 0.14 % difference) was a refinement artefact and is
   withdrawn (section 3). The size of this sensitivity for real model errors is not established by synthetic data.
3. **Few modes give competing minima.** With four FIT modes, a second minimum fits to 0.74 %.
4. **The correspondence is a rank hypothesis at a declared reference point.** Branches are followed by Ritz shape only.
   - Over large parts of the plane (44 % to 98 % of the nodes in these cases) a FIT branch cannot be followed at the
     tracking level, because modes cross and veer within one grid step.
   - Those regions are now reported as inadmissible, not used. That is a gap in what the data are compared against,
     not a statement about the material.
   - A reference point near the end of the range (F) leaves almost the whole plane inadmissible.
   - No measured shape is compared.
5. **Valley minima.** In a narrow curved valley, a minimum of a distant basin may not settle within 12 re-centred
   brackets. It is then listed and marked `settled: false`. The best minimum in every case here settled with 0
   re-centres.
6. **Square plates.**
   - Pairs and exact crossings on grid nodes are followed as subspaces.
   - The length and width sensitivity of a square plate stays NOT_ASSESSED: a changed side splits the pairs, and the
     ranks do not say which record is which.
7. **Orientation.** The axes are declared along the edges; nothing selects or checks them, and nothing uses MAC for it.
8. **E and G12 inherit thickness^-3.** D11, D66 and H are the primary results. E, G12 and ν12 are conditional
   constants, reported only when ν12 is resolved.
9. **Runtime at degree 12, one BLAS thread:**
   - 50 to 105 s per identification with the second tracking path and refinement;
   - 58 s for case C with one path;
   - 35 s on the coarse grid;
   - 200 s on the fine grid.

   Cancellation and progress are supported.
10. **No real-data validation.** Every result is synthetic. Real data is a separate, HUMAN-gated task.

## 5. Readiness for GUI integration

**The backend is ready for a research-only GUI step. It is not ready as a user-facing material estimate.**

Ready now:
- the service runs in a worker thread with cancel and progress;
- results are saved as strict JSON and reopened with every verdict recomputed;
- tampered or damaged files are refused;
- references, inputs, assumptions, priors and estimates are labelled apart;
- diagnostic ranges are kept apart from statistical intervals;
- every numerical policy carries a provisional status.

Still open before a GUI step:
1. **Reference point.** How the user gives the reference ν12 and G12/E, or how it is derived, is the owner's decision.
   Case F shows why it matters.
2. **Owner review of the provisional numerical policies:**
   - grid steps;
   - convergence 0.005 / 0.002;
   - discretization factor 10;
   - re-centring limit 12;
   - three interior crossing checks;
   - the second-path rule, including "unconfirmed" nodes.
3. **Presentation:**
   - show D11, D66 and H first;
   - show ν12 only with its statistical interval, the diagnostic range and the inadmissible regions;
   - show E and G12 only when resolved.
4. **Runtime.** About 1–2 minutes per run at degree 12: a progress display is needed, and a coarse first pass may be
   wanted.
5. **Real data.** Validation on real data, under a separate HUMAN gate.

## 6. Tests (`tests/test_orthotropic_nu_profile.py`, 52 tests, about 4 minutes at degree 10)

The tests run on coarse grids: ν step 0.05 and ln-ratio step 0.2 (actual step 0.196), and for the correspondence,
holdout, prior and competing-minima tests ν step 0.1 with the same ln-ratio step. Where the second tracking path is not
what a test checks, that test runs one path only. The grid-refinement and path comparison of the evidence above uses
the default and fine grids. The re-centred refinement is the dominant cost: the four-mode competing-minima case takes
about 45 s even on the coarsest grid, almost all of it in `local_minima`.

| Class | What it proves |
|---|---|
| RectangularRecoveryTests | recovery and verdict; bending apart from constants; all minima kept; analytic Jacobian = finite differences; SVD, rank, condition, correlations; exact and numerical input sensitivities; convergence and cross-check; exact bounds; reference, assumptions and estimates kept apart, policies marked provisional; lost branches never evidence |
| SquareRecoveryTests | pairs as subspaces; order change inside a pair is not a convergence failure; changed side NOT_ASSESSED; the exact crossing at ν12 = 0 does not break the branches |
| TrackingPathTests | without the subspace step the crossing is ambiguous (MAC 0.5); both paths follow every branch through it and agree; a node the paths disagree on, or one the second path does not confirm, is inadmissible |
| GridEndpointTests | exact ends and reported spacing for divisible and non-divisible steps; the former grid missed G12/E = 10 |
| InadmissibleRegionTests | an interval stops at an inadmissible point and is not justified; an end that is not a crossing is not verified; the diagnostic range holds admissible points only; inadmissible minima are listed apart and never chosen; a hidden one within the level, a minimum at an inadmissible edge, or none admissible: not resolved |
| NoisyObservationTests | intervals cover the truth, are justified and agree with the linearization; diagnostic range wider; inconsistent SD unjustified; input propagation; the 0.05 and 0.1 ν grids give the same result |
| WeakSensitivityTests | strip not resolved; bending ranges given; the refined minimum follows the narrow valley and does not depend on the grid |
| CompetingMinimaTests | four FIT modes: the competing minimum is listed, none is chosen |
| BoundaryMinimumTests | boundary refused; sensitivities NOT_ASSESSED; with a step of 0.07 the upper end 0.95 is still searched and reached |
| NarrowIntervalTests | an interval 1/14 of the grid spacing around an off-grid minimum, ends verified from the refined minimum, no grid node inside; the grid points alone give none |
| CorrespondenceTests | exchanged ranks → high misfit; a missed mode is named; a far reference → permutations, not resolved |
| HoldoutAndPriorTests | HOLDOUT and a prior change no minimum and no verdict |
| PersistenceTests | strict JSON; reopen = live block; forged verdicts are ignored and recomputed; a competing minimum added as evidence changes the reopened verdict; 14 kinds of tampering or damage are refused; other versions and extra parts are refused |
| RefusalTests, CancelTests | refusals before any solve; cancellation returns nothing |

The evidence above was produced with the same synthetic generators as the tests, at degree 12. The scripts and JSON
files are kept in the work root (`build/ortho_nu01_f1/`) and are not part of the repository.
