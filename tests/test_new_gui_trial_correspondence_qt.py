"""MODAL-AUTO-MATCH-01: the Trial MAC correspondence on the Review page. Synthetic plate; Qt ``offscreen``; no Abaqus.

The Trial MAC result of the MAC / Points page is offered on Review, one entry per usable placement, and Frequency only
stays the default. A chosen placement fills every row with its FE mode (or none), shows MAC, status and the frequency-only
candidate beside it, and the shapes follow. A new, cancelled or stale trial, or another analysis, goes back to Frequency
only. The analysis, its comparison and its export do not change.
"""

from __future__ import annotations

import time
import unittest
from unittest import mock

import test_new_gui_trial_mac_qt as trial

from new_gui import review_model as rv
from new_gui.workspace_state import FE
from services import trial_modal_assignment as tma


def table_cells(table) -> list:
    return [[table.item(r, c).text() if table.item(r, c) else "" for c in range(table.columnCount())]
            for r in range(table.rowCount())]


class _Review(trial._Flow):
    def trial_ready(self):
        window, panel, card = self.ran()
        review = window.review
        self.assertIsNotNone(review.state)
        self.assertIsNotNone(review.state.assignments, review.trial_summary.text())
        return window, panel, card, review

    def placements(self, review) -> list:
        combo = review.trial_source
        return [combo.itemData(i) for i in range(combo.count())]

    def choose(self, review, name) -> bool:
        combo = review.trial_source
        combo.setCurrentIndex(combo.findData(name or ""))
        changed = review.use_placement(name)
        self.app.processEvents()
        return changed

    def wait_shapes(self, panel, timeout=30.0):
        end = time.monotonic() + timeout
        while panel.busy() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()


class OfferTests(_Review):
    def test_frequency_only_stays_the_default_and_every_usable_placement_is_offered(self):
        window, panel, card, review = self.trial_ready()
        before = [row.cells() for row in review.state.rows()]
        names = self.placements(review)
        self.assertEqual(names[0], "")
        self.assertEqual(review.trial_source.itemText(0), rv.FREQUENCY_ONLY)
        self.assertEqual(tuple(names[1:]), tuple(t.name for t in card.run_result.usable))  # predefined order, unranked
        self.assertEqual(review.trial_source.currentIndex(), 0)
        self.assertIsNone(review.state.trial)  # nothing is chosen for the person
        self.assertIn("none is chosen by MAC or frequency agreement", review.trial_summary.text())
        self.assertTrue(review.trial_table.isHidden())
        self.assertEqual([row.cells() for row in review.state.rows()], before)

    def test_placements_that_disagree_are_marked_and_none_is_preferred(self):
        """The synthetic scan is built on placement T1 (test_trial_point_mac.experimental_shapes): its family gives the
        one-to-one correspondence of the construction, the other family does not, and the rows say so. Both stay
        offered; the page keeps Frequency only until the person chooses."""
        window, panel, card, review = self.trial_ready()
        found = review.state.assignments
        self.assertEqual(found.distinct, 2)
        self.assertEqual(found.placement("T1_C").fe_of(), {1: 7, 2: 8, 3: 9, 4: 10})
        self.assertTrue(all(row.verdict == tma.CANDIDATE for row in found.placement("T1_C").rows))
        self.assertNotEqual(found.placement("T0_C").fe_of(), found.placement("T1_C").fe_of())
        self.assertEqual(found.agreement[1], tma.PLACEMENT_DEPENDENT)
        self.assertIn("2 different", review.trial_summary.text())
        self.assertIsNone(review.state.trial)
        self.assertEqual(review.trial_source.currentIndex(), 0)

    def test_without_a_trial_nothing_is_offered(self):
        window, panel = self.analysed(unv=self.measured())
        review = window.review
        self.assertIsNone(review.state.assignments)
        self.assertEqual(review.trial_source.count(), 1)
        self.assertFalse(review.trial_source.isEnabled())
        self.assertTrue(review.trial_box.isHidden())  # the page keeps the height it had without a trial


class ApplyTests(_Review):
    def test_a_chosen_placement_fills_the_table_and_the_shapes_follow(self):
        window, panel, card, review = self.trial_ready()
        analysis, comparison = panel.analysis, panel.analysis.comparison
        name = card.run_result.usable[0].name
        expected = tma.assign_trial(card.run_result).placement(name)
        review.select_row(0)
        self.assertTrue(self.choose(review, name))
        state = review.state
        self.assertEqual(state.trial.placement, name)
        for index, row in enumerate(state.rows()):
            found = expected.row(int(row.exp_mode))
            self.assertEqual(row.selected_mode, "" if found.fe_mode is None else str(found.fe_mode))
            self.assertTrue(row.trial)
            self.assertEqual(row.nearest_mode, state.nearest[index][3])  # the frequency-only candidate is kept
        cells = table_cells(review.trial_table)
        self.assertEqual(len(cells), len(state))
        column = {title: k for k, title in enumerate(rv.TRIAL_HEADERS)}
        self.assertEqual([c[column["Nearest FE"]] for c in cells], [row[3] for row in state.nearest])
        self.assertTrue(all(c[column["Status"]] in rv.TRIAL_STATUS_TEXT.values() for c in cells))
        self.assertEqual([c[column["FE mode"]] for c in cells], [r.selected_mode or "—" for r in state.rows()])
        self.assertFalse(review.trial_table.isHidden())
        self.assertIn(name, review.trial_applied.text())
        self.assertIn(rv.TRIAL_TINT_TEXT, review.colour_legend.text())
        matched = next(r for r in state.rows() if r.selected_mode)
        review.select_row(matched.row)
        self.app.processEvents()
        fe_panel = panel.shape_panels[FE]
        self.wait_shapes(fe_panel)
        shown = panel.inputs.fe.modes[fe_panel.item_combo.currentData()]
        self.assertEqual(str(shown.number), matched.selected_mode)
        self.assertIn("Trial MAC", review.statements.candidate_short)
        self.assertIn("exploratory Trial MAC correspondence", review.selection_label.text())  # the shapes' caption
        self.assertIs(panel.analysis, analysis)  # the analysis and its comparison are untouched
        self.assertIs(panel.analysis.comparison, comparison)
        self.assertTrue(self.choose(review, None))  # Frequency only: as computed
        self.assertTrue(all(not row.trial and row.selected_mode == row.nearest_mode for row in state.rows()))
        self.assertTrue(review.trial_table.isHidden())

    def test_a_manual_choice_goes_over_the_correspondence_and_reset_returns_to_it(self):
        window, panel, card, review = self.trial_ready()
        self.choose(review, card.run_result.usable[0].name)
        state = review.state
        base = state.selected(0)
        other = next(number for number, _text in state.options if number != base)
        state.assign(0, other, allow_duplicate=True)
        self.assertTrue(state.row(0).manual)
        state.reset(0)
        self.assertEqual(state.selected(0), base)
        self.assertTrue(state.row(0).trial)
        state.assign(0, other, allow_duplicate=True)
        self.choose(review, card.run_result.usable[-1].name if len(card.run_result.usable) > 1 else None)
        self.assertEqual(state.manual, {})  # another source: the manual choices of the earlier one are dropped


class _SwappedFlow(_Review):
    """MODAL-AUTO-MATCH-01-F1: FE 9 lies at 46 Hz and EXP 2 and EXP 3 are measured at 45 and 41 Hz, so by frequency EXP 2
    is nearest to FE 9 and EXP 3 to FE 8, while their shapes (built on placement T1) are those of FE 8 and FE 9. Under
    T1_C the two FE assignments are exchanged against the frequency order, each within the frequency gate."""

    SWAPPED_FREQUENCIES = (21.0, 45.0, 41.0, 84.0)

    def modes(self):
        return [(number, 46.0 if number == 9 else hz, shape) for number, hz, shape in super().modes()]

    def measured(self, name="plate scan.unv"):
        return trial.base.write_unv(self.inputs / name, trial.plate.experimental_nodes(), self.SWAPPED_FREQUENCIES,
                                    shapes=trial.plate.experimental_shapes(len(self.SWAPPED_FREQUENCIES)))

    def row_of(self, state, exp_mode) -> int:
        return next(row.row for row in state.rows() if int(row.exp_mode) == exp_mode)

    def fe_shown(self, review, panel, exp_mode) -> str:
        review.select_row(self.row_of(review.state, exp_mode))
        self.app.processEvents()
        fe_panel = panel.shape_panels[FE]
        self.wait_shapes(fe_panel)
        self.assertIsNotNone(fe_panel.slot.outcome)
        return str(panel.inputs.fe.modes[fe_panel.item_combo.currentData()].number)


class SwappedTests(_SwappedFlow):
    def test_two_fe_assignments_are_exchanged_and_the_shapes_follow_them(self):
        window, panel, card, review = self.trial_ready()
        state = review.state
        self.assertEqual(state.selected(self.row_of(state, 2)), "9")  # Frequency only: the nearest FE mode
        self.assertEqual(state.selected(self.row_of(state, 3)), "8")
        self.assertEqual(self.fe_shown(review, panel, 2), "9")
        self.assertEqual(self.fe_shown(review, panel, 3), "8")
        found = state.assignments.placement("T1_C")
        self.assertEqual(found.fe_of()[2], 8)  # the exchange comes from the trial's own MAC, not from a mock
        self.assertEqual(found.fe_of()[3], 9)
        self.assertTrue(self.choose(review, "T1_C"))
        self.assertEqual(state.selected(self.row_of(state, 2)), "8")
        self.assertEqual(state.selected(self.row_of(state, 3)), "9")
        self.assertTrue(state.row(self.row_of(state, 2)).trial)
        self.assertEqual(state.row(self.row_of(state, 2)).nearest_mode, "9")  # the frequency candidate stays beside it
        self.assertEqual(state.row(self.row_of(state, 3)).nearest_mode, "8")
        cells = table_cells(review.trial_table)
        column = {title: k for k, title in enumerate(rv.TRIAL_HEADERS)}
        self.assertEqual(cells[self.row_of(state, 2)][column["FE mode"]], "8")
        self.assertEqual(cells[self.row_of(state, 2)][column["Nearest FE"]], "9")
        self.assertEqual(cells[self.row_of(state, 3)][column["FE mode"]], "9")
        self.assertEqual(cells[self.row_of(state, 3)][column["Nearest FE"]], "8")
        self.assertEqual(self.fe_shown(review, panel, 2), "8")  # the displayed shapes follow the exchange
        self.assertEqual(self.fe_shown(review, panel, 3), "9")
        self.assertIn("exploratory Trial MAC correspondence", review.selection_label.text())
        self.assertTrue(self.choose(review, None))  # Frequency only again: the shapes go back with it
        self.assertEqual(self.fe_shown(review, panel, 2), "9")
        self.assertEqual(self.fe_shown(review, panel, 3), "8")


class UnmatchedTests(_Review):
    def test_an_unmatched_row_shows_no_fe_mode(self):
        """T0_C of the default synthetic scan matches only EXP 3; the other rows are unmatched (from the real trial)."""
        window, panel, card, review = self.trial_ready()
        state = review.state
        found = state.assignments.placement("T0_C")
        unmatched = [number for number, fe in found.fe_of().items() if fe is None]
        self.assertTrue(unmatched)
        self.assertTrue(self.choose(review, "T0_C"))
        row = next(r.row for r in state.rows() if int(r.exp_mode) == unmatched[0])
        self.assertEqual(state.selected(row), "")
        self.assertEqual(state.row(row).selected_text, "—")
        self.assertEqual(table_cells(review.trial_table)[row][rv.TRIAL_HEADERS.index("Status")],
                         rv.TRIAL_STATUS_TEXT[tma.UNMATCHED])
        review.select_row(row)
        self.app.processEvents()
        self.assertIsNone(panel.shape_panels[FE].slot.outcome)  # no FE mode is drawn for an unmatched row
        self.assertIn("unmatched", review.selection_label.text())


class InvalidationTests(_Review):
    def test_a_new_run_goes_back_to_frequency_only(self):
        window, panel, card, review = self.trial_ready()
        self.choose(review, card.run_result.usable[0].name)
        self.assertIsNotNone(review.state.trial)
        self.assertTrue(card.run())  # the result is cleared at once, before the new one comes
        self.assertIsNone(review.state.trial)
        self.assertIsNone(review.state.assignments)
        self.assertEqual(review.trial_source.currentIndex(), 0)
        self.finish(card)
        self.assertIsNotNone(review.state.assignments)
        self.assertIsNone(review.state.trial)  # a new result is offered, not applied

    def test_a_cancelled_run_offers_nothing(self):
        window, panel, card, review = self.trial_ready()
        self.choose(review, card.run_result.usable[0].name)
        self.assertTrue(card.run())
        card.cancel()
        self.app.processEvents()
        self.assertIsNone(review.state.assignments)
        self.assertIsNone(review.state.trial)
        self.assertTrue(all(not row.trial for row in review.state.rows()))
        self.assertTrue(review.trial_box.isHidden())

    def test_another_analysis_goes_back_to_frequency_only(self):
        window, panel, card, review = self.trial_ready()
        self.choose(review, card.run_result.usable[0].name)
        old = review.state
        self.assertTrue(panel.analyze())
        self.wait(panel)
        self.app.processEvents()
        self.assertIsNot(review.state, old)
        self.assertIsNone(review.state.trial)
        self.assertIsNone(review.state.assignments)  # the trial was of the earlier data: removed, not offered
        self.assertIsNone(card.run_result)

    def test_a_stale_trial_is_not_offered(self):
        window, panel, card, review = self.trial_ready()
        with mock.patch.object(card, "current_result", return_value=None):
            review.trial_changed()
        self.assertIsNone(review.state.assignments)
        self.assertEqual(review.trial_source.count(), 1)


class _Mapping:
    """MODAL-AUTO-MATCH-01-F1: a result computed with another mapping method or INP is kept, but is not current."""

    def applied(self, card, review):
        self.assertIsNotNone(review.state.assignments, review.trial_summary.text())
        name = card.run_result.usable[0].name
        self.assertTrue(self.choose(review, name))
        self.assertIsNotNone(review.state.trial)
        return name

    def assert_frequency_only(self, card, review, run):
        state = review.state
        self.assertIsNone(state.trial)
        self.assertIsNone(state.assignments)
        self.assertEqual(review.trial_source.currentIndex(), 0)
        self.assertEqual(review.trial_source.count(), 1)
        self.assertTrue(all(not row.trial and row.selected_mode == row.nearest_mode for row in state.rows()))
        self.assertIsNone(card.current_result())
        self.assertIs(card.run_result, run)  # kept: shown, exportable and still unsaved, but not offered as current
        self.assertEqual(len(card.unsaved_results()), 1)
        self.assertTrue(card.export_button.isEnabled())
        self.assertTrue(card.mapping_changed)
        self.assertIn("not current", card.status.text())

    def assert_offered_again(self, card, review):
        self.finish(card)
        self.assertIsNotNone(review.state.assignments)  # a new result is offered, not applied
        self.assertIsNone(review.state.trial)
        self.assertEqual(review.trial_source.currentIndex(), 0)
        self.assertFalse(card.mapping_changed)
        self.assertIs(card.current_result(), card.run_result)


class MethodInvalidationTests(_Mapping, _Review):
    def test_another_mapping_method_returns_review_to_frequency_only(self):
        window, panel, card, review = self.trial_ready()
        self.applied(card, review)
        run = card.run_result
        card.method_combo.setCurrentIndex(card.method_combo.findData(trial.mp.METHOD_ELEMENT))
        self.app.processEvents()
        self.assert_frequency_only(card, review, run)
        card.method_combo.setCurrentIndex(card.method_combo.findData(trial.mp.METHOD_NEAREST))
        self.app.processEvents()
        self.assertIsNone(review.state.assignments)  # going back does not make the earlier result current again
        self.assertIsNone(card.current_result())
        self.assertTrue(card.run())
        self.assert_offered_again(card, review)


class InpInvalidationTests(_Mapping, trial._ElementFlow, _Review):
    def test_another_inp_returns_review_to_frequency_only(self):
        window, panel, card, path = self.element_ran()
        review = window.review
        self.applied(card, review)
        run = card.run_result
        other = self.inp(path.read_text(encoding="utf-8") + "** another INP\n", name="plate shells other.inp")
        self.chosen(card, other)
        self.assertEqual(card.inp_choice.name, other.name)
        self.assert_frequency_only(card, review, run)
        self.assertTrue(card.run(), card.inp_status.text())
        self.assert_offered_again(card, review)

    def test_choosing_an_inp_again_returns_review_to_frequency_only(self):
        """A new choice drops the earlier one at once (MAC-MAPPING-06), even before the same file is checked again."""
        window, panel, card, path = self.element_ran()
        review = window.review
        self.applied(card, review)
        run = card.run_result
        self.chosen(card, path)
        self.assert_frequency_only(card, review, run)

    def test_another_method_drops_the_inp_and_returns_review_to_frequency_only(self):
        window, panel, card, path = self.element_ran()
        review = window.review
        self.applied(card, review)
        run = card.run_result
        card.method_combo.setCurrentIndex(card.method_combo.findData(trial.mp.METHOD_SOLID))  # the shell INP is dropped
        self.app.processEvents()
        self.assertIsNone(card.inp_choice)
        self.assert_frequency_only(card, review, run)


if __name__ == "__main__":
    unittest.main()
