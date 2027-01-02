"""AUDIT-FIX-01: how a research result is written to disk without losing a file that is already there. No Qt.

An export is one file, a JSON record with a readable .txt beside it, or the .txt and .csv files for a manual Abaqus run. Before anything is written, every destination is
resolved and checked: it has the ending of its kind, it is not a source or project file under any name (path spelling,
symbolic link or hard link), and a file that exists there is replaced only when the caller names it in ``overwrite``.

The complete content is then staged in temporary files beside the destinations, flushed and read back. Each destination is
replaced atomically. When a later file of a pair fails, the files already replaced get their earlier content back and new
ones are removed; when that is impossible the earlier content stays in a ``.bak`` file which the error names.

Limitation: two files cannot be replaced in one atomic step. If the process or the machine stops between the two
replacements, the JSON record may be new while the .txt is the earlier one (or missing). Neither file is ever partial, and
the earlier content is in the ``.bak`` files beside them; leftover ``.tmp`` and ``.bak`` files are not removed later.

PMI-01B: a record is strict JSON, which has no NaN and no Infinity. An undefined number is written as null, and its place
and what it was are listed under ``non_finite_values``; a record without one is written exactly as before.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
import shutil
from typing import Any, Iterable, Mapping, Sequence
import uuid

JSON_SUFFIX, TEXT_SUFFIX, TABLE_SUFFIX = ".json", ".txt", ".csv"

# refusal codes
WRONG_NAME = "EXPORT_WRONG_NAME"
PROTECTED = "EXPORT_PROTECTED_FILE"
COLLISION = "EXPORT_DESTINATIONS_COLLIDE"
EXISTS = "EXPORT_DESTINATION_EXISTS"

_SOURCE_KEYS = ("path", "inp", "dat", "unv", "odb", "evidence_location")


class ExportRefused(ValueError):
    """Nothing was written; ``code`` names the reason and the message is for the user."""

    def __init__(self, code: str, text: str) -> None:
        super().__init__(text)
        self.code = code


def named_sources(value: Any) -> tuple:
    """The source files a document names (``path``, ``*_path``, ``inp``, ...). None of them is opened."""
    found: list = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            if isinstance(item, (str, Path)):
                if str(item).strip() and isinstance(key, str) and (key in _SOURCE_KEYS or key.endswith("_path")):
                    found.append(str(item))
            else:
                found.extend(named_sources(item))
    elif isinstance(value, (list, tuple)):
        for item in value:
            found.extend(named_sources(item))
    return tuple(dict.fromkeys(found))


def _resolved(path) -> Path:
    try:
        return Path(path).resolve()
    except (OSError, RuntimeError) as error:  # a loop of links
        raise ExportRefused(WRONG_NAME, f"{path} cannot be resolved: {error}.") from error


def _same_file(target: Path, other) -> bool:
    try:
        if target == Path(other).resolve():
            return True
        return os.path.samefile(target, other)
    except (OSError, RuntimeError, ValueError):  # one of them does not exist, or is not a path at all
        return False


def _check(paths: Sequence, protected: Iterable) -> list:
    """The resolved destinations. The ending asked for is the ending of the file really written, behind any link."""
    protected = [item for item in protected if item]
    targets = []
    for path in (Path(item) for item in paths):
        target = _resolved(path)
        suffix = path.suffix.lower()
        if suffix not in (JSON_SUFFIX, TEXT_SUFFIX, TABLE_SUFFIX) or target.suffix.lower() != suffix or ":" in target.name:
            raise ExportRefused(WRONG_NAME, f"{path.name} is not a {JSON_SUFFIX}, {TEXT_SUFFIX} or {TABLE_SUFFIX} file; it is "
                                            "not written.")
        if any(_same_file(target, item) for item in protected):
            raise ExportRefused(PROTECTED, f"{path.name} is a source or project file in use; it is not overwritten. "
                                           "Choose another name.")
        if any(_same_file(target, other) for other in targets):
            raise ExportRefused(COLLISION, f"{path.name} is the same file as another file of this export. Choose another name.")
        if target.exists() and not target.is_file():
            raise ExportRefused(WRONG_NAME, f"{path.name} exists and is not a file.")
        targets.append(target)
    return targets


def pair_of(path) -> tuple:
    """(the JSON file, the readable text beside it)."""
    path = Path(path)
    if path.suffix.lower() != JSON_SUFFIX:
        raise ExportRefused(WRONG_NAME, f"{path.name} is not a {JSON_SUFFIX} file; it is not written.")
    return path, path.with_suffix(TEXT_SUFFIX)


def existing_files(paths: Sequence, protected: Iterable = ()) -> tuple:
    """The destinations that exist, to be asked about before a write. Raises ``ExportRefused`` for one never allowed."""
    return tuple(target for target in _check(paths, protected) if target.exists())


def _stage(temporary: Path, data: bytes) -> None:
    with open(temporary, "xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    if temporary.read_bytes() != data:
        raise OSError(f"{temporary.name} could not be read back as it was written")


def _move_new(temporary: Path, target: Path) -> None:
    """Give a staged file its name; a file that has appeared there meanwhile is never replaced."""
    if os.name == "nt":
        os.rename(temporary, target)  # refuses an existing name on Windows
        return
    try:
        os.link(temporary, target)
    except FileExistsError:
        raise
    except OSError:  # a file system without hard links
        if target.exists():
            raise FileExistsError(f"{target.name} has appeared meanwhile") from None
        os.replace(temporary, target)


def _restore(done: list) -> list:
    """Undo the replacements made, last first; what could not be undone, in words."""
    problems = []
    for target, backup in reversed(done):
        try:
            if backup is None:
                target.unlink(missing_ok=True)
            else:
                os.replace(backup, target)
        except OSError as error:
            problems.append(f"{target.name} was not put back ({error})"
                            + (f"; its earlier content is in {backup}" if backup is not None else ""))
    return problems


def write_files(files: Sequence, protected: Iterable = (), overwrite: Iterable = ()) -> None:
    """Write [(path, bytes)] all or nothing, as the module says. Raises ``ExportRefused`` or ``OSError``."""
    targets = _check([path for path, _data in files], protected)
    agreed = [_resolved(item) for item in overwrite]
    existing = [target for target in targets if target.exists()]
    refused = [target.name for target in existing if target not in agreed]
    if refused:
        raise ExportRefused(EXISTS, "Not written, the file already exists: " + ", ".join(refused) + ".")
    for target in existing:
        if not os.access(target, os.W_OK):
            raise PermissionError(f"{target.name} is read-only")
    mark = uuid.uuid4().hex
    staged = [target.with_name(f"{target.name}.{mark}.tmp") for target in targets]
    backups = {target: target.with_name(f"{target.name}.{mark}.bak") for target in existing} if len(targets) > 1 else {}
    done: list = []
    keep_backups = False
    try:
        for temporary, target, (_path, data) in zip(staged, targets, files):
            _stage(temporary, data)
            if target in existing:
                shutil.copymode(target, temporary)
        for target, backup in backups.items():
            shutil.copy2(target, backup)
        for temporary, target in zip(staged, targets):
            if target in existing:
                os.replace(temporary, target)
            else:
                _move_new(temporary, target)
            done.append((target, backups.get(target)))
    except BaseException as error:
        problems = _restore(done)
        if problems:
            keep_backups = True
            raise OSError(f"{error}. " + "; ".join(problems)) from error
        raise
    finally:
        for leftover in staged + ([] if keep_backups else list(backups.values())):
            try:
                leftover.unlink(missing_ok=True)
            except OSError:
                pass


def _text_bytes(text: str) -> bytes:
    return text.replace("\n", os.linesep).encode("utf-8")  # as Path.write_text wrote the exports before


NON_FINITE = "non_finite_values"
_NAMED = {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf}


def _without_non_finite(value: Any, place: tuple, found: list) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        found.append({"path": list(place), "value": "NaN" if math.isnan(value) else "Infinity" if value > 0 else "-Infinity"})
        return None
    if isinstance(value, dict):  # record numbers are the only other keys
        return {key: _without_non_finite(item, (*place, key if isinstance(key, str) else str(key)),
                                         found) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_without_non_finite(item, (*place, index), found) for index, item in enumerate(value)]
    return value


def _json_text(document: Any) -> str:
    found: list = []
    strict = _without_non_finite(document, (), found)
    if found:
        if not isinstance(strict, dict) or NON_FINITE in strict:
            raise ValueError("an undefined number cannot be marked in this record")
        strict[NON_FINITE] = found
    return json.dumps(strict, indent=1, default=str, ensure_ascii=False, allow_nan=False)


def restore_non_finite(document: dict) -> dict:
    """The record with the undefined numbers it lists put back, each where the file holds null. ``ValueError`` when the
    list does not fit the record."""
    if NON_FINITE not in document:
        return document
    listed = document.pop(NON_FINITE)
    try:
        for item in listed:
            *parents, last = item["path"]
            holder = document
            for step in parents:
                holder = holder[step]
            if holder[last] is not None:
                raise ValueError("not null")
            holder[last] = _NAMED[item["value"]]
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise ValueError(f"its list of undefined numbers does not fit it ({type(error).__name__}).") from None
    return document


def write_json(document: Mapping, path, protected: Iterable = (), overwrite: Iterable = ()) -> Path:
    """One JSON record. The source files the document names are protected as well."""
    path = Path(path)
    if path.suffix.lower() != JSON_SUFFIX:
        raise ExportRefused(WRONG_NAME, f"{path.name} is not a {JSON_SUFFIX} file; it is not written.")
    write_files([(path, _text_bytes(_json_text(document)))], (*protected, *named_sources(document)), overwrite)
    return path


def write_text(text: str, path, protected: Iterable = (), overwrite: Iterable = ()) -> Path:
    """One readable text file."""
    path = Path(path)
    if path.suffix.lower() != TEXT_SUFFIX:
        raise ExportRefused(WRONG_NAME, f"{path.name} is not a {TEXT_SUFFIX} file; it is not written.")
    write_files([(path, _text_bytes(text))], protected, overwrite)
    return path


def write_pair(document: Mapping, text: str, path, protected: Iterable = (), overwrite: Iterable = ()) -> tuple:
    """(the JSON record, the readable text beside it), both or neither."""
    record, readable = pair_of(path)
    write_files([(record, _text_bytes(_json_text(document))), (readable, _text_bytes(text))],
                (*protected, *named_sources(document)), overwrite)
    return record, readable


__all__ = ["COLLISION", "EXISTS", "ExportRefused", "JSON_SUFFIX", "PROTECTED", "TABLE_SUFFIX", "TEXT_SUFFIX", "WRONG_NAME",
           "existing_files", "named_sources", "pair_of", "restore_non_finite", "write_files", "write_json", "write_pair", "write_text"]
