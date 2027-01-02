"""CI-FAST-FULL-02: the parallel full suite (tests/ci_shards.py, tests/ci_run_suite.py --shard).

A small synthetic suite is run by the runner in processes of its own, serially and in shards, as the CI runs the real one.
Then the records are damaged in every way a CI run can go wrong, and each of them has to be a failure.
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))

import ci_shards as cs  # noqa: E402

PYTHON = ".".join(map(str, sys.version_info[:2]))
SUITE = {
    "test_alpha.py": '''
import unittest

LOG = []


def setUpModule():
    LOG.append("module")


def tearDownModule():
    assert LOG == ["module", "class", 1, 2], LOG


class Shared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        LOG.append("class")

    def test_1(self):
        LOG.append(1)

    def test_2_needs_the_first(self):
        LOG.append(2)
        self.assertEqual(LOG, ["module", "class", 1, 2])
''',
    "test_beta.py": '''
import unittest


class Plain(unittest.TestCase):
    def test_ok(self):
        pass

    @unittest.skip("SKIPPED_WINDOWS_ONLY: Win32")
    def test_windows(self):
        self.fail()

    @unittest.expectedFailure
    def test_known(self):
        self.fail()

    def test_parts(self):
        for k in range(3):
            with self.subTest(k=k):
                if k == 1:
                    self.skipTest("one part")


class NoFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raise unittest.SkipTest("no data here")

    def test_a(self):
        self.fail()

    def test_b(self):
        self.fail()
''',
    "test_gamma.py": '''
import unittest
from test_beta import Plain


class Own(unittest.TestCase):
    def test_own(self):
        pass
''',
    "test_delta.py": '''
import unittest
raise unittest.SkipTest("whole file")
''',
    "test_epsilon.py": '''
import unittest


def setUpModule():
    raise unittest.SkipTest("whole module")


class E(unittest.TestCase):
    def test_e(self):
        self.fail()
''',
}
TOTAL = 2 + 6 + 5 + 1 + 1


def run_suite(folder: Path, files: dict, shards: int, only=None) -> Path:
    """Run the files as the workflow does, one process for each shard; the folder with one artifact folder per shard."""
    tests = folder / "suite"
    tests.mkdir(exist_ok=True)
    for name, text in files.items():
        (tests / name).write_text(text, encoding="utf-8")
    out = folder / f"of-{shards}"
    waiting = []
    for k in only or range(1, shards + 1):
        place = out / f"results-{PYTHON}-{k}"
        place.mkdir(parents=True)
        more = ["--shard", f"{k}/{shards}"] if shards > 1 else []
        waiting.append((place, subprocess.Popen(
            [sys.executable, str(TESTS / "ci_run_suite.py"), "--start", str(tests), "--trace", str(place / "trace.jsonl"),
             "--occurrences", str(place / "occurrences.jsonl"), *more], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, env={**os.environ, "GITHUB_SHA": "abc"})))
    for place, process in waiting:
        output = process.communicate(timeout=120)[0]
        (place / "log.txt").write_bytes(output)
        with open(place / "occurrences.jsonl", "a", encoding="utf-8") as handle:  # as the shell of the workflow does
            handle.write(f'\n{{"event": "exit", "code": {process.returncode}}}\n')
    return out


def read_all(folder: Path) -> list:
    return [cs.read_record(path) for path in sorted(folder.glob("*/occurrences.jsonl"))]


def quiet(argv) -> tuple:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), mock.patch.dict(os.environ):
        os.environ.pop("GITHUB_STEP_SUMMARY", None)
        code = cs.main([str(a) for a in argv])
    return code, out.getvalue()


class PlanTests(unittest.TestCase):
    MANIFEST = [[f"test_{k}", [[f"test_{k}.T.t{n}", f"test_{k}.T"] for n in range(k + 1)]] for k in range(30)]

    def test_every_file_is_in_exactly_one_shard_in_discovery_order(self):
        for count in (1, 3, 8, 40):
            shards = cs.plan(self.MANIFEST, count)
            self.assertEqual(len(shards), count)
            self.assertEqual(sorted(k for shard in shards for k in shard), list(range(30)))
            self.assertTrue(all(shard == sorted(shard) for shard in shards))

    def test_the_plan_is_the_same_every_time_and_balanced(self):
        timings = {"seconds": {f"test_{k}": 10 + 7 * (k % 5) for k in range(30)}}
        shards = cs.plan(self.MANIFEST, 4, timings)
        self.assertEqual(shards, cs.plan(copy.deepcopy(self.MANIFEST), 4, dict(timings)))
        heavy = cs.weights(self.MANIFEST, timings)
        loads = [sum(heavy[k] for k in shard) for shard in shards]
        self.assertLess(max(loads) - min(loads), max(heavy))

    def test_a_new_file_is_planned_and_a_removed_or_damaged_entry_does_no_harm(self):
        timings = {"seconds": {"test_0": 5, "test_1": "x", "test_2": -4, "test_3": float("nan"), "test_4": True, "test_gone": 9e9}}
        self.assertEqual(cs.weights(self.MANIFEST, timings)[:5], [5.0, 2.0, 3.0, 4.0, 5.0])
        self.assertEqual(sorted(k for shard in cs.plan(self.MANIFEST, 8, timings) for k in shard), list(range(30)))

    def test_the_first_shard_leaves_room_for_its_extra_checks(self):
        manifest = [[f"test_{k}", [["a", "b"]]] for k in range(20)]
        shards = cs.plan(manifest, 2, {"first_shard_extra_seconds": 10})
        self.assertEqual([len(shard) for shard in shards], [5, 15])

    def test_shard_texts(self):
        self.assertEqual(cs.parse_shard("3/8"), (3, 8))
        for wrong in ("0/8", "9/8", "3", "", None, "a/b", "-1/8"):
            with self.assertRaises(ValueError):
                cs.parse_shard(wrong)
        with self.assertRaises(ValueError):
            cs.plan([], 0)

    def test_no_timings_file_is_no_obstacle(self):
        self.assertEqual(cs.read_timings(None), {})
        self.assertEqual(cs.read_timings(TESTS / "no-such-file.json"), {})

    def test_the_saved_timings_are_usable(self):
        saved = cs.read_timings(TESTS / "ci_timings.json")
        self.assertGreater(len(saved["seconds"]), 200)
        self.assertTrue(all(isinstance(v, (int, float)) and v >= 0 for v in saved["seconds"].values()))


class CompleteRunTests(unittest.TestCase):
    """The synthetic suite serially and in three shards; the damaged copies are made from these records."""

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        cls.serial = run_suite(cls.folder, SUITE, 1)
        cls.parallel = run_suite(cls.folder, SUITE, 3)
        cls.records = read_all(cls.parallel)

    def damaged(self):
        return copy.deepcopy(self.records)

    def problems(self, records, count=3) -> str:
        found = cs.verify_records(records, count)["problems"]
        self.assertTrue(found, "the damage was not seen")
        return " | ".join(found)

    def with_result(self, records):
        return next(r for r in records if len(r["rows"]) > 1)

    def test_the_shards_run_every_discovered_occurrence_once(self):
        facts = cs.verify_records(self.records, 3)
        self.assertEqual(facts["problems"], [])
        self.assertEqual(cs.accounting(facts), {
            "discovered": TOTAL, "distinct_ids": TOTAL - 4, "extra_occurrences_of_an_id": 4, cs.PASSED: 5, cs.SKIPPED: 5,
            cs.XFAILED: 2, cs.XPASSED: 0, cs.FAILED: 0, cs.ERROR: 0, cs.NOT_STARTED: 3,
            "of_the_skipped_SKIPPED_WINDOWS_ONLY": 2})

    def test_the_serial_run_says_the_same(self):
        serial, parallel = cs.verify_records(read_all(self.serial), 1), cs.verify_records(self.records, 3)
        self.assertEqual(serial["problems"], [])
        self.assertEqual(serial["digest"], parallel["digest"])
        self.assertEqual(cs.compare_runs(serial, parallel), [])
        self.assertEqual(cs.accounting(serial), cs.accounting(parallel))

    def test_the_digest_covers_what_discovery_itself_finds(self):
        count = sum(len(rows) for _name, rows in self.records[0]["header"]["manifest"])
        code = f"import unittest; print(unittest.TestLoader().discover({str(self.folder / 'suite')!r}).countTestCases())"
        said = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(int(said.stdout), count)

    def test_the_command_line_accepts_the_run_and_writes_the_durations(self):
        out = self.folder / "measured.json"
        code, text = quiet(["verify", self.parallel, "--shards", 3, "--python", PYTHON, "--jobs", "success", "--timings-out", out,
                            "--min-tests", TOTAL])
        self.assertEqual(code, 0, text)
        self.assertIn("PASS", text)
        self.assertIn("test_alpha", json.loads(out.read_text(encoding="utf-8"))["seconds"])
        code, text = quiet(["compare", self.serial, self.parallel, "--shards", 3, "--python", PYTHON])
        self.assertEqual(code, 0, text)
        self.assertIn("EQUIVALENT", text)

    def test_the_command_line_refuses(self):
        base = ["verify", self.parallel, "--shards", 3, "--python", PYTHON]
        for more in (["--jobs", "failure"], ["--jobs", "cancelled"], ["--python", "2.7"], ["--min-tests", TOTAL + 1]):
            self.assertEqual(quiet(base + more)[0], 1, more)
        self.assertEqual(quiet(["verify", self.parallel, "--shards", 4, "--python", PYTHON])[0], 1)
        self.assertEqual(quiet(["compare", self.folder / "nothing", self.parallel, "--shards", 3, "--python", PYTHON])[0], 1)

    def test_a_missing_shard(self):
        self.assertIn("no record of shard(s) 2 of 3", self.problems([r for r in self.damaged() if r["header"]["shard"][0] != 2]))
        self.assertIn("no record of shard(s) 1, 2, 3", self.problems([]))

    def test_a_shard_twice(self):
        records = self.damaged()
        self.assertIn("repeated", self.problems(records + [copy.deepcopy(records[0])]))

    def test_a_missing_result(self):
        records = self.damaged()
        gone = self.with_result(records)["rows"].pop()
        text = self.problems(records)
        self.assertIn(gone["id"], text)
        self.assertIn("have no accepted result", text)

    def test_a_missing_occurrence_of_a_repeated_id(self):
        records = self.damaged()
        for record in records:
            for row in record["rows"]:
                if row["id"] == "test_beta.Plain.test_ok":
                    record["rows"].remove(row)
                    self.assertIn("test_beta.Plain.test_ok", self.problems(records))
                    return
        self.fail("the repeated test did not run")

    def test_a_result_twice_and_a_test_nobody_assigned(self):
        records = self.damaged()
        chosen = self.with_result(records)
        chosen["rows"].append(dict(chosen["rows"][0]))
        self.assertIn("two results", self.problems(records))
        chosen["rows"][-1] = {**chosen["rows"][0], "id": "test_other.T.test"}
        self.assertIn("not assigned", self.problems(records))

    def test_a_failure_in_a_row_with_a_good_exit_code(self):
        for outcome in (cs.FAILED, cs.ERROR, cs.XPASSED):
            records = self.damaged()
            self.with_result(records)["rows"][0]["outcome"] = outcome
            self.assertIn("test(s) failed", self.problems(records))

    def test_no_end_no_exit_code_or_a_bad_one(self):
        for key, value, words in (("end", None, "did not finish"), ("exit", None, "not recorded"), ("exit", {"code": 124}, "is 124"),
                                  ("begin", None, "did not finish")):
            records = self.damaged()
            records[0][key] = value
            self.assertIn(words, self.problems(records))
        records = self.damaged()
        records[0]["end"]["successful"] = False
        self.assertIn("successful=False", self.problems(records))
        records = self.damaged()
        records[0]["end"]["tests_run"] += 1
        self.assertIn("recorded", self.problems(records))

    def test_a_shard_that_ended_before_discovery(self):
        records = self.damaged()
        records[1]["header"] = None
        self.assertIn("no manifest", self.problems(records))

    def test_shards_that_disagree(self):
        for key in ("sha", "digest", "python_full"):
            records = self.damaged()
            records[1]["header"][key] = "other"
            self.assertIn("do not agree", self.problems(records))
        records = self.damaged()
        for record in records:
            record["header"]["manifest"][0][1].pop()  # the same shorter list everywhere, but not the one of the digest
        self.assertIn("do not agree", self.problems(records))

    def test_a_file_that_no_shard_or_two_shards_have(self):
        records = self.damaged()
        chosen = self.with_result(records)
        unit = chosen["header"]["units"].pop()
        self.assertIn("not assigned to exactly one shard", self.problems(records))
        records = self.damaged()
        next(r for r in records if unit not in r["header"]["units"])["header"]["units"].append(unit)
        self.assertIn("not assigned to exactly one shard", self.problems(records))

    def test_a_test_that_did_not_start_needs_the_skip_of_its_fixture(self):
        records = self.damaged()
        for record in records:
            record["fixtures"] = []
        text = self.problems(records)
        self.assertIn("test_beta.NoFixture.test_a", text)
        self.assertIn("test_epsilon.E.test_e", text)

    def test_differences_between_serial_and_parallel(self):
        serial, records = cs.verify_records(read_all(self.serial), 1), self.damaged()
        row = next(row for r in records for row in r["rows"] if row["outcome"] == cs.PASSED)
        row.update(outcome=cs.SKIPPED, skips=1, reason="only here")
        parallel = cs.verify_records(records, 3)
        self.assertEqual(parallel["problems"], [])  # a skip alone is no failure of the shards: the comparison names it
        self.assertEqual(cs.compare_runs(serial, parallel), [f"{row['id']}: serial passed (0 skip(s)), parallel skipped (1 skip(s))"])
        self.assertTrue(cs.compare_runs(serial, {**parallel, "sha": "other"}))
        self.assertTrue(cs.compare_runs(cs.verify_records([], 1), parallel))

    def test_other_words_of_a_skip_are_named_only(self):
        serial, records = cs.verify_records(read_all(self.serial), 1), self.damaged()
        next(row for r in records for row in r["rows"] if row["outcome"] == cs.SKIPPED)["reason"] = "other words"
        parallel = cs.verify_records(records, 3)
        self.assertEqual(cs.compare_runs(serial, parallel), [])
        self.assertEqual(len(cs.other_reasons(serial, parallel)), 1)


class BrokenSuiteTests(unittest.TestCase):
    """Real processes that end badly, alone in one shard."""

    def facts_of(self, text: str) -> tuple:
        with tempfile.TemporaryDirectory() as folder:
            out = run_suite(Path(folder), {"test_x.py": text}, 1)
            records = read_all(out)
            return records[0], " | ".join(cs.verify_records(records, 1)["problems"])

    HEAD = "import os, unittest\n\n\nclass T(unittest.TestCase):\n    def test_a(self):\n        pass\n\n"

    def test_a_crash_leaves_the_rest_not_run(self):
        record, text = self.facts_of(self.HEAD + "    def test_b(self):\n        os._exit(9)\n\n    def test_c(self):\n        pass\n")
        self.assertEqual([row["id"] for row in record["rows"]], ["test_x.T.test_a"])
        self.assertIn("did not finish", text)
        self.assertIn("test_x.T.test_b; test_x.T.test_c", text)
        self.assertIn("exit code of the test process is 9", text)

    def test_failures_errors_and_subtests(self):
        record, text = self.facts_of(self.HEAD + "    def test_b(self):\n        self.fail()\n\n    def test_c(self):\n        1 / 0\n\n"
                                     "    def test_d(self):\n        with self.subTest(k=1):\n            self.fail()\n\n"
                                     "    @unittest.expectedFailure\n    def test_e(self):\n        pass\n\n"
                                     "    def test_f(self):\n        self.addCleanup(lambda: 1 / 0)\n")
        self.assertEqual([row["outcome"] for row in record["rows"]],
                         [cs.PASSED, cs.FAILED, cs.ERROR, cs.FAILED, cs.XPASSED, cs.ERROR])
        self.assertIn("5 test(s) failed", text)

    def test_a_file_that_cannot_be_imported(self):
        record, text = self.facts_of("import no_such_module_at_all\n")
        self.assertEqual(record["header"]["manifest"][0][0], "test_x")
        self.assertIn("unittest.loader._FailedTest.test_x", text)

    def test_a_fixture_that_fails(self):
        for name, call in (("setUpClass", "raise ValueError('no')"), ("tearDownClass", "raise ValueError('no')")):
            _record, text = self.facts_of(self.HEAD + f"    @classmethod\n    def {name}(cls):\n        {call}\n")
            self.assertIn(f"{name} (test_x.T)", text)

    def test_the_runner_refuses_a_shard_without_a_record_and_a_wrong_shard(self):
        for more in (["--shard", "1/2"], ["--shard", "3/2", "--occurrences", "never-written.jsonl"]):
            done = subprocess.run([sys.executable, str(TESTS / "ci_run_suite.py"), "--trace", "never-written.jsonl", *more],
                                  capture_output=True, stdin=subprocess.DEVNULL, timeout=60)
            self.assertEqual(done.returncode, 2)
        self.assertFalse(Path("never-written.jsonl").exists())


class WorkflowTests(unittest.TestCase):
    """What the workflow promises, read as text (no YAML package is a dependency of the program)."""

    @classmethod
    def setUpClass(cls):
        text = (TESTS.parent / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        cls.jobs, name = {}, None
        for line in text.split("\njobs:\n")[1].splitlines():
            if line.startswith("  ") and line[2] not in " #":
                name = line.strip().rstrip(":")
                cls.jobs[name] = ""
            elif name:
                cls.jobs[name] += line + "\n"

    def test_the_serial_validation_and_the_other_checks_are_still_there(self):
        self.assertEqual(list(self.jobs), ["test", "full-shard", "full-parallel", "focused", "windows-supervisor"])
        self.assertIn("--min-tests 4000", self.jobs["test"])
        self.assertNotIn("--shard", self.jobs["test"])
        self.assertIn("test_solid_forward_runner.py", self.jobs["windows-supervisor"])

    def test_the_shards_run_as_the_serial_job(self):
        serial, shard = self.jobs["test"], self.jobs["full-shard"]
        for words in ("fail-fast: false", "QT_QPA_PLATFORM: offscreen", 'NEW_GUI_REQUIRE_QT: "1"',
                      'PYTHONFAULTHANDLER: "1"', 'OMP_NUM_THREADS: "1"', 'OPENBLAS_NUM_THREADS: "1"', 'MKL_NUM_THREADS: "1"',
                      "ci_bool_refcount_probe.py", "--memory memory-trace.jsonl", "--trace refcount-trace.jsonl",
                      "--occurrences occurrences.jsonl", "--refcounts refcount-trace.jsonl", "--summarise-memory",
                      '-p "test_new_gui1_qt.py"', "--min-tests 18 --no-skips", "-s research/m11_r65", "${PIPESTATUS[0]}"):
            self.assertIn(words, serial)
            self.assertIn(words, shard)

    def test_each_full_suite_has_one_python_version(self):
        for job, version in (("test", "3.11"), ("full-shard", "3.14")):
            self.assertEqual(re.findall(r"(?m)^        python: (.*)$", self.jobs[job]), [f'["{version}"]'])
            self.assertIn("python-version: ${{ matrix.python }}", self.jobs[job])
            self.assertNotRegex(self.jobs[job], r"(?m)^        (include|exclude):")

    def test_the_number_of_shards_is_the_same_everywhere(self):
        self.assertIn("shard: [1, 2, 3, 4, 5, 6, 7, 8]", self.jobs["full-shard"])
        self.assertIn('--shard "${{ matrix.shard }}/8"', self.jobs["full-shard"])
        self.assertIn("ci_shards.py verify shard-results --shards 8 --python 3.14 --min-tests 4000", self.jobs["full-parallel"])
        self.assertEqual(self.jobs["full-parallel"].count("--python "), 1)
        self.assertIn("always() && (", self.jobs["full-parallel"])
        self.assertIn('--jobs "${{ needs.full-shard.result }}"', self.jobs["full-parallel"])

    def runs(self, job: str, event: str, ref: str) -> bool:
        """Whether the ``if`` of the job is true for the event, by its own words (no ``if``: always)."""
        found = re.search(r"^    if: >-\n((?:      .*\n)+)", self.jobs[job], re.M)
        if not found:
            self.assertNotRegex(self.jobs[job], r"(?m)^    if:")
            return True
        text = " ".join(found[1].split())
        for old, new in (("github.event_name", "event"), ("github.ref", "ref"), ("always()", "True"), ("&&", " and "),
                         ("||", " or ")):
            text = text.replace(old, new)
        text = re.sub(r"!(?!=)", " not ", text)
        names = {"event": event, "ref": ref, "startsWith": lambda value, start: value.startswith(start), "__builtins__": {}}
        return bool(eval(text, names))  # the text is this repository's own workflow file

    def test_which_jobs_run_for_which_event(self):
        shards, serial = {"full-shard", "full-parallel"}, {"test"}
        windows, focused = {"windows-supervisor"}, {"focused"}
        for event, ref, expected in (
                ("pull_request", "refs/pull/124/merge", shards | windows),
                ("push", "refs/heads/feature/materials-offline-v1", focused),
                ("push", "refs/heads/full-ci-is-no-tag", focused),
                ("push", "refs/heads/main", focused | windows),
                ("push", "refs/tags/full-ci-final", serial),
                ("workflow_dispatch", "refs/heads/feature/materials-offline-v1", serial | shards | windows),
                ("workflow_dispatch", "refs/heads/main", serial | shards | windows)):
            with self.subTest(event=event, ref=ref):
                self.assertEqual({job for job in self.jobs if self.runs(job, event, ref)}, expected)

    def test_the_full_suites_do_not_wait_for_each_other(self):
        self.assertNotIn("pull_request", self.jobs["test"])
        self.assertNotRegex(self.jobs["test"], r"(?m)^    needs:")
        self.assertIn("needs: full-shard\n", self.jobs["full-parallel"])

    def test_the_checkpoint_is_refused_before_the_suite_when_it_is_not_the_pull_request(self):
        job = self.jobs["test"]
        self.assertLess(job.index("Guard - the tag is the head of a pull request"), job.index("pip install"))
        for words in ("refs/pull/*/head", "refs/heads/main", "FETCH_HEAD^{tree}", "HEAD^{tree}", "exit 1"):
            self.assertIn(words, job)

    def test_the_workflow_starts_for_all_these_events(self):
        text = (TESTS.parent / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertIn('\non:\n  push:\n    branches: ["**"]\n    tags: ["full-ci-*"]\n  pull_request:\n  workflow_dispatch:\n', text)

    def test_nothing_cancels_another_run(self):
        text = (TESTS.parent / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertNotIn("cancel-in-progress", text)


if __name__ == "__main__":
    unittest.main()
