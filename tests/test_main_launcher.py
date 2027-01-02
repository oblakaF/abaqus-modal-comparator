"""ABM main launcher: RUN_PROGRAM.cmd starts the PySide6 program through RUN_NEW_GUI.cmd by default and the legacy
interface only with the explicit "legacy" option. The routing tests run the real launcher with cmd.exe in a temporary
folder against a stub RUN_NEW_GUI.cmd (and, for legacy, a stand-in .venv with stub scripts), so no package is installed
and no program window or Abaqus is started.
RUN_NEW_GUI.cmd itself is run the same way against an empty stand-in .venv with fake Qt distributions and a stand-in pip:
it starts the program only when the pinned Windows Qt pair is installed and imports, installs the declared requirements
otherwise, and refuses to start when the install or the second check fails."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "RUN_PROGRAM.cmd"
LABEL_LINE = "\n:legacy\n"  # the label itself, not "goto :legacy"


def _routes(text: str) -> tuple:
    head, _sep, legacy = text.replace("\r\n", "\n").partition(LABEL_LINE)
    return head, legacy


class LauncherText(unittest.TestCase):
    def test_the_default_route_reuses_the_new_gui_launcher_without_its_own_bootstrap(self):
        head, legacy = _routes(LAUNCHER.read_text(encoding="utf-8"))
        self.assertTrue(legacy)
        self.assertIn('call "%~dp0RUN_NEW_GUI.cmd"', head)
        for duplicated in ("ensure_dependencies", "-m venv", "pip install", "python.exe", "-m new_gui"):
            self.assertNotIn(duplicated, head)
        self.assertIn("exit /b %RESULT%", head)  # the program's exit code is passed on

    def test_the_legacy_interface_needs_the_explicit_option(self):
        head, legacy = _routes(LAUNCHER.read_text(encoding="utf-8"))
        self.assertIn('if /i "%~1"=="legacy" goto :legacy', head)
        self.assertIn('".venv\\Scripts\\python.exe" src\\main.py', legacy)
        self.assertIn('".venv\\Scripts\\python.exe" src\\ensure_dependencies.py', legacy)
        self.assertIn("exit /b 1", legacy)

    def test_the_new_gui_launcher_still_starts_the_program_window(self):
        self.assertIn("-m new_gui", (ROOT / "RUN_NEW_GUI.cmd").read_text(encoding="utf-8"))


@unittest.skipUnless(sys.platform == "win32", "cmd.exe launcher")
class LauncherRouting(unittest.TestCase):
    def run_launcher(self, stub_exit: int, *args: str, legacy_exit=None):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copyfile(LAUNCHER, folder / "RUN_PROGRAM.cmd")
        (folder / "RUN_NEW_GUI.cmd").write_bytes(
            f"@echo off\r\necho STUB_NEW_GUI args=[%*]\r\nexit /b {stub_exit}\r\n".encode("ascii"))
        if legacy_exit is not None:  # a stand-in .venv (the running interpreter) and stub legacy scripts
            scripts = folder / ".venv" / "Scripts"
            scripts.mkdir(parents=True)
            shutil.copyfile(sys.executable, scripts / "python.exe")
            config = Path(sys.prefix) / "pyvenv.cfg"
            if config.exists():
                shutil.copyfile(config, folder / ".venv" / "pyvenv.cfg")
            (folder / "src").mkdir()
            (folder / "src" / "ensure_dependencies.py").write_text("print('STUB_ENSURE')\n", encoding="ascii")
            (folder / "src" / "main.py").write_text(f"import sys\nprint('STUB_LEGACY_MAIN')\nsys.exit({legacy_exit})\n",
                                                    encoding="ascii")
        return subprocess.run(["cmd.exe", "/d", "/c", str(folder / "RUN_PROGRAM.cmd"), *args], cwd=str(folder),
                              capture_output=True, text=True, timeout=120, env=dict(os.environ), stdin=subprocess.DEVNULL)

    def test_double_click_starts_the_new_gui_launcher_and_returns_its_exit_code(self):
        done = self.run_launcher(0)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("STUB_NEW_GUI args=[]", done.stdout)
        failed = self.run_launcher(7)
        self.assertEqual(failed.returncode, 7, failed.stdout + failed.stderr)
        self.assertIn("STUB_NEW_GUI", failed.stdout)

    def test_an_unknown_option_is_refused_and_starts_nothing(self):
        done = self.run_launcher(0, "newgui")
        self.assertEqual(done.returncode, 2)
        self.assertIn('Unknown option "newgui"', done.stdout)
        self.assertNotIn("STUB_NEW_GUI", done.stdout)

    def test_the_legacy_option_runs_the_legacy_program_and_reports_its_exit(self):
        done = self.run_launcher(0, "LEGACY", legacy_exit=0)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("STUB_ENSURE", done.stdout)
        self.assertIn("STUB_LEGACY_MAIN", done.stdout)
        self.assertIn("legacy interface", done.stdout)
        self.assertNotIn("STUB_NEW_GUI", done.stdout)
        failed = self.run_launcher(0, "legacy", legacy_exit=3)
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertIn("could not start or finished with an error", failed.stdout)
        self.assertNotIn("STUB_NEW_GUI", failed.stdout)


NEW_GUI_LAUNCHER = ROOT / "RUN_NEW_GUI.cmd"
REQUIREMENTS = ROOT / "requirements-new-gui.txt"
PINNED = "6.11.2"
QT_DISTRIBUTIONS = ("PySide6_Essentials", "shiboken6")
# A stand-in pip: it logs its arguments and, by the mode in pip_mode.txt, installs the pinned pair ("fix"), fails
# ("fail") or exits 0 without changing anything ("noop"). Nothing is downloaded or installed for real.
PIP_STUB = """import pathlib, sys
here = pathlib.Path.cwd()
with open(here / "pip_calls.txt", "a", encoding="ascii") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
mode = (here / "pip_mode.txt").read_text(encoding="ascii").strip()
if mode == "fail":
    print("STUB_PIP_FAILED")
    sys.exit(1)
if mode == "fix":
    site = pathlib.Path(__file__).resolve().parents[1]
    for name in %r:
        for old in site.glob(name + "-*.dist-info"):
            (old / "METADATA").unlink()
            old.rmdir()
        info = site / (name + "-%s.dist-info")
        info.mkdir()
        (info / "METADATA").write_text("Metadata-Version: 2.1\\nName: " + name + "\\nVersion: %s\\n", encoding="ascii")
    (site / "PySide6").mkdir(exist_ok=True)
    (site / "PySide6" / "__init__.py").write_text("", encoding="ascii")
    (site / "PySide6" / "QtWidgets.py").write_text("", encoding="ascii")
""" % (QT_DISTRIBUTIONS, PINNED, PINNED)


class NewGuiLauncherText(unittest.TestCase):
    def test_the_launcher_pins_the_same_windows_qt_pair_as_the_requirements(self):
        text = NEW_GUI_LAUNCHER.read_text(encoding="utf-8")
        pins = set()
        for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
            requirement, _sep, marker = line.partition(";")
            if "==" in requirement and 'sys_platform == "win32"' in marker:
                pins.add(requirement.strip())
        self.assertEqual(pins, {f"PySide6-Essentials=={PINNED}", f"shiboken6=={PINNED}"})
        self.assertIn(f'set "QT_PINS={" ".join(sorted(pins))}"', text)
        self.assertNotIn('-c "import PySide6.QtWidgets" >nul', text)  # an import alone no longer passes the check


@unittest.skipUnless(sys.platform == "win32", "cmd.exe launcher")
@unittest.skipUnless((Path(sys.prefix) / "pyvenv.cfg").exists(), "needs a venv interpreter to stand in for .venv")
class NewGuiLauncherQtVersions(unittest.TestCase):
    """RUN_NEW_GUI.cmd in a temporary folder with an empty stand-in .venv (the running venv's launcher, with no system
    site-packages), fake Qt distributions, a stand-in pip and a stub program: no package is installed and no window opens."""

    def run_new_gui(self, installed, pip_mode="fix", importable=None):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        shutil.copyfile(NEW_GUI_LAUNCHER, folder / "RUN_NEW_GUI.cmd")
        shutil.copyfile(REQUIREMENTS, folder / "requirements-new-gui.txt")
        venv = folder / ".venv"
        (venv / "Scripts").mkdir(parents=True)
        shutil.copyfile(sys.executable, venv / "Scripts" / "python.exe")
        config = [line for line in (Path(sys.prefix) / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
                  if not line.lower().startswith("include-system-site-packages")]
        (venv / "pyvenv.cfg").write_text("\n".join(config + ["include-system-site-packages = false"]) + "\n",
                                         encoding="utf-8")
        site = venv / "Lib" / "site-packages"
        (site / "pip").mkdir(parents=True)
        (site / "pip" / "__init__.py").write_text("", encoding="ascii")
        (site / "pip" / "__main__.py").write_text(PIP_STUB, encoding="ascii")
        for name, version in installed.items():
            info = site / f"{name}-{version}.dist-info"
            info.mkdir()
            (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n", encoding="ascii")
        if bool(installed) if importable is None else importable:
            (site / "PySide6").mkdir()
            (site / "PySide6" / "__init__.py").write_text("", encoding="ascii")
            (site / "PySide6" / "QtWidgets.py").write_text("", encoding="ascii")
        (folder / "pip_mode.txt").write_text(pip_mode, encoding="ascii")
        (folder / "src" / "new_gui").mkdir(parents=True)
        (folder / "src" / "ensure_dependencies.py").write_text("print('STUB_ENSURE')\n", encoding="ascii")
        (folder / "src" / "new_gui" / "__init__.py").write_text("", encoding="ascii")
        (folder / "src" / "new_gui" / "__main__.py").write_text("print('STUB_NEW_GUI_STARTED')\n", encoding="ascii")
        env = {key: value for key, value in os.environ.items()
               if key.upper() not in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE")}
        env["PYTHONNOUSERSITE"] = "1"
        done = subprocess.run(["cmd.exe", "/d", "/c", str(folder / "RUN_NEW_GUI.cmd")], cwd=str(folder),
                              capture_output=True, text=True, timeout=120, env=env, stdin=subprocess.DEVNULL)
        calls = folder / "pip_calls.txt"
        return done, (calls.read_text(encoding="ascii").splitlines() if calls.exists() else [])

    def assert_started(self, done):
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("STUB_ENSURE", done.stdout)
        self.assertIn("STUB_NEW_GUI_STARTED", done.stdout)

    def assert_refused(self, done):
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("could not be installed or verified", done.stdout)
        self.assertIn("the program was not started", done.stdout)
        self.assertNotIn("STUB_NEW_GUI_STARTED", done.stdout)

    def assert_one_install(self, calls):
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("install", calls[0].split())
        self.assertIn("-r requirements-new-gui.txt", calls[0])

    def test_the_pinned_pair_starts_the_program_without_installing(self):
        done, calls = self.run_new_gui({name: PINNED for name in QT_DISTRIBUTIONS})
        self.assert_started(done)
        self.assertEqual(calls, [])
        self.assertNotIn("Installing", done.stdout)

    def test_missing_qt_is_installed_verified_and_started(self):
        done, calls = self.run_new_gui({})
        self.assert_one_install(calls)
        self.assertIn("PySide6-Essentials is missing, needs 6.11.2", done.stdout)
        self.assert_started(done)

    def test_an_incorrect_qt_version_is_replaced_by_the_pinned_one(self):
        done, calls = self.run_new_gui({"PySide6_Essentials": "6.12.0", "shiboken6": "6.12.0"})
        self.assert_one_install(calls)
        self.assertIn("PySide6-Essentials 6.12.0, needs 6.11.2", done.stdout)
        self.assertIn("shiboken6 6.12.0, needs 6.11.2", done.stdout)
        self.assert_started(done)
        mixed, calls = self.run_new_gui({"PySide6_Essentials": PINNED, "shiboken6": "6.12.0"})
        self.assert_one_install(calls)
        self.assert_started(mixed)

    def test_a_failed_install_refuses_to_start(self):
        done, calls = self.run_new_gui({"PySide6_Essentials": "6.12.0", "shiboken6": "6.12.0"}, pip_mode="fail")
        self.assert_one_install(calls)
        self.assertIn("STUB_PIP_FAILED", done.stdout)
        self.assert_refused(done)

    def test_a_failed_verification_after_install_refuses_to_start(self):
        done, calls = self.run_new_gui({"PySide6_Essentials": "6.12.0", "shiboken6": "6.12.0"}, pip_mode="noop")
        self.assert_one_install(calls)
        self.assert_refused(done)
        broken, calls = self.run_new_gui({name: PINNED for name in QT_DISTRIBUTIONS}, pip_mode="noop", importable=False)
        self.assert_one_install(calls)  # the versions match, but PySide6.QtWidgets does not import
        self.assert_refused(broken)


if __name__ == "__main__":
    unittest.main()
