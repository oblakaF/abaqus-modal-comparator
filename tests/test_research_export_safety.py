"""AUDIT-FIX-01: the research exports never lose a file that is already there (audit findings D-01 and D-02).

Temporary synthetic files only. The panel tests need PySide6, run offscreen and show no window."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from new_gui import research_tuning_model as rm  # noqa: E402
from services import research_export_safety as safety  # noqa: E402
from services import research_frequency_tuning as rft  # noqa: E402

NEW = {"schema": "synthetic/1", "value": 1.5, "name": "\u03bd12"}
TEXT = "NEW SUMMARY \u03bd12\nline 2\n"


class _Case(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, True)

    def make(self, name: str, text: str) -> Path:
        path = self.folder / name
        path.write_text(text, encoding="utf-8")
        return path

    def content(self) -> dict:
        return {path.name: path.read_bytes() for path in self.folder.iterdir()}

    def refused(self, code: str, call, *args, **kwargs):
        before = self.content()
        with self.assertRaises(safety.ExportRefused) as caught:
            call(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual(self.content(), before)  # nothing changed, nothing left behind
        return str(caught.exception)

    def link(self, make, source: Path, name: str) -> Path:
        try:
            make(source, self.folder / name)
        except (OSError, NotImplementedError) as error:
            self.skipTest(f"links are not available here: {error}")
        return self.folder / name


class WriterTests(_Case):
    """Every writer of a JSON record with a text beside it; the documents themselves are stubbed."""

    def setUp(self):
        super().setUp()
        for module, name, value in ((rm.bae, "export_document", NEW), (rm, "beam_summary_text", TEXT),
                                    (rm.sip, "export_document", NEW), (rm, "isotropic_summary_text", TEXT),
                                    (rm, "nu_export_document", NEW), (rm, "nu_summary_text", TEXT),
                                    (rm.spe, "review_document", NEW), (rm, "shape_review_text", TEXT)):
            patch = mock.patch.object(module, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        self.writers = {"beam": lambda *a, **k: rm.write_beam({}, *a, **k),
                        "isotropic": lambda *a, **k: rm.write_isotropic({}, *a, **k),
                        "nu": lambda *a, **k: rm.write_nu({}, {}, *a, **k),
                        "review": lambda *a, **k: rm.write_shape_review({}, *a, **k)}

    def test_an_unrelated_text_beside_the_record_is_never_replaced_silently(self):
        for kind, write in self.writers.items():
            with self.subTest(kind):
                self.make(f"{kind}.txt", "MY NOTES")
                self.assertIn(f"{kind}.txt", self.refused(safety.EXISTS, write, self.folder / f"{kind}.json"))

    def test_an_existing_record_is_never_replaced_silently(self):
        for kind, write in self.writers.items():
            with self.subTest(kind):
                self.make(f"{kind}.json", "EARLIER")
                self.assertIn(f"{kind}.json", self.refused(safety.EXISTS, write, self.folder / f"{kind}.json"))

    def test_a_source_is_refused_even_when_its_replacement_is_agreed_to(self):
        points = self.make("points.txt", "SOURCE")
        for kind, write in self.writers.items():
            with self.subTest(kind):
                self.refused(safety.PROTECTED, write, self.folder / "points.json", protected=(points,), overwrite=(points,))

    def test_both_files_are_written_and_an_agreed_replacement_leaves_nothing_behind(self):
        for kind, write in self.writers.items():
            with self.subTest(kind):
                old = [self.make(f"{kind}.json", "EARLIER"), self.make(f"{kind}.txt", "EARLIER")]
                record, text = write(self.folder / f"{kind}.json", overwrite=old)
                self.assertEqual([record, text], old)
                document = json.loads(record.read_text(encoding="utf-8"))
                self.assertEqual(document["shape_review"] if kind == "review" else document, NEW)
                self.assertEqual(text.read_text(encoding="utf-8"), TEXT)
        self.assertEqual({path.suffix for path in self.folder.iterdir()}, {".json", ".txt"})

    def test_a_failed_second_file_puts_the_first_one_back(self):
        real = os.replace

        def failing(source, target):
            if str(target).endswith(".txt"):
                raise PermissionError("the text is open in another program")
            return real(source, target)

        for kind, write in self.writers.items():
            with self.subTest(kind):
                old = [self.make(f"{kind}.json", "EARLIER RECORD"), self.make(f"{kind}.txt", "EARLIER TEXT")]
                before = self.content()
                with mock.patch.object(safety.os, "replace", failing), self.assertRaises(PermissionError):
                    write(self.folder / f"{kind}.json", overwrite=old)
                self.assertEqual(self.content(), before)


class ServiceTests(_Case):
    def test_the_bytes_of_a_record_are_what_they_were_before(self):
        path = rft.write_export(NEW, self.folder / "new.json")
        earlier = self.folder / "earlier.json"
        earlier.write_text(json.dumps(NEW, indent=1, default=str, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(path.read_bytes(), earlier.read_bytes())
        self.assertEqual(rft.read_export(path), NEW)
        self.refused(safety.EXISTS, rft.write_export, NEW, path)

    def test_only_the_ending_of_the_kind_is_written(self):
        for name in ("model.inp", "modes.unv", "project.mcproj", "result.txt", "result", "result.json."):
            with self.subTest(name):
                path = self.make(name, "SOURCE")
                self.refused(safety.WRONG_NAME, safety.write_pair, NEW, TEXT, path, overwrite=(path,))
        self.refused(safety.WRONG_NAME, safety.write_json, NEW, str(self.folder / "model.inp") + ":x.json")
        self.refused(safety.WRONG_NAME, safety.write_text, TEXT, self.folder / "summary.json")

    def test_a_source_named_by_the_document_is_protected_without_the_caller(self):
        points = self.make("points.json", "SOURCE")
        document = {"facts": [{"document": {"path": str(points)}}]}
        self.assertEqual(safety.named_sources(document), (str(points),))
        self.refused(safety.PROTECTED, safety.write_json, document, points, overwrite=(points,))
        self.assertEqual(safety.named_sources({"second_path": {"x": 1}, "path": " ", "experimental_path": "a", "f": 1}), ("a",))

    def test_every_alias_of_a_source_is_found(self):
        source = self.make("source.json", "SOURCE")
        (self.folder / "sub").mkdir()
        spelled = self.folder / "sub" / ".." / "source.json"
        hard = self.link(lambda a, b: os.link(a, b), source, "hard.json")
        targets = [spelled, hard] + ([self.folder / "SOURCE.JSON"] if os.name == "nt" else [])
        for target in targets:
            with self.subTest(str(target)), self.assertRaises(safety.ExportRefused) as caught:
                safety.write_json(NEW, target, protected=(source,), overwrite=(target,))
            self.assertEqual(caught.exception.code, safety.PROTECTED)
        self.assertEqual(source.read_text(encoding="utf-8"), "SOURCE")

    def test_a_symbolic_link_to_a_source_is_found(self):
        source = self.make("model.inp", "SOURCE")
        link = self.link(lambda a, b: os.symlink(a, b), source, "linked.json")
        self.refused(safety.WRONG_NAME, safety.write_json, NEW, link, overwrite=(link,))
        data = self.make("data.json", "SOURCE")
        self.refused(safety.PROTECTED, safety.write_json, NEW,
                     self.link(lambda a, b: os.symlink(a, b), data, "data_link.json"), protected=(data,), overwrite=(data,))

    def test_the_two_files_of_an_export_cannot_be_one_file(self):
        record = self.make("r.json", "EARLIER")
        text = self.link(lambda a, b: os.link(a, b), record, "r.txt")
        self.refused(safety.COLLISION, safety.write_pair, NEW, TEXT, record, overwrite=(record, text))

    def test_replacing_a_hard_linked_file_leaves_its_other_name_alone(self):
        other = self.make("other.dat", "SOURCE")  # not known to the caller
        target = self.link(lambda a, b: os.link(a, b), other, "r.json")
        safety.write_json(NEW, target, overwrite=(target,))
        self.assertEqual(other.read_text(encoding="utf-8"), "SOURCE")

    def test_a_failed_write_changes_nothing(self):
        record, text = self.make("r.json", "EARLIER"), self.make("r.txt", "EARLIER TEXT")
        before = self.content()
        with mock.patch.object(safety.os, "fsync", side_effect=OSError("disk full")), self.assertRaisesRegex(OSError, "disk full"):
            safety.write_pair(NEW, TEXT, record, overwrite=(record, text))
        self.assertEqual(self.content(), before)
        with mock.patch.object(safety.shutil, "copy2", side_effect=OSError("disk full")), self.assertRaises(OSError):
            safety.write_pair(NEW, TEXT, record, overwrite=(record, text))
        self.assertEqual(self.content(), before)

    def test_a_failed_replacement_changes_nothing(self):
        record = self.make("r.json", "EARLIER")
        before = self.content()
        with mock.patch.object(safety.os, "replace", side_effect=PermissionError("in use")), self.assertRaises(PermissionError):
            safety.write_json(NEW, record, overwrite=(record,))
        self.assertEqual(self.content(), before)

    def test_a_failed_new_text_removes_the_new_record(self):
        real = safety._move_new

        def failing(temporary, target):
            if target.suffix == ".txt":
                raise OSError("disk full")
            real(temporary, target)

        with mock.patch.object(safety, "_move_new", failing), self.assertRaises(OSError):
            safety.write_pair(NEW, TEXT, self.folder / "r.json")
        self.assertEqual(self.content(), {})

    def test_an_impossible_restore_keeps_the_earlier_content_and_names_it(self):
        record, text = self.make("r.json", "EARLIER"), self.make("r.txt", "EARLIER TEXT")
        real, calls = os.replace, []

        def failing(source, target):
            calls.append(target)
            if len(calls) > 1:
                raise PermissionError("in use")
            return real(source, target)

        with mock.patch.object(safety.os, "replace", failing), self.assertRaises(OSError) as caught:
            safety.write_pair(NEW, TEXT, record, overwrite=(record, text))
        kept = [path for path in self.folder.glob("r.json.*.bak")]
        self.assertEqual([path.read_text(encoding="utf-8") for path in kept], ["EARLIER"])
        self.assertIn(kept[0].name, str(caught.exception))
        self.assertEqual(text.read_text(encoding="utf-8"), "EARLIER TEXT")

    def test_a_file_that_appears_during_the_write_is_not_replaced(self):
        target, real = self.folder / "r.json", safety._stage

        def slow(temporary, data):
            real(temporary, data)
            target.write_text("SOMEBODY ELSE", encoding="utf-8")

        with mock.patch.object(safety, "_stage", slow), self.assertRaises(FileExistsError):
            safety.write_json(NEW, target)
        self.assertEqual(self.content(), {"r.json": b"SOMEBODY ELSE"})

    def test_a_read_only_file_is_not_replaced(self):
        record = self.make("r.json", "EARLIER")
        record.chmod(0o444)
        self.addCleanup(record.chmod, 0o666)
        if os.access(record, os.W_OK):
            self.skipTest("this account may write read-only files")
        with self.assertRaises(PermissionError):
            safety.write_json(NEW, record, overwrite=(record,))
        self.assertEqual(self.content(), {"r.json": b"EARLIER"})


class AbaqusFilesTests(_Case):
    def test_the_candidate_files_are_written_all_or_none(self):
        documents = ({"stem": "a", "txt": "T\n", "csv": "C\r\n"}, {"stem": "b", "txt": "T\n", "csv": "C\r\n"})
        real = safety._move_new

        def failing(temporary, target):
            if target.name == "b_s.csv":
                raise OSError("disk full")
            real(temporary, target)

        with mock.patch.object(rm, "tuning_sources_changed", return_value=""), \
                mock.patch.object(rm, "abaqus_documents", return_value=documents):
            with mock.patch.object(safety, "_move_new", failing), self.assertRaisesRegex(OSError, "disk full"):
                rm.export_abaqus(None, None, self.folder, "s")
            self.assertEqual(self.content(), {})
            written = rm.export_abaqus(None, None, self.folder, "s")
            self.assertEqual([path.name for path in written], ["a_s.txt", "a_s.csv", "b_s.txt", "b_s.csv"])
            self.assertEqual((written[0].read_bytes(), written[1].read_bytes()), (b"T\n", b"C\r\n"))  # the bytes as before
            before = self.content()
            with self.assertRaises(rft.TuningRefused):
                rm.export_abaqus(None, None, self.folder, "s")
            self.assertEqual(self.content(), before)


try:
    from PySide6.QtWidgets import QApplication, QWidget
    from new_gui import research_tuning_panel as rtp
    from new_gui.theme import create_application
except ImportError:
    rtp = None


@unittest.skipIf(rtp is None, "PySide6 is not installed")
class PanelTests(_Case):
    """The export commands of the page, on synthetic results; no window is shown."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or create_application([])

    def setUp(self):
        super().setUp()
        self.asked, self.answer = [], False
        self.panel = rtp.ResearchTuningPanel(ask_confirm=self.confirm)
        self.addCleanup(self.panel.deleteLater)
        for module, name, value in ((rm.bae, "export_document", NEW), (rm, "beam_summary_text", TEXT),
                                    (rm, "summary_text", TEXT), (rft, "export_document", NEW)):
            patch = mock.patch.object(module, name, return_value=value)
            patch.start()
            self.addCleanup(patch.stop)
        self.panel.beam_block = {"synthetic": True}

    def confirm(self, _title, text):
        self.asked.append(text)
        return self.answer

    def fitted(self):
        self.panel.result = SimpleNamespace(status=rft.SUPPORTED)
        self.panel.sources = SimpleNamespace(
            inputs=SimpleNamespace(inp_path="", inp_sha256=""), dat_path=None, unv_path="", unv_sha256="", set_title="")

    def test_a_new_export_asks_nothing(self):
        self.assertTrue(self.panel.export_beam(str(self.folder / "beam")))  # the ending is added
        self.assertEqual(self.asked, [])
        self.assertEqual(set(self.content()), {"beam.json", "beam.txt"})

    def test_a_declined_replacement_keeps_every_file(self):
        self.make("beam.txt", "MY NOTES")
        before = self.content()
        self.assertFalse(self.panel.export_beam(str(self.folder / "beam.json")))
        self.assertIn("beam.txt", self.asked[0].splitlines()[0])  # the question itself names the file
        self.assertEqual(self.content(), before)
        self.assertEqual(self.panel._kept, {})  # still an unsaved result
        self.answer = True
        self.assertTrue(self.panel.export_beam(str(self.folder / "beam.json")))
        self.assertEqual((self.folder / "beam.txt").read_text(encoding="utf-8"), TEXT)

    def test_the_proposal_is_asked_about_and_reopens(self):
        self.fitted()
        path = self.make("proposal.json", "EARLIER")
        self.assertFalse(self.panel.export(str(path)))
        self.assertEqual(path.read_text(encoding="utf-8"), "EARLIER")
        self.answer = True
        self.assertTrue(self.panel.export(str(path)))
        self.assertEqual(rft.read_export(path), NEW)

    def test_the_summary_never_replaces_a_source_or_the_open_result(self):
        self.fitted()
        self.panel.block, self.answer = {"schema": "x"}, True
        points = self.make("points.txt", "SOURCE")
        self.panel.mapping = SimpleNamespace(source={"path": str(points)})
        self.assertFalse(self.panel.export_summary(str(points)))
        self.assertEqual((points.read_text(encoding="utf-8"), self.asked), ("SOURCE", []))  # refused, not asked
        saved = self.make("saved.json", "SAVED RESULT")
        self.panel.saved_path = str(saved)
        self.assertFalse(self.panel.export_summary(str(saved)))
        self.assertEqual(saved.read_text(encoding="utf-8"), "SAVED RESULT")
        self.assertTrue(self.panel.export_summary(str(self.folder / "summary.txt")))
        self.assertEqual((self.folder / "summary.txt").read_text(encoding="utf-8"), TEXT)

    def test_the_active_project_and_its_registration_are_protected(self):
        window = QWidget()  # never shown
        self.addCleanup(window.deleteLater)
        project, confirmation = self.make("study.mcproj", "PROJECT"), self.make("confirmation.json", "CONFIRMATION")
        window.analyze = SimpleNamespace(project_path=project, inputs=None, snapshot=None, confirmation_ref=None,
                                         registration_ref=SimpleNamespace(confirmation_path=str(confirmation), draft_path=""))
        self.panel.setParent(window)
        self.answer = True
        alias = self.link(lambda a, b: os.link(a, b), project, "alias.json")
        for target in (confirmation, alias, project):
            with self.subTest(target.name):
                before = self.content()
                self.assertFalse(self.panel.export_beam(str(target)))
                self.assertEqual(self.content(), before)
        self.assertEqual(self.asked, [])
        self.panel.setParent(None)


if __name__ == "__main__":
    unittest.main()
