"""CI-FAST-FULL-02: the full suite in parallel shards, and the proof that nothing is lost (this file is not a test module).

    python tests/ci_run_suite.py --trace T --occurrences O --shard 3/8 --timings tests/ci_timings.json   (one shard)
    python tests/ci_shards.py verify FOLDER --shards 8 --python 3.11 --python 3.14       (all shards of one workflow run)
    python tests/ci_shards.py compare SERIAL PARALLEL --shards 8 --python 3.11 --python 3.14   (against the serial run)

A shard discovers the WHOLE suite as ``unittest discover`` does and then runs its own part of it. The part is made of whole
test modules (one unit: everything discovery found in one test file), in the order of discovery, so class and module
fixtures and what the classes of a file share stay as in the serial run. Every shard computes the same plan from the same
discovery and the saved durations; a test file without a saved duration is estimated from its number of tests, so a new
file is always in the plan and nobody has to list it. The durations decide the balance only, never what runs.

An OCCURRENCE is one test object that discovery found. The same test id may occur several times (a TestCase class imported
into other test files is found in each of them); every occurrence has its own number and has to run on its own.

The record of a shard (``--occurrences``) holds the complete manifest, one flushed line per finished occurrence, the class
and module fixtures that skipped or failed, an end line, and the exit code that the shell saw. ``verify`` accepts a run only
when every shard is there with the same manifest and commit, all ended with exit code 0, and every occurrence of the
manifest has exactly one result that is no failure. An occurrence whose class or module fixture raised ``SkipTest`` is
never started by unittest: it is counted apart as NOT_STARTED_FIXTURE_SKIP, and only when that fixture's skip is recorded.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import time
import unittest

PASSED, SKIPPED, XFAILED = "passed", "skipped", "expected failure"
FAILED, ERROR, XPASSED = "failed", "error", "unexpected success"
GOOD = (PASSED, SKIPPED, XFAILED)
SEVERITY = (PASSED, SKIPPED, XFAILED, XPASSED, FAILED, ERROR)  # of several events of one test the last of these counts
WINDOWS_ONLY = "SKIPPED_WINDOWS_ONLY"  # the reason of the Win32 tests, which the Windows job runs natively
NOT_STARTED = "NOT_STARTED_FIXTURE_SKIP"
MARK = "_ci_occurrence"
SECONDS_PER_UNKNOWN_TEST = 1.0
MAX_NAMED = 12


# ------------------------------------------------------------------------------------------------ discovery and plan


class NamingLoader(unittest.TestLoader):
    """The ordinary loader, which also remembers the module each suite was made from."""

    def __init__(self):
        super().__init__()
        self.names = {}

    def loadTestsFromModule(self, module, *args, **kwargs):
        suite = super().loadTestsFromModule(module, *args, **kwargs)
        self.names[id(suite)] = module.__name__
        return suite


def leaves(suite) -> list:
    found = []
    for item in suite:
        found.extend(leaves(item) if isinstance(item, unittest.TestSuite) else [item])
    return found


def units_of(suite, names=None) -> list:
    """[(name, suite)] of every test file, in the order of discovery. A file that cannot be imported is unittest's own
    ``_FailedTest`` (or ``ModuleSkipped``), named by its last part: it is a unit like any other and fails its shard."""
    units = []
    for item in suite:
        tests = leaves(item) if isinstance(item, unittest.TestSuite) else [item]
        name = (names or {}).get(id(item)) or (tests[0].id().split(".")[-1] if tests else "(empty)")
        units.append((name, item))
    return units


def class_name(test) -> str:
    return unittest.util.strclass(type(test))


def number(units) -> list:
    """The manifest [[unit name, [[test id, class], ...]], ...]; every test object gets the number of its occurrence."""
    manifest, count = [], 0
    for name, suite in units:
        rows = []
        for test in leaves(suite) if isinstance(suite, unittest.TestSuite) else [suite]:
            setattr(test, MARK, count)
            rows.append([test.id(), class_name(test)])
            count += 1
        manifest.append([name, rows])
    return manifest


def digest(manifest) -> str:
    return hashlib.sha256(json.dumps(manifest).encode("utf-8")).hexdigest()


def read_timings(path) -> dict:
    """The saved durations, or none at all: they are advice for the balance and may be absent or out of date."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")) if path else {}
    except (OSError, ValueError):
        return {}


def weights(manifest, timings) -> list:
    known = timings.get("seconds") or {}
    found = []
    for name, rows in manifest:
        value = known.get(name)
        usable = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < float("inf")
        found.append(float(value) if usable else SECONDS_PER_UNKNOWN_TEST * len(rows))
    return found


def plan(manifest, count: int, timings=None) -> list:
    """[[unit index, ...], ...] for ``count`` shards: the longest unit first, each to the shard with the least so far. The
    first shard starts with the time of the separate checks it also runs."""
    if count < 1:
        raise ValueError("at least one shard is needed")
    timings = timings or {}
    heavy = weights(manifest, timings)
    load = [0.0] * count
    load[0] = float(timings.get("first_shard_extra_seconds") or 0.0) if count > 1 else 0.0
    shards = [[] for _ in range(count)]
    for index in sorted(range(len(manifest)), key=lambda k: (-heavy[k], k)):
        target = min(range(count), key=lambda k: (load[k], k))
        shards[target].append(index)
        load[target] += heavy[index]
    return [sorted(shard) for shard in shards]


def parse_shard(text: str) -> tuple:
    found = re.fullmatch(r"(\d+)/(\d+)", text or "")
    if not found or not 1 <= int(found[1]) <= int(found[2]):
        raise ValueError(f"'{text}' is not a shard K/N with 1 <= K <= N")
    return int(found[1]), int(found[2])


# ------------------------------------------------------------------------------------------------ the record of a run


class Recorder:
    """Writes the record of one shard (or of the serial run, shard 1/1), a flushed line at a time."""

    def __init__(self, stream, manifest, shard=(1, 1), units=None):
        self.stream, self.current = stream, None
        self.write({"event": "manifest", "python": ".".join(map(str, sys.version_info[:2])),
                    "python_full": sys.version.split()[0], "sha": os.environ.get("GITHUB_SHA", ""), "shard": list(shard),
                    "digest": digest(manifest), "units": list(range(len(manifest))) if units is None else list(units),
                    "manifest": manifest})

    def write(self, row: dict) -> None:
        self.stream.write(json.dumps(row) + "\n")
        self.stream.flush()

    def begin(self) -> None:
        self.write({"event": "begin", "time": round(time.time(), 3)})

    def start(self, test) -> None:
        self.current = {"o": getattr(test, MARK, None), "id": test.id(), "events": [], "reason": ""}

    def event(self, outcome: str, test, reason: str = "") -> None:
        if self.current is None:  # no test runs: a class or module fixture
            self.write({"event": "fixture", "outcome": outcome, "name": test.id(), "reason": str(reason)[:300]})
            return
        self.current["events"].append(outcome)
        self.current["reason"] = self.current["reason"] or str(reason)[:300]

    def finish(self) -> None:
        row, self.current = self.current, None
        events = row.pop("events")
        row["outcome"] = max(events, key=SEVERITY.index) if events else ERROR  # a test without any result is no pass
        row["skips"] = events.count(SKIPPED)
        row["time"] = round(time.time(), 3)
        self.write(row)

    def end(self, result) -> None:
        self.write({"event": "end", "time": round(time.time(), 3), "tests_run": result.testsRun,
                    "successful": result.wasSuccessful()})


def recording(base, recorder):
    """The result class ``base`` that also tells ``recorder`` what happens. Verdict and output stay those of ``base``."""
    class RecordingResult(base):
        def startTest(self, test):
            recorder.start(test)
            super().startTest(test)

        def stopTest(self, test):
            super().stopTest(test)  # may still add an error (the deferred Qt deletions of the test)
            recorder.finish()

        def addSuccess(self, test):
            super().addSuccess(test)
            recorder.event(PASSED, test)

        def addError(self, test, err):
            super().addError(test, err)
            recorder.event(ERROR, test, err[1])

        def addFailure(self, test, err):
            super().addFailure(test, err)
            recorder.event(FAILED, test, err[1])

        def addSkip(self, test, reason):
            super().addSkip(test, reason)
            recorder.event(SKIPPED, test, reason)

        def addExpectedFailure(self, test, err):
            super().addExpectedFailure(test, err)
            recorder.event(XFAILED, test, err[1])

        def addUnexpectedSuccess(self, test):
            super().addUnexpectedSuccess(test)
            recorder.event(XPASSED, test)

        def addSubTest(self, test, subtest, err):
            super().addSubTest(test, subtest, err)
            if err is not None:
                recorder.event(FAILED if issubclass(err[0], test.failureException) else ERROR, subtest, err[1])

    return RecordingResult


def read_record(path) -> dict:
    """The parts of one record file; a line cut short by the end of a process is left out and is missed later."""
    record = {"path": str(path), "header": None, "begin": None, "end": None, "exit": None, "rows": [], "fixtures": []}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        kind = row.get("event")
        if kind is None:
            record["rows"].append(row)
        elif kind == "fixture":
            record["fixtures"].append(row)
        else:
            record["header" if kind == "manifest" else kind] = row
    return record


# ------------------------------------------------------------------------------------------------ what a run proves


def _named(items) -> str:
    items = list(items)
    return "; ".join(map(str, items[:MAX_NAMED])) + (f"; and {len(items) - MAX_NAMED} more" if len(items) > MAX_NAMED else "")


def _fixture_skips(record) -> tuple:
    """(Counter of classes, Counter of modules) whose fixture raised SkipTest."""
    classes, modules = Counter(), Counter()
    for row in record["fixtures"]:
        found = re.fullmatch(r"(setUpClass|setUpModule) \((.+)\)", row["name"])
        if row["outcome"] == SKIPPED and found:
            (classes if found[1] == "setUpClass" else modules)[found[2]] += 1
    return classes, modules


def check_record(record, first) -> tuple:
    """({occurrence: (outcome, reason, skips)}, problems) of one record. ``first``: the number of the first occurrence of
    every unit. What the unit list assigns must be finished once each, or be left out by a recorded fixture skip."""
    problems, results = [], {}
    header = record["header"]
    manifest, units = header["manifest"], header["units"]
    label = "shard {}/{}".format(*header["shard"])
    expected = {first[u] + k: (u, *row) for u in units for k, row in enumerate(manifest[u][1])}
    for row in record["rows"]:
        known = expected.get(row["o"])
        if known is None or known[1] != row["id"]:
            problems.append(f"{label}: {row['id']} ran but is not assigned to it")
        elif row["o"] in results:
            problems.append(f"{label}: occurrence {row['o']} ({row['id']}) has two results")
        else:
            results[row["o"]] = (row["outcome"], row["reason"], row["skips"])
    bad = [f"{expected[o][1]} ({r[0]}: {r[1]})" for o, r in results.items() if r[0] not in GOOD]
    if bad:
        problems.append(f"{label}: {len(bad)} test(s) failed: {_named(bad)}")
    broken = [f"{row['name']} ({row['reason']})" for row in record["fixtures"] if row["outcome"] != SKIPPED]
    if broken:
        problems.append(f"{label}: fixture(s) failed: {_named(broken)}")
    classes, modules = _fixture_skips(record)
    groups = defaultdict(list)
    for o, (unit, _id, cls) in expected.items():
        groups[unit, cls].append(o)
    missing = []
    for (unit, cls), numbers in groups.items():
        absent = [o for o in numbers if o not in results]
        if not absent:
            continue
        module = cls.rsplit(".", 1)[0]
        whole = len(absent) == len(numbers)  # a fixture that skips leaves out all tests of its class
        if whole and classes[cls]:
            classes[cls] -= 1
        elif not (whole and modules[module]):
            missing += [expected[o][1] for o in absent]
            continue
        results.update({o: (NOT_STARTED, "", 0) for o in absent})
    if missing:
        problems.append(f"{label}: {len(missing)} assigned test(s) have no result: {_named(missing)}")
    end, exit_code = record["end"], (record["exit"] or {}).get("code")
    if record["begin"] is None or end is None:
        problems.append(f"{label}: the run did not finish (a crash, a kill or a timeout)")
    elif not end["successful"] or end["tests_run"] != len(record["rows"]):
        problems.append(f"{label}: unittest ended with successful={end['successful']}, {end['tests_run']} test(s) run, "
                        f"{len(record['rows'])} recorded")
    if exit_code != 0:
        problems.append(f"{label}: the exit code of the test process is {'not recorded' if exit_code is None else exit_code}")
    return results, problems


def verify_records(records, count: int) -> dict:
    """What the records of one Python version prove. ``problems`` empty: a complete run without a failure."""
    out = {"problems": [], "results": {}, "manifest": None, "digest": None, "python": None, "shards": {}}
    problems = out["problems"]
    usable = []
    for record in records:
        if record["header"] is None:
            problems.append(f"{record['path']}: no manifest: the shard ended before discovery was finished")
        else:
            usable.append(record)
    places = Counter(tuple(r["header"]["shard"]) for r in usable)
    absent = [k for k in range(1, count + 1) if not places[k, count]]
    if absent:
        problems.append(f"no record of shard(s) {', '.join(map(str, absent))} of {count}: NOT_RUN")
    strange = [f"{k}/{n}" for (k, n), times in places.items() if n != count or times > 1]
    if strange:
        problems.append(f"unexpected or repeated shard record(s): {', '.join(strange)}")
    if not usable:
        return out
    head = usable[0]["header"]
    if any((r["header"]["digest"], r["header"]["sha"], r["header"]["python_full"])
           != (head["digest"], head["sha"], head["python_full"]) or digest(r["header"]["manifest"]) != r["header"]["digest"]
           for r in usable):
        problems.append("the shards do not agree on the discovered tests, the commit or the Python version")
        return out
    manifest = head["manifest"]
    out.update(manifest=manifest, digest=head["digest"], python=head["python_full"], sha=head["sha"])
    assigned = Counter(u for r in usable for u in r["header"]["units"])
    wrong = [manifest[u][0] for u in range(len(manifest)) if assigned[u] != 1]
    if wrong:
        problems.append(f"{len(wrong)} test file(s) are not assigned to exactly one shard: {_named(wrong)}")
    first, total = [], 0
    for _name, rows in manifest:
        first.append(total)
        total += len(rows)
    out["discovered"] = total
    for record in usable:
        results, found = check_record(record, first)
        problems += found
        out["results"].update(results)
        out["shards"][record["header"]["shard"][0]] = timing(record, first)
    # the statement itself, on its own: the multiset of the ids with a result is the multiset of the discovered ids
    ids = [test_id for _name, rows in manifest for test_id, _cls in rows]
    if Counter(ids[o] for o in out["results"]) != Counter(ids):
        problems.append(f"{total - len(out['results'])} of {total} discovered occurrence(s) have no accepted result")
    return out


def timing(record, first) -> dict:
    """The seconds of the shard and of each of its units. The time of a unit runs from the last result of the unit before
    it to its own last result, so its fixtures count."""
    begin, end = record["begin"], record["end"]
    manifest = record["header"]["manifest"]
    unit_of = {first[u] + k: u for u in record["header"]["units"] for k in range(len(manifest[u][1]))}
    last = {}
    for row in record["rows"]:
        if row["o"] in unit_of:
            last[unit_of[row["o"]]] = row["time"]
    seconds, before = {}, begin["time"] if begin else None
    for u in record["header"]["units"]:
        if u in last and before is not None:
            seconds[manifest[u][0]] = round(last[u] - before, 2)
            before = last[u]
    return {"begin": begin and begin["time"], "end": end and end["time"], "units": seconds, "tests": len(record["rows"]),
            "seconds": round(end["time"] - begin["time"], 1) if begin and end else None}


def accounting(facts) -> dict:
    outcomes = Counter(outcome for outcome, _reason, _skips in facts["results"].values())
    ids = Counter(test_id for _name, rows in facts["manifest"] or [] for test_id, _cls in rows)
    return {"discovered": facts.get("discovered", 0), "distinct_ids": len(ids), "extra_occurrences_of_an_id": sum(ids.values()) - len(ids),
            **{name: outcomes[name] for name in (*SEVERITY, NOT_STARTED)},
            "of_the_skipped_" + WINDOWS_ONLY: sum(WINDOWS_ONLY in reason for outcome, reason, _skips in facts["results"].values()
                                                  if outcome == SKIPPED)}


def compare_runs(serial, parallel) -> list:
    """The differences between the serial and the parallel run of one commit: the tests, their outcomes and their skips."""
    if serial["manifest"] is None or parallel["manifest"] is None:
        return ["there are not two runs to compare"]
    if (serial["digest"], serial["python"], serial["sha"]) != (parallel["digest"], parallel["python"], parallel["sha"]):
        return ["the two runs differ in the discovered tests, the Python version or the commit"]
    ids = [test_id for _name, rows in serial["manifest"] for test_id, _cls in rows]
    found = []
    for o, test_id in enumerate(ids):
        a, b = (run["results"].get(o, ("no result", "", 0)) for run in (serial, parallel))
        if (a[0], a[2]) != (b[0], b[2]):
            found.append(f"{test_id}: serial {a[0]} ({a[2]} skip(s)), parallel {b[0]} ({b[2]} skip(s))")
    return found


def other_reasons(serial, parallel) -> list:
    """Tests that both runs skipped with different words (a path, a number): named for the reader, no difference in what ran."""
    both = ((o, a, parallel["results"].get(o)) for o, a in serial["results"].items())
    return [f"occurrence {o}: '{a[1]}' and '{b[1]}'" for o, a, b in both if b and a[0] == b[0] == SKIPPED and a[1] != b[1]]


# ------------------------------------------------------------------------------------------------ command line


def _records(folder, python: str) -> list:
    found = [read_record(path) for path in sorted(Path(folder).glob("**/occurrences.jsonl"))]
    return [r for r in found if r["header"] is None and f"-{python}" in r["path"] or r["header"] and r["header"]["python"] == python]


def _say(kind: str, title: str, text: str) -> None:
    clean = text.replace("%", "%25").replace("\r", " ").replace("\n", " ")
    name = title.replace("%", "%25").replace(":", "%3A").replace(",", "%2C")  # they would end the title
    print(f"::{kind} title={name}::{clean}", flush=True)
    target = os.environ.get("GITHUB_STEP_SUMMARY")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(f"**{title}**: {text}\n\n")


def _account_text(facts) -> str:
    return ", ".join(f"{key.replace('_', ' ')} {value}" for key, value in accounting(facts).items())


def _times_text(facts) -> str:
    known = {k: s["seconds"] for k, s in sorted(facts["shards"].items()) if s["seconds"] is not None}
    if not known:
        return "no complete shard"
    return (f"longest shard {max(known.values()):.0f} s, sum {sum(known.values()):.0f} s; "
            + ", ".join(f"{k}: {value:.0f} s ({facts['shards'][k]['tests']} tests)" for k, value in known.items()))


def verify(folder, count: int, pythons, jobs: str = "", timings_out=None, min_tests: int = 1) -> int:
    failed, measured = False, defaultdict(list)
    if jobs and jobs != "success":
        failed = True
        _say("error", "parallel full suite: jobs", f"the shard jobs ended with '{jobs}'; every shard job has to succeed")
    for python in pythons:
        facts = verify_records(_records(folder, python), count)
        if facts.get("discovered", 0) < min_tests:
            facts["problems"].append(f"{facts.get('discovered', 0)} test(s) discovered; at least {min_tests} are required")
        failed = failed or bool(facts["problems"])
        title = f"parallel full suite, Python {python}: {'FAIL' if facts['problems'] else 'PASS'}"
        _say("error" if facts["problems"] else "notice", title, f"{_account_text(facts)}. Every discovered occurrence has to be "
             "accounted for once; skipped and not started tests are not passes." + "".join(f" PROBLEM: {p}." for p in facts["problems"][:8]))
        _say("notice", f"parallel shard times, Python {python}", _times_text(facts))
        units = {name: value for shard in facts["shards"].values() for name, value in shard["units"].items()}
        for name, value in units.items():
            measured[name].append(value)
        _say("notice", f"seconds by test file, Python {python}", " ".join(
            f"{name[5:] if name.startswith('test_') else name}={value:.0f}" for name, value in
            sorted(units.items(), key=lambda item: -item[1]) if value >= 1.0))
    if timings_out:
        Path(timings_out).write_text(json.dumps({"seconds": {name: round(sum(v) / len(v), 1) for name, v in sorted(measured.items())}},
                                                indent=1) + "\n", encoding="utf-8")
    return 1 if failed else 0


def compare(serial_folder, parallel_folder, count: int, pythons) -> int:
    failed = False
    for python in pythons:
        serial = verify_records(_records(serial_folder, python), 1)
        parallel = verify_records(_records(parallel_folder, python), count)
        found = compare_runs(serial, parallel)
        problems = [f"serial: {p}" for p in serial["problems"]] + [f"parallel: {p}" for p in parallel["problems"]]
        failed = failed or bool(found or problems)
        same = accounting(serial) == accounting(parallel)
        words = other_reasons(serial, parallel)
        _say("error" if found or problems else "notice",
             f"serial against parallel, Python {python}: {'DIFFERENT' if found or problems else 'EQUIVALENT'}",
             f"manifest {str(serial['digest'])[:12]} and {str(parallel['digest'])[:12]}, commit {serial.get('sha')}; accounting "
             f"{'equal' if same else 'NOT equal'}. Serial: {_account_text(serial)}. Parallel: {_account_text(parallel)}. "
             f"{len(found)} difference(s)." + (f" {_named(found)}" if found else "")
             + (f" {len(words)} skip(s) with other words: {_named(words)}." if words else "") + "".join(f" PROBLEM: {p}." for p in problems[:8]))
        one = [s["seconds"] for s in serial["shards"].values() if s["seconds"]]
        many = [s["seconds"] for s in parallel["shards"].values() if s["seconds"]]
        if one and many:
            spread = [s[key] for s in parallel["shards"].values() for key in ("begin", "end") if s[key]]
            _say("notice", f"serial against parallel run time, Python {python}",
                 f"tests only: serial {one[0]:.0f} s; parallel longest shard {max(many):.0f} s (speed-up {one[0] / max(many):.1f}), "
                 f"first start to last end {max(spread) - min(spread):.0f} s, sum of the shards {sum(many):.0f} s "
                 f"({sum(many) / one[0]:.2f} of the serial time)")
            units = next(iter(serial["shards"].values()))["units"]
            _say("notice", f"serial seconds by test file, Python {python}", " ".join(
                f"{name[5:] if name.startswith('test_') else name}={value:.0f}" for name, value in
                sorted(units.items(), key=lambda item: -item[1]) if value >= 5.0))
    return 1 if failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("verify", "compare"):
        sub = commands.add_parser(name)
        if name == "compare":
            sub.add_argument("serial")
        sub.add_argument("folder")
        sub.add_argument("--shards", type=int, required=True)
        sub.add_argument("--python", action="append", required=True)
    commands.choices["verify"].add_argument("--jobs", default="", help="the result of the shard jobs, as GitHub says it")
    commands.choices["verify"].add_argument("--timings-out")
    commands.choices["verify"].add_argument("--min-tests", type=int, default=1, help="fewer discovered tests are a failure")
    args = parser.parse_args(argv)
    if args.command == "verify":
        return verify(args.folder, args.shards, args.python, args.jobs, args.timings_out, args.min_tests)
    return compare(args.serial, args.folder, args.shards, args.python)


if __name__ == "__main__":
    sys.exit(main())
