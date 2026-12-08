# WORKSPACE-UX-02: workspace layout of Review, the pages and Material Estimation

Presentation only. No solver, estimation, MAC mapping, correspondence rule, threshold, gate, pairing, saved format or
export content is changed; no scientific statement is removed or weakened; nothing is confirmed for the user. The
interface is English. M8 GATE NOT_MET, D-077 NO_GLOBAL_PARAMETER_VALUE and Production Auto-ID BLOCKED are unchanged.
Estimation with an unknown nu is not part of this change (it is the next separate task).

## Navigation

| Before | After |
|---|---|
| Five pages: Analyze, Review, MAC / Points, Materials, Research Tuning | Four pages: Analyze, Review, MAC / Points, Material Estimation |
| Materials in the page list | Tools > Method Validation (the same workspace: benchmarks, inspection, saved results, exports; project files unchanged) |

`production_window`: `PAGES`, `ESTIMATION_PAGE` (= `TUNING_PAGE`), `METHOD_PAGE` (= `MATERIALS_PAGE`), `METHOD_ACTION`.
A page opened from the Tools menu marks no button of the list. The list has a fixed width of 188 px (the full name is
also the tooltip), so a font without Segoe UI does not widen it and narrow the pages.

## Review

- **Status.** One line (the status sentence), the next step in one sentence, and Details, which opens the full status card
  (at most 40 % of the page height; it scrolls inside beyond that). Next step (`review_model.next_step`):
  - FRF peak records: MAC and mode pairs need fitted modes;
  - fitted records without registration: MAC needs a registration, set up on MAC / Points;
  - a failed check: Details shows why.
- **Tabs.** Comparison, Frequency plots, FRF spectrum and All tables. Comparison holds the frequency table and the EXP and
  FE shapes, with a draggable divider (`_Grip`). From a pane width of 860 px the table stands beside the shapes; in a
  narrower pane it stands above them. Beside the shapes, the table is as high as its rows; the room below its notes stays
  empty.
- **Pictures first.** In each shape view the picture and its Copy / Save buttons come right under the view's title, so
  that the two pictures stand side by side at the same height. The view, rotation and mirror choices are behind
  View settings.
- **Maximize plots / Restore layout.** Hides the status line and the table pane; the arrows keep working.
- **Previous / Next.** `‹ Row` and `Row ›` select a table row as a click does: both shapes follow and the selection stays
  in step with the table. `‹ EXP`, `EXP ›`, `‹ FE` and `FE ›` change only the drawing. They change no row, no FE choice
  and no candidate, and the line above the pictures says "Viewing EXP … and FE …, chosen with the arrows: a look at two
  shapes, not a candidate." Each arrow is enabled only when it has somewhere to go.
- **A row click in a narrow window.** With the table above the shapes the pane is low. The pictures of the row get their
  height only after the click, so the check made at the click saw no picture and could leave the pane showing a strip
  of it (62 px of 228 with DejaVu Sans, the Linux CI font, at 900 × 700). The check is made again once the pictures have
  a height, unless the person has scrolled the pane meanwhile; a programmatic redraw keeps the place, as before.
- The navigation and the corner buttons are compact. Before this change, the button row made the page 174 px wider than
  a 900 × 680 window and the page scrolled sideways; it now fits.

## Material Estimation

Each sample type (orthotropic plate, isotropic plate, cantilever beam, FE model) has four tabs (`tuning_widgets.PageTabs`):

| Tab | Holds |
|---|---|
| Setup | the file, geometry, mass, material model, assumptions and where the values come from |
| Frequencies | the records, FIT / HOLDOUT / EXCLUDED roles, the correspondence and its confirmation, Calculate |
| Results | the quantities, the validity statement, residuals, the drawing and export; "No result yet" before a calculation |
| Diagnostics | the statements, reasons and codes, the optional shape review (available before a calculation), sensitivity, uncertainty and stability |

- The status line and the message of the page stay above the tabs.
- Results opens after a calculation and after a result is opened from a file.
- A refusal brings its field into view (its tab is chosen).
- Changing the tab or the sample type changes nothing that was entered, read or estimated.
- An edit still clears a result, as before.
- A form whose parts stand on two tabs is shown, hidden and enabled as one (`tuning_widgets.Linked`).
- `ResearchTuningPanel.shown(widget)` says whether a widget is shown on its tab.
- The frequency error drawing of a plate result is drawn at the width of the page when its tab is not shown yet (it was
  drawn at a stale width).

## Provenance

- "Where these values come from" is a choice of the user: Measured on this specimen, Drawing or specification, Supplier
  datasheet, Earlier test report. A custom description is typed beside it.
- The statement given to the estimate is made only of what the user chose and typed (`research_tuning_model.compose_source`):
  "Kind: details", the kind alone, or the details alone.
- Nothing is chosen for the user. With neither a kind nor details, the existing validation refuses, as before.
- A line under the values says what Measured, Declared, Fixed and Estimated mean. No value is entered or assumed by the
  program.
- The beam takes its source the same way.

## Tests

- New: `tests/test_workspace_ux02.py` covers:
  - the three navigation mechanisms and their agreement;
  - the EXP and FE arrows, which change no assignment;
  - the divider at both widths, Maximize plots, Details and View settings;
  - the next-step hints;
  - the four tabs of every sample type;
  - the Results tab opening after a calculation, entries kept between tabs, a result cleared by an edit;
  - cancellation, export and reopening;
  - provenance;
  - Tools > Method Validation;
  - no sideways scroll at 900 × 680, 1366 × 768, 1920 × 1080 and 3840 × 2160;
  - a row click at 900 × 700 brings a picture into the low pane (fails without the fix when run with DejaVu Sans).
- Changed by the owner's authorisation: the names of the pages, the menus and the README in the existing tests. Where a
  widget moved to another tab or pane, the test now opens that tab (`reveal`, `show_tab`) or checks the widget on its tab
  (`shown`). Every numerical, status, refusal, export and scientific assertion is unchanged.

## Screenshots

`D:\git\abaqus-modal-comparator-work\build\workspace_ux02\`, made with Qt offscreen rendering of synthetic inputs:
- `shots_before` and `shots_after`: 900 × 680, 1366 × 768, 1920 × 1080 and 3840 × 2160;
- `shots_scale125` and `shots_scale150`: Windows display scaling;
- `shots_defaultfont`: a font without Segoe UI.

## Remaining limits

- Display scaling is checked with `QT_SCALE_FACTOR` in offscreen rendering, not on a real Windows desktop.
- In the frequency table beside the shapes, the long statements under the table are shortened with an ellipsis. The full
  text is in the tooltip; dragging the divider shows it whole.
