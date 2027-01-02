"""ABM-PLATE-H-01: the measured thickness of one rectangular plate: table, checks, statistics and a simple profile
(no Qt, no solver).

The profile is ``h = c0 + c1 X + c2 Y`` (or a part of it, or the second order as an extra option) with ``X = 2x/a - 1`` and
``Y = 2y/b - 1``. Nothing is invented: a missing coordinate, an unclear unit, an ambiguous decimal mark or an insufficient set of
points is a stated refusal of the variable-thickness model, and the uniform model stays available."""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import math
import re
from typing import Mapping, Optional, Sequence

import numpy as np

from domain.plate_thickness import ThicknessShape, area_mean, evaluate_terms, extrema
from services import registered_ritz_estimation as rre
from services import research_frequency_tuning as rft

SCHEMA = "plate-thickness-profile/1"
EXPORT_KEY = "thickness_profile"
ALONG_X, ALONG_Y, PLANE, QUADRATIC = "X", "Y", "PLANE", "QUADRATIC"
BASES = {ALONG_X: ((0, 0), (1, 0)), ALONG_Y: ((0, 0), (0, 1)), PLANE: ((0, 0), (1, 0), (0, 1)),
         QUADRATIC: ((0, 0), (1, 0), (0, 1), (2, 0), (1, 1), (0, 2))}
BASIS_NAMES = {ALONG_X: "linear along the length", ALONG_Y: "linear along the width", PLANE: "inclined plane",
               QUADRATIC: "second order"}
EDGES = {"y=0": "along the length at y = 0", "x=a": "along the width at x = a", "y=b": "along the length at y = b",
         "x=0": "along the width at x = 0"}
CORNERS = {"00": "(0, 0)", "a0": "(a, 0)", "ab": "(a, b)", "0b": "(0, b)"}
TO_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "um": 1.0e-3, "µm": 1.0e-3, "μm": 1.0e-3, "in": 25.4}
COLUMNS = ("point_id", "x_mm", "y_mm", "thickness_mm", "edge", "distance_mm", "from_corner", "repeat_id", "sigma_mm", "note")
LENGTHS = {"x": "x_mm", "y": "y_mm", "thickness": "thickness_mm", "h": "thickness_mm", "distance": "distance_mm",
           "sigma": "sigma_mm"}
TEXTS = {"point_id": "point_id", "point": "point_id", "id": "point_id", "edge": "edge", "from_corner": "from_corner",
         "repeat_id": "repeat_id", "repeat": "repeat_id", "note": "note"}
SAME_PLACE_MM = 1.0e-3  # positions closer than this are one place (numerical)
RANK_TOLERANCE = 1.0e-8  # relative singular value below which the points do not determine the profile (numerical)
UNIT_FACTOR = 5.0  # a mean thickness this far from the entered one is a unit mistake, not a profile
INSIDE_ASSUMED = ("All points lie on the edges. Inside the plate the profile is assumed: a bulge such as (1 - X²)(1 - Y²) is zero on "
                  "every edge and cannot be seen by these points. An independent measurement at the centre and the quarter points "
                  "would check it.")


@dataclass(frozen=True)
class Point:
    point_id: str
    x_mm: float
    y_mm: float
    thickness_mm: float
    repeat_id: str = ""
    sigma_mm: Optional[float] = None
    edge: str = ""
    note: str = ""


@dataclass(frozen=True)
class Placement:
    """How the coordinates of the table lie on the plate: the plate corner at which the table has its origin, and whether the
    table's x runs along the plate width. A statement about the table only: the material axes do not turn with it."""

    corner: str = "00"
    swapped: bool = False
    confirmed: bool = False

    @property
    def plain(self) -> bool:
        return self.corner == "00" and not self.swapped


@dataclass(frozen=True)
class Profile:
    """The entered facts. Everything else (``evaluate``) follows from them."""

    points: tuple
    length_mm: float
    width_mm: float
    basis: str = PLANE
    placement: Placement = Placement()
    weights_reason: str = ""  # why the stated sigmas may weight the points; "": every place counts alike
    source: str = ""
    viewed_from: str = ""  # the side of the plate the table was written from, in the user's words

    @property
    def identity(self) -> str:
        return hashlib.sha256(json.dumps(_facts(self), sort_keys=True).encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------------------------ the table


def perimeter_template(per_side: int = 5) -> list:
    """Empty rows for a measurement along the four sides: the side is named, no coordinate and no thickness is filled in."""
    return [{"point_id": f"{edge} #{k}", "edge": edge} for edge in EDGES for k in range(1, per_side + 1)]


def _number(text: str) -> float:
    """A plain number with one decimal mark. Anything that could be read in two ways is refused."""
    text = str(text).strip().replace("\u00a0", "").replace("\u2212", "-")
    if not re.fullmatch(r"[+-]?(\d+([.,]\d*)?|[.,]\d+)([eE][+-]?\d+)?", text):
        raise ValueError(f"'{text}' is not a number with one decimal mark")
    return float(text.replace(",", "."))


def _split(line: str, delimiter: str) -> list:
    return [cell.strip().strip('"').strip() for cell in line.split(delimiter)]


def read_table(text: str) -> tuple:
    """(rows, problems) of a CSV text or a pasted table. ``rows``: [{column: text, "row": line number}] in millimetres. The
    header names the unit of every length (x_mm, y_mm, thickness_um, ...); a length without a unit is refused. Delimiter: a tab,
    else a semicolon, else a comma; with a comma between the columns a decimal comma cannot be told apart and is refused."""
    lines = [(k, line) for k, line in enumerate(str(text).lstrip("\ufeff").splitlines(), start=1) if line.strip()]
    if not lines:
        return [], ["The table is empty."]
    head = lines[0][1]
    delimiter = "\t" if "\t" in head else ";" if ";" in head else ","
    columns, problems = [], []
    for name in _split(head.lower(), delimiter):
        plain = re.sub(r"[\s\[\]()]+", "_", name).strip("_")
        if plain in TEXTS:
            columns.append((TEXTS[plain], None))
            continue
        base, _mark, unit = plain.rpartition("_")
        if base in LENGTHS and unit in TO_MM:
            columns.append((LENGTHS[base], TO_MM[unit]))
        elif plain in LENGTHS or base in LENGTHS:
            problems.append(f"Row {lines[0][0]}: the column '{name}' does not state its unit (for example {plain}_mm).")
        else:
            problems.append(f"Row {lines[0][0]}: the column '{name}' is not known. Columns: " + ", ".join(COLUMNS) + ".")
    names = [name for name, _factor in columns]
    if len(set(names)) != len(names):
        problems.append(f"Row {lines[0][0]}: a column is given twice.")
    if "thickness_mm" not in names and not problems:
        problems.append(f"Row {lines[0][0]}: there is no thickness column.")
    if problems:
        return [], problems
    rows, marks = [], set()
    for number, line in lines[1:]:
        cells = _split(line, delimiter)
        if len(cells) != len(columns):
            problems.append(f"Row {number}: {len(cells)} values for {len(columns)} columns." + (
                " A comma separates the columns here, so it cannot also be the decimal mark: use points or semicolons."
                if delimiter == "," and len(cells) > len(columns) else ""))
            continue
        row = {"row": number}
        for (name, factor), cell in zip(columns, cells):
            if factor is not None and cell:
                try:
                    value = _number(cell)
                except ValueError as error:
                    problems.append(f"Row {number}, {name}: {error}.")
                    continue
                marks.update(mark for mark in ".," if mark in cell)
                cell = cell if factor == 1.0 else repr(value * factor)
            row[name] = cell
        rows.append(row)
    if len(marks) > 1:
        problems.append("The table uses both a point and a comma as the decimal mark; it is not clear which is meant.")
    return ([] if problems else rows), problems


def _on_edge(row: Mapping, length: float, width: float) -> tuple:
    edge, corner = str(row.get("edge", "")).strip(), str(row.get("from_corner", "")).strip()
    if edge not in EDGES:
        raise ValueError("a distance along a side needs the side: " + ", ".join(EDGES))
    ends = {"y=0": ("00", "a0"), "x=a": ("a0", "ab"), "y=b": ("0b", "ab"), "x=0": ("00", "0b")}[edge]
    if corner not in ends:
        raise ValueError(f"a distance along {edge} needs its start corner ({' or '.join(ends)})")
    size = length if edge in ("y=0", "y=b") else width
    along = _number(row["distance_mm"])
    along = along if corner == ends[0] else size - along
    return {"y=0": (along, 0.0), "y=b": (along, width), "x=0": (0.0, along), "x=a": (length, along)}[edge]


def points_of(rows: Sequence[Mapping], length_mm: float, width_mm: float) -> tuple:
    """(points, problems) of table rows; completely empty rows of the template are passed over, never filled."""
    points, problems = [], []
    for k, row in enumerate(rows, start=1):
        number = row.get("row", k)
        given = {key: str(row.get(key, "") or "").strip() for key in COLUMNS}
        if not any(given[key] for key in ("x_mm", "y_mm", "thickness_mm", "distance_mm")):
            continue
        try:
            if given["distance_mm"]:
                if given["x_mm"] or given["y_mm"]:
                    raise ValueError("give either x and y, or a distance along a side")
                x, y = _on_edge(given, length_mm, width_mm)
            else:
                for key in ("x_mm", "y_mm"):
                    if not given[key]:
                        raise ValueError(f"{key} is missing")
                x, y = _number(given["x_mm"]), _number(given["y_mm"])
            if not given["thickness_mm"]:
                raise ValueError("thickness_mm is missing")
            points.append(Point(given["point_id"] or str(k), x, y, _number(given["thickness_mm"]), given["repeat_id"],
                                _number(given["sigma_mm"]) if given["sigma_mm"] else None, given["edge"], given["note"]))
        except ValueError as error:
            problems.append(f"Row {number} ({given['point_id'] or 'no name'}): {error}.")
    return tuple(points), problems


# ------------------------------------------------------------------------------------------------------------ the profile


def _placed(profile: Profile) -> np.ndarray:
    """(n, 2) positions on the plate in mm."""
    table = np.array([[p.x_mm, p.y_mm] for p in profile.points], dtype=float).reshape(-1, 2)
    if profile.placement.swapped:
        table = table[:, ::-1]
    x, y = table[:, 0], table[:, 1]
    if "a" in profile.placement.corner:
        x = profile.length_mm - x
    if "b" in profile.placement.corner:
        y = profile.width_mm - y
    return np.column_stack([x, y])


def _check(profile: Profile) -> list:
    problems = []
    a, b = profile.length_mm, profile.width_mm
    if not all(isinstance(v, (int, float)) and math.isfinite(v) and v > 0.0 for v in (a, b)):
        return ["The length and the width of the plate are needed first."]
    if profile.basis not in BASES:
        problems.append("The form of the profile is not chosen.")
    if profile.placement.corner not in CORNERS:
        problems.append("The corner at the origin of the table is not chosen.")
    elif not profile.placement.plain and not profile.placement.confirmed:
        problems.append("The table is turned or mirrored against the plate: confirm its position first.")
    if not profile.points:
        return problems + ["There is no thickness measurement."]
    seen, place = set(), {}
    for p in profile.points:
        name = f"Point {p.point_id}"
        if not (math.isfinite(p.thickness_mm) and p.thickness_mm > 0.0):
            problems.append(f"{name}: the thickness must be positive.")
        if p.sigma_mm is not None and not (math.isfinite(p.sigma_mm) and p.sigma_mm > 0.0):
            problems.append(f"{name}: sigma must be positive.")
        if (p.point_id, p.repeat_id) in seen:
            problems.append(f"{name} is listed twice; repeated measurements need different repeat_id values.")
        seen.add((p.point_id, p.repeat_id))
        at = place.setdefault(p.point_id, (p.x_mm, p.y_mm))
        if not max(abs(at[0] - p.x_mm), abs(at[1] - p.y_mm)) <= SAME_PLACE_MM:
            problems.append(f"{name} is given at two different positions.")
    if profile.placement.corner in CORNERS:
        for p, (x, y) in zip(profile.points, _placed(profile)):
            if not (-SAME_PLACE_MM <= x <= a + SAME_PLACE_MM and -SAME_PLACE_MM <= y <= b + SAME_PLACE_MM):
                problems.append(f"Point {p.point_id} lies outside the plate ({p.x_mm:g}, {p.y_mm:g} mm on {a:g} × {b:g} mm): "
                                "check the unit, the origin and the plate dimensions.")
    return problems


def _places(profile: Profile) -> list:
    """The measured places: every repeat and every second name of one place is kept and averaged there."""
    found: list = []
    for p, (x, y) in zip(profile.points, _placed(profile)):
        for item in found:
            if max(abs(item["x_mm"] - x), abs(item["y_mm"] - y)) <= SAME_PLACE_MM:
                break
        else:
            item = {"x_mm": float(x), "y_mm": float(y), "names": [], "values": [], "sigmas": []}
            found.append(item)
        item["names"].append(p.point_id)
        item["values"].append(p.thickness_mm)
        item["sigmas"].append(p.sigma_mm)
    found.sort(key=lambda item: (item["y_mm"], item["x_mm"]))  # the order of the rows never changes a number
    for item in found:
        item["mean_mm"] = math.fsum(item["values"]) / len(item["values"])
        item["scatter_mm"] = max(item["values"]) - min(item["values"])
    return found


def _design(places, basis: str, a: float, b: float) -> tuple:
    X = np.array([2.0 * p["x_mm"] / a - 1.0 for p in places])
    Y = np.array([2.0 * p["y_mm"] / b - 1.0 for p in places])
    return np.column_stack([X ** i * Y ** j for i, j in BASES[basis]]), X, Y


def _fit(places, basis: str, a: float, b: float, weighted: bool) -> dict:
    """Least squares by SVD; ``terms`` is None when the points do not determine the profile."""
    design, X, Y = _design(places, basis, a, b)
    h = np.array([p["mean_mm"] for p in places])
    w = np.ones(h.size)
    if weighted:  # the variance of a mean of repeats
        w = 1.0 / np.sqrt([sum(s * s for s in p["sigmas"]) / len(p["sigmas"]) ** 2 for p in places])
    u, s, vt = np.linalg.svd(design * w[:, None], full_matrices=False)
    rank = int(np.sum(s > RANK_TOLERANCE * s[0]))
    full = rank == design.shape[1]
    out = {"rank": rank, "needed": design.shape[1], "condition": float(s[0] / s[-1]) if full and s.size == design.shape[1] else None,
           "terms": None, "rms_mm": None, "largest_residual_mm": None, "residuals_mm": None}
    if not full:
        return out
    c = vt.T @ ((u.T @ (h * w)) / s)
    residual = h - design @ c
    out.update(terms=tuple((i, j, float(v)) for (i, j), v in zip(BASES[basis], c)),
               rms_mm=float(np.sqrt(np.mean(residual ** 2))), largest_residual_mm=float(np.max(np.abs(residual))),
               residuals_mm=[float(v) for v in residual])
    return out


def _sides(place: Mapping, a: float, b: float) -> tuple:
    near = {"y=0": place["y_mm"], "x=a": a - place["x_mm"], "y=b": b - place["y_mm"], "x=0": place["x_mm"]}
    return tuple(edge for edge, distance in near.items() if abs(distance) <= SAME_PLACE_MM)


def _grid(terms) -> np.ndarray:
    line = np.linspace(-1.0, 1.0, 21)
    return evaluate_terms(terms, line[:, None], line[None, :])


def statistics(places, points, terms=None, entered_mm: Optional[float] = None) -> dict:
    raw = np.array([p.thickness_mm for p in points], dtype=float)
    means = np.array([p["mean_mm"] for p in places], dtype=float)
    sd = float(np.std(raw, ddof=1)) if raw.size > 1 else None
    return {"measurements": int(raw.size), "places": int(means.size), "repeats": int(raw.size - means.size),
            "raw_mean_mm": float(raw.mean()), "place_mean_mm": float(means.mean()), "min_mm": float(raw.min()),
            "max_mm": float(raw.max()), "sd_mm": sd, "cv": None if sd is None else sd / float(raw.mean()),
            "largest_repeat_scatter_mm": max(p["scatter_mm"] for p in places),
            "area_mean_mm": None if terms is None else area_mean(terms, 1),
            "stiffness_mean_mm": None if terms is None else area_mean(terms, 3) ** (1.0 / 3.0),
            "entered_mm": entered_mm}


def evaluate(profile: Profile, entered_mm: Optional[float] = None) -> dict:
    """Everything that follows from the entered facts. ``terms`` (mm, in X and Y) is None and ``problems`` says why when the
    variable-thickness model cannot be used; the uniform model never depends on it."""
    out = {"problems": _check(profile), "notes": [], "terms": None, "statistics": None, "places": [], "fit": None,
           "left_out": [], "range_mm": None}
    if out["problems"]:
        return out
    a, b = float(profile.length_mm), float(profile.width_mm)
    places = _places(profile)
    sigmas = [p.sigma_mm for p in profile.points]
    weighted = bool(profile.weights_reason.strip()) and all(s is not None for s in sigmas)
    if profile.weights_reason.strip() and not weighted:
        out["problems"].append("Weights need a sigma for every measurement.")
        return out
    fit = _fit(places, profile.basis, a, b, weighted)
    out.update(places=places, fit=fit, statistics=statistics(places, profile.points, fit["terms"], entered_mm))
    mean = out["statistics"]["place_mean_mm"]
    if entered_mm is not None and not 1.0 / UNIT_FACTOR < mean / entered_mm < UNIT_FACTOR:
        out["problems"].append(f"The measured mean is {mean:.4g} mm but the entered thickness is {entered_mm:.4g} mm: check the "
                               "unit of the thickness column.")
    if fit["terms"] is None:
        out["problems"].append(f"{len(places)} measured places determine {fit['rank']} of the {fit['needed']} coefficients of the "
                               f"{BASIS_NAMES[profile.basis]} profile (for example all points on one line). Add points or "
                               "choose a simpler profile.")
        return out
    low, high = extrema(fit["terms"])
    out["range_mm"] = [low, high]
    if not low > 0.0:
        out["problems"].append(f"The fitted profile reaches {low:.4g} mm somewhere on the plate: it is not a thickness.")
    for place, value in zip(places, fit["residuals_mm"]):
        place["residual_mm"] = value
    sides = [_sides(p, a, b) for p in places]
    if len(places) == fit["needed"]:
        out["notes"].append("There are as many places as coefficients: the residuals are zero by construction and check nothing.")
    if fit["condition"] is not None and fit["condition"] > rft.CONDITION_LIMIT:
        out["notes"].append(f"The points determine the profile poorly (condition number {fit['condition']:.3g}).")
    if all(sides):
        out["notes"].append(INSIDE_ASSUMED)
    full = _grid(fit["terms"])
    for edge in EDGES:
        kept = [p for p, on in zip(places, sides) if edge not in on]
        if len(kept) == len(places):
            continue
        other = _fit(kept, profile.basis, a, b, weighted) if kept else {"terms": None}
        out["left_out"].append({"edge": edge, "places": len(places) - len(kept), "terms": other["terms"],
                                "largest_change_mm": None if other["terms"] is None else
                                float(np.max(np.abs(_grid(other["terms"]) - full))),
                                "area_mean_mm": None if other["terms"] is None else area_mean(other["terms"], 1)})
    if not out["problems"]:
        out["terms"] = fit["terms"]
    return out


def side_profile(terms, edge: str, count: int = 41) -> tuple:
    """(relative position along the side 0…1, thickness in mm)."""
    t = np.linspace(-1.0, 1.0, count)
    X, Y = {"y=0": (t, -1.0), "y=b": (t, 1.0), "x=0": (-1.0, t), "x=a": (1.0, t)}[edge]
    return (t + 1.0) / 2.0, evaluate_terms(terms, X, Y)


# ------------------------------------------------------------------------------------------------------------ the plates


def _terms_for(plate: rre.Plate, profile: Profile, facts: Optional[Mapping]) -> tuple:
    facts = evaluate(profile, plate.thickness_mm) if facts is None else facts
    problems = list(facts["problems"])
    if (profile.length_mm, profile.width_mm) != (plate.length_mm, plate.width_mm):
        problems.append("The plate dimensions changed after the thickness points were placed: check the coordinates again.")
    if problems:
        raise rre.EstimationRefused(rre.INVALID_INPUT, "The variable-thickness model is not available: " + " ".join(problems))
    return facts["terms"]


def plate_of_terms(plate: rre.Plate, terms) -> rre.Plate:
    reference, shape = ThicknessShape.from_field(terms)
    return replace(plate, thickness_mm=reference, thickness_shape=shape)


def variable_plate(plate: rre.Plate, profile: Profile, facts: Optional[Mapping] = None) -> rre.Plate:
    """Model V: the entered plate, its mass unchanged, with the thickness field in the stiffness and in the mass matrix. Its
    ``thickness_mm`` is the cube root of the area mean of h³, so every stated D is an area mean of D(x, y)."""
    return plate_of_terms(plate, _terms_for(plate, profile, facts))


def area_plate(plate: rre.Plate, profile: Profile, facts: Optional[Mapping] = None) -> rre.Plate:
    """Model U_A: uniform with the area mean thickness of the same profile, as a control."""
    return replace(plate, thickness_mm=area_mean(_terms_for(plate, profile, facts), 1), thickness_shape=None)


def physical(plate: rre.Plate) -> dict:
    """The mass check and the density that follow from the entered mass: rho = m / (integral of h dA)."""
    mean = plate.thickness_mm * (1.0 if plate.thickness_shape is None else plate.thickness_shape.mean)
    volume = plate.length_mm * plate.width_mm * mean
    low, high = (1.0, 1.0) if plate.thickness_shape is None else extrema(plate.thickness_shape.terms)
    return {"mass_g": plate.mass_g, "area_mean_mm": mean, "density_kg_m3": plate.mass_g / volume * 1.0e6,
            "stiffness_range": [low ** 3, high ** 3]}


def physical_of(length_mm: float, width_mm: float, mass_g: float, terms) -> dict:
    """``physical`` for a fitted profile and an entered mass, before there is a complete plate."""
    return physical(plate_of_terms(rre.Plate(length_mm, width_mm, 1.0, mass_g, 0.0), terms))


# ------------------------------------------------------------------------------------------------------------ saving


def _facts(profile: Profile) -> dict:
    return {"points": [{"point_id": p.point_id, "x_mm": p.x_mm, "y_mm": p.y_mm, "thickness_mm": p.thickness_mm,
                        "repeat_id": p.repeat_id, "sigma_mm": p.sigma_mm, "edge": p.edge, "note": p.note} for p in profile.points],
            "length_mm": profile.length_mm, "width_mm": profile.width_mm, "basis": profile.basis,
            "placement": {"corner": profile.placement.corner, "swapped": profile.placement.swapped,
                          "confirmed": profile.placement.confirmed},
            "weights_reason": profile.weights_reason, "source": profile.source, "viewed_from": profile.viewed_from}


def document(profile: Profile, entered_mm: Optional[float] = None) -> dict:
    facts = evaluate(profile, entered_mm)
    return {"schema": SCHEMA, "units": "mm", **_facts(profile), "identity": profile.identity,
            "coefficients_mm": None if facts["terms"] is None else [list(t) for t in facts["terms"]],
            "statistics": facts["statistics"]}


def profile_from_document(saved) -> Profile:
    """A saved profile; its coefficients must follow from its own measurements."""
    try:
        if saved["schema"] != SCHEMA or saved["units"] != "mm":
            raise ValueError("another version")
        place = saved["placement"]
        profile = Profile(tuple(Point(str(p["point_id"]), float(p["x_mm"]), float(p["y_mm"]), float(p["thickness_mm"]),
                                      str(p["repeat_id"]), None if p["sigma_mm"] is None else float(p["sigma_mm"]),
                                      str(p["edge"]), str(p["note"])) for p in saved["points"]),
                          float(saved["length_mm"]), float(saved["width_mm"]), str(saved["basis"]),
                          Placement(str(place["corner"]), bool(place["swapped"]), bool(place["confirmed"])),
                          str(saved["weights_reason"]), str(saved["source"]), str(saved["viewed_from"]))
        terms, kept = evaluate(profile)["terms"], saved["coefficients_mm"]
        if (terms is None) != (kept is None) or terms is not None and (
                [t[:2] for t in terms] != [(int(k[0]), int(k[1])) for k in kept]
                or any(abs(t[2] - float(k[2])) > 1.0e-9 * max(abs(v[2]) for v in terms) for t, k in zip(terms, kept))):
            raise ValueError("its coefficients do not follow from its measurements")
        return profile
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise rft.TuningRefused(f"The saved thickness profile is damaged ({error}).") from None


def profile_of_export(saved: Mapping, plate: rre.Plate) -> Optional[Profile]:
    """The measurements saved beside a result, checked against the thickness the result was calculated with. None for a
    uniform result; a variable-thickness result without its measurements is refused."""
    part = saved.get(EXPORT_KEY)
    if plate.thickness_shape is None:
        return None if part is None else profile_from_document(part)
    if part is None:
        raise rft.TuningRefused("The variable-thickness result holds no thickness measurements; it is not opened.")
    profile = profile_from_document(part)
    try:
        reference, shape = ThicknessShape.from_field(_terms_for(replace(plate, thickness_shape=None), profile, evaluate(profile)))
    except (rft.TuningRefused, ValueError) as error:
        raise rft.TuningRefused(f"The saved thickness profile does not fit its result ({error}).") from None
    same = abs(reference / plate.thickness_mm - 1.0) < 1.0e-9 and len(shape.terms) == len(plate.thickness_shape.terms) and all(
        p[:2] == q[:2] and abs(p[2] - q[2]) < 1.0e-9 for p, q in zip(shape.terms, plate.thickness_shape.terms))
    if not same:
        raise rft.TuningRefused("The saved result was not calculated with its saved thickness measurements; it is not opened.")
    return profile


__all__ = ["BASES", "BASIS_NAMES", "CORNERS", "EDGES", "EXPORT_KEY", "Placement", "Point", "Profile", "area_plate", "document",
           "evaluate", "perimeter_template", "physical", "physical_of", "plate_of_terms", "points_of", "profile_from_document",
           "profile_of_export", "read_table", "side_profile", "variable_plate"]
