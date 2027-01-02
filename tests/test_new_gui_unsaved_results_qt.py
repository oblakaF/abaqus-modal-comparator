"""APP-READINESS-01-F1: closing the program asks first when a shown result is neither saved nor exported.

The question is a non-blocking dialog (``ProductionWindow.close_box``); every test answers it by its buttons, so no test
waits on a modal loop. A close of the window system is a close of the native window (``windowHandle().close()``, the
route of the close button and of UI Automation); ``QWidget.close()`` called by the program itself is not asked about.

APP-READINESS-01-F2: Close Project asks the same way (``ProductionWindow.project_box``), naming only the unsaved results
it discards: the analysis, its Trial MAC result and an estimate of the registered set taken from the comparison.
"""

from __future__ import annotations

import time
import unittest
from unittest import mock

from PySide6.QtWidgets import QApplication

import test_abm_aud5_ritz_estimation as ritz
import test_new_gui_trial_mac_qt as trial
import test_orthotropic_nu_gui as nug
import test_working_draft_r2_project as r2
from plate_forward_support import AbaqusForbiddenMixin

from new_gui import analyze_panel as ap_panel
from new_gui import mac_points_panel as mpp
from new_gui import production_window as pw
from new_gui import project_model as pj
from new_gui import research_tuning_model as rm
from new_gui import research_tuning_panel as rtp
from new_gui.analyze_panel import DONE, IDLE
from services import research_frequency_tuning as rft


def button_close(window) -> bool:
    """A close of the window system; returns whether the window closed."""
    window.windowHandle().close()
    QApplication.processEvents()
    return not window.isVisible()


def answer(test, window, text: str) -> None:
    box = window.close_box
    test.assertIsNotNone(box)
    button = next(b for b in box.buttons() if b.text() == text)
    button.click()
    test.app.processEvents()


def answer_project(test, window, text: str) -> None:
    box = window.project_box
    test.assertIsNotNone(box)
    button = next(b for b in box.buttons() if b.text() == text)
    button.click()
    test.app.processEvents()


def close_project_action(window):
    return next(a for a in window.menuBar().actions()[0].menu().actions() if a.text() == ap_panel.CLOSE_PROJECT)


class _Asked:
    def assert_project_asked(self, window, lost):
        """The Close Project question names exactly ``lost``, and nothing else that is unsaved."""
        box = window.project_box
        self.assertIsNotNone(box, "no question was asked")
        self.assertTrue(box.isVisible())
        self.assertEqual(box.text(), pw.PROJECT_CLOSE_TEXT)
        self.assertEqual(box.defaultButton().text(), pw.KEEP_WORKING)
        self.assertEqual(box.escapeButton().text(), pw.KEEP_WORKING)
        self.assertEqual(sorted(b.text() for b in box.buttons()),
                         sorted((pw.KEEP_WORKING, pw.CLOSE_PROJECT_WITHOUT_SAVING)))
        listed = tuple(line[2:] for line in box.informativeText().splitlines() if line.startswith("- "))
        self.assertEqual(listed, tuple(lost))
        return box

    def assert_asked(self, window, *parts):
        box = window.close_box
        self.assertIsNotNone(box, "no question was asked")
        self.assertTrue(box.isVisible())
        self.assertEqual(box.text(), pw.CLOSE_TEXT)
        self.assertEqual(box.defaultButton().text(), pw.KEEP_WORKING)
        self.assertEqual(box.escapeButton().text(), pw.KEEP_WORKING)
        self.assertEqual(sorted(b.text() for b in box.buttons()), sorted((pw.KEEP_WORKING, pw.CLOSE_WITHOUT_SAVING)))
        for part in parts:
            self.assertIn(part, box.informativeText())
        return box


class AnalysisTests(_Asked, r2._Project):
    def test_no_result_closes_without_a_question(self):
        window = self.window()
        self.assertEqual(window.unsaved_results(), ())
        self.assertTrue(button_close(window))
        self.assertIsNone(window.close_box)
        window = self.window()
        self.assertTrue(window.request_close())  # File > Exit
        self.assertIsNone(window.close_box)
        self.assertFalse(window.isVisible())

    def test_keep_working_keeps_the_result_and_close_without_saving_closes(self):
        window, panel = self.analysed()
        analysis = panel.analysis
        self.assertFalse(button_close(window))
        box = self.assert_asked(window, "Analysis of ", "File > Save Project")
        self.assertTrue(window.isVisible())
        self.assertFalse(button_close(window))  # asked again: the same question, raised
        self.assertIs(window.close_box, box)
        answer(self, window, pw.KEEP_WORKING)
        self.assertIsNone(window.close_box)
        self.assertTrue(window.isVisible())
        self.assertIs(panel.analysis, analysis)
        self.assertEqual(panel.state, DONE)
        self.assertFalse(window.request_close())  # File > Exit asks the same
        self.assert_asked(window, "Analysis of ")
        answer(self, window, pw.CLOSE_WITHOUT_SAVING)
        self.assertFalse(window.isVisible())
        self.assertIsNone(window.close_box)
        self.assertEqual(panel.state, IDLE)  # the shutdown of every page ran as before

    def test_the_exit_action_asks(self):
        window, _panel = self.analysed()
        exit_action = next(a for a in window.menuBar().actions()[0].menu().actions() if a.text() == "Exit")
        exit_action.trigger()
        self.app.processEvents()
        self.assert_asked(window)
        answer(self, window, pw.KEEP_WORKING)
        self.assertTrue(window.isVisible())

    def test_saving_clears_it_and_a_new_calculation_restores_it(self):
        window, panel = self.analysed()
        self.assertEqual(len(panel.unsaved_results()), 1)
        self.saved(panel)
        self.assertEqual(panel.unsaved_results(), ())
        self.assertEqual(window.unsaved_results(), ())
        self.assertTrue(button_close(window))  # nothing unsaved: no question
        self.assertIsNone(window.close_box)
        window, panel = self.analysed()
        self.saved(panel)
        self.assertTrue(panel.analyze())  # the same files again: another result
        self.wait(panel)
        self.assertEqual(panel.state, DONE, panel.message.text())
        self.assertEqual(len(panel.unsaved_results()), 1)

    def test_a_failed_or_cancelled_save_keeps_it_unsaved(self):
        _window, panel = self.analysed()
        with mock.patch.object(pj, "save_analysis", side_effect=OSError("disk full")):
            self.assertTrue(panel.save_project_as(str(self.project)))
            self.wait(panel)
        self.assertIn("Project not saved", panel.message.text())
        self.assertEqual(len(panel.unsaved_results()), 1)
        with mock.patch.object(ap_panel.QFileDialog, "getSaveFileName", return_value=("", "")):
            self.assertFalse(panel.save_project_as())  # the file choice cancelled
        self.assertEqual(len(panel.unsaved_results()), 1)
        real = pj.save_analysis

        def slow(*args):
            time.sleep(0.5)
            return real(*args)

        with mock.patch.object(pj, "save_analysis", side_effect=slow):
            self.assertTrue(panel.save_project_as(str(self.root / "cancelled.mcproj")))
            panel.cancel()
            self.wait(panel)
        self.assertEqual(panel.state, DONE)
        self.assertEqual(len(panel.unsaved_results()), 1)

    def test_a_reopened_project_is_not_unsaved(self):
        _window, panel = self.analysed()
        self.saved(panel)
        window, panel = self.reopened()
        self.assertIsNotNone(panel.snapshot)
        self.assertEqual(window.unsaved_results(), ())
        self.assertTrue(button_close(window))
        self.assertIsNone(window.close_box)

    def test_a_close_by_the_program_is_not_asked_about(self):
        window, panel = self.analysed()
        self.assertTrue(window.close())
        self.assertIsNone(window.close_box)
        self.assertEqual(panel.state, IDLE)

    def test_a_close_by_the_program_while_asked_ends_the_question(self):
        window, _panel = self.analysed()
        self.assertFalse(button_close(window))
        self.assertIsNotNone(window.close_box)
        self.assertTrue(window.close())
        self.app.processEvents()
        self.assertIsNone(window.close_box)


class ProjectCloseTests(_Asked, r2._Project):
    """APP-READINESS-01-F2: Close Project of an analysis, saved or not."""

    def test_a_saved_analysis_closes_without_a_question(self):
        window, panel = self.analysed()
        self.saved(panel)
        self.assertEqual(window.project_close_losses(), ())
        close_project_action(window).trigger()
        self.app.processEvents()
        self.assertIsNone(window.project_box)
        self.assertIsNone(panel.analysis)
        self.assertEqual(panel.state, IDLE)
        self.assertTrue(self.project.is_file())  # the saved file is untouched

    def test_an_empty_page_closes_without_a_question(self):
        window = self.window()
        self.assertTrue(window.request_close_project())
        self.assertIsNone(window.project_box)

    def test_an_unsaved_analysis_asks_keep_working_keeps_it_and_close_discards_it(self):
        window, panel = self.analysed()
        analysis, inputs = panel.analysis, panel.inputs
        lost = window.project_close_losses()
        self.assertEqual(len(lost), 1)
        self.assertTrue(lost[0].startswith("Analysis of "))
        close_project_action(window).trigger()
        self.app.processEvents()
        box = self.assert_project_asked(window, lost)
        self.assertFalse(window.request_close_project())  # asked again: the same question, raised
        self.assertIs(window.project_box, box)
        answer_project(self, window, pw.KEEP_WORKING)
        self.assertIsNone(window.project_box)
        self.assertIs(panel.analysis, analysis)
        self.assertIs(panel.inputs, inputs)
        self.assertEqual(panel.state, DONE)
        self.assertEqual(window.unsaved_results(), lost)
        self.assertFalse(window.request_close_project())
        answer_project(self, window, pw.CLOSE_PROJECT_WITHOUT_SAVING)
        self.assertIsNone(window.project_box)
        self.assertIsNone(panel.analysis)
        self.assertEqual(panel.state, IDLE)
        self.assertTrue(window.isVisible())  # only the project closed
        self.assertEqual(window.unsaved_results(), ())

    def test_a_failed_save_still_asks(self):
        window, panel = self.analysed()
        with mock.patch.object(pj, "save_analysis", side_effect=OSError("disk full")):
            self.assertTrue(panel.save_project_as(str(self.project)))
            self.wait(panel)
        self.assertFalse(window.request_close_project())
        self.assertIsNotNone(window.project_box)
        answer_project(self, window, pw.KEEP_WORKING)
        self.assertIsNotNone(panel.analysis)

    def test_the_snapshot_card_button_of_a_reopened_project_closes_without_a_question(self):
        _window, panel = self.analysed()
        self.saved(panel)
        window, panel = self.reopened()
        self.assertIsNotNone(panel.snapshot)
        button = panel.findChild(ap_panel.QPushButton, "projectClose")
        self.assertIsNotNone(button)
        button.click()
        self.app.processEvents()
        self.assertIsNone(window.project_box)
        self.assertIsNone(panel.snapshot)
        self.assertIsNone(panel.analysis)

    def test_the_snapshot_card_button_asks_through_the_window(self):
        window, panel = self.analysed()
        self.saved(panel)
        self.assertTrue(panel.analyze())  # another result than the saved one, on the same project page
        self.wait(panel)
        self.assertEqual(panel.state, DONE, panel.message.text())
        self.assertFalse(panel.request_close_project())
        self.assertIsNotNone(window.project_box)
        answer_project(self, window, pw.KEEP_WORKING)
        self.assertIsNotNone(panel.analysis)

    def test_closing_the_program_while_asked_ends_the_question_and_keeps_the_project(self):
        window, panel = self.analysed()
        self.assertFalse(window.request_close_project())
        box = window.project_box
        self.assertIsNotNone(box)
        self.assertTrue(window.close())
        self.app.processEvents()
        self.assertIsNone(window.project_box)
        self.assertEqual(panel.state, IDLE)  # the shutdown of every page ran as before


class TrialMacTests(_Asked, trial._Flow):
    export = trial.ExportTests.export

    def test_the_trial_is_unsaved_until_exported_and_again_after_a_new_run(self):
        window, panel, card = self.ran()
        self.assertEqual(card.unsaved_results(), (mpp.TRIAL_UNSAVED.format(method=card.method_combo.currentText()),))
        self.assertFalse(button_close(window))
        self.assert_asked(window, "Analysis of ", "Trial MAC result, ", "Export on MAC / Points")
        answer(self, window, pw.KEEP_WORKING)
        self.assertIsNotNone(card.run_result)
        card.ask_export_path = lambda: ""
        self.assertFalse(card.export())  # the file choice cancelled
        self.assertEqual(len(card.unsaved_results()), 1)
        kept = self.inputs / "kept.zip"
        kept.write_bytes(b"an earlier export")
        self.export(card, kept)  # refused: an existing archive is never replaced
        self.assertTrue(card.export_status.text().startswith("Not exported: "))
        self.assertEqual(len(card.unsaved_results()), 1)
        self.export(card, self.inputs / "trial.zip")
        self.assertTrue(card.export_status.text().startswith("Exported to "))
        self.assertEqual(card.unsaved_results(), ())
        self.saved(panel)
        self.assertEqual(window.unsaved_results(), ())
        self.assertTrue(card.run())  # recalculated: another result
        self.finish(card)
        self.assertIsNotNone(card.run_result)
        self.assertEqual(len(card.unsaved_results()), 1)

    def test_close_project_names_only_the_unsaved_trial_of_a_saved_analysis(self):
        window, panel, card = self.ran()
        self.saved(panel)
        run = card.run_result
        lost = window.project_close_losses()
        self.assertEqual(lost, (mpp.TRIAL_UNSAVED.format(method=card.method_combo.currentText()),))
        self.assertFalse(window.request_close_project())
        self.assert_project_asked(window, lost)
        answer_project(self, window, pw.KEEP_WORKING)
        self.assertIs(card.run_result, run)
        self.assertIsNotNone(panel.analysis)
        self.assertFalse(window.request_close_project())
        answer_project(self, window, pw.CLOSE_PROJECT_WITHOUT_SAVING)
        self.assertIsNone(panel.analysis)
        self.assertIsNone(card.run_result)
        self.assertEqual(window.unsaved_results(), ())

    def test_close_project_after_the_trial_and_the_analysis_are_kept_asks_nothing(self):
        window, panel, card = self.ran()
        self.saved(panel)
        self.export(card, self.inputs / "trial.zip")
        self.assertEqual(card.unsaved_results(), ())
        self.assertTrue(window.request_close_project())
        self.assertIsNone(window.project_box)
        self.assertIsNone(panel.analysis)

    def test_keep_working_lets_a_running_trial_finish(self):
        window, _panel, card = self.ran()
        self.assertTrue(card.run())
        self.assertFalse(button_close(window))
        self.assert_asked(window, "Analysis of ")
        answer(self, window, pw.KEEP_WORKING)
        self.finish(card)
        self.assertIsNotNone(card.run_result, card.status.text())
        self.assertTrue(window.isVisible())


class RegisteredEstimateTests(_Asked, ritz._Page):
    """An estimate of the registered set taken from the comparison on Analyze goes with that comparison."""

    def test_an_estimate_of_the_registered_set_is_named_and_kept_by_keep_working(self):
        window, analyze, tuning = self.tuning()
        self.assertTrue(tuning.use_registered(), tuning.registered_state.text())
        self.assertIsNotNone(tuning.registered)
        self.assertFalse(tuning.standalone)
        analysis_lost = analyze.unsaved_results()
        self.assertEqual(window.project_close_losses(), analysis_lost)  # no estimate yet
        result = mock.Mock(status="done")  # a stand-in: no material is estimated here
        tuning.result = result
        lost = analysis_lost + (rtp.UNSAVED_FIT,)
        self.assertEqual(window.project_close_losses(), lost)
        self.assertFalse(window.request_close_project())
        self.assert_project_asked(window, lost)
        answer_project(self, window, pw.KEEP_WORKING)
        self.assertIs(tuning.result, result)
        self.assertIsNotNone(tuning.registered)
        self.assertIsNotNone(analyze.analysis)
        tuning._kept[rtp.UNSAVED_FIT] = dict(tuning._result_keys())[rtp.UNSAVED_FIT]  # as after its export
        self.assertEqual(window.project_close_losses(), analysis_lost)
        tuning._kept.clear()
        self.assertFalse(window.request_close_project())
        answer_project(self, window, pw.CLOSE_PROJECT_WITHOUT_SAVING)
        self.assertIsNone(analyze.analysis)
        self.assertIsNone(tuning.registered)  # released with the comparison, as before
        self.assertIsNone(tuning.result)
        self.assertEqual(window.unsaved_results(), ())


class EstimationTests(_Asked, AbaqusForbiddenMixin, unittest.TestCase):
    """The page fixture of the estimated-nu12 tests (coarse grid), without their tests."""

    setUpClass = classmethod(nug.PageTests.setUpClass.__func__)
    tearDownClass = classmethod(nug.PageTests.tearDownClass.__func__)
    panel, wait, entered, estimated = (nug.PageTests.panel, nug.PageTests.wait, nug.PageTests.entered,
                                       nug.PageTests.estimated)

    def test_the_estimated_nu12_result_until_exported_and_after_reopening(self):
        panel = self.estimated(self.entered(self.panel()))
        window = self.window
        self.assertEqual(panel.unsaved_results(), (rtp.UNSAVED_NU,))
        self.assertFalse(button_close(window))
        self.assert_asked(window, rtp.UNSAVED_NU)
        answer(self, window, pw.KEEP_WORKING)
        self.assertIsNotNone(panel.nu_block)
        with mock.patch.object(rm, "write_nu", side_effect=OSError("disk full")):
            self.assertFalse(panel.export_nu(str(self.folder / "failed.json")))
        self.assertEqual(panel.unsaved_results(), (rtp.UNSAVED_NU,))
        panel._ask_save_nu = lambda _start: ""
        self.assertFalse(panel.export_nu())  # the file choice cancelled
        self.assertEqual(panel.unsaved_results(), (rtp.UNSAVED_NU,))
        target = self.folder / "unsaved_nu.json"
        self.assertTrue(panel.export_nu(str(target)), panel.message.text())
        self.assertEqual(panel.unsaved_results(), ())
        self.assertEqual(window.unsaved_results(), ())
        self.estimated(panel)  # recalculated: another result
        self.assertEqual(panel.unsaved_results(), (rtp.UNSAVED_NU,))
        self.assertTrue(panel.open_result(str(target)), panel.message.text())
        self.assertEqual(panel.unsaved_results(), ())  # opened from its own file
        self.assertTrue(button_close(window))
        self.assertIsNone(window.close_box)

    def test_the_fixed_nu12_result_until_exported_and_after_a_stability_part(self):
        panel = self.entered(self.panel(), form=rft.TIED)
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run(), panel.message.text())
        self.wait(panel)
        self.assertIsNotNone(panel.result, panel.message.text())
        self.assertEqual(panel.unsaved_results(), (rtp.UNSAVED_FIT,))
        with mock.patch.object(rft, "write_export", side_effect=OSError("disk full")):
            self.assertFalse(panel.export(str(self.folder / "failed_fit.json")))
        self.assertEqual(panel.unsaved_results(), (rtp.UNSAVED_FIT,))
        target = self.folder / "fit.json"
        self.assertTrue(panel.export(str(target)), panel.message.text())
        self.assertEqual(panel.unsaved_results(), ())
        panel.stability = {"status": "a part added after the export"}  # the result to be exported is another one now
        self.assertEqual(panel.unsaved_results(), (rtp.UNSAVED_FIT,))
        panel.stability = None
        self.assertTrue(panel.open_result(str(target)), panel.message.text())
        self.assertEqual(panel.unsaved_results(), ())

    def test_close_project_keeps_an_estimate_of_other_files_and_asks_nothing(self):
        panel = self.estimated(self.entered(self.panel()))
        window = self.window
        block = panel.nu_block
        self.assertEqual(window.unsaved_results(), (rtp.UNSAVED_NU,))
        self.assertTrue(panel.standalone)
        self.assertEqual(window.project_close_losses(), ())  # the standalone plate's file is not the project's
        self.assertTrue(window.request_close_project())
        self.assertIsNone(window.project_box)
        self.assertIs(panel.nu_block, block)
        self.assertEqual(window.unsaved_results(), (rtp.UNSAVED_NU,))  # still asked about when the program closes

    def test_nothing_is_asked_while_an_estimate_only_runs(self):
        panel = self.entered(self.panel())
        panel.reg_fixed.setChecked(True)
        self.assertTrue(panel.run(), panel.message.text())
        self.assertEqual(self.window.unsaved_results(), ())  # no result yet; closing stops the estimate as before
        self.assertTrue(button_close(self.window))
        self.assertIsNone(self.window.close_box)
        self.assertFalse(panel.busy())


if __name__ == "__main__":
    unittest.main()
