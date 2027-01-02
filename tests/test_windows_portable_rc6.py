"""WINDOWS PORTABLE RC6: the portable build with the direct ODB import (PRIORITY-0) is made apart from RC1-RC5 (no
PyInstaller needed to run these tests).

- its name is AbaqusModalComparator_RC6; it never writes the RC1-RC5 desktop copies, and nothing that exists in its
  build folder or on the desktop is deleted or replaced (no --replace);
- the RC1-RC5 packaging is unchanged (SHA-256 of every file);
- the ODB extractor abaqus_scripts/extract_odb.py is copied beside the program, where the frozen abaqus_bridge
  resolves it (_internal\\abaqus_bridge.pyc -> parents[1]/abaqus_scripts/extract_odb.py), byte-identical to the
  repository's, opening the ODB readOnly=True; the extractor itself is not changed by RC6;
- the research checks of RC5 still hold from another folder, the package list and the ZIP rules are those of RC5.

WINDOWS-PREVIEW-01: the delivered folder and ZIP are named AbaqusModalComparator_Preview_0.1 (the RC6 specification stays
the internal build source, and an RC6 desktop copy is now an earlier, protected one). README_PORTABLE.txt names the
release first, describes the five pages of the window the program opens with the program's own words, sends the user
to no page of the earlier research window, and says what is blocked.

WINDOWS-PREVIEW-02-BUILD: the delivered name is AbaqusModalComparator_Preview_0.2 (a Preview 0.1 desktop copy is an
earlier, protected one). The README describes the three standalone research modes of Research Tuning, and the build
starts the finished program with ``--research-self-check``: the three modes run on synthetic inputs without a window.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging" / "portable_rc6"
sys.path.insert(0, str(ROOT / "src"))

# SHA-256 (LF) of every RC1-RC5 packaging file at 3d4e38b (the RC5 branch RC6 starts from)
UNCHANGED = dict(line.split()[::-1] for line in """
6fa841ee8fb260dcb7913402f9c9363897cd3a49edec123b0873c3a7a77b68c6 portable_rc1/AbaqusModalComparator_RC1.spec
678fcb21ee6baad666c678dda3dcc2d2a5b1028a10a275af75a5201c7c0950c6 portable_rc1/build_portable.py
22e45629fd671a2d3d71e1de65c5dbe23ac1964bf55fda8d420aee7ae4669792 portable_rc1/launch_new_gui.py
744d85c94bd61f92968088609ddb52cf8bdf541db7dc97270c16367eb562d7db portable_rc1/requirements-build.txt
0d7f6ae051bd05313ac67aa481cec4c016b31bd09a45d469677bb21cce669c0c portable_rc1/rthook_open_audit.py
b832b519692299a187e43116d9c5cd35ddaa4e8550d00fd2f446ad968af11d56 portable_rc2/AbaqusModalComparator_RC2.spec
09e0d219c85cd2c61b83cfb5a40c4a4876d977f578ba3868900a326d5ba45e06 portable_rc2/build_portable.py
b19ccbd30c00faf57df966cba8eeb211b87032be64288bfe31f1099f81862810 portable_rc2/launch_new_gui.py
2cd98f1a55916f130720782a379c39b88e0e681f58edaaf9e6bd6dc01251bdc5 portable_rc2/requirements-build.txt
2c1f70ed0aea33426a641026a00ab069368c49a94d432ea87341b51a86179ff0 portable_rc2/rthook_open_audit.py
88b68b36594dbe9d18941190c96b6ecfd27bca1c734e211dc114df8d9127c81d portable_rc3/AbaqusModalComparator_RC3.spec
99511fdecc93de41c59efa5764ce9eb111d1dcc91eace73f077e26d34352a195 portable_rc3/build_portable.py
063d9f97be9cc19c4fe14dd7a489607aaf9d0648357c2bc294a51db4aba02b7c portable_rc3/launch_new_gui.py
af07fc8af05f7576f85c2455d127d60e54e88e5f69ff57dcc5a7ac04f33d6efd portable_rc3/requirements-build.txt
93cbafcdce13ac7477eb3a38bfad9dbb327a6beacb87cae8e9bba10805b29a0a portable_rc3/rthook_open_audit.py
c6182b36c90a1aaa9f118469f5842ae8b5871f241f3e1aca5ec2990752c9dd5c portable_rc3_f1/AbaqusModalComparator_RC3_F1.spec
3217fe3d8a808280e0687bdf2cad1180461e22dba40804ab6cdff8837b794d7b portable_rc3_f1/build_portable.py
a3dd30426ec7d7ab2c698d0d44752e880ff3f23cb3943b37b450cc400450740e portable_rc3_f1/launch_new_gui.py
5a2f5df5bb44e5c34f70713dba7cfbde4ced9069c32d573af21f560a44f2b1aa portable_rc3_f1/requirements-build.txt
ba62e13e2927cfc32339665678af37d2ea54cf3314bfbfaadfd218119e1984b1 portable_rc3_f1/rthook_open_audit.py
3019e28c8d5061d7c83fe53835fd3ede18c383ed7fc6b5351ae4bbc04a7a1447 portable_rc3_f2/AbaqusModalComparator_RC3_F2.spec
babf41bc5a6679795630976c61838fd3ee309dbace05e6edc278e40d7434be79 portable_rc3_f2/build_portable.py
184747142b5f2f2b8dc5b034b9ea5d69fc473ddcfb4675a18d2aa70bf7ca938b portable_rc3_f2/launch_new_gui.py
e8dad62bc1935fbaf3ee070d5dce95ccf5c3effda5b5f9eeba943df67da9f2c3 portable_rc3_f2/requirements-build.txt
44015afdfc29c666cda9870498c73b46f7a668da4ff0bda7edab494c727b73e6 portable_rc3_f2/rthook_open_audit.py
e2019f94f0487133e0f3926af223038c77649ea6d97ee5e033671c1fcb7df725 portable_rc4/AbaqusModalComparator_RC4.spec
d07991d8737caa8ff5f55fd5545c5040fe0c47761d60da68343ac1f3094200d7 portable_rc4/build_portable.py
44a8c606368f4f36f98b52f071d4104daf09782374863db51468406e6261c63b portable_rc4/launch_new_gui.py
931827bf082423e72b37664daeef529215dd24eca3c1ac1493246e93a817ccaa portable_rc4/requirements-build.txt
35e4ae8eee35fc3137037ffdf0713974d676faa4f7a663e9cb7ab239c44d80cb portable_rc4/rthook_open_audit.py
76e0bcb3ee69d6a7497e6a53e57f368b7b969026b1ea2f666c34a59bc5960ee6 portable_rc4_f1/AbaqusModalComparator_RC4_F1.spec
a6840c8df473a791a67a8f58645e5484fb213f2bfa9d356a393a249aea8d3215 portable_rc4_f1/build_portable.py
975bf8c0487a362cc75067af01b7d8adb267dc6757f6f47421b69f06c6ca9ca0 portable_rc4_f1/launch_new_gui.py
e374f726c378572d598743023da17a9abc8cbfad0c63f738343a0285f2b3f77f portable_rc4_f1/requirements-build.txt
b19a9f65004fd054cde8c359bb3457d62a4edf6d66dc520050b8ea0ed97387e1 portable_rc4_f1/rthook_open_audit.py
f47e196d12fd07e7801369ebf557bc45d5a1a2153c97d4fa948c90e9a7661004 portable_rc5/AbaqusModalComparator_RC5.spec
67009d61d507a1e27f02e059f66e0bf2cda0815551be789bb113f8d372feef6a portable_rc5/build_portable.py
44783cfaaac3a775e805b0f4a1170984f19df4e6a295ec8304dab28c389d154e portable_rc5/launch_new_gui.py
eb7d665c5ad62a8a2f6a25d537a717365f8fca02a6f5639a3e0154e252f62a38 portable_rc5/requirements-build.txt
82c9718e1b8e57ab343fd3c1c4738bd0777f99a1c831cd83904cfc879a2fc27d portable_rc5/rthook_open_audit.py
""".split("\n") if line.strip())
# the extractor as pinned by the RC6 route: PRIORITY-0 changes nothing in it
EXTRACTOR_SHA256 = hashlib.sha256((ROOT / "abaqus_scripts" / "extract_odb.py").read_bytes()
                                  .replace(b"\r\n", b"\n")).hexdigest()


def _build_module():
    spec = importlib.util.spec_from_file_location("build_portable_rc6", PACKAGING / "build_portable.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PortableRc6PackagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = _build_module()

    def test_a_separate_build_that_never_writes_the_earlier_ones(self):
        self.assertEqual(self.build.NAME, "AbaqusModalComparator_RC6")
        spec = (PACKAGING / "AbaqusModalComparator_RC6.spec").read_text(encoding="utf-8")
        self.assertIn('name="AbaqusModalComparator_RC6"', spec)
        for module in ("services.odb_import_service", "abaqus_bridge", "ui_policy",
                       "services.single_plate_fe_response"):
            self.assertIn(f'"{module}"', spec)
        self.assertEqual(set(self.build.PROTECTED_DESKTOP), {
            f"AbaqusModalComparator_{name}{suffix}"
            for name in ("RC1", "RC2", "RC3", "RC3_F1", "RC3_F2", "RC4", "RC4_F1", "RC5", "RC6", "Preview_0.1")
            for suffix in ("", ".zip")})
        # the delivered name is its own: the internal RC6 name is an earlier desktop copy now, never written
        self.assertEqual((self.build.RELEASE, self.build.DELIVERED), ("Preview 0.2", "AbaqusModalComparator_Preview_0.2"))
        self.assertIn(self.build.NAME, self.build.PROTECTED_DESKTOP)
        self.assertNotIn(self.build.DELIVERED, self.build.PROTECTED_DESKTOP)

    def test_rc1_to_rc5_packaging_unchanged(self):
        packaging = ROOT / "packaging"
        earlier = sorted(p.relative_to(packaging).as_posix() for p in packaging.glob("portable_rc*/*")
                         if p.is_file() and p.parent.name != "portable_rc6" and p.suffix in {".py", ".spec", ".txt"})
        self.assertEqual(earlier, sorted(UNCHANGED))
        for relative, expected in UNCHANGED.items():
            data = (packaging / relative).read_bytes().replace(b"\r\n", b"\n")
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected, relative)

    def test_nothing_existing_is_deleted_or_replaced(self):
        with tempfile.TemporaryDirectory(prefix="RC6 existing ") as folder:
            folder = Path(folder)
            earlier = folder / "dist" / "AbaqusModalComparator_RC6" / "BUILD_INFO.json"
            earlier.parent.mkdir(parents=True)
            earlier.write_text("{}", encoding="utf-8")
            with self.assertRaises(SystemExit):
                self.build.refuse_existing(folder)
            with self.assertRaises(SystemExit):
                self.build.main(["--out", str(folder)])
            self.assertEqual(earlier.read_text(encoding="utf-8"), "{}")
            desktop = folder / "desktop"
            desktop.mkdir()
            (desktop / "AbaqusModalComparator_RC6.zip").write_bytes(b"earlier RC6")  # not this build's: left alone
            self.assertEqual([t.name for t in self.build.desktop_targets(desktop)],
                             ["AbaqusModalComparator_Preview_0.2", "AbaqusModalComparator_Preview_0.2.zip",
                              "AbaqusModalComparator_Preview_0.2.zip.sha256"])
            (desktop / "AbaqusModalComparator_Preview_0.1.zip").write_bytes(b"earlier preview 0.1")  # left alone too
            self.assertEqual(len(self.build.desktop_targets(desktop)), 3)
            (desktop / "AbaqusModalComparator_Preview_0.2.zip").write_bytes(b"earlier preview")
            with self.assertRaises(SystemExit):
                self.build.desktop_targets(desktop)
            self.assertEqual((desktop / "AbaqusModalComparator_RC6.zip").read_bytes(), b"earlier RC6")
            self.assertEqual((desktop / "AbaqusModalComparator_Preview_0.1.zip").read_bytes(), b"earlier preview 0.1")
            self.assertEqual((desktop / "AbaqusModalComparator_Preview_0.2.zip").read_bytes(), b"earlier preview")
            # the built folder takes its delivered name only where nothing has it
            built, delivered = folder / "built" / self.build.NAME, folder / "built" / self.build.DELIVERED
            built.mkdir(parents=True)
            (built / "AbaqusModalComparator.exe").write_bytes(b"exe")
            self.build.deliver(built, delivered)
            self.assertEqual(((delivered / "AbaqusModalComparator.exe").read_bytes(), built.exists()), (b"exe", False))
            built.mkdir()
            with self.assertRaises(SystemExit):
                self.build.deliver(built, delivered)
            self.assertEqual((delivered / "AbaqusModalComparator.exe").read_bytes(), b"exe")
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):  # there is no --replace
            self.build.main(["--out", "unused", "--replace"])

    def test_the_readme_describes_the_window_the_program_opens(self):
        """WINDOWS-PREVIEW-01: the names are the program's own, read from the modules that show them."""
        from new_gui import analyze_panel, mac_points_model, materials_study_model as sm, materials_study_panel
        from new_gui import production_window as pw

        text = self.build.readme("0" * 40, "some-branch", "2026-01-01T00:00:00Z")
        lines = text.splitlines()
        self.assertEqual(lines[0], "Abaqus\u2013Simcenter Modal Comparator \u2014 Preview 0.2")
        self.assertGreaterEqual(text.count("Preview 0.2"), 3)
        self.assertNotIn("Preview 0.1", text)
        self.assertNotIn("{", text)  # every field is filled
        self.assertEqual(pw.PAGES, ("Analyze", "Review", "MAC / Points", "Material Estimation"))
        self.assertIn("four pages: " + ", ".join(pw.PAGES) + ".", text)
        headings = [line for line in lines if line[:1].isdigit()]
        for page in pw.PAGES:  # each page has its own numbered part
            self.assertTrue(any(page.upper() in heading for heading in headings), page)
        for shown in (analyze_panel.OPEN_PROJECT, analyze_panel.SAVE_PROJECT, analyze_panel.SAVE_PROJECT_AS,
                      analyze_panel.CLOSE_PROJECT, analyze_panel.SET_UP_REGISTRATION, mac_points_model.TRIAL_RUN,
                      mac_points_model.TRIAL_EXPORT, materials_study_panel.SYNTHETIC_CHOICE,
                      materials_study_panel.REAL_CHOICE, *sm.METHOD_NAMES.values(), *materials_study_panel.TAB_TITLES,
                      "FE / Experiment", "Run calculation", "Export report...", "Choose file...", "Start Abaqus Python?",
                      "MAC NOT AVAILABLE", "REGISTRATION_REQUIRED", "SAVED SNAPSHOT", self.build.EXE):
            self.assertIn(shown, text, shown)
        self.assertIn(sm.RUN_BLOCKED, text)  # "Real-data inverse execution: BLOCKED"
        for statement in ("Production Auto-ID: BLOCKED", "M8 GATE NOT_MET", "D-077 NO_GLOBAL_PARAMETER_VALUE",
                          "does NOT identify material properties", "never a verified MAC",
                          "EXPLORATORY MAC - UNCONFIRMED GEOMETRIC MAPPING", "NOT_A_RELEASE_VALUE"):
            self.assertIn(statement, text, statement)
        # each method with what it needs
        ritz = next(line for line in lines if line.strip().startswith("- " + sm.METHOD_NAMES[sm.RITZ]))
        stage = next(line for line in lines if line.strip().startswith("- " + sm.METHOD_NAMES[sm.STAGE_A]))
        self.assertIn("length a, width b and mass", ritz)
        self.assertIn("matrix package", stage)
        # no page, command or route of the earlier research window, and no RC6 name as the release
        # WINDOWS-PREVIEW-01-REFRESH: "Research Results" is now the Help command of this window (its own test below)
        for obsolete in ("Workspace", "Plate Study", "Extract modal results", "Physical Readiness",
                         "FE Response", "Research Workbench", "Choose a known new experimental source", "Use this package",
                         "manifest.json", "new interface (", "RC5"):
            self.assertNotIn(obsolete, text, obsolete)
        self.assertEqual(text.count("RC6"), 1)  # only as the internal build source, in the last line
        self.assertIn("Internal build source: AbaqusModalComparator_RC6.", lines[-1])
        text.encode("utf-8-sig")
        self.assertLessEqual(max(len(line) for line in lines), 120)

    def test_the_readme_describes_both_reports_the_snapshot_rule_and_the_observed_memory(self):
        """PREVIEW-01-COMPACT-REBUILD-02: the words are the program's own; the memory figure is one observation."""
        from new_gui import analyze_model as am, analyze_panel, comparison_model as cm, report_export as rx
        from new_gui import review_panel as rp

        text = self.build.readme("0" * 40, "some-branch", "2026-01-01T00:00:00Z")
        flat = " ".join(text.split())
        review = flat[flat.index("2. REVIEW"):flat.index("3. MAC / POINTS")]
        self.assertIn(rp.EXPORT_REPORT, review)
        frequency = review[review.index("- Frequency-only"):review.index("- Registered comparison")]
        registered = review[review.index("- Registered comparison"):]
        self.assertIn(am.REGISTRATION_REQUIRED, frequency)
        self.assertIn("PDF and Excel", frequency)
        self.assertIn("no MAC and no mode pairs", frequency)
        self.assertNotIn("JSON", frequency)
        for word in ("PDF, Excel and a JSON record", "mode pairs", "signed frequency errors", "MAC",
                     "archived verified registration", "user-confirmed", "verdict of every measured record",
                     cm.GROUP_VERDICT, cm.AMBIGUOUS_VERDICT, "a high MAC alone is not proof"):
            self.assertIn(word, registered, word)
        self.assertIn("A high MAC is not proof", rx.IDENTITY_NOT_CLAIMED)  # what the report's first page says
        self.assertIn("the page says why beside the button", review)
        saved = flat[flat.index("4. SAVE AND REOPEN"):flat.index("5. METHOD VALIDATION")]
        self.assertIn("A SAVED SNAPSHOT cannot be exported as a report", saved)
        self.assertIn(analyze_panel.CHECK_SOURCES, saved)
        self.assertIn("then Analyze again, and export the fresh result", saved)
        self.assertIn("Check source files", am.REPORT_SNAPSHOT)
        memory = flat[flat.index("MEMORY "):flat.index("WHAT IS BLOCKED")]
        self.assertIn("up to approximately 8.6 GB", memory)
        self.assertIn("one large sandwich-panel example", memory)
        self.assertIn("it is not a maximum, and not a minimum system requirement", memory)
        for claim in ("requires", "at least", "minimum of", "recommended"):
            self.assertNotIn(claim, memory.lower(), claim)
        tuning = flat[flat.index("6. MATERIAL ESTIMATION"):flat.index("MEMORY ")]
        self.assertIn("flat plate in the global XY plane", tuning)
        self.assertIn("is refused", tuning)
        self.assertLessEqual(max(len(line) for line in text.splitlines()), 120)
        # the compact exclusions and the blocked statements are as they were
        self.assertEqual(self.build.EXCLUDED_MODULES, ("PySide6.QtNetwork", "PIL._avif"))
        for statement in ("Real-data inverse execution: BLOCKED", "Production Auto-ID: BLOCKED", "M8 GATE NOT_MET"):
            self.assertIn(statement, text)

    def test_only_what_the_program_never_loads_is_left_out(self):
        """WINDOWS-PREVIEW-01-COMPACT."""
        build = self.build
        for shipped in ("PySide6\\Qt6Core.dll", "PySide6\\Qt6Gui.dll", "PySide6\\Qt6Widgets.dll", "PySide6\\Qt6Svg.dll",
                        "PySide6\\plugins\\platforms\\qwindows.dll", "PySide6\\plugins\\imageformats\\qjpeg.dll",
                        "PySide6\\plugins\\styles\\qmodernwindowsstyle.dll", "libcrypto-3.dll", "libssl-3.dll",
                        "PIL\\_imaging.cp314-win_amd64.pyd", "PIL\\_webp.cp314-win_amd64.pyd",
                        "matplotlib\\mpl-data\\fonts\\ttf\\DejaVuSans.ttf", "matplotlib\\mpl-data\\matplotlibrc",
                        "numpy.libs\\libscipy_openblas64_-b788.dll", "scipy.libs\\libscipy_openblas-197e.dll",
                        "scipy\\optimize\\_highspy\\_core.cp314-win_amd64.pyd", "scipy\\stats\\_stats.cp314-win_amd64.pyd",
                        "python314.dll", "base_library.zip", "pyside6/translations.txt"):
            self.assertEqual(build.left_out(shipped), "", shipped)
        for dropped in ("PySide6\\opengl32sw.dll", "PySide6\\translations\\qtbase_de.qm", "PySide6\\Qt6Network.dll",
                        "PySide6\\QtNetwork.pyd", "PySide6\\plugins\\tls\\qopensslbackend.dll",
                        "PySide6\\plugins\\networkinformation\\qnetworklistmanager.dll", "libcrypto-3-x64.dll",
                        "libssl-3-x64.dll", "PIL\\_avif.cp314-win_amd64.pyd", "PIL/_avif.cp311-win_amd64.pyd",
                        "matplotlib\\mpl-data\\sample_data\\grace_hopper.jpg"):
            self.assertTrue(build.left_out(dropped), dropped)
        self.assertEqual(build.EXCLUDED_MODULES, ("PySide6.QtNetwork", "PIL._avif"))
        self.assertEqual(build.ZIP_LEVEL, 9)
        # the program itself never asks for what is left out
        sources = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in (ROOT / "src").rglob("*.py"))
        for unused in ("QtNetwork", "QNetwork", "QTranslator", "QtOpenGL", "QOpenGL", "avif", "get_sample_data", "import ssl"):
            self.assertNotIn(unused, sources, unused)
        # the specification applies this list and no other
        spec = (PACKAGING / "AbaqusModalComparator_RC6.spec").read_text(encoding="utf-8")
        self.assertIn("*_build.EXCLUDED_MODULES]", spec)
        self.assertIn("a.binaries = [entry for entry in a.binaries if not _build.left_out(entry[0])]", spec)
        self.assertIn("a.datas = [entry for entry in a.datas if not _build.left_out(entry[0])]", spec)
        for unsafe in ("upx=True", "strip=True"):
            self.assertNotIn(unsafe, spec)
        # the finished folder: nothing left out is in it, and nothing needed is missing
        with tempfile.TemporaryDirectory(prefix="RC6 compact ") as folder:
            internal = Path(folder) / "_internal"
            for pattern in build.REQUIRED:
                target = internal / pattern.replace("*", "x")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(b"x")
            checked = build.check_compact(Path(folder))
            self.assertEqual((len(checked["left_out"]), checked["required_present"]), (len(build.LEFT_OUT), len(build.REQUIRED)))
            (internal / "PySide6" / "opengl32sw.dll").write_bytes(b"x")
            with self.assertRaises(SystemExit):
                build.check_compact(Path(folder))
            (internal / "PySide6" / "opengl32sw.dll").unlink()
            (internal / "PySide6" / "plugins" / "platforms" / "qwindows.dll").unlink()
            with self.assertRaises(SystemExit):
                build.check_compact(Path(folder))

    def test_the_extractor_is_packaged_where_the_frozen_bridge_resolves_it(self):
        with tempfile.TemporaryDirectory(prefix="RC6 extractor ") as folder:
            folder = Path(folder)
            with self.assertRaises(SystemExit):  # not there yet
                self.build.check_extractor(folder)
            copied = self.build.copy_extractor(folder)
            self.assertEqual(copied["path"], "abaqus_scripts/extract_odb.py")
            packaged = folder / "abaqus_scripts" / "extract_odb.py"
            self.assertTrue(packaged.is_file())
            self.assertEqual(packaged.read_bytes(), (ROOT / "abaqus_scripts" / "extract_odb.py").read_bytes())
            checked = self.build.check_extractor(folder)
            self.assertEqual(Path(checked["resolved_by_bridge"]), packaged.resolve())
            self.assertTrue(checked["read_only"])
            # the same path the service names in the source tree: parents[1] of abaqus_bridge + abaqus_scripts
            import abaqus_bridge
            from services import odb_import_service as svc
            self.assertEqual(svc.extractor_script_path(),
                             Path(abaqus_bridge.__file__).resolve().parents[1] / "abaqus_scripts" / "extract_odb.py")
            self.assertTrue(svc.extractor_script_path().is_file())
            # RC6 does not change the extractor
            self.assertEqual(hashlib.sha256(packaged.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
                             EXTRACTOR_SHA256)
            self.assertIn("readOnly=True", packaged.read_text(encoding="utf-8"))
            packaged.write_text("changed", encoding="utf-8")
            with self.assertRaises(SystemExit):
                self.build.check_extractor(folder)
            self.assertEqual(self.build.forbidden_files(folder), [])  # a .py beside the program is allowed

    def test_the_results_and_the_demonstration_run_from_another_folder(self):
        with tempfile.TemporaryDirectory(prefix="RC6 other folder ") as folder:
            self.build.copy_documents(Path(folder))
            self.assertEqual(self.build.forbidden_files(Path(folder)), [])
            result = self.build.check_research(Path(folder))
        self.assertEqual(result["matching_rows"], {"PLATE": 11, "SP-13": 12, "SP-10": 12})
        fe = result["fe_response"]
        self.assertEqual((fe["status"], fe["terms"], fe["fe7_f0_hz"]), ("ARCHIVED_FE_RESULT", 13, 19.07217))

    # ---- WINDOWS-PREVIEW-01-REFRESH
    def test_the_readme_describes_help_research_results(self):
        from new_gui import production_window as pw, research_results_model as rm, research_results_panel as rp
        from services import research_results_reader as rr

        text = self.build.readme("0" * 40, "some-branch", "2026-01-01T00:00:00Z")
        lines = text.splitlines()
        self.assertEqual(pw.RESEARCH_ACTION, "Research Results...")
        self.assertIn("The Help menu has About and Research Results... (part 7).", text)
        start = lines.index("7. RESEARCH RESULTS - Help > Research Results...")
        part = "\n".join(lines[start:lines.index("MEMORY")])
        for title in rm.PLATE_MODEL_TITLES.values():  # the four models by the names of their buttons
            self.assertIn(title, part, title)
        self.assertEqual(len(rm.PLATE_MODEL_TITLES), 4)
        for words in ("separate read-only window", "opens only from the Help menu", "not one of the\n  four pages",
                      "11 measured records", "11 x 14 research MAC matrix", "independent of the files chosen on Analyze",
                      "NOT VERIFIED", "Nothing is calculated", "Abaqus is never started", "HISTORICAL",
                      "superseded scan geometry", "not current results", "no row is a\n  confirmed mode pair",
                      "missing or changed", *rr.PLATE_COMPARISON_LABELS[:3]):
            self.assertIn(words, part, words)
        self.assertIn("RESEARCH ONLY", rp.DIALOG_TITLE)  # the window the part describes is the labelled one
        # the four pages are still the window's navigation; the dialog is no sixth page and no earlier research page
        self.assertIn("four pages: " + ", ".join(pw.PAGES) + ".", text)
        self.assertEqual([line[:2] for line in lines if line[:1].isdigit()], ["1.", "2.", "3.", "4.", "5.", "6.", "7."])
        self.assertEqual(text.count("Research Results"), 2)  # the Help menu line and the part's heading
        self.assertLessEqual(max(len(line) for line in lines), 120)

    def test_the_plate_comparison_snapshot_is_verified_in_the_portable_folder(self):
        from services import research_results_reader as rr

        relative, recorded = rr.PLATE_COMPARISON_FILE
        self.assertIn(relative, self.build.tracked_documents())  # shipped with the other reference files
        with tempfile.TemporaryDirectory(prefix="RC6 snapshot ") as folder:
            root = Path(folder)
            self.build.copy_documents(root)
            packaged = root.joinpath(*relative.split("/"))
            self.assertEqual(hashlib.sha256(packaged.read_bytes().replace(b"\r\n", b"\n")).hexdigest(), recorded)
            result = self.build.check_plate_comparison(root)
            self.assertEqual(result["sha256"], recorded)
            self.assertEqual(result["recorded_sha256"], recorded)
            self.assertEqual(result["models"], list(rr.PLATE_MODELS))
            self.assertEqual((len(result["models"]), result["records_per_model"], result["matrix"]), (4, 11, "11 x 14"))
            self.assertEqual(result["labels"][:3], ["RESEARCH_ONLY", "PHYSICAL_REGISTRATION_NOT_VERIFIED",
                                                    "NOT_A_MATERIAL_PROPERTY"])
            self.assertEqual(self.build.check_research(root)["plate_comparison"], result)  # part of the build's checks
            self.assertEqual(self.build.forbidden_files(root), [])  # it is a reference file, not a measurement
            original = packaged.read_bytes()
            for name, damaged in (("changed", original.replace(b'"FAIL"', b'"PASS"')), ("truncated", original[:2000]),
                                  ("empty", b"")):
                with self.subTest(case=name):
                    packaged.write_bytes(damaged)
                    with self.assertRaises(SystemExit) as refused:
                        self.build.check_plate_comparison(root)
                    self.assertIn("refused: the plate comparison snapshot", str(refused.exception))
                    with self.assertRaises(SystemExit):
                        self.build.check_research(root)  # the build stops; no package is written after it
            packaged.unlink()
            with self.assertRaises(SystemExit) as refused:
                self.build.check_plate_comparison(root)
            self.assertIn("is not in the build", str(refused.exception))

    def test_the_packaged_program_holds_the_research_dialog_and_its_reader(self):
        """The frozen program takes every new_gui module and the reader by name; the snapshot is beside the program."""
        spec = (PACKAGING / "AbaqusModalComparator_RC6.spec").read_text(encoding="utf-8")
        self.assertIn('collect_submodules("new_gui")', spec)
        self.assertIn('"services.research_results_reader"', spec)
        self.assertTrue((ROOT / "src" / "new_gui" / "research_results_panel.py").is_file())
        from services import research_results_reader as rr

        # a frozen module's __file__ is _internal\services\<module>.pyc: parents[2] is the portable folder, where docs lie
        frozen = Path("X:/portable/_internal/services/research_results_reader.pyc")
        self.assertEqual(frozen.parents[2] / rr.PLATE_COMPARISON_FILE[0],
                         Path("X:/portable") / "docs/research/plate_only/plate_comparison_261027.json")
        self.assertEqual(rr.REPO, Path(rr.__file__).resolve().parents[2])

    # ---- WINDOWS-PREVIEW-01-SOLID-WORKER-FIX
    def _launcher(self):
        spec = importlib.util.spec_from_file_location("launch_new_gui_rc6", PACKAGING / "launch_new_gui.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # __name__ is not "__main__": nothing starts
        return module

    def test_the_entry_script_asks_the_worker_question_before_any_interface_module(self):
        import subprocess

        from services import solid_forward_runner as sfr

        text = (PACKAGING / "launch_new_gui.py").read_text(encoding="utf-8")
        self.assertLess(text.index("frozen_worker_dispatch(sys.argv[1:])"), text.index("from new_gui.__main__ import"))
        self.assertNotIn("PySide6", text)
        launcher = self._launcher()
        interface = mock.Mock(return_value=0)
        with mock.patch("new_gui.__main__.main", interface):
            for arguments, code in ((["-m", "services.solid_forward_runner", "--child"], sfr.EXIT_MALFORMED_INVOCATION),
                                    ([sfr.WORKER_OPTION, "extra"], sfr.EXIT_MALFORMED_INVOCATION)):
                with mock.patch.object(sys, "argv", ["AbaqusModalComparator.exe", *arguments]):
                    self.assertEqual(launcher.main(), code)
            with mock.patch.object(sys, "argv", ["AbaqusModalComparator.exe", sfr.WORKER_OPTION]), \
                    mock.patch.object(sfr, "_inherited_pipes", return_value=(mock.Mock(), mock.Mock())), \
                    mock.patch.object(sfr, "_child_main", return_value=3) as worker:
                self.assertEqual(launcher.main(), 3)  # the worker's own exit code
            worker.assert_called_once()
            interface.assert_not_called()  # a worker invocation, well formed or not, never opens the interface
            for arguments in ([], ["--research"]):
                with mock.patch.object(sys, "argv", ["AbaqusModalComparator.exe", *arguments]):
                    self.assertEqual(launcher.main(), 0)
            self.assertEqual(interface.call_count, 2)  # the normal start is as before
        # in a fresh process: a refused worker invocation ends without importing the interface or Qt at all
        probe = ("import importlib.util, sys\n"
                 f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
                 f"spec = importlib.util.spec_from_file_location('launcher', {str(PACKAGING / 'launch_new_gui.py')!r})\n"
                 "module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)\n"
                 "sys.argv = ['AbaqusModalComparator.exe', '-m', 'services.solid_forward_runner', '--child']\n"
                 "code = module.main()\n"
                 "loaded = [m for m in sys.modules if m.split('.')[0] in ('PySide6', 'shiboken6', 'new_gui', 'matplotlib')]\n"
                 "print(code, loaded)\n")
        done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.stdout.strip(), f"{sfr.EXIT_MALFORMED_INVOCATION} []", done.stderr)

    def test_the_packaged_program_holds_the_solid_worker_and_the_build_starts_it(self):
        from services import solid_forward_runner as sfr

        spec = (PACKAGING / "AbaqusModalComparator_RC6.spec").read_text(encoding="utf-8")
        self.assertIn("*_build.SOLID_WORKER_MODULES,", spec)
        self.assertIn("console=False", spec)  # still a windowed program: the worker opens its pipes itself
        self.assertIn("services.solid_forward_runner", self.build.SOLID_WORKER_MODULES)
        for module in self.build.SOLID_WORKER_MODULES:
            self.assertTrue((ROOT / "src").joinpath(*module.split(".")).with_suffix(".py").is_file(), module)
        source = (PACKAGING / "build_portable.py").read_text(encoding="utf-8")
        self.assertLess(source.index('research["solid_worker"] = check_solid_worker(folder)'),
                        source.index("write_package_list(folder)\n    verified"))  # before the package is listed
        with tempfile.TemporaryDirectory(prefix="RC6 worker ") as folder:
            folder = Path(folder)
            stand_in = folder / "stand_in.py"
            body = ("import sys, time\n"
                    f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
                    "sys.stdin = sys.stdout = sys.stderr = None\n"
                    "from services.solid_forward_runner import frozen_worker_dispatch\n"
                    "code = frozen_worker_dispatch(sys.argv[1:])\n"
                    "{window}"
                    "raise SystemExit(code)\n")
            # a program that ignores the worker arguments and opens its window (the defect): the build stops
            stand_in.write_text(body.format(window="code = None\ntime.sleep(60)\n"), encoding="utf-8")
            with mock.patch.object(self.build, "SOLID_WORKER_SECONDS", 3.0), self.assertRaises(SystemExit) as refused:
                self.build.check_solid_worker(folder, [sys.executable, str(stand_in)])
            self.assertIn("must never open the interface", str(refused.exception))
            # a program that answers a refused invocation with another exit code: the build stops
            stand_in.write_text(body.format(window="code = 0\n"), encoding="utf-8")
            with self.assertRaises(SystemExit) as refused:
                self.build.check_solid_worker(folder, [sys.executable, str(stand_in)])
            self.assertIn("source command", str(refused.exception))
            if sys.platform == "win32":  # the inherited pipes are Win32; the Windows build is where the check runs
                stand_in.write_text(body.format(window=""), encoding="utf-8")
                checked = self.build.check_solid_worker(folder, [sys.executable, str(stand_in)])
                self.assertEqual((checked["worker_argument"], checked["calculations"], checked["interface_opened"]),
                                 (sfr.WORKER_OPTION, 0, False))
                self.assertEqual((checked["source_command_exit_code"], checked["no_pipes_exit_code"]),
                                 (sfr.EXIT_MALFORMED_INVOCATION, sfr.EXIT_NO_PIPES))
                self.assertEqual(sorted(p.name for p in folder.iterdir()), ["stand_in.py"])  # nothing was written

    def test_the_readme_describes_the_three_standalone_research_modes(self):
        """WINDOWS-PREVIEW-02-BUILD: with the words the page itself shows."""
        from new_gui import research_tuning_model as rm

        text = self.build.readme("0" * 40, "some-branch", "2026-01-01T00:00:00Z")
        part = text[text.index("6. MATERIAL ESTIMATION"):text.index("7. RESEARCH RESULTS")]
        for shown in ("SAMPLE TYPE", "- Orthotropic plate:", "- Isotropic plate:", "- Cantilever beam:",
                      rm.SHAPE_REVIEW_BUTTON, rm.TRACK_CHECK, "NU_NOT_RESOLVED", "FIT / HOLDOUT / EXCLUDED",
                      "need no Abaqus, INP or ODB", "no material value is entered or assumed",
                      "a MAC is a\n  diagnostic and not a mode identity", "no result of this page is a material property"):
            self.assertIn(shown, part, shown)
        for name, title in (("Orthotropic plate", rm.STANDALONE_TITLE), ("Isotropic plate", rm.ISO_CARD_TITLE),
                            ("Cantilever beam", rm.BEAM_TITLE)):  # the sample types the page offers, and their cards
            self.assertIn(name, dict(rm.WORKFLOW_CHOICES).values())
            self.assertIn(name, title)
        for claim in ("verified", "identified material", "accepted"):
            self.assertNotIn(claim, part.lower().replace("not a material property", ""))

    def test_the_packaged_program_holds_the_three_research_modes(self):
        spec = (PACKAGING / "AbaqusModalComparator_RC6.spec").read_text(encoding="utf-8")
        self.assertIn("*_build.RESEARCH_MODE_MODULES]", spec)
        for module in ("services.standalone_plate_estimation", "services.standalone_isotropic_plate",
                       "services.beam_analytical_estimation"):
            self.assertIn(module, self.build.RESEARCH_MODE_MODULES)
        for module in self.build.RESEARCH_MODE_MODULES:
            self.assertTrue((ROOT / "src").joinpath(*module.split(".")).with_suffix(".py").is_file(), module)
        source = (PACKAGING / "build_portable.py").read_text(encoding="utf-8")
        self.assertLess(source.index('research["research_modes"] = check_research_modes(folder, out / "self_check")'),
                        source.index("write_package_list(folder)\n    verified"))  # before the package is listed
        launcher = self._launcher()
        self.assertEqual((launcher.SELF_CHECK_OPTION, launcher.SELF_CHECK_INPUTS, launcher.SELF_CHECK_RESULT),
                         (self.build.SELF_CHECK_OPTION, self.build.SELF_CHECK_INPUTS, self.build.SELF_CHECK_RESULT))
        text = (PACKAGING / "launch_new_gui.py").read_text(encoding="utf-8")
        self.assertLess(text.index("frozen_worker_dispatch(sys.argv[1:])"), text.index("if SELF_CHECK_OPTION in sys.argv[1:]"))
        self.assertLess(text.index("if SELF_CHECK_OPTION in sys.argv[1:]"), text.index("from new_gui.__main__ import"))
        interface = mock.Mock(return_value=0)
        with mock.patch("new_gui.__main__.main", interface), mock.patch.object(launcher, "research_self_check",
                                                                               return_value=0) as check:
            for arguments in ([launcher.SELF_CHECK_OPTION], [launcher.SELF_CHECK_OPTION, "a", "b"],
                              ["x", launcher.SELF_CHECK_OPTION]):
                with mock.patch.object(sys, "argv", ["AbaqusModalComparator.exe", *arguments]):
                    self.assertEqual(launcher.main(), 2)  # malformed: refused, and never the interface
            check.assert_not_called()
            with mock.patch.object(sys, "argv", ["AbaqusModalComparator.exe", launcher.SELF_CHECK_OPTION, "some folder"]):
                self.assertEqual(launcher.main(), 0)
            check.assert_called_once_with("some folder")
            interface.assert_not_called()

    def test_the_build_refuses_a_program_whose_research_modes_do_not_pass(self):
        with tempfile.TemporaryDirectory(prefix="Preview 02 modes ") as base:
            base = Path(base)
            folder = base / "portable"
            folder.mkdir()
            (folder / "AbaqusModalComparator.exe").write_bytes(b"exe")
            stand_in = base / "stand_in.py"
            body = ("import json, sys\nfrom pathlib import Path\n"
                    "work = Path(sys.argv[2])\n"
                    "assert sys.argv[1] == '--research-self-check' and (work / 'self_check_inputs.json').is_file()\n"
                    "{action}")
            good = ("modes = {name: {'passed': True} for name in ('orthotropic_plate', 'isotropic_plate', "
                    "'cantilever_beam')}\n")
            write = "(work / 'self_check_result.json').write_text(json.dumps({'passed': %s, 'modes': modes, 'error': ''}))\n"

            def run(action, name):
                stand_in.write_text(body.format(action=action), encoding="utf-8")
                return self.build.check_research_modes(folder, base / name, [sys.executable, str(stand_in)])

            with self.assertRaises(SystemExit) as refused:  # no result file at all
                run("raise SystemExit(0)\n", "none")
            self.assertIn("wrote no self-check result", str(refused.exception))
            with self.assertRaises(SystemExit) as refused:  # one mode did not pass
                run(good + "modes['isotropic_plate']['passed'] = False\n" + write % "False" + "raise SystemExit(1)\n", "failed")
            self.assertIn("isotropic_plate", str(refused.exception))
            with self.assertRaises(SystemExit) as refused:  # an exit code other than 0, whatever the file says
                run(good + write % "True" + "raise SystemExit(3)\n", "code")
            self.assertIn("exit code 3", str(refused.exception))
            with self.assertRaises(SystemExit) as refused:  # the program wrote into its own folder
                run(good + write % "True" + f"Path({str(folder)!r}, 'left behind.json').write_text('x')\n", "wrote")
            self.assertIn("wrote into its own folder", str(refused.exception))
            (folder / "left behind.json").unlink()
            checked = run(good + write % "True", "passed")
            self.assertEqual((checked["exit_code"], checked["synthetic_only"], checked["wrote_into_the_portable_folder"]),
                             (0, True, False))
            with self.assertRaises(SystemExit) as refused:  # a folder that already holds a check is never reused
                run(good + write % "True", "passed")
            self.assertIn("is not empty", str(refused.exception))
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["AbaqusModalComparator.exe"])

    def test_the_three_research_modes_pass_the_self_check_in_the_source_tree(self):
        """The check the build starts in the finished program, run here on the source: synthetic inputs, no window."""
        import json

        with tempfile.TemporaryDirectory(prefix="Preview 02 self check ") as base:
            base = Path(base)
            folder = base / "portable"
            folder.mkdir()
            (folder / "placeholder.txt").write_text("x", encoding="utf-8")
            stand_in = base / "stand_in.py"
            stand_in.write_text("import importlib.util, sys\n"
                                f"sys.path.insert(0, {str(ROOT / 'src')!r})\n"
                                f"spec = importlib.util.spec_from_file_location('launcher', {str(PACKAGING / 'launch_new_gui.py')!r})\n"
                                "module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)\n"
                                "raise SystemExit(module.main())\n", encoding="utf-8")
            checked = self.build.check_research_modes(folder, base / "work", [sys.executable, str(stand_in)])
            modes = checked["modes"]
            self.assertEqual(sorted(modes), ["cantilever_beam", "isotropic_plate", "orthotropic_plate"])
            self.assertTrue(all(mode["passed"] and mode["reopened_identical"] for mode in modes.values()))
            self.assertAlmostEqual(modes["orthotropic_plate"]["fitted_mpa"]["E1"] / 30000.0, 1.0, places=4)
            self.assertTrue(modes["orthotropic_plate"]["tracked"] and modes["orthotropic_plate"]["reference_order_differs"])
            self.assertAlmostEqual(modes["isotropic_plate"]["nu"], 0.31, places=3)
            self.assertAlmostEqual(modes["cantilever_beam"]["E_pa"] / 3.37e9, 1.0, places=3)
            given = json.loads((base / "work" / self.build.SELF_CHECK_INPUTS).read_text(encoding="utf-8"))
            self.assertTrue(given["synthetic_only"])
            for name in ("orthotropic_plate_estimate.json", "isotropic_plate_estimate.json", "cantilever_beam_estimate.json"):
                self.assertTrue((base / "work" / name).is_file(), name)
            self.assertEqual(sorted(p.name for p in folder.iterdir()), ["placeholder.txt"])  # nothing written there

    def test_package_list_zip_and_forbidden_files(self):
        with tempfile.TemporaryDirectory(prefix="RC6 package ") as folder:
            root = Path(folder) / "AbaqusModalComparator_RC6"
            for relative in ("AbaqusModalComparator.exe", "_internal/lib/sample.dat", "abaqus_scripts/extract_odb.py"):
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_bytes(relative.encode())
            self.assertEqual(self.build.forbidden_files(root), [])
            self.build.write_package_list(root)
            self.assertTrue(self.build.verify_folder(root)["verified"])
            archive = Path(folder) / "AbaqusModalComparator_RC6.zip"
            self.build.make_zip(root, archive)
            self.assertEqual(self.build.check_zip(root, archive), {"zip_files": 4, "crc": "OK"})
            with self.assertRaises(SystemExit):  # an existing ZIP is never replaced
                self.build.make_zip(root, archive)
            with mock.patch.object(self.build.os, "rename", os.replace), self.assertRaises(SystemExit):
                self.build.make_zip(root, archive)
            for relative in ("docs/model.inp", "docs/job.odb", "docs/pack/manifest.json", "data/test.unv"):
                (root / relative).parent.mkdir(parents=True, exist_ok=True)
                (root / relative).write_bytes(b"x")
            self.assertEqual(self.build.forbidden_files(root), sorted(
                ["docs/model.inp", "docs/job.odb", "docs/pack/manifest.json", "data/test.unv"]))


if __name__ == "__main__":
    unittest.main()
