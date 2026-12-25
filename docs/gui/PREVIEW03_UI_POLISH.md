# WINDOWS-PREVIEW-03: final UI polish

Presentation only. No service, algorithm, threshold, gate, pairing, saved format or estimation logic is changed, and no
scientific warning or limitation is removed. Every number shown is the one the tables already gave. The interface is
English.

Scope: the five pages of the program's window (`new_gui.production_window`): Analyze, Review, MAC / Points, Materials and
Research Tuning, in their empty, loaded, successful, refused and diagnostic-only states, at 900 x 680, 1366 x 768 and
1920 x 1080.

## What changed

### All pages

| Change | Where |
|---|---|
| One look for every tab row (the Materials tabs were the only styled ones), a soft selection colour in tables (a selected row no longer hides its own drop-down), slim scroll bars, one border for the log and text areas | `theme.py` |
| A file is shown by its name; the whole path is the tooltip of the field. What is used is still the path | Analyze, Materials (FE / Experiment), Research Tuning (INP, UNV, ODB, plate file, point document, beam file) |
| Shorter page subtitles. The limitation in each is kept ("Nothing here is computed from a manual choice", "No material value is issued") | `production_window.py` |

### Analyze and Review

| Change | Detail |
|---|---|
| The status is read in words beside its code | "Registration required" next to the badge `REGISTRATION_REQUIRED`; the badge keeps the code exactly, with a tooltip saying it is the code that is saved and exported. An unknown code is shown with its underscores as spaces |
| Review without a result has its title and one sentence at the top | before: one sentence in the middle of an untitled page |

### MAC / Points

| Change | Detail |
|---|---|
| Without a result only the readiness card and the exploratory card are shown | the second card repeated "No result yet" under a red badge; it returns with a result, where it says why MAC is missing |
| "Details" is named "Evidence levels" | what its table holds |
| An empty registration or comparison part takes no room | before: a gap of two spacings |
| The comparison's tab row is as high as the tab that is shown | before: as high as the highest tab; with a confirmed comparison the page was about 5400 px high and is now about 2300 px; a tab that is not shown keeps its content |

### Research Tuning

| Change | Detail |
|---|---|
| The status statement of a result is a callout: headline in bold, the explanation, then "Status codes: ..." in small type | `StatusLine`; its text is the statement exactly as before (headline, explanation, ` | `, the codes): nothing is reworded or dropped. Orthotropic plate, isotropic plate and cantilever beam |
| A drawing is never cut | `Picture`: a drawing wider than its place (the window was made narrower after the result) is shown smaller, whole and in proportion. Before, its left and right edges were cut, with the axis label. The saved drawing is unchanged |
| The tiles of a result stand in even rows | every tile is as high as the highest one |
| Short card titles | "1. Orthotropic plate: modal file and plate", "1. Isotropic plate: modal file and plate", "1. Cantilever beam: modal file and beam", "1b. Registered modal set from Analyze (instead of an INP)". "No FE model" stays under the sample-type selector |
| A plate type starts with "Choose the modal file." | before: "Choose the two files.", the words of the FE route |
| The ten-point research summary of a plate result is a section that opens with a click | it repeats the tables below it; the tiles, the seven statements and the tables come first. Its points are unchanged and are exported as before |
| The long introduction of the sandwich trial is behind "About this trial and its limits" | its red label, its steps and its state stay in view |

## WINDOWS-PREVIEW-03-F1: final layout corrections

Presentation only, as above: no number, status code, table, warning, export or saved format is changed.

### The result of an orthotropic plate is compact

In view without a press, in this order: the three status lines and their reasons, the status statement with its codes,
the tiles, the seven separate statements (the verdict), the accuracy statement, the export buttons, the frequency error
drawing and the FIT / HOLDOUT frequency table. For a shape-tracked fit the table of MAC before and after the fit follows.

Every other table is in a part that opens with a click and is closed until asked:

| Part | Tables in it | What stays in view above it |
|---|---|---|
| Bending stiffness and engineering constants | stiffness, constants | the condition of the constants (`tuningConstantsNote`) |
| Minima reached from the starts and mode identities | minima, identities | the ambiguity statement (`tuningIdentityStatement`) |
| Input uncertainty | stated inputs, local sensitivity, ends of the ranges | the command and its state (`NOT_ASSESSED` or the assessment); the part opens by itself when an assessment exists |
| Research summary in ten points | the ten points | |
| Branch tracking and shape tables at the fitted values | branches, fitted and reference correspondence, close modes, frame | |
| Fit details | spectral fit quality, fitted correspondence, measured / assumed / fitted quantities | the three status lines at the top |
| Diagnostics (as before) | lowest record, fixed inputs, minima, convergence, sensitivity, surrogate | |

The export buttons moved from the end of the page to the place under the estimates. The FE route (INP) shares the
card: its estimate and candidate tables stay in view, and "Fit details" is folded there too.

With the synthetic plate of the build's self-check, at 1366 px, the page with a result is about 7300 px high (before:
about 10400 px), of which the result itself is about 2500 px (before: about 5650 px). With every part opened it is what
it was.

### No page scrolls sideways with a result

The cause was not a table of a result but controls of the forms above it, which could not be narrower than their text.
With Segoe UI they fitted a 900 px window by a few pixels; with the wider default font of a test machine they did not.

| Control | Before | Now |
|---|---|---|
| A statement beside a check box (mapping, tracking, fixing, the beam's statements, the quick form's confirmations) | one line, as wide as its text | `WrapCheck`: the statement continues on the next line; the same check box in every other respect |
| A button or a "details" toggle with a long caption | as wide as its caption | `Button`: with room it is unchanged; without room the caption ends in an ellipsis and is whole in the tooltip |
| FIT / HOLDOUT / EXCLUDED of a record | three buttons in one fixed row | the row continues on the next line before it widens the page |
| The reference constants of the plate | caption beside field, three times in a row | caption above its field |
| The two drop-downs of the shape drawing; the beam's "directions" choice | one fixed row | a row that wraps |
| The beam's assignment and point grids, the record grids | fixed column widths | narrower minimum widths; with room they are as wide as before |

### The title of the MAC picture

The title of the MAC matrix picture (MAC / Points, tab of the matrix) was cut by the right edge of the picture when the
matrix had few experimental modes. It is now one line where the picture is wide enough, two lines where it is not, and
smaller type only if two lines were still too wide (`review_model.fit_title`). Its words are unchanged.

## What was deliberately not changed

- Every status, warning, review note, limitation, confirmation, refusal and separate statement stays in view.
- The exploratory Trial MAC card, its label and its closed-by-default rule.
- The record tables, the roles, the confirmations of the quick form, export and reopening.
- The groups of controls shown for each sample type (tested by `test_preview02_ui_polish`).
- The legacy window (`new_gui.window`, opened only by a command-line option) and the Tk program.

## Verification

- `tests/test_preview03_ui_polish.py`: the widgets, the four comparison pages on the synthetic two-file analysis, and the
  Research Tuning page on the portable build's synthetic inputs, with every page checked for sideways scrolling at the
  three window sizes.
- F1, in the same module: the wrapping check box and the shrinking button; the title of the MAC picture inside its
  picture for 1 to 30 modes; the result of a cantilever beam, an isotropic plate and an orthotropic plate at the three
  window sizes with no sideways scroll, also with every part opened; the orthotropic result with its verdict, residuals
  and export in view, every folded table shown again by a press on its part, with the cells it held, and the two exports
  equal to the service's documents.
- Before-and-after screenshots (Qt offscreen rendering: no window on the desktop, no input sent) are made by a script
  kept outside the repository; they are build outputs and are not committed.

## Remaining usability limitations

- The form of the orthotropic plate above its result is long (about 5000 px with a shape review at 1366 px): the result
  is compact, the way to it is not.
- The verdict cells of the statement tables hold codes (for example `FIT_WITHIN_DIAGNOSTIC_THRESHOLD`); only the status
  statement above them is drawn in words.
- The legend of the frequency error drawing of a plate lists its values with every digit (`research_tuning_model`, not
  part of these tasks).
- With a font much wider than Segoe UI, in a 900 px window, a long button caption ends in an ellipsis (whole in the
  tooltip) and the three role buttons of a record stand on two or three lines.
- The Materials study tabs (Calculation, Results, Plots, Diagnostics) and the dialogs keep their layout
  (`materials_study_panel` and the dialog modules are not part of these tasks); their full-width status badges differ
  from the compact badges of the other pages.
- A drawing shown smaller in a narrow window has smaller lettering; it is drawn anew at full size with the next result.
- Combo boxes keep the platform (Fusion) look, which differs slightly from the text fields.
