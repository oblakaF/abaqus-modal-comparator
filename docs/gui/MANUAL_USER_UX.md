# MANUAL-USER-UX-01: usability defects found in manual use

The owner used the Windows program with real experimental files and reported the defects below. Every change is in the
presentation: no solver, algorithm, threshold, gate, pairing, saved format, export content or estimation logic is
changed, no scientific warning is removed, and nothing is confirmed for the user. The interface is English.

## Review

| Defect | Cause | Change |
|---|---|---|
| A large empty area under the frequency table | The table pane took a share of the page whatever the number of rows; the table filled it | The pane is never higher than its notes and every row of its table (`_TablePane.cap`, `_RowsTable.full_height`). The rest goes to the shapes and plots below, which also get the larger stretch |
| The FE mode selector stretched over most of the table | The selector's column was the only one that stretched | EXP frequency, FE frequency, Δf and the FE mode choice share the width equally; the selector keeps its compact width (an existing test keeps the FE column growing with the window, which it still does) |
| The pane dividers could not be seen or found | The splitter handle was a thin line of the background colour | A bar with a grip of five dots, blue under the mouse, with the resize cursor and the tooltip "Drag to give more room to the table or to the shapes and plots" (`_Grip`). It takes no more height than before, so the page still fits the small windows the existing tests check |
| "Registration required" was not explained | The badge and the status sentence say what is missing, not what to do | One sentence in the status card, under the badge: what a registration is and where it is set up (MAC / Points, Set up registration...). With a new result the status pane is as high as its card (at most 30 % of the panes) so the sentence is on screen. Not shown for FRF peak records, which a registration does not help |

## MAC / Points: "11 fitted PolyMAX modes" beside a Trial MAC that reports FRF peaks

Not reproduced. The readiness card and the Trial MAC card read the same predicate of the same result
(`mac_points_model._provisional`), and both are rebuilt on every change of the result shown (`result_shown`). Checked:

- an FRF peak file analysed, then a fitted file with 11 modes analysed in its place, and the reverse;
- a new file chosen without analysing it again (the result is cleared on both cards);
- a file with two fitted sets, each analysed;
- the owner's real `SP13_a_polymax.unv` (12 and 21 records), `SP10_b_polymax.unv` and the two `*_polytec.unv` files (19 FRF
  peak records), read only with the program's own reader and analysed against the synthetic FE fixture: the two cards
  agree in every state.

No UI state was changed, because no stale state was found. `test_manual_user_ux.MacStateTests` keeps the transitions
checked. To reproduce the owner's case, the exact file and the steps (and whether a saved result was opened) are needed.

## Materials

| Defect | Change |
|---|---|
| The geometry fields stretched over the card, with their units far from them | Short fields (110 px) with the unit right beside each value; the length unit is chosen beside the width and repeated beside the length |
| The synthetic method test could be taken for an estimation from a real file | The banner "BUILT-IN SYNTHETIC EXAMPLE ... it does not identify your material" is drawn as a callout; in the row of the page's tabs, "Measured modal file? Open Research Tuning" says where a measured file is estimated (its tooltip: by sample type on Research Tuning; the Calculation tab is a method test on synthetic data and does not estimate your material) |
| The intended workflow was hard to find | That button opens Research Tuning (nothing is started or read). It is in the tab row, so it takes no height: Run stays in view in a 900 x 700 window and no choice list is narrowed, as existing tests require |

## Research Tuning: the orthotropic plate

The quick form of the isotropic plate was the reference: the file, the values, their provenance and Calculate first.

| Change | Detail |
|---|---|
| The optional parts are closed | Reference constants, the point document of a shape check, the stated input ranges and the numerical settings (Ritz basis degree, search range) are parts that open with a click. An entered reference value or a read point document opens its part. On the registered FE route, where the reference constants are required, they are open |
| The provenance is beside its value | Measured / Declared on the row of each value (as before) |
| The source is obviously required | Its caption and placeholder say "required" |
| A refusal is said beside the value | The refusal text is the same as before; in addition the value it is about gets a red border and a short note beside it ("Missing: enter a number", "Choose Measured or Declared", "Required: say where these values come from"), and the cursor goes to the first of them. The note goes away when that value is edited. The notes only read the problems of the existing validation (`rm.plate_marks`) |
| The confirmation of the correspondence is under the table | "Declared ranks", then the fixing statement, right under the records with their ranks and FIT / HOLDOUT / EXCLUDED roles (still editable). A refusal for an unfixed correspondence marks the statement |
| Both routes stay | The frequency-only fit and the shape-supported diagnostic (Review shapes, then follow the reviewed branches) are both on the page; the shape review's button stays in view |

The detailed isotropic workflow (not part of this task) keeps its point document and numerical settings open.

## The result of the three standalone workflows

Orthotropic plate, isotropic plate and cantilever beam open with the same overview:

1. the verdict in one line: the headline in bold and its explanation, which holds every limitation of the verdict;
2. the principal quantities as tiles;
3. the FIT / HOLDOUT errors: the drawing, the frequency table, and for the orthotropic plate one line from its own
   statements 3 and 4;
4. the export.

One press away, word for word: "Why this verdict: separate statements, reasons and status codes" (the separate statements,
the reasons of the verdict and the machine-readable codes; for the orthotropic plate also the optimizer, spectral fit and
physical validity statements), and the diagnostics (secondary quantities tables, sensitivity, ranges, profile, shape
tables). A warning of the fit itself stays in view. Nothing is removed from the exports; the codes are unchanged in the
statement (`StatusLine.text()`), in the export and in the readable summary. The INP route keeps its three statements open
at the top of its result, as before.

## The frequency error drawing of a plate

`error_plot` named its first bar series with the list of residuals (`before` was used for the label and then replaced by
the values), so the legend listed the numbers. Now FIT and HOLDOUT are drawn in their own colours and named in the legend,
each bar carries its value, and only the fitted errors are drawn unless "Also show the error at the reference values" is
ticked under the drawing. The numbers are the result's own ln residuals, as before.

## The confirmation of a calculation

It used to show the whole statement in a 720 x 600 text box. It now shows the question, the main inputs (as written in
the statement), a count of the records by role, and the closing statement; "Show every input and assumption" shows the
whole statement, word for word, in the same dialog. No is the default answer; nothing starts unless Yes is pressed.

## Tests changed with the owner's authorisation

The new layout moves the separate statements and the status codes out of the always-visible part. The owner authorised
updating these assertions to "one press away":

- `tests/test_preview02_ui_polish.py`: the beam's statements table;
- `tests/test_preview03_ui_polish.py`: the codes drawn in the status line, the beam's statements, the seven statements of
  the orthotropic result and the three statements of the fit;
- `tests/test_preview02_ui_polish.py` (second authorisation): the search range and the optional reference constants of the
  orthotropic plate are closed by default and shown by one press on their section.

## Verification

- `tests/test_manual_user_ux.py`: the drawing's legend and default, the compact confirmation, the status line, the result
  overview of the three workflows (opening the parts shows every table again), the orthotropic form (closed parts,
  provenance beside values, refusal marks and focus, confirmation under the table, editable roles), Review (pane height,
  shared widths, the grip, the registration sentence), Materials (guide, button, units beside values) and the MAC /
  Points transitions.
- Before-and-after screenshots (Qt offscreen; no window on the desktop, no input sent) at 900 x 680, 1366 x 768 and
  1920 x 1080, with the default font of a test machine, and at 125 % and 150 % display scaling. They are build outputs and
  are not committed.

## Remaining limitations

- The verdict cells of the statement tables hold codes; they are in the closed part.
- The MAC / Points contradiction is not reproduced; it needs the owner's file and steps.
- The registered FE route of the plate form keeps its long layout (it was not part of this task).
