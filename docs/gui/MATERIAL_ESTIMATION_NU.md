# Material Estimation: estimated nu12 (MATERIAL-ESTIMATION-NU-GUI-01)

Research-level GUI integration of the unknown-Poisson-ratio service
`services/orthotropic_nu_profile.py` (ORTHOTROPIC-NU-01, F1, F2) into the Windows
Material Estimation workspace (orthotropic plate workflow). The service is used
unchanged; no solver, optimizer, threshold or gate was added or changed.

The workflow status is unchanged: M8 GATE NOT_MET, D-077 NO_GLOBAL_PARAMETER_VALUE,
Production Auto-ID BLOCKED. Every number this page shows is a conditional research
result of the declared model (free Kirchhoff plate, uniform thickness and density,
material axes along the plate edges).

## 1. The three "Fitted inputs" forms

| Form (combo item) | Fitted | nu12 |
|---|---|---|
| `E1=E2, G12` (`rft.TIED`) | E1 = E2, G12 | fixed, entered on the plate form |
| `E1, E2, G12` (`rft.FREE`) | E1, E2, G12 | fixed, entered on the plate form |
| `E1=E2, G12, nu12 estimated` (`rm.NU_FORM`) | D11 = D22, D12, D66; then E1 = E2, G12, nu12 when resolved | estimated by the profile |

There is no four-parameter route (E1, E2, G12 and nu12 together). The two fixed
forms behave as before; only the diagnostic table of rejected candidates (section 5)
was added to them.

In the estimated form the plate form's nu12 field and its category are disabled; that
nu12 is not used and not saved. The shape review stays optional and no measured shape
enters the estimate.

## 2. Reference nu12 and reference G12 / E (Advanced settings)

Both fields sit under *Advanced numerical settings* and are labelled
"(branch tracking only)". They are **not material values and not starting guesses**:

- The Ritz ranks assigned in section 2 (Frequencies) name the Ritz modes at this one
  point (nu12, G12 / E). Each mode is then followed by its Ritz shape over the whole
  searched plane, so the result does not depend on the reference unless tracking
  fails.
- Choose a point where the frequency order of the Ritz modes is the order you
  assigned.
- Defaults:
  - nu12 = 0.3, the reference nu of the isotropic route;
  - G12 / E = 0.1, the geometric middle of the searched range 0.001 to 10.
- A point near an end of a range leaves most of the plane unfollowable; the service
  marks it inadmissible and the profile shows it shaded.

*Declared SD of ln f* (optional) is the standard uncertainty of each measured ln f
(for example 0.002). It is used only for the conditional statistical interval. When
it is empty, the interval comes from the FIT residuals only, when that is justified.

## 3. Running

The existing Setup / Frequencies / Results / Diagnostics tabs, UNV import, geometry,
mass and provenance are reused. FIT / HOLDOUT / EXCLUDED stay as the user assigned
them; the first mode is never excluded automatically.

"Estimate nu12, E1 = E2 and G12..." asks for confirmation, then runs
`orthotropic_nu_profile.run_profile` in the existing worker. The progress line
reports the Ritz solves; *Cancel* stops the profile and shows no result. The run is
refused (with the reason) when:

- no standalone plate file is loaded, or the plate or the references are invalid;
- the Ritz degree is invalid, or shape tracking is chosen;
- the experimental records changed, or the correspondence is not fixed.

A change of any input clears a shown live result (no stale results). On success the
Results tab opens.

## 4. Results and Diagnostics

**Results** (compact):

- a status line: *CONDITIONAL RESEARCH ESTIMATE (nu12 resolved)* or
  *DIAGNOSTIC ONLY: no engineering constant is released*;
- tiles and a quantities table: D11 = D22, D12, D66, H first; then E1 = E2, G12, nu12.
  When nu12 is not resolved, E1 = E2, G12 and nu12 show *NOT RESOLVED* or
  *NOT REPORTED: no unique value*, never a number. Each row has its diagnostic range
  (not a confidence interval). A conditional 95 % interval is shown only when the
  service justifies it; otherwise the row reads "not given: not statistically
  justified";
- FIT and HOLDOUT frequencies with their errors;
- the profile over nu12, with numbered minima, rejected minima crossed out and
  inadmissible stretches shaded;
- sensitivity to the inputs.

**Diagnostics** (the verdict fold and the details fold): statements, intervals, all
minima with their status (*lowest admissible minimum*, *competing within the
diagnostic level*, "...; not chosen"), rejected candidates with the reason, influence
of each FIT record, branch tracking, the kind of each quantity, and the numerical
policies (marked PROVISIONAL where the service marks them so).

Resolved, unresolved and rejected values are always kept apart. A competing
minimum is never chosen automatically.

## 5. Rejected candidates of the fixed-nu12 forms

When a fixed-nu12 fit ends with `PARAMETER_AT_BOUND` or `STARTS_DISAGREE`, or the
presentation verdict is `NO_ESTIMATE`, the Results page shows the table
*Numerical candidates that were NOT accepted (diagnostic only; not engineering
constants)*. Each row is one minimum the starts reached: values, search bounds,
parameters at a bound, cost, FIT RMS, and the refusal status with its reasons. The
constants table is not shown in that case. Nothing is computed for these candidates
and none of them is chosen.

## 6. Saving and reopening

*Export result (JSON and readable .txt)...* writes two files:

- `<name>.json`, schema `material-estimation-nu-gui/1`, with exactly four top-level
  keys: `schema`, `label`, `source`, `profile`.
  - `profile` is the service's own strict `orthotropic-nu-profile/2` document,
    unchanged (observations, geometry, references, provenance, limitations).
  - `source` holds the experimental file name, path, SHA-256, size, modal-set title,
    other fitted sets and the records `[record, Hz]` that were read.
- `<name>.txt`, a readable summary.

Saving is refused if the experimental file changed since it was read.

*Open result...* recognises the schema and opens the file without fitting or solving
and without reading any file it names. The service recomputes every derived part and
verdict from the saved data. The source part must match the saved observations
exactly. Any damage or forged verdict refuses the file with the reason. Opening
releases the current modal set.

## 7. Test seam

`research_tuning_model.NU_GRID_OPTIONS` (empty by default) is passed into
`ProfileRequest`. It exists only so the page tests can use a coarser grid; it is not
a user setting. `tests/test_orthotropic_nu_gui.py` sets it to
`nu_step 0.1, ln_ratio_step 0.2, tracking_check False` with Ritz degree 10.

## 8. Limitations

- Runtime: at the default grid and Ritz degree 12 one profile takes from about one to
  several minutes on a desktop CPU.
- The reference point is the user's decision; a poor choice gives inadmissible
  stretches or lost branches, which are shown, never hidden.
- The numerical policies (diagnostic level, interval rules) are PROVISIONAL, as in
  the service.
- Verified on synthetic plates only. No real specimen was fitted and no Abaqus run was
  made for this integration.
- Material axes along the plate edges and E1 = E2 are assumptions of the route, not
  checked by it.
