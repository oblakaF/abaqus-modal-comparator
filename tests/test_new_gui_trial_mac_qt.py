"""ABM-PLATE-POINT-MAC-GUI-1: "Run trial MAC" on the MAC / Points page. Synthetic plate; Qt ``offscreen``; no Abaqus."""

from __future__ import annotations

import csv
import gc
import io
import json
import threading
import time
from unittest import mock
import unittest
import zipfile

import numpy as np

import test_trial_point_mac as plate
import test_universal_two_file_analysis as base
import test_working_draft_r2_project as r2

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel

from new_gui import analyze_model as am
from new_gui import mac_points_model as mp
from new_gui import mac_points_panel as panel_module
from new_gui import production_window as pw
from new_gui.workspace_state import EXPERIMENTAL, FE
from services import analysis_project as ap
from services import trial_mac_export as te
from services import trial_point_mac as tp

FREQUENCIES = (21.0, 42.0, 63.0, 84.0)


def cells(table) -> list:
    return [[table.item(r, c).text() for c in range(table.columnCount())] for r in range(table.rowCount())]


class _Flow(r2._Project):
    nodes = staticmethod(plate.fe_nodes)

    def modes(self):
        nodes = self.nodes()
        xyz = np.array([n[1:] for n in nodes])
        modes = [(i + 1, 0.0011 + 0.0001 * i, shape) for i, shape in enumerate(base.rigid_shapes(nodes))]
        for k in range(19):
            vectors = np.zeros_like(xyz)
            vectors[:, 2] = plate.field(k, xyz[:, 0], xyz[:, 1])
            modes.append((7 + k, 20.0 * (k + 1), vectors))
        return modes

    def measured(self, name="plate scan.unv"):
        return base.write_unv(self.inputs / name, plate.experimental_nodes(), FREQUENCIES,
                              shapes=plate.experimental_shapes(len(FREQUENCIES)))

    def ready(self):
        window, panel = self.analysed(unv=self.measured())
        window.show_page(pw.MAC_PAGE)
        self.app.processEvents()
        return window, panel, window.mac_points.trial

    def finish(self, card, timeout=120.0):
        end = time.monotonic() + timeout
        while (card.busy() or card._cancel is not None) and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertFalse(card.busy())

    def ran(self):
        window, panel, card = self.ready()
        self.assertTrue(card.run())
        self.finish(card)
        self.assertIsNotNone(card.run_result, card.status.text())
        return window, panel, card


class AvailabilityTests(_Flow):
    def test_without_a_result_the_action_is_off_and_says_why(self):
        window = self.window()
        card = window.mac_points.trial
        self.assertEqual(card.run_button.text(), "Run trial MAC")
        self.assertFalse(card.run_button.isEnabled())
        self.assertEqual(card.status.text(), mp.TRIAL_NEEDS_RESULT)
        self.assertFalse(card.run())
        self.assertTrue(card.results.isHidden())

    def test_frf_peak_records_and_saved_results_are_refused_in_words(self):
        provisional = mock.Mock(registration_outcome=am.PROVISIONAL, experimental_rows=())
        fitted = mock.Mock(registration_outcome=am.REFUSED, experimental_rows=())
        self.assertEqual(mp.trial_problem(provisional, object(), False), mp.TRIAL_NEEDS_FITTED)
        self.assertEqual(mp.trial_problem(fitted, object(), True), mp.TRIAL_NEEDS_SOURCE)
        self.assertEqual(mp.trial_problem(fitted, None, False), mp.TRIAL_NEEDS_RESULT)
        self.assertEqual(mp.trial_problem(fitted, object(), False), "")

    def test_a_saved_result_cannot_start_the_trial(self):
        _window, panel, card = self.ran()
        self.saved(panel)
        with zipfile.ZipFile(self.project) as archive:  # nothing of the trial is in the saved result
            for name in archive.namelist():
                data = archive.read(name)
                for word in (b"EXPLORATORY", b"UNCONFIRMED", b"trial", b"Trial", b"T1_C"):
                    self.assertNotIn(word, data, name)
        window, _again = self.reopened()
        card = window.mac_points.trial
        self.assertFalse(card.run_button.isEnabled())
        self.assertEqual(card.status.text(), mp.TRIAL_NEEDS_SOURCE)
        with mock.patch.object(tp, "run_trials", side_effect=AssertionError("no trial on a saved result")):
            self.assertFalse(card.run())
        self.assertIsNone(card.run_result)


class RunTests(_Flow):
    def test_the_action_shows_the_forty_placements_and_the_services_own_values(self):
        window, panel, card = self.ran()
        run = card.run_result
        expected = tp.run_trials(*mp.trial_modes(panel.inputs, panel.analysis))
        self.assertEqual(len(run.trials), 40)
        self.assertEqual(run.fe_numbers, tuple(range(7, 21)))
        self.assertEqual(run.experimental_numbers, (1, 2, 3, 4))
        rows = cells(card.mapping_table)
        self.assertEqual([row[0] for row in rows], [t.name for t in expected.trials])
        for row, trial in zip(rows, expected.trials):
            self.assertEqual(row[5:9], ["25 of 25", "25", f"{trial.rms_distance:.3f}", f"{trial.max_distance:.3f}"])
            self.assertEqual(row[10], "Mapped")
        self.assertEqual(card.trial_combo.count(), 40)
        for index in (0, 7, 23, 39):  # each placement can be inspected: its own matrix, to four decimals
            card.trial_combo.setCurrentIndex(index)
            self.app.processEvents()
            trial = expected.trials[index]
            shown = cells(card.matrix_table)
            self.assertEqual(len(shown), 4)
            for i, row in enumerate(shown):
                self.assertTrue(row[0].startswith(f"EXP {i + 1} "))
                self.assertEqual(row[1:], [f"{value:.4f}" for value in trial.mac[i]])
            self.assertIsNotNone(card.shape_image.source)
        np.testing.assert_array_equal(run.trial("T1_C").mac, expected.trial("T1_C").mac)
        self.assertGreater(run.trial("T1_C").mac[0, 0], 0.9)  # the shapes were made at T1; shown, never chosen
        self.assertEqual(card.trial_combo.currentIndex(), 39)

    def test_the_mode_shape_comparison_follows_the_three_choices(self):
        _window, _panel, card = self.ran()
        first = card.shape_image.data
        self.assertTrue(first)
        card.exp_combo.setCurrentIndex(2)
        second = card.shape_image.data
        card.fe_combo.setCurrentIndex(5)
        third = card.shape_image.data
        card.trial_combo.setCurrentIndex(6)
        self.assertEqual(len({first, second, third, card.shape_image.data}), 4)
        self.assertTrue(card.shape_actions.copy_button.isEnabled())

    def test_the_families_are_shown_side_by_side_and_none_is_marked(self):
        _window, _panel, card = self.ran()
        self.assertEqual(card.run_result.families, (("T0_C", "T2_C", "B0_C", "B2_C"), ("T1_C", "T3_C", "B1_C", "B3_C")))
        text = card.family_text.text()
        self.assertIn("Family A: T0_C, T2_C, B0_C, B2_C", text)
        self.assertIn("Family B: T1_C, T3_C, B1_C, B3_C", text)
        self.assertIsNotNone(card.family_image.source)
        self.assertGreater(card.family_image.source.width(), card.family_image.source.height())  # two matrices in a row
        shown = " ".join(label.text() for label in card.findChildren(QLabel)).lower()
        for word in ("best", "preferred", "recommended", "most likely", "correct placement", "validated", "verified"):
            self.assertNotIn(word, shown, word)
        self.assertEqual(card.trial_combo.currentIndex(), 0)  # the first of the fixed order, not a choice by value

    def test_every_part_of_the_result_carries_the_label(self):
        _window, _panel, card = self.ran()
        label = "EXPLORATORY MAC — UNCONFIRMED GEOMETRIC MAPPING"
        badges = [w for w in card.findChildren(QLabel) if w.objectName() == "badge"]
        self.assertEqual([b.text() for b in badges], [label] * 4)  # the card, the mapping, the families, one placement
        self.assertTrue(all(not b.isHidden() for b in badges))
        self.assertEqual(card.run_result.label, label)

    def test_the_results_do_not_make_the_page_scroll_sideways(self):
        window, _panel, card = self.ran()
        for size in ((900, 680), (1366, 768)):
            window.resize(*size)
            self.app.processEvents()
            area = window.stack.currentWidget()
            self.assertFalse(card.results.isHidden())
            self.assertEqual(area.horizontalScrollBar().maximum(), 0, size)

    def test_the_normal_result_stays_registration_required_with_no_pair(self):
        window, panel, card = self.ran()
        mac = window.mac_points
        self.assertEqual(panel.analysis.status, am.REGISTRATION_REQUIRED)
        self.assertIsNone(panel.analysis.comparison)
        self.assertIsNone(panel.comparison_tabs)
        self.assertNotIn("mac", panel.tables)
        self.assertIsNone(mac.result)
        self.assertIsNone(mac.point_table)
        self.assertFalse(mac.badge.isHidden())
        self.assertEqual(mac.badge.text(), mp.UNAVAILABLE_BADGE)
        self.assertEqual(mac.reason.text(), mp.REASONS[am.REFUSED])
        self.assertTrue(mac.readiness_answers()["MAC"].startswith("No"))
        self.assertTrue(mac.pair_card.isHidden())
        self.assertEqual(cells(mac.evidence_table)[1][1], "Not available")
        self.assertEqual(panel.registration_kind(), ap.KIND_NONE)
        self.assertEqual(len(panel.review_state.manual), 0)
        self.assertIsNone(panel.confirmation)
        self.assertFalse(card.isAncestorOf(panel.registration_box))
        self.assertFalse(card.isAncestorOf(panel.comparison_box))

    def test_no_process_and_no_extraction_are_started(self):
        window, panel, card = self.ready()
        calls = len(self.runner.calls)
        with mock.patch("subprocess.Popen", side_effect=AssertionError("no process")) as popen, \
                mock.patch("subprocess.run", side_effect=AssertionError("no process")) as run:
            self.assertTrue(card.run())
            self.assertTrue(window.busy())
            self.finish(card)
        self.assertIsNotNone(card.run_result, card.status.text())
        self.assertEqual((popen.call_count, run.call_count, len(self.runner.calls)), (0, 0, calls))

    def test_the_source_files_are_unchanged(self):
        window, panel, card = self.ready()
        def state() -> dict:  # the ODB, the UNV, the FE package and everything else the test made: nothing new either
            return {str(p): base.sha(p) for p in sorted(self.root.rglob("*")) if p.is_file()}

        before = state()
        self.assertIn(str(self.odb), before)
        self.assertIn(str(self.exp_path), before)
        self.assertGreater(len(before), 20)
        self.assertTrue(card.run())
        self.finish(card)
        self.assertIsNotNone(card.run_result)
        self.assertEqual(state(), before)


class SafetyTests(_Flow):
    def test_cancel_stops_the_worker_and_shows_nothing(self):
        window, _panel, card = self.ready()
        started = threading.Event()

        def slow(_fe, _experimental, cancel_event=None, *_more):
            started.set()
            cancel_event.wait(30)
            raise tp.TrialCancelled()

        with mock.patch.object(tp, "run_trials", side_effect=slow):
            self.assertTrue(card.run())
            self.assertFalse(card.run_button.isEnabled())
            self.assertTrue(card.cancel_button.isEnabled())
            self.assertFalse(card.run())  # one calculation at a time
            self.assertTrue(started.wait(30))
            card.cancel()
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertIsNone(card.mapping_table)
        self.assertEqual(card.status.text(), mp.TRIAL_CANCELLED)
        self.assertTrue(card.results.isHidden())
        self.assertTrue(card.run_button.isEnabled())
        self.assertFalse(window.busy())

    def test_a_file_changed_after_the_read_gives_no_value(self):
        _window, _panel, card = self.ready()
        self.exp_path.write_text(self.exp_path.read_text() + "\n")
        with mock.patch.object(tp, "run_trials", side_effect=AssertionError("changed sources are not used")):
            self.assertTrue(card.run())
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), am.STALE_TEXT)
        self.assertTrue(card.results.isHidden())

    def test_a_file_changed_during_the_calculation_gives_no_value(self):
        _window, _panel, card = self.ready()
        real = tp.run_trials

        def then_changed(*args, **kwargs):
            run = real(*args, **kwargs)
            self.exp_path.write_text(self.exp_path.read_text() + "\n")
            return run

        with mock.patch.object(tp, "run_trials", side_effect=then_changed):
            self.assertTrue(card.run())
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), am.STALE_TEXT)

    def test_a_new_analysis_removes_the_trial_values(self):
        _window, panel, card = self.ran()
        self.run_analysis(panel)
        self.assertEqual(panel.analysis.status, am.REGISTRATION_REQUIRED)
        self.assertIsNone(card.run_result)
        self.assertIsNone(card.matrix_table)
        self.assertTrue(card.results.isHidden())
        self.assertEqual(card.status.text(), "")
        self.assertTrue(card.run_button.isEnabled())

    def test_a_result_for_replaced_data_is_never_shown(self):
        _window, panel, card = self.ready()
        release = threading.Event()
        real = tp.run_trials

        def held(*args, **kwargs):
            release.wait(30)
            return real(*args, **kwargs)

        with mock.patch.object(tp, "run_trials", side_effect=held):
            self.assertTrue(card.run())
            panel.choose_file(EXPERIMENTAL, str(self.measured("another scan.unv")))  # the result shown is gone
            self.app.processEvents()
            release.set()
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertTrue(card.results.isHidden())
        self.assertFalse(card.run_button.isEnabled())

    def test_data_the_trial_is_not_defined_for_are_refused_in_words(self):
        window, panel = self.analysed()  # the base fixture: experimental points on the FE nodes' own labels, random shapes
        card = window.mac_points.trial
        self.assertTrue(card.run_button.isEnabled())
        self.assertTrue(card.run())
        self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertTrue(card.status.text())
        self.assertTrue(card.results.isHidden())
        self.assertEqual(panel.analysis.status, am.REGISTRATION_REQUIRED)

    def test_closing_the_window_stops_the_trial(self):
        window, _panel, card = self.ready()

        def slow(_fe, _experimental, cancel_event=None, *_more):
            cancel_event.wait(30)
            raise tp.TrialCancelled()

        with mock.patch.object(tp, "run_trials", side_effect=slow):
            self.assertTrue(card.run())
            window.close()
            self.finish(card)
        self.assertIsNone(card.run_result)


class ExportTests(_Flow):
    """TRIAL-MAC-EXPORT-1: "Export all Trial MAC..." writes the values shown, of the data shown, and nothing else."""

    def export(self, card, path, expect=True):
        card.ask_export_path = lambda: str(path)
        self.assertEqual(card.export(), expect)
        end = time.monotonic() + 120.0
        while (card.busy() or card._exporting is not None) and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertIsNone(card._exporting)

    def left(self) -> list:
        return sorted(p.name for p in self.inputs.iterdir() if p.suffix in (".zip", ".partial"))

    def test_the_button_is_off_until_a_trial_is_shown_and_while_one_runs(self):
        window, _panel, card = self.ready()
        self.assertEqual(card.export_button.text(), "Export all Trial MAC...")
        self.assertFalse(card.export_button.isEnabled())  # analyzed, but no trial yet
        asked = []
        card.ask_export_path = lambda: asked.append(1) or str(self.inputs / "early.zip")
        self.assertFalse(card.export())
        release = threading.Event()
        real = tp.run_trials

        def held(*args, **kwargs):
            release.wait(30)
            return real(*args, **kwargs)

        with mock.patch.object(tp, "run_trials", side_effect=held):
            self.assertTrue(card.run())
            self.assertFalse(card.export_button.isEnabled())  # during the calculation
            self.assertFalse(card.export())
            release.set()
            self.finish(card)
        self.assertIsNotNone(card.run_result)
        self.assertTrue(card.export_button.isEnabled())
        self.assertEqual((asked, self.left()), ([], []))
        self.assertFalse(self.window().mac_points.trial.export_button.isEnabled())  # no result at all

    def test_the_archive_holds_the_forty_placements_of_the_run_shown(self):
        _window, panel, card = self.ran()
        run, target = card.run_result, self.inputs / "all trials"  # no suffix given: .zip is added
        self.export(card, target)
        target = target.with_name("all trials.zip")
        self.assertEqual(card.export_status.text(), f"Exported to {target}")
        self.assertFalse(card.export_status.isHidden())
        self.assertEqual(self.left(), ["all trials.zip"])
        with zipfile.ZipFile(target) as archive:
            self.assertIsNone(archive.testzip())
            names = archive.namelist()
            self.assertEqual(names, ["README.txt", "manifest.json", "placements.csv", "point_mapping.csv", "families.csv"]
                             + [f"matrices/{t.name}.csv" for t in run.trials])
            manifest = json.loads(archive.read("manifest.json"))
            readme = archive.read("README.txt").decode("utf-8-sig")
            for trial in run.trials:
                rows = list(csv.reader(io.StringIO(archive.read(f"matrices/{trial.name}.csv").decode("utf-8-sig"))))
                self.assertEqual([r[0] for r in rows[1:]], ["EXP 1", "EXP 2", "EXP 3", "EXP 4"])
                self.assertEqual([h.split(" (")[0] for h in rows[0][2:]], [f"FE {n}" for n in range(7, 21)])
                np.testing.assert_array_equal(np.array([[float(v) for v in r[2:]] for r in rows[1:]]), trial.mac)
            points = list(csv.reader(io.StringIO(archive.read("point_mapping.csv").decode("utf-8-sig"))))
            self.assertEqual(len(points), 1 + 40 * 25)
            self.assertEqual({r[0] for r in points[1:]}, {"UNCONFIRMED"})
            for data in (archive.read(n) for n in names):  # the source files are not in the archive
                self.assertNotEqual(data, self.exp_path.read_bytes())
        self.assertTrue(readme.startswith("EXPLORATORY MAC — UNCONFIRMED GEOMETRIC MAPPING"))
        self.assertEqual(manifest["label"], "EXPLORATORY MAC — UNCONFIRMED GEOMETRIC MAPPING")
        sources = manifest["sources"]
        self.assertEqual((sources["experimental"]["verified_at_export"], sources["experimental"]["sha256"]),
                         (True, base.sha(self.exp_path)))
        self.assertEqual(sources["experimental"]["path"], str(self.exp_path))
        package = panel.inputs.identities["fe"]["package"]
        self.assertEqual((sources["fe_package"]["verified_at_export"], sources["fe_package"]["package_sha256"]),
                         (True, package["package_sha256"]))
        self.assertEqual(len(sources["fe_package"]["files"]), len(package["files"]))
        self.assertEqual((sources["odb"]["verified_at_export"], sources["odb"]["check"], sources["odb"]["recorded_sha256"]),
                         (True, "SOURCE_UNCHANGED", base.sha(self.odb)))  # hashed again by the existing source check
        self.assertIn("the ODB was hashed again", readme)
        self.assertEqual(manifest["modal_set"]["index"], panel.analysis.set_index)
        self.assertEqual(manifest["modal_set"]["record_count"], 4)
        self.assertEqual(manifest["rigid_body_fe_modes_excluded"], sorted(int(n) for n in panel.analysis.rigid_modes))
        self.assertEqual([m["number"] for m in manifest["fe_modes"]], list(run.fe_numbers))
        self.assertEqual([m["frequency_hz"] for m in manifest["experimental_modes"]], list(run.experimental_frequencies))

    def test_an_odb_that_no_longer_matches_the_package_is_never_stated_as_verified(self):
        _window, _panel, card = self.ran()
        recorded = base.sha(self.odb)
        self.odb.write_bytes(self.odb.read_bytes() + b"later")  # the package read is still the package: the values stand
        target = self.inputs / "odb changed.zip"
        self.export(card, target)
        self.assertEqual(card.export_status.text(), f"Exported to {target}")
        with zipfile.ZipFile(target) as archive:
            odb = json.loads(archive.read("manifest.json"))["sources"]["odb"]
            readme = archive.read("README.txt").decode("utf-8-sig")
        self.assertEqual((odb["verified_at_export"], odb["check"], odb["recorded_sha256"]), (False, "SOURCE_CHANGED", recorded))
        self.assertIn("the ODB identity is only the one recorded with the package and was not verified by this export", readme)
        self.assertNotIn("the ODB was hashed again", readme)

    def test_exporting_changes_no_status_no_pair_and_no_value(self):
        window, panel, card = self.ran()
        run, analysis, mac = card.run_result, panel.analysis, window.mac_points
        matrices = [t.mac.copy() for t in run.trials]
        shown = (cells(card.mapping_table), cells(card.matrix_table), card.summary.text(), card.family_text.text(),
                 mac.badge.text(), mac.reason.text(), mac.readiness_answers(), cells(mac.evidence_table))
        calls = len(self.runner.calls)
        with mock.patch.object(tp, "run_trials", side_effect=AssertionError("nothing is recomputed")), \
                mock.patch("subprocess.Popen", side_effect=AssertionError("no process")) as popen, \
                mock.patch("subprocess.run", side_effect=AssertionError("no process")) as started:
            self.export(card, self.inputs / "unchanged.zip")
        self.assertTrue(card.export_status.text().startswith("Exported to "), card.export_status.text())
        self.assertEqual((popen.call_count, started.call_count, len(self.runner.calls)), (0, 0, calls))
        self.assertIs(card.run_result, run)
        self.assertIs(panel.analysis, analysis)
        for trial, before in zip(run.trials, matrices):
            np.testing.assert_array_equal(trial.mac, before)
        self.assertEqual((cells(card.mapping_table), cells(card.matrix_table), card.summary.text(), card.family_text.text(),
                          mac.badge.text(), mac.reason.text(), mac.readiness_answers(), cells(mac.evidence_table)), shown)
        self.assertEqual(panel.analysis.status, am.REGISTRATION_REQUIRED)
        self.assertIsNone(panel.analysis.comparison)
        self.assertEqual(panel.registration_kind(), ap.KIND_NONE)
        self.assertEqual(len(panel.review_state.manual), 0)
        self.assertIsNone(panel.confirmation)
        self.assertIsNone(mac.result)
        self.assertTrue(card.export_button.isEnabled())  # and it can be exported again, to another file
        self.assertTrue(card.run_button.isEnabled())

    def test_the_source_files_are_unchanged_and_only_the_archive_is_new(self):
        _window, _panel, card = self.ran()

        def state() -> dict:
            return {str(p): base.sha(p) for p in sorted(self.root.rglob("*")) if p.is_file()}

        before, target = state(), self.inputs / "only this.zip"
        self.export(card, target)
        after = state()
        self.assertEqual(set(after) - set(before), {str(target)})
        self.assertEqual({k: v for k, v in after.items() if k in before}, before)

    def test_a_cancelled_file_choice_writes_nothing(self):
        _window, _panel, card = self.ran()
        card.ask_export_path = lambda: ""
        self.assertFalse(card.export())
        self.assertIsNone(card._exporting)
        self.assertEqual((card.export_status.text(), self.left()), ("", []))
        self.assertIsNotNone(card.run_result)
        self.assertTrue(card.export_button.isEnabled())

    def test_an_existing_archive_is_not_replaced_and_the_message_says_so(self):
        _window, _panel, card = self.ran()
        target = self.inputs / "kept.zip"
        target.write_bytes(b"an earlier export")
        self.export(card, target)
        self.assertIn("already exists and is not replaced", card.export_status.text())
        self.assertTrue(card.export_status.text().startswith("Not exported: "))
        self.assertEqual(target.read_bytes(), b"an earlier export")
        self.assertEqual(self.left(), ["kept.zip"])
        self.assertIsNotNone(card.run_result)  # the values are still those of the files read
        self.export(card, self.inputs / "new name.zip")
        self.assertEqual(self.left(), ["kept.zip", "new name.zip"])
        self.assertTrue(card.export_status.text().startswith("Exported to "))

    def test_a_write_failure_is_said_and_leaves_no_partial_archive(self):
        _window, _panel, card = self.ran()
        with mock.patch.object(zipfile.ZipFile, "writestr", side_effect=OSError("disk full")):
            self.export(card, self.inputs / "broken.zip")
        self.assertTrue(card.export_status.text().startswith("Not exported: "))
        self.assertIn("disk full", card.export_status.text())
        self.assertEqual(self.left(), [])
        self.export(card, self.inputs / "no such folder" / "x.zip")
        self.assertTrue(card.export_status.text().startswith("Not exported: "))
        self.assertIsNotNone(card.run_result)
        self.assertTrue(card.export_button.isEnabled())

    def test_a_source_changed_after_the_trial_is_not_exported_and_the_values_go(self):
        _window, _panel, card = self.ran()
        self.exp_path.write_text(self.exp_path.read_text() + "\n")
        with mock.patch.object(te, "write_archive", side_effect=AssertionError("changed sources are not exported")):
            self.export(card, self.inputs / "stale.zip")
        self.assertEqual(self.left(), [])
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), am.STALE_TEXT)
        self.assertEqual(card.export_status.text(), "")
        self.assertTrue(card.results.isHidden())
        self.assertFalse(card.export_button.isEnabled())

    def test_a_source_changed_while_the_archive_is_written_leaves_no_archive(self):
        _window, _panel, card = self.ran()
        real = te.build_files

        def then_changed(*args, **kwargs):
            files = real(*args, **kwargs)
            self.exp_path.write_text(self.exp_path.read_text() + "\n")
            return files

        with mock.patch.object(te, "build_files", side_effect=then_changed):
            self.export(card, self.inputs / "late.zip")
        self.assertEqual(self.left(), [])
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), am.STALE_TEXT)
        self.assertFalse(card.export_button.isEnabled())

    def test_a_new_analysis_or_another_file_turns_the_export_off(self):
        _window, panel, card = self.ran()
        self.assertTrue(card.export_button.isEnabled())
        self.run_analysis(panel)  # the same files analyzed again: the values shown before belong to no current result
        self.assertIsNone(card.run_result)
        self.assertFalse(card.export_button.isEnabled())
        asked = []
        card.ask_export_path = lambda: asked.append(1) or str(self.inputs / "old.zip")
        self.assertFalse(card.export())
        self.assertTrue(card.run())
        self.finish(card)
        self.assertTrue(card.export_button.isEnabled())
        panel.choose_file(EXPERIMENTAL, str(self.measured("another scan.unv")))
        self.app.processEvents()
        self.assertFalse(card.export_button.isEnabled())
        self.assertFalse(card.export())
        self.assertEqual((asked, self.left()), ([], []))

    def test_data_replaced_while_the_file_is_being_chosen_are_not_exported(self):
        _window, panel, card = self.ran()

        def choosing() -> str:  # the dialog is open while the result shown is replaced
            panel.choose_file(EXPERIMENTAL, str(self.measured("another scan.unv")))
            self.app.processEvents()
            return str(self.inputs / "replaced.zip")

        card.ask_export_path = choosing
        with mock.patch.object(mp, "export_trial", side_effect=AssertionError("values of replaced data are not exported")):
            self.assertFalse(card.export())
        self.assertEqual(self.left(), [])
        self.assertIsNone(card._exporting)

    def test_the_export_control_does_not_make_the_page_scroll_sideways(self):
        window, _panel, card = self.ran()
        self.export(card, self.inputs / "wide.zip")
        for size in ((900, 680), (1366, 768)):
            window.resize(*size)
            self.app.processEvents()
            self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0, size)


SHELL_TEXT, SHELL_COORDINATES = plate.shell_inp(8, instance_part=True)
SHELL_TEXT = SHELL_TEXT.replace("*Instance, name=Plate-1,", "*Instance, name=Part-1,")  # the package's instance, any case


def shell_nodes():
    return [(label, x, y, 0.0) for label, (x, y) in SHELL_COORDINATES.items()]


class _ElementFlow(_Flow):
    """MAC-MAPPING-03: the same flow on a planar S8R plate, whose INP is written beside the inputs."""

    nodes = staticmethod(shell_nodes)

    def inp(self, text=SHELL_TEXT, name="plate shells.inp"):
        path = self.inputs / name
        path.write_text(text, encoding="utf-8")
        return path

    def checked(self, card, timeout=120.0):
        """MAC-MAPPING-06: the INP is read and checked in a worker; wait for its outcome to reach the card."""
        end = time.monotonic() + timeout
        while card.checking() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertFalse(card.checking())

    def chosen(self, card, path=None, acknowledge=True, method=mp.METHOD_ELEMENT):
        path = path or self.inp()
        card.method_combo.setCurrentIndex(card.method_combo.findData(method))
        card.ask_inp_path = lambda: str(path)
        card.choose_inp()
        self.checked(card)
        if acknowledge and card.inp_ack.isEnabled():
            card.inp_ack.setChecked(True)
        self.app.processEvents()
        return path

    def element_ran(self):
        window, panel, card = self.ready()
        path = self.chosen(card)
        self.assertTrue(card.run(), card.inp_status.text())
        self.finish(card)
        self.assertIsNotNone(card.run_result, card.status.text())
        return window, panel, card, path

    def export(self, card, path):
        card.ask_export_path = lambda: str(path)
        result = card.export()
        end = time.monotonic() + 120.0
        while (card.busy() or card._exporting is not None) and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        return result


class ElementMethodTests(_ElementFlow):
    def test_two_explicit_methods_with_the_nearest_node_by_default(self):
        _window, _panel, card = self.ready()
        self.assertEqual([card.method_combo.itemText(i) for i in range(card.method_combo.count())],
                         ["Nearest FE node", "Shell element interpolation", "Solid element surface interpolation"])
        self.assertEqual(card.method(), mp.METHOD_NEAREST)
        self.assertTrue(card.inp_box.isHidden())
        self.assertTrue(card.run_button.isEnabled())
        card.method_combo.setCurrentIndex(1)
        self.assertFalse(card.inp_box.isHidden())
        self.assertFalse(card.run_button.isEnabled())  # no INP: no run, and no fall-back to the nearest node
        self.assertEqual(card.inp_status.text(), mp.INP_NEEDED)
        self.assertIn("do not prove", card.inp_limitation.text())
        with mock.patch.object(tp, "run_trials", side_effect=AssertionError("nothing runs without the INP")):
            self.assertFalse(card.run())
        card.method_combo.setCurrentIndex(0)
        self.assertTrue(card.run_button.isEnabled())

    def test_a_chosen_inp_is_checked_shown_and_needs_the_statement(self):
        _window, _panel, card = self.ready()
        path = self.chosen(card, acknowledge=False)
        choice = card.inp_choice
        self.assertTrue(choice.usable, choice.problem)
        sha = base.sha(path)
        self.assertEqual(choice.sha256, sha)
        for words in ("plate shells.inp", sha, "S8R 320", "Node labels and coordinates match"):
            self.assertIn(words, card.inp_label.text())
        self.assertFalse(card.inp_ack.isChecked())  # never acknowledged in advance
        self.assertEqual(card.inp_status.text(), mp.INP_NEEDS_ACK)
        self.assertFalse(card.run_button.isEnabled())
        card.inp_ack.setChecked(True)
        self.assertEqual(card.inp_status.text(), "")
        self.assertTrue(card.run_button.isEnabled())
        self.assertEqual(path.read_text(encoding="utf-8"), SHELL_TEXT)  # read, never changed

    def test_an_inp_of_another_topology_or_an_unreadable_one_is_refused(self):
        _window, _panel, card = self.ready()
        moved = SHELL_TEXT.replace("\n2, 0.0, 1.5, 0.\n", "\n2, 0.0, 1.6, 0.\n")
        self.assertNotEqual(moved, SHELL_TEXT)
        rotated = SHELL_TEXT.replace("name=Part-1, part=Plate\n", "name=Part-1, part=Plate\n0., 0., 0.\n0,0,0,0,0,1,90.\n")
        for text, words in ((moved, "does not match the FE package"), (rotated, "cannot be used"),
                            (SHELL_TEXT.replace("Part-1", "Part-9"), "does not match the FE package"),
                            ("not an input file", "cannot be used")):
            with self.subTest(words=words, text=text[:40]):
                self.chosen(card, self.inp(text, "other.inp"))
                self.assertIn(words, card.inp_status.text())
                self.assertFalse(card.inp_ack.isEnabled())
                self.assertFalse(card.run_button.isEnabled())
                self.assertFalse(card.run())
        self.chosen(card, self.inp(SHELL_TEXT, "missing.inp")).unlink()
        self.chosen(card, self.inputs / "missing.inp")
        self.assertIn("could not be read", card.inp_status.text())


class ElementRunTests(_ElementFlow):
    def test_the_result_shows_the_method_the_inp_elements_xi_eta_and_weights(self):
        _window, panel, card, path = self.element_ran()
        run = card.run_result
        from services import fe_surface_mesh as fsm
        expected = tp.run_trials(*mp.trial_modes(panel.inputs, panel.analysis), shell_model=fsm.read_inp(path))
        self.assertEqual((run.mapping, len(run.trials), len(run.usable)), (tp.MAPPING_ELEMENT, 40, 40))
        self.assertEqual(run.label, tp.LABEL)
        self.assertEqual([t.name for t in run.trials], [t.name for t in expected.trials])
        for got, want in zip(run.trials, expected.trials):
            np.testing.assert_array_equal(got.mac, want.mac)
        self.assertIn("Mapping method: Shell element interpolation (S8R 320); points are not FE nodes", card.summary.text())
        info = dict(cells(card.info_table))
        self.assertEqual(info["Mapping method"], "Shell element interpolation")
        self.assertEqual(info["Points accepted"], "1000 points in 40 of 40 placements")
        self.assertEqual(info["Element types used"], "S8R: 320")
        self.assertEqual(info["INP SHA-256"], base.sha(path))
        self.assertEqual(info["Your statement"], mp.INP_ACKNOWLEDGE)
        self.assertIn("does not prove", info["Topology limitation"])
        for row in cells(card.mapping_table):  # no node count or node distance is shown as a measurement
            self.assertEqual(row[6:9], ["N/A", "N/A", "N/A"])
            self.assertEqual((row[5], row[10]), ("25 of 25", "Mapped"))
        card.trial_combo.setCurrentIndex(6)
        self.app.processEvents()
        trial = run.trials[6]
        rows = cells(card.point_table)
        self.assertEqual(len(rows), 25)
        for order, row in enumerate(rows):
            self.assertEqual(row[1], run.point_ids[order])
            self.assertEqual(row[4], trial.element_ids[order])
            self.assertEqual(row[5:7], [f"{v:.4f}" for v in trial.parametric[order]])
            self.assertEqual(row[7], "; ".join(f"{n} x {w:.4f}" for n, w in trial.support[order]))
            self.assertEqual(row[8], mp.TRIAL_POINT_IN)
        self.assertFalse(card.points_title.isHidden())
        self.assertEqual(card.run_result.families, (("T0_C", "T2_C", "B0_C", "B2_C"), ("T1_C", "T3_C", "B1_C", "B3_C")))
        shown = " ".join(label.text() for label in card.findChildren(QLabel)).lower()
        for word in ("best", "preferred", "recommended", "most likely", "correct placement"):
            self.assertNotIn(word, shown, word)

    def test_rejected_points_are_shown_with_their_reasons(self):
        _window, _panel, card = self.ready()
        self.chosen(card)
        real = tp.run_trials
        with mock.patch.object(tp, "run_trials", side_effect=lambda *a, **k: real(*a, scale=1600.0, **k)):
            self.assertTrue(card.run())
            self.finish(card)
        run = card.run_result
        rejected = [i for i, t in enumerate(run.trials) if not t.usable]
        self.assertTrue(rejected)
        card.trial_combo.setCurrentIndex(rejected[0])
        self.app.processEvents()
        trial = run.trials[rejected[0]]
        rows = cells(card.point_table)
        self.assertEqual(len(rows), 25)
        for row in rows:
            self.assertEqual(row[4:8], ["N/A"] * 4)
            self.assertIn(f"Placement rejected: {trial.rejected_because}", row[8])
        self.assertTrue(any(row[8].startswith(mp.TRIAL_POINT_OUT) for row in rows))
        self.assertIsNone(card.matrix_table)

    def test_the_nearest_node_result_has_no_element_table_and_both_methods_run_in_one_session(self):
        _window, _panel, card = self.ready()
        self.assertTrue(card.run())
        self.finish(card)
        self.assertEqual(card.run_result.mapping, tp.MAPPING_NEAREST)  # S8R mid-side nodes: rejected by distance
        self.assertEqual(len(card.run_result.usable), 0)
        self.assertEqual(dict(cells(card.info_table))["Mapping method"], "Nearest FE node")
        self.assertIsNone(card.point_table)
        self.assertTrue(card.points_title.isHidden())
        self.chosen(card)
        self.assertTrue(card.run())
        self.finish(card)
        self.assertEqual((card.run_result.mapping, len(card.run_result.usable)), (tp.MAPPING_ELEMENT, 40))

    def test_a_trial_that_does_not_use_the_inp_is_never_shown(self):
        _window, _panel, card = self.ready()
        self.chosen(card)
        real = tp.run_trials
        with mock.patch.object(tp, "run_trials", side_effect=lambda fe, exp, cancel, **_k: real(fe, exp, cancel)):
            self.assertTrue(card.run())
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), mp.INP_NOT_USED)

    def test_an_inp_changed_before_or_during_the_run_gives_no_value(self):
        _window, _panel, card = self.ready()
        path = self.chosen(card)
        path.write_text(SHELL_TEXT + "** changed\n", encoding="utf-8")
        with mock.patch.object(tp, "run_trials", side_effect=AssertionError("a changed INP is not used")):
            self.assertTrue(card.run())
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), mp.INP_CHANGED)
        self.assertIsNone(card.inp_choice)  # chosen, checked and acknowledged again
        self.assertFalse(card.run_button.isEnabled())
        path = self.chosen(card, self.inp())
        real = tp.run_trials

        def then_changed(*args, **kwargs):
            run = real(*args, **kwargs)
            path.write_text(SHELL_TEXT + "** changed again\n", encoding="utf-8")
            return run

        with mock.patch.object(tp, "run_trials", side_effect=then_changed):
            self.assertTrue(card.run())
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), mp.INP_CHANGED)

    def test_cancel_and_controls_locked_while_running(self):
        window, _panel, card = self.ready()
        self.chosen(card)
        started = threading.Event()

        def slow(_fe, _experimental, cancel_event=None, **_more):
            started.set()
            cancel_event.wait(30)
            raise tp.TrialCancelled()

        with mock.patch.object(tp, "run_trials", side_effect=slow):
            self.assertTrue(card.run())
            self.assertTrue(started.wait(30))
            self.app.processEvents()
            self.assertFalse(card.method_combo.isEnabled())
            self.assertFalse(card.inp_button.isEnabled())
            self.assertFalse(card.inp_ack.isEnabled())
            self.assertFalse(card.choose_inp())
            card.cancel()
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), mp.TRIAL_CANCELLED)
        self.assertTrue(card.run_button.isEnabled())  # the checked, acknowledged INP stays chosen for these data
        self.assertFalse(window.busy())

    def test_a_new_analysis_removes_the_values_and_the_inp_choice(self):
        _window, panel, card, _path = self.element_ran()
        self.run_analysis(panel)
        self.assertIsNone(card.run_result)
        self.assertIsNone(card.run_inp)
        self.assertIsNone(card.inp_choice)
        self.assertFalse(card.inp_ack.isChecked())
        self.assertEqual(card.method(), mp.METHOD_ELEMENT)
        self.assertEqual(card.inp_status.text(), mp.INP_NEEDED)
        self.assertFalse(card.run_button.isEnabled())
        self.assertFalse(card.export_button.isEnabled())

    def test_the_element_controls_do_not_make_the_page_scroll_sideways(self):
        window, _panel, card, _path = self.element_ran()
        for size in ((900, 680), (1366, 768)):
            window.resize(*size)
            self.app.processEvents()
            self.assertFalse(card.inp_box.isHidden())
            self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0, size)


class ElementExportTests(_ElementFlow):
    def test_the_archive_is_the_versioned_element_format_with_the_inp(self):
        _window, panel, card, path = self.element_ran()
        run, target = card.run_result, self.inputs / "element trials.zip"
        self.assertTrue(self.export(card, target))
        self.assertEqual(card.export_status.text(), f"Exported to {target}")
        with zipfile.ZipFile(target) as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read("manifest.json"))
            readme = archive.read("README.txt").decode("utf-8-sig")
            points = list(csv.reader(io.StringIO(archive.read("point_mapping.csv").decode("utf-8-sig"))))
            self.assertNotIn(path.read_bytes(), [archive.read(n) for n in names])  # the INP is not copied
        self.assertIn("interpolation_weights.csv", names)
        self.assertEqual(manifest["schema"], te.SCHEMA_ELEMENT)
        inp = manifest["mapping"]["inp"]
        self.assertEqual((inp["sha256"], inp["name"], inp["verified_at_export"], inp["acknowledged_topology_source"]),
                         (base.sha(path), "plate shells.inp", True, True))
        self.assertEqual(inp["path"], str(path))
        self.assertIn("does not prove", manifest["mapping"]["topology_limitation"])
        self.assertEqual(manifest["sources"]["experimental"]["sha256"], base.sha(self.exp_path))
        self.assertIn(base.sha(path), readme)
        self.assertEqual(len(points), 1 + 40 * 25)
        header = points[0]
        self.assertNotIn("assumed_fe_node_id", header)
        first = dict(zip(header, points[1]))
        self.assertEqual(first["assumed_fe_element_id"], run.trials[0].element_ids[0])

    def test_an_inp_changed_after_the_run_is_not_exported_and_the_values_go(self):
        _window, _panel, card, path = self.element_ran()
        path.write_text(SHELL_TEXT + "** later\n", encoding="utf-8")
        with mock.patch.object(te, "write_archive", side_effect=AssertionError("a changed INP is not exported")):
            self.export(card, self.inputs / "stale.zip")
        self.assertFalse((self.inputs / "stale.zip").exists())
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), mp.INP_CHANGED)
        self.assertIsNone(card.inp_choice)
        self.assertFalse(card.export_button.isEnabled())

    def test_an_inp_changed_while_the_archive_is_written_leaves_no_archive(self):
        _window, _panel, card, path = self.element_ran()
        real = te.build_files

        def then_changed(*args, **kwargs):
            files = real(*args, **kwargs)
            path.write_text(SHELL_TEXT + "** meanwhile\n", encoding="utf-8")
            return files

        with mock.patch.object(te, "build_files", side_effect=then_changed):
            self.export(card, self.inputs / "late.zip")
        self.assertEqual(sorted(p.name for p in self.inputs.iterdir() if p.suffix in (".zip", ".partial")), [])
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), mp.INP_CHANGED)

    def test_an_element_result_without_its_inp_is_not_exported(self):
        _window, panel, card, _path = self.element_ran()
        outcome = mp.export_trial(panel.inputs, panel.analysis, card.run_result, self.inputs / "no inp.zip", 1,
                                  threading.Event())
        self.assertEqual(outcome.error, mp.INP_MISSING_FOR_EXPORT)
        self.assertFalse((self.inputs / "no inp.zip").exists())


SOLID_TEXT, SOLID_COORDINATES = plate.solid_plate(instance_part=True)  # C3D8I, local numbering turned per element
SOLID_TEXT = SOLID_TEXT.replace("*Instance, name=Plate-1,", "*Instance, name=Part-1,")


def solid_nodes():
    return [(label, x, y, z) for label, (x, y, z) in SOLID_COORDINATES.items()]


class _SolidFlow(_ElementFlow):
    """MAC-MAPPING-06: the same flow on a single two-layer C3D8I plate, whose INP is written beside the inputs."""

    nodes = staticmethod(solid_nodes)

    def inp(self, text=SOLID_TEXT, name="plate solids.inp"):
        return super().inp(text, name)

    def solid_chosen(self, card, path=None, acknowledge=True):
        return self.chosen(card, path, acknowledge, method=mp.METHOD_SOLID)

    def solid_ran(self):
        window, panel, card = self.ready()
        path = self.solid_chosen(card)
        self.assertTrue(card.run(), card.inp_status.text())
        self.finish(card)
        self.assertIsNotNone(card.run_result, card.status.text())
        return window, panel, card, path

    def held_check(self):
        """``check_inp`` that waits until released; the cancel events it was given are kept."""
        release, started, given = threading.Event(), threading.Event(), []
        real = mp.check_inp

        def held(*args, **kwargs):
            given.append(args[4] if len(args) > 4 else kwargs.get("cancel_event"))
            started.set()
            release.wait(30)
            return real(*args, **kwargs)

        return held, release, started, given

    def start_check(self, card, method=mp.METHOD_SOLID):
        path = self.inp()
        card.method_combo.setCurrentIndex(card.method_combo.findData(method))
        card.ask_inp_path = lambda: str(path)
        return card.choose_inp()


class SolidMethodTests(_SolidFlow):
    def test_the_solid_method_is_explicit_states_its_limitations_and_needs_an_inp(self):
        _window, _panel, card = self.ready()
        self.assertEqual(card.method(), mp.METHOD_NEAREST)
        self.assertTrue(card.solid_limitation.isHidden())
        card.method_combo.setCurrentIndex(card.method_combo.findData(mp.METHOD_SOLID))
        self.assertFalse(card.inp_box.isHidden())
        self.assertEqual(card.inp_note.text(), mp.SOLID_NOTE)
        self.assertFalse(card.solid_limitation.isHidden())
        self.assertIn("incompatible-mode contribution is not in the nodal output", card.solid_limitation.text())
        self.assertIn("do not prove", card.inp_limitation.text())
        self.assertEqual(card.inp_status.text(), mp.INP_NEEDED_SOLID)
        self.assertFalse(card.run_button.isEnabled())
        with mock.patch.object(tp, "run_trials", side_effect=AssertionError("nothing runs without the INP")):
            self.assertFalse(card.run())  # and no fall-back to another method
        card.method_combo.setCurrentIndex(card.method_combo.findData(mp.METHOD_ELEMENT))
        self.assertEqual(card.inp_note.text(), mp.INP_NOTE)
        self.assertTrue(card.solid_limitation.isHidden())

    def test_a_chosen_solid_inp_is_checked_shown_and_needs_the_statement(self):
        _window, _panel, card = self.ready()
        path = self.solid_chosen(card, acknowledge=False)
        choice = card.inp_choice
        self.assertTrue(choice.usable, choice.problem)
        self.assertEqual((choice.kind, choice.sha256), (mp.KIND_SOLID, base.sha(path)))
        for words in ("plate solids.inp", base.sha(path), "Solid elements: C3D8I 640 in instance PART-1",
                      "Node labels and coordinates match", "no element is inverted"):
            self.assertIn(words, card.inp_label.text())
        self.assertFalse(card.inp_ack.isChecked())
        self.assertEqual(card.inp_status.text(), mp.INP_NEEDS_ACK)
        self.assertFalse(card.run_button.isEnabled())
        card.inp_ack.setChecked(True)
        self.assertTrue(card.run_button.isEnabled())
        self.assertEqual(path.read_text(encoding="utf-8"), SOLID_TEXT)  # read, never changed

    def test_unsupported_or_mismatched_models_are_refused_in_words(self):
        _window, _panel, card = self.ready()
        sandwich = SOLID_TEXT.replace("*End Assembly", "*Instance, name=Part-2, part=Plate\n0., 0., 1.\n*End Instance\n"
                                                       "*End Assembly")
        moved = SOLID_TEXT.replace("\n2, 3.0, 0.0, 0.0\n", "\n2, 3.1, 0.0, 0.0\n")
        self.assertNotEqual(moved, SOLID_TEXT)
        mixed, _coordinates = plate.solid_plate(types=("C3D8I", "C3D20R"), instance_part=True)  # a C3D20R layer
        cases = ((SHELL_TEXT, mp.METHOD_SOLID, "no C3D8, C3D8R or C3D8I element"),
                 (mixed.replace("name=Plate-1,", "name=Part-1,"), mp.METHOD_SOLID, "other than C3D8, C3D8R and C3D8I (C3D20R"),
                 (sandwich, mp.METHOD_SOLID, "only a single solid plate"),
                 (moved, mp.METHOD_SOLID, "does not match the FE package"),
                 (SOLID_TEXT, mp.METHOD_ELEMENT, "no S4, S4R, S8R or S8R5 element"))
        for text, method, words in cases:
            with self.subTest(words=words):
                self.chosen(card, self.inp(text, "other.inp"), method=method)
                self.assertIn(words, card.inp_status.text())
                self.assertFalse(card.inp_ack.isEnabled())
                self.assertFalse(card.run_button.isEnabled())
                with mock.patch.object(tp, "run_trials", side_effect=AssertionError("a refused INP is not used")):
                    self.assertFalse(card.run())

    def test_an_inp_checked_for_one_method_is_not_used_by_another(self):
        _window, _panel, card = self.ready()
        self.solid_chosen(card)
        self.assertTrue(card.run_button.isEnabled())
        card.method_combo.setCurrentIndex(card.method_combo.findData(mp.METHOD_ELEMENT))
        self.assertIsNone(card.inp_choice)
        self.assertEqual(card.inp_status.text(), mp.INP_NEEDED)
        self.assertFalse(card.run_button.isEnabled())
        card.method_combo.setCurrentIndex(card.method_combo.findData(mp.METHOD_SOLID))
        self.assertIsNone(card.inp_choice)  # chosen, checked and acknowledged again
        self.assertFalse(card.run_button.isEnabled())


class InpCheckWorkerTests(_SolidFlow):
    """MAC-MAPPING-06: reading and checking the INP never holds the window's event loop."""

    def test_the_check_runs_in_a_worker_while_the_window_keeps_working(self):
        _window, _panel, card = self.ready()
        held, release, started, _given = self.held_check()
        with mock.patch.object(mp, "check_inp", side_effect=held):
            self.assertTrue(self.start_check(card))  # returns at once; the check waits in its worker
            self.assertTrue(started.wait(30))
            ticks = []
            QTimer.singleShot(0, lambda: ticks.append("tick"))
            self.app.processEvents()
            self.assertEqual(ticks, ["tick"])  # the event loop runs while the INP is read
            self.assertTrue(card.checking())
            self.assertEqual(card.inp_status.text(), mp.INP_CHECKING)
            for control in (card.run_button, card.method_combo, card.inp_button, card.inp_ack, card.export_button):
                self.assertFalse(control.isEnabled(), control.objectName())
            self.assertTrue(card.cancel_button.isEnabled())
            self.assertFalse(card.choose_inp())  # one check at a time
            self.assertFalse(card.run())
            release.set()
            self.checked(card)
        self.assertTrue(card.inp_choice.usable)
        self.assertFalse(card.busy())

    def test_cancel_stops_the_check_and_keeps_nothing_of_it(self):
        window, _panel, card = self.ready()
        held, release, started, given = self.held_check()
        with mock.patch.object(mp, "check_inp", side_effect=held):
            self.assertTrue(self.start_check(card))
            self.assertTrue(started.wait(30))
            card.cancel()
            self.assertTrue(given[0].is_set())
            self.assertFalse(card.checking())
            release.set()
            self.finish(card)
        self.assertIsNone(card.inp_choice)
        self.assertEqual(card.inp_status.text(), mp.INP_CHECK_CANCELLED)
        self.assertFalse(card.run_button.isEnabled())
        self.assertFalse(card.cancel_button.isEnabled())
        self.assertTrue(card.inp_button.isEnabled())
        self.assertFalse(window.busy())

    def test_a_check_for_data_or_a_method_no_longer_shown_is_never_kept(self):
        _window, panel, card = self.ready()
        for change in ("analysis", "method"):
            with self.subTest(change):
                held, release, started, given = self.held_check()
                with mock.patch.object(mp, "check_inp", side_effect=held):
                    self.assertTrue(self.start_check(card))
                    self.assertTrue(started.wait(30))
                    if change == "analysis":
                        self.run_analysis(panel)
                    else:
                        card.method_combo.setEnabled(True)  # the person cannot, but a stale outcome must still be refused
                        card.method_combo.setCurrentIndex(card.method_combo.findData(mp.METHOD_ELEMENT))
                    self.assertTrue(given[0].is_set())
                    release.set()
                    self.finish(card)
                self.assertIsNone(card.inp_choice)
                self.assertEqual(card.inp_status.text(), mp.INP_NEEDED_SOLID if change == "analysis" else mp.INP_NEEDED)
                self.assertFalse(card.run_button.isEnabled())
                card.method_combo.setCurrentIndex(card.method_combo.findData(mp.METHOD_SOLID))

    def test_closing_the_window_stops_the_check(self):
        window, _panel, card = self.ready()
        held, release, started, given = self.held_check()
        with mock.patch.object(mp, "check_inp", side_effect=held):
            self.assertTrue(self.start_check(card))
            self.assertTrue(started.wait(30))
            card.shutdown()
            self.assertTrue(given[0].is_set())
            release.set()
            self.finish(card)
        self.assertIsNone(card.inp_choice)
        self.assertFalse(window.busy())

    def test_a_failing_check_is_a_refusal_in_words(self):
        _window, _panel, card = self.ready()
        with mock.patch.object(mp.fsm, "read_inp", side_effect=MemoryError("too large")):
            self.solid_chosen(card)
        self.assertIn("could not be checked (MemoryError: too large)", card.inp_status.text())
        self.assertFalse(card.inp_choice.usable)
        self.assertFalse(card.run_button.isEnabled())


class SolidRunTests(_SolidFlow):
    def test_the_result_is_the_services_and_names_element_face_xi_eta_and_weights(self):
        _window, panel, card, path = self.solid_ran()
        run = card.run_result
        from services import fe_surface_mesh as fsm
        expected = tp.run_trials(*mp.trial_modes(panel.inputs, panel.analysis), shell_model=fsm.read_inp(path, solids=True))
        self.assertEqual((run.mapping, run.label, len(run.trials), len(run.usable)), (tp.MAPPING_ELEMENT, tp.LABEL, 40, 40))
        self.assertTrue(te.is_solid(run))
        self.assertEqual([t.name for t in run.trials], [t.name for t in expected.trials])
        for got, want in zip(run.trials, expected.trials):
            np.testing.assert_array_equal(got.mac, want.mac)
            self.assertEqual((got.element_ids, got.element_faces), (want.element_ids, want.element_faces))
        self.assertEqual(run.families, expected.families)
        self.assertIn("Mapping method: Solid element surface interpolation (C3D8I 640); points are not FE nodes",
                      card.summary.text())
        info = dict(cells(card.info_table))
        self.assertEqual(info["Mapping method"], "Solid element surface interpolation")
        self.assertEqual(info["Points accepted"], "1000 points in 40 of 40 placements")
        self.assertEqual(info["Solid element types"], "C3D8I: 640")
        self.assertEqual(info["Solid instance"], "PART-1")
        self.assertEqual(info["External faces on each face"], "T: 320, B: 320")
        faces = run.mapping_info["face_ids"]
        self.assertEqual(info["Abaqus face identifiers"],
                         "; ".join(f"{k}: " + ", ".join(f"{f} {n}" for f, n in v.items()) for k, v in faces.items()))
        self.assertGreater(len(faces["T"]), 1)  # the measured face is not one fixed Abaqus face number
        self.assertEqual(info["INP SHA-256"], base.sha(path))
        self.assertEqual(info["Your statement"], mp.INP_ACKNOWLEDGE)
        self.assertIn("incompatible-mode contribution is not in the nodal output", info["C3D8I limitation"])
        self.assertIn("does not prove", info["Topology limitation"])
        for row in cells(card.mapping_table):
            self.assertEqual(row[6:9], ["N/A", "N/A", "N/A"])
        for index in (6, 27):  # one placement on each face
            card.trial_combo.setCurrentIndex(index)
            self.app.processEvents()
            trial = run.trials[index]
            self.assertEqual(card.points_title.text(), mp.TRIAL_SOLID_POINTS_TITLE)
            self.assertEqual([card.point_table.horizontalHeaderItem(c).text()
                              for c in range(card.point_table.columnCount())], list(mp.TRIAL_SOLID_POINT_HEADERS))
            rows = cells(card.point_table)
            self.assertEqual(len(rows), 25)
            for order, row in enumerate(rows):
                self.assertEqual((row[1], row[4], row[5]),
                                 (run.point_ids[order], trial.element_ids[order], trial.element_faces[order]))
                self.assertIn(row[5], ("S1", "S2", "S3", "S4", "S5", "S6"))
                self.assertEqual(row[6:8], [f"{v:.4f}" for v in trial.parametric[order]])
                self.assertEqual(row[8], "; ".join(f"{n} x {w:.4f}" for n, w in trial.support[order]))
                self.assertEqual(row[9], mp.TRIAL_SOLID_POINT_IN)
        badges = [label for label in card.findChildren(QLabel) if label.text() == tp.LABEL]
        self.assertGreaterEqual(len(badges), 4)
        shown = " ".join(label.text() for label in card.findChildren(QLabel)).lower()
        for word in ("best", "preferred", "recommended", "most likely", "correct placement"):
            self.assertNotIn(word, shown, word)

    def test_rejected_points_are_shown_with_their_reasons(self):
        _window, _panel, card = self.ready()
        self.solid_chosen(card)
        real = tp.run_trials
        with mock.patch.object(tp, "run_trials", side_effect=lambda *a, **k: real(*a, scale=1600.0, **k)):
            self.assertTrue(card.run())
            self.finish(card)
        run = card.run_result
        rejected = [i for i, t in enumerate(run.trials) if not t.usable]
        self.assertTrue(rejected)
        card.trial_combo.setCurrentIndex(rejected[0])
        self.app.processEvents()
        trial = run.trials[rejected[0]]
        for row in cells(card.point_table):
            self.assertEqual(row[4:9], ["N/A"] * 5)
            self.assertIn(f"Placement rejected: {trial.rejected_because}", row[9])
        self.assertIsNone(card.matrix_table)

    def test_the_nearest_node_still_runs_on_the_same_plate_and_is_unchanged(self):
        _window, panel, card = self.ready()
        self.assertTrue(card.run())
        self.finish(card)
        run = card.run_result
        expected = tp.run_trials(*mp.trial_modes(panel.inputs, panel.analysis))
        self.assertEqual(run.mapping, tp.MAPPING_NEAREST)
        for got, want in zip(run.trials, expected.trials):
            self.assertEqual((got.name, got.usable, got.node_ids), (want.name, want.usable, want.node_ids))
            np.testing.assert_array_equal(got.mac if got.mac is not None else [], want.mac if want.mac is not None else [])
        self.assertEqual(dict(cells(card.info_table))["Mapping method"], "Nearest FE node")
        self.assertIsNone(card.point_table)
        self.solid_chosen(card)
        self.assertTrue(card.run())
        self.finish(card)
        self.assertTrue(te.is_solid(card.run_result))

    def test_a_trial_that_does_not_use_the_solid_faces_is_never_shown(self):
        _window, _panel, card = self.ready()
        self.solid_chosen(card)
        real = tp.run_trials
        with mock.patch.object(tp, "run_trials", side_effect=lambda fe, exp, cancel, **_k: real(fe, exp, cancel)):
            self.assertTrue(card.run())
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), mp.INP_NOT_USED)

    def test_the_solid_controls_do_not_make_the_page_scroll_sideways(self):
        window, _panel, card, _path = self.solid_ran()
        card.trial_combo.setCurrentIndex(6)
        for size in ((900, 680), (1366, 768)):
            window.resize(*size)
            self.app.processEvents()
            self.assertFalse(card.solid_limitation.isHidden())
            self.assertEqual(window.stack.currentWidget().horizontalScrollBar().maximum(), 0, size)


class SolidExportTests(_SolidFlow):
    def test_the_archive_is_the_solid_format_and_rebuilds_the_interpolated_values(self):
        _window, panel, card, path = self.solid_ran()
        run, target = card.run_result, self.inputs / "solid trials.zip"
        self.assertTrue(self.export(card, target))
        self.assertEqual(card.export_status.text(), f"Exported to {target}")
        with zipfile.ZipFile(target) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            readme = archive.read("README.txt").decode("utf-8-sig")
            points = list(csv.reader(io.StringIO(archive.read("point_mapping.csv").decode("utf-8-sig"))))
            weights = list(csv.reader(io.StringIO(archive.read("interpolation_weights.csv").decode("utf-8-sig"))))
            self.assertNotIn(path.read_bytes(), [archive.read(n) for n in archive.namelist()])
        self.assertEqual((manifest["schema"], manifest["label"]), (te.SCHEMA_SOLID, tp.LABEL))
        mapping = manifest["mapping"]
        self.assertEqual((mapping["element_kind"], mapping["solid_types"]), (te.ELEMENT_KIND_SOLID, {"C3D8I": 640}))
        self.assertEqual(mapping["abaqus_face_ids"], run.mapping_info["face_ids"])
        self.assertIn("incompatible-mode contribution", mapping["incompatible_modes_limitation"])
        self.assertIn("does not prove", mapping["topology_limitation"])
        inp = mapping["inp"]
        self.assertEqual((inp["sha256"], inp["name"], inp["path"], inp["verified_at_export"],
                          inp["acknowledged_topology_source"], inp["element_kind"]),
                         (base.sha(path), "plate solids.inp", str(path), True, True, te.ELEMENT_KIND_SOLID))
        for words in ("SOLID PLATE SURFACE INTERPOLATION", base.sha(path), "incompatible-mode", "does not prove"):
            self.assertIn(words, readme)
        self.assertEqual(len(points), 1 + 40 * 25)
        first = dict(zip(points[0], points[1]))
        self.assertEqual((first["assumed_fe_element_id"], first["assumed_abaqus_face"]),
                         (run.trials[0].element_ids[0], run.trials[0].element_faces[0]))
        fe, _experimental = mp.trial_modes(panel.inputs, panel.analysis)
        row_of = {str(node): k for k, node in enumerate(fe[0].node_ids)}
        values = np.column_stack([np.asarray(m.vectors)[:, 2] for m in fe])
        rebuilt: dict = {}
        for _status, placement, order, _point, element, face, node, weight in weights[1:]:
            key = (placement, int(order) - 1)
            rebuilt[key] = rebuilt.get(key, 0) + float(weight) * values[row_of[node]]
            trial = run.trial(placement)
            self.assertEqual((element, face), (trial.element_ids[key[1]], trial.element_faces[key[1]]))
        for trial in run.trials:
            sign = 1.0 if trial.face == "T" else -1.0
            got = np.array([sign * rebuilt[(trial.name, k)] for k in range(trial.points)])
            np.testing.assert_allclose(got, trial.fe_at, rtol=0, atol=1e-12, err_msg=trial.name)

    def test_an_inp_changed_after_the_run_is_not_exported_and_the_values_go(self):
        _window, _panel, card, path = self.solid_ran()
        path.write_text(SOLID_TEXT + "** later\n", encoding="utf-8")
        with mock.patch.object(te, "write_archive", side_effect=AssertionError("a changed INP is not exported")):
            self.export(card, self.inputs / "stale.zip")
        self.assertFalse((self.inputs / "stale.zip").exists())
        self.assertIsNone(card.run_result)
        self.assertEqual(card.status.text(), mp.INP_CHANGED)
        self.assertIsNone(card.inp_choice)

    def test_a_solid_result_with_an_inp_of_another_kind_is_not_exported(self):
        _window, panel, card, _path = self.solid_ran()
        from dataclasses import replace
        shell = replace(card.run_inp, kind=mp.KIND_SHELL)
        outcome = mp.export_trial(panel.inputs, panel.analysis, card.run_result, self.inputs / "kind.zip", 1,
                                  threading.Event(), inp=shell)
        self.assertEqual(outcome.error, mp.INP_MISSING_FOR_EXPORT)
        self.assertFalse((self.inputs / "kind.zip").exists())


class SeparationTests(r2._Project):
    """PREVIEW-01-MAC-TRIAL-SEPARATION-01: beside a comparison with mode pairs the exploratory card is closed until it is
    opened on purpose, so its label is not read as the status of the registered comparison."""

    SIZES = ((900, 680), (1366, 768), (1600, 900))

    def setUp(self):
        # the windows of earlier tests are freed here, in the GUI thread: a collection that starts inside a drawing
        # thread would destroy their widgets there
        gc.collect()
        super().setUp()
        self.addCleanup(gc.collect)

    def compared(self):
        window, panel = self.analysed()
        self.confirmed(panel)
        self.compare(panel)
        self.wait(panel)
        self.assertEqual(panel.analysis.status, am.CONFIRMED_COMPARISON)
        window.show_page(pw.MAC_PAGE)
        self.app.processEvents()
        return window, panel, window.mac_points.trial

    def labels(self, card) -> list:
        return [label for label in card.findChildren(QLabel) if label.text() == mp.TRIAL_LABEL]

    def registered(self, window, panel) -> dict:
        mac = window.mac_points
        return {"pairs": cells(panel.tables["pairs"]), "mac": cells(panel.tables["mac"]),
                "evidence": cells(mac.evidence_table), "coverage": cells(mac.coverage_table),
                "tabs": [panel.comparison_tabs.tabText(i) for i in range(panel.comparison_tabs.count())],
                "status": panel.analysis.status, "answers": mac.readiness_answers(),
                "result": panel.analysis.comparison_result, "view": panel.analysis.comparison}

    def test_beside_a_registered_comparison_the_card_is_closed_at_first(self):
        window, panel, card = self.compared()
        self.assertTrue(card.registered())
        self.assertFalse(card.is_open())
        self.assertTrue(card.toggle.isVisible())
        self.assertFalse(card.toggle.isChecked())
        self.assertEqual(card.toggle.text(), panel_module.TRIAL_SHOW)
        self.assertEqual(card.toggle.accessibleName(), panel_module.TRIAL_SHOW)
        self.assertTrue(card.separate.isVisible())
        for words in ("independent of the registered comparison", "does not establish a physical registration"):
            self.assertIn(words, card.separate.text())
            self.assertIn(words, card.toggle.toolTip())
        self.assertIn("starts no calculation", card.toggle.toolTip())
        self.assertTrue(self.labels(card))
        self.assertFalse(any(label.isVisible() for label in self.labels(card)))  # the label is not beside the pairs
        self.assertFalse(card.run_button.isVisible())
        self.assertTrue(panel.tables["pairs"].isVisible())
        self.assertTrue(window.mac_points.badge.isHidden())  # the registered comparison's own state: MAC is available

    def test_opening_and_closing_start_nothing_and_change_nothing_registered(self):
        window, panel, card = self.compared()
        before, token = self.registered(window, panel), card.token
        with mock.patch.object(mp, "run_trial", side_effect=AssertionError("opening starts no trial")), \
                mock.patch.object(tp, "run_trials", side_effect=AssertionError("opening starts no trial")):
            card.toggle.click()
            self.app.processEvents()
            self.assertTrue(card.is_open())
            self.assertEqual(card.toggle.text(), panel_module.TRIAL_HIDE)
            self.assertTrue(self.labels(card)[0].isVisible())  # the warning, whole and unchanged, when open
            self.assertEqual(self.labels(card)[0].text(), tp.LABEL)
            self.assertTrue(card.run_button.isVisible() and card.run_button.isEnabled())
            self.assertTrue(card.separate.isVisible())
            self.assertEqual((card.token, card._cancel, card.run_result, card.busy()), (token, None, None, False))
            opened = self.registered(window, panel)
            card.toggle.click()
            self.app.processEvents()
        self.assertFalse(card.is_open())
        self.assertFalse(card.run_button.isVisible())
        self.assertEqual(card.token, token)
        closed = self.registered(window, panel)
        for name, value in before.items():
            if name in ("result", "view"):
                self.assertIs(opened[name], value)
                self.assertIs(closed[name], value)
            else:
                self.assertEqual(opened[name], value, name)
                self.assertEqual(closed[name], value, name)

    def test_without_a_registered_comparison_the_card_is_as_it_was(self):
        window, panel = self.analysed()
        window.show_page(pw.MAC_PAGE)
        self.app.processEvents()
        card = window.mac_points.trial
        self.assertFalse(card.registered())
        self.assertTrue(card.is_open())
        self.assertFalse(card.toggle.isVisible())
        self.assertFalse(card.separate.isVisible())
        self.assertTrue(self.labels(card)[0].isVisible())
        self.assertTrue(card.run_button.isVisible() and card.run_button.isEnabled())
        self.assertIsNone(panel.analysis.comparison)

    def test_a_saved_comparison_is_closed_and_cannot_run_the_trial_when_opened(self):
        window, panel, _card = self.compared()
        stored = cells(panel.tables["pairs"])
        self.saved(panel)
        window, again = self.reopened()
        window.show_page(pw.MAC_PAGE)
        self.app.processEvents()
        card = window.mac_points.trial
        self.assertIsNotNone(again.snapshot)
        self.assertTrue(card.registered())
        self.assertFalse(card.is_open())
        with mock.patch.object(mp, "run_trial", side_effect=AssertionError("no trial on a saved result")), \
                mock.patch.object(tp, "run_trials", side_effect=AssertionError("no trial on a saved result")):
            card.toggle.click()
            self.app.processEvents()
            self.assertTrue(card.is_open())
            self.assertFalse(card.run_button.isEnabled())
            self.assertFalse(card.export_button.isEnabled())
            self.assertEqual(card.status.text(), mp.TRIAL_NEEDS_SOURCE)
            self.assertTrue(card.status.isVisible())
            card.run_button.click()
            self.assertFalse(card.run())
            self.assertFalse(card.export())
            self.app.processEvents()
        self.assertIsNone(card.run_result)
        self.assertFalse(card.busy())
        self.assertEqual(cells(again.tables["pairs"]), stored)

    def held(self, release):
        def work(_inputs, _analysis, token, _cancel):
            release.wait(30)
            return mp.TrialOutcome(token, cancelled=True)
        return work

    def finish(self, card):
        end = time.monotonic() + 60
        while card.busy() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.app.processEvents()
        self.assertFalse(card.busy())

    def test_a_new_analysis_stops_the_running_trial_and_resets_the_section(self):
        _window, panel, card = self.compared()
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(mp, "run_trial", side_effect=self.held(release)):
            card.toggle.click()
            self.assertTrue(card.run())
            self.app.processEvents()
            self.assertFalse(card.toggle.isEnabled())  # not closed over a running trial: Cancel stays in view
            self.assertTrue(card.cancel_button.isVisible() and card.cancel_button.isEnabled())
            token = card.token
            self.run_analysis(panel)  # another result, without a comparison
            self.assertIsNone(panel.analysis.comparison)
            self.assertIsNone(card._cancel)
            self.assertNotEqual(card.token, token)
            self.assertIsNone(card.run_result)
            self.assertFalse(card.toggle.isChecked())
            self.assertFalse(card.toggle.isVisible())
            self.assertTrue(card.is_open())  # no registered comparison: the card as it always was
            self.assertTrue(card.run_button.isEnabled())
            release.set()
            self.finish(card)
        self.assertIsNone(card.run_result)
        self.assertTrue(card.results.isHidden())

    def test_a_comparison_that_arrives_closes_the_section_and_the_same_result_keeps_it_as_set(self):
        window, panel = self.analysed()
        window.show_page(pw.MAC_PAGE)
        card = window.mac_points.trial
        self.assertTrue(card.is_open())
        self.confirmed(panel)
        self.compare(panel)
        self.wait(panel)
        self.assertTrue(card.registered())
        self.assertFalse(card.is_open())
        card.toggle.click()
        self.assertTrue(card.is_open())
        window.show_page(pw.REVIEW_PAGE)  # the same result: what the user opened stays open
        window.show_page(pw.MAC_PAGE)
        window.mac_points.rebuild()
        self.assertTrue(card.is_open())
        self.run_analysis(panel)
        self.assertFalse(card.toggle.isChecked())

    def test_a_trial_still_running_when_the_comparison_arrives_keeps_its_cancel_in_view(self):
        window, panel = self.analysed()
        self.confirmed(panel)
        window.show_page(pw.MAC_PAGE)
        card = window.mac_points.trial
        release = threading.Event()
        self.addCleanup(release.set)
        with mock.patch.object(mp, "run_trial", side_effect=self.held(release)):
            self.assertTrue(card.run())
            self.compare(panel)
            self.wait(panel)
            self.assertTrue(card.registered())
            self.assertIsNotNone(card._cancel)  # the same data: the trial goes on, and can still be cancelled
            self.assertTrue(card.is_open())
            self.assertTrue(card.cancel_button.isVisible() and card.cancel_button.isEnabled())
            card.cancel()
            self.assertTrue(card.toggle.isEnabled())
            release.set()
            self.finish(card)
        self.assertIsNone(card.run_result)

    def settle(self):
        for _ in range(8):
            self.app.processEvents()

    def test_the_section_adds_no_sideways_scroll_of_its_own_and_is_shorter_closed(self):
        window, _panel, card = self.compared()
        for size in self.SIZES:
            window.resize(*size)
            self.settle()
            area = window.stack.currentWidget()
            self.assertFalse(card.is_open())
            card.setVisible(False)  # the page without the card: the comparison's own tables set its width
            self.settle()
            sideways = area.horizontalScrollBar().maximum()
            card.setVisible(True)
            self.settle()
            self.assertEqual(area.horizontalScrollBar().maximum(), sideways, size)
            closed = area.verticalScrollBar().maximum()
            card.toggle.click()
            self.settle()
            self.assertEqual(area.horizontalScrollBar().maximum(), sideways, size)
            self.assertGreater(area.verticalScrollBar().maximum(), closed, size)
            card.toggle.click()
            self.settle()
            self.assertEqual(area.horizontalScrollBar().maximum(), sideways, size)
            self.assertEqual(area.verticalScrollBar().maximum(), closed, size)


if __name__ == "__main__":
    unittest.main()
