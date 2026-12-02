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
- Before-and-after screenshots (Qt offscreen rendering: no window on the desktop, no input sent) are made by a script
  kept outside the repository; they are build outputs and are not committed.

## Remaining usability limitations

- A result of the orthotropic plate is still a long page (many diagnostic tables are in view by design of their tests).
- The verdict cells of the statement tables hold codes (for example `FIT_WITHIN_DIAGNOSTIC_THRESHOLD`); only the status
  statement above them is drawn in words.
- The title of the MAC matrix picture on MAC / Points is cut in a narrow column (`review_model.mac_plot`, not part of
  this task).
- The Materials study tabs (Calculation, Results, Plots, Diagnostics) and the dialogs keep their layout
  (`materials_study_panel` and the dialog modules are not part of this task); their full-width status badges differ from
  the compact badges of the other pages.
- A drawing shown smaller in a narrow window has smaller lettering; it is drawn anew at full size with the next result.
- Combo boxes keep the platform (Fusion) look, which differs slightly from the text fields.
