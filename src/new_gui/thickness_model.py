"""ABM-PLATE-H-01: what both windows show of the plate thickness: the entries, the tables and the drawings (no Qt).

The entries hold what the user typed; the services decide what can be used. Nothing here fits, selects or judges."""

from __future__ import annotations

import io
import math
import textwrap
from typing import Mapping, Optional

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.tri import Triangulation
import numpy as np

from domain.plate_thickness import evaluate_terms
from services import mode_count_stability as mcs
from services import research_frequency_tuning as rft
from services import thickness_distribution as td
from services import thickness_study as ts

METHODS = ((ts.UNIFORM, "Uniform"), (ts.VARIABLE, "Measured profile"), (ts.COMPARE, "Compare both"))
METHOD_TEXT = {ts.UNIFORM: "One thickness for the whole plate: the value entered above.",
               ts.VARIABLE: "The measured profile enters the stiffness and the mass; the entered mass stays the total.",
               ts.COMPARE: "Estimates the constants with both, from the same records, ranges and rules. No method is chosen."}
COLUMNS = (("point_id", "Point"), ("x_mm", "x, mm"), ("y_mm", "y, mm"), ("thickness_mm", "Thickness, mm"), ("edge", "Side"),
           ("repeat_id", "Repeat"), ("sigma_mm", "SD, mm"), ("note", "Note"))
BASES = ((td.PLANE, "Inclined plane"), (td.ALONG_X, "Linear along the length"), (td.ALONG_Y, "Linear along the width"),
         (td.QUADRATIC, "Second order (extra)"))
CORNERS = (("00", "origin corner (0, 0)"), ("a0", "corner (a, 0)"), ("ab", "corner (a, b)"), ("0b", "corner (0, b)"))
DIMENSIONS_CHANGED = ("The plate dimensions changed after the points were entered: check the coordinates, then confirm them.")
INK, MUTED, LINE, ACCENT, GREY, WARN = "#1c2430", "#5f6b7a", "#e6e8ec", "#2563eb", "#8a94a3", "#b45309"
DPI = 100
FONT = ["Segoe UI", "DejaVu Sans"]


class ThicknessEntry:
    """What is entered about the thickness: shared by every place that shows it."""

    def __init__(self):
        self.method = ts.UNIFORM
        self.clear()

    def clear(self) -> None:
        self.rows: list = []
        self.basis, self.corner, self.swapped, self.confirmed = td.PLANE, "00", False, False
        self.weights_reason = self.source = self.viewed_from = ""
        self.placed_for: Optional[tuple] = None  # the plate size the coordinates were entered for

    def signature(self) -> tuple:
        rows = tuple(tuple(str(row.get(key, "") or "").strip() for key in (*td.COLUMNS,)) for row in self.rows)
        return (rows, self.basis, self.corner, self.swapped, self.confirmed, self.weights_reason.strip(), self.source.strip(),
                self.viewed_from.strip())

    def profile(self, length: Optional[float], width: Optional[float]) -> tuple:
        """(profile or None, problems) for the plate size entered now."""
        if not all(isinstance(v, float) and math.isfinite(v) and v > 0.0 for v in (length, width)):
            return None, ["Enter the length and the width of the plate first."]
        if self.rows and self.placed_for is not None and self.placed_for != (length, width):
            return None, [DIMENSIONS_CHANGED]
        points, problems = td.points_of(self.rows, length, width)
        if problems:
            return None, problems
        if not points:
            return None, ["Enter or import the measured thickness points."]
        return td.Profile(points, length, width, self.basis, td.Placement(self.corner, self.swapped, self.confirmed),
                          self.weights_reason.strip(), self.source.strip(), self.viewed_from.strip()), []

    def load(self, profile: td.Profile) -> None:
        """The measurements of a saved result as entries."""
        self.rows = [{"point_id": p.point_id, "x_mm": repr(p.x_mm), "y_mm": repr(p.y_mm), "thickness_mm": repr(p.thickness_mm),
                      "edge": p.edge, "repeat_id": p.repeat_id, "sigma_mm": "" if p.sigma_mm is None else repr(p.sigma_mm),
                      "note": p.note} for p in profile.points]
        self.basis, self.corner, self.swapped = profile.basis, profile.placement.corner, profile.placement.swapped
        self.confirmed, self.weights_reason = profile.placement.confirmed, profile.weights_reason
        self.source, self.viewed_from = profile.source, profile.viewed_from
        self.placed_for = (profile.length_mm, profile.width_mm)


def terms_text(terms) -> str:
    names = {(0, 0): "", (1, 0): "·X", (0, 1): "·Y", (2, 0): "·X²", (1, 1): "·X·Y", (0, 2): "·Y²"}
    return "h = " + " ".join(f"{v:{'+' if k else ''}.5g}{names[i, j]}" for k, (i, j, v) in enumerate(terms)) + " mm, X = 2x/a − 1, Y = 2y/b − 1"


def confirmation_text(method: str, profile: Optional[td.Profile], entered_mm: float) -> str:
    """What the confirmation of a calculation says about the thickness."""
    if method == ts.UNIFORM or profile is None:
        return ""
    facts = td.evaluate(profile, entered_mm)
    return ("\n\nThickness: " + ("both the uniform value and the measured profile, in two separate estimations over one search range."
                                 if method == ts.COMPARE else "the measured profile, in the stiffness and in the mass matrix.")
            + f" {facts['statistics']['places']} measured places, {td.BASIS_NAMES[profile.basis]}: {terms_text(facts['terms'])}. "
            "The entered mass stays the total mass. " + " ".join(facts["notes"]))


def _mm(value, digits: int = 4) -> str:
    return "—" if value is None else f"{value:.{digits}f} mm"


def statistics_rows(statistics: Mapping) -> tuple:
    s = statistics
    return (("Measurements", f"{s['measurements']} at {s['places']} places" + (f", {s['repeats']} repeated" if s["repeats"] else "")),
            ("Mean of all measurements", _mm(s["raw_mean_mm"])), ("Mean of the places", _mm(s["place_mean_mm"])),
            ("Lowest and highest", f"{s['min_mm']:.4f} to {s['max_mm']:.4f} mm"),
            ("Standard deviation", _mm(s["sd_mm"]) + ("" if s["cv"] is None else f" ({s['cv']:.1%} of the mean)")),
            ("Largest difference of repeats", _mm(s["largest_repeat_scatter_mm"])),
            ("Area mean of the profile", _mm(s["area_mean_mm"])),
            ("Cube root of the area mean of h³", _mm(s["stiffness_mean_mm"])),
            ("Entered uniform thickness", _mm(s["entered_mm"])))


def fit_rows(facts: Mapping, physical: Optional[Mapping] = None) -> tuple:
    fit = facts["fit"]
    rows = [("Coefficients determined", f"{fit['rank']} of {fit['needed']}"),
            ("Condition number", "—" if fit["condition"] is None else f"{fit['condition']:.3g}"),
            ("Residual, RMS and largest", f"{_mm(fit['rms_mm'])} and {_mm(fit['largest_residual_mm'])}"),
            ("Profile over the plate", "—" if facts["range_mm"] is None else f"{facts['range_mm'][0]:.4f} to {facts['range_mm'][1]:.4f} mm")]
    for left in facts["left_out"]:
        rows.append((f"Without the side {left['edge']}", "the other points do not determine the profile" if left["terms"] is None else
                     f"the profile moves by up to {left['largest_change_mm']:.4f} mm"))
    if physical is not None:
        low, high = physical["stiffness_range"]
        rows += [("Mass kept", f"{physical['mass_g']:g} g"), ("Density that follows", f"{physical['density_kg_m3']:.1f} kg/m³"),
                 ("Bending stiffness over the plate", f"{low:.3f} to {high:.3f} of its area mean")]
    return tuple(rows)


RESIDUAL_HEADERS = ("Point", "x, mm", "y, mm", "Mean, mm", "Repeat spread, mm", "Measured − profile, mm")


def residual_rows(facts: Mapping) -> tuple:
    return tuple((", ".join(dict.fromkeys(p["names"])), f"{p['x_mm']:g}", f"{p['y_mm']:g}", f"{p['mean_mm']:.4f}",
                  f"{p['scatter_mm']:.4f}", "—" if p.get("residual_mm") is None else f"{round(p['residual_mm'], 4) + 0.0:+.4f}") for p in facts["places"])


# ------------------------------------------------------------------------------------------------ tables of a comparison

USE = {rft.FIT: "Estimate", rft.HOLDOUT: "Check", rft.EXCLUDED: "Ignore"}
METHOD_HEADERS = ("Record", "Use", "Rank U", "Rank V", "Experiment, Hz", "U, Hz", "V, Hz", "U error, %", "V error, %", "MAC U", "MAC V")
LINKS = {ts.FOLLOWED: "followed", ts.AMBIGUOUS: "ambiguous", ts.CLUSTERED: "close group only", ts.LOST: "lost"}


def _hz(value) -> str:
    return "—" if value is None else f"{value:.3f}"


def _percent(value) -> str:
    return "—" if value is None else f"{round(value, 2) + 0.0:+.2f}"


def _share(value) -> str:
    return "—" if value is None else f"{value:.3f}"


def method_rows(study: Mapping, u: int = 1, v: int = 1) -> tuple:
    return tuple((str(r["record"]), USE[r["role"]], "—" if r["rank_u"] is None else str(r["rank_u"]),
                  "—" if r["rank_v"] is None else str(r["rank_v"]), _hz(r["exp_hz"]), _hz(r["u_hz"]), _hz(r["v_hz"]),
                  _percent(r["u_percent"]), _percent(r["v_percent"]), _share(r["u_mac"]), _share(r["v_mac"]))
                 for r in ts.method_rows(study, u, v))


SUMMARY_HEADERS = ("Records", "In U, in V, in both", "U: RMS", "V: RMS", "U: largest error", "V: largest error")
SUMMARY_NOTE = "Both errors are taken over the records that have a frequency in both. U_A has exactly the errors of U."


def summary_rows(study: Mapping, u: int = 1, v: int = 1) -> tuple:
    found, rows = ts.summary(ts.method_rows(study, u, v)), []

    def text(value, form) -> str:
        return "—" if value is None else form.format(value)

    for role, caption in ((rft.FIT, "Used for the estimate"), (rft.HOLDOUT, "Kept back (HOLDOUT)")):
        item = found[role]
        if not item["count_u"] and not item["count_v"]:
            rows.append((caption, "0", ts.NO_HOLDOUT, "—", "—", "—"))
            continue
        rows.append((caption, f"{item['count_u']}, {item['count_v']}, {item['count_common']}", text(item["u_rms"], "{:.3%}"),
                     text(item["v_rms"], "{:.3%}"), text(item["u_max"], "{:.2f} %"), text(item["v_max"], "{:.2f} %")))
    return tuple(rows)


PARAMETER_HEADERS = ("Quantity", "Unit", "Status", "U", "U_A", "V", "V − U", "Change, %")
NAMES = {"E": "E1 = E2", "nu12": "ν12", "nu": "ν", "D11": "D11, area mean in V", "D22": "D22, area mean in V",
         "D12": "D12, area mean in V", "D66": "D66, area mean in V"}


def parameter_rows(study: Mapping, u: int = 1, v: int = 1) -> tuple:
    names = {**NAMES, "E": "E" if study["form"] == ts.ISOTROPIC_FORM else "E1 = E2"}

    def text(value: float, signed: bool = False) -> str:
        return f"{value + 0.0:{'+' if signed else ''}.5g}"

    return tuple((names.get(r["name"], r["name"]), r["unit"] or "—", r["kind"], text(r["u"]),
                  "—" if r["u_a"] is None else text(r["u_a"]), text(r["v"]), text(r["change"], True),
                  "—" if r["percent"] is None else f"{round(r['percent'], 2) + 0.0:+.2f}") for r in ts.parameter_rows(study, u, v))


def control_text(study: Mapping, u: int = 1) -> str:
    """What U_A is, or why it is not available for this solution."""
    own = ts.control(study, u)
    if own is None:
        return ""
    return ts.CONTROL_NOTE if own["available"] else f"U_A is not available for this solution: {own['reason']}."


DIRECT_HEADERS = ("Record", "Use", "Rank U → V", "U, Hz", "U, area mean, Hz", "V, Hz", "V / U − 1, %", "V / area mean − 1, %", "Mode link")


def direct_rows(item: Mapping) -> tuple:
    """A difference stands only where one mode was followed; a group shows its frequencies as a range."""
    def mode(r, key) -> str:
        group = r.get(f"group_{key}") or ()
        return str(r[f"rank_{key}"]) if r[f"rank_{key}"] is not None else "{" + ", ".join(map(str, group)) + "}" if group else "—"

    def hertz(r, key) -> str:
        span = r.get(f"{key}_range_hz")
        return _hz(r[f"{key}_hz"]) if r[f"{key}_hz"] is not None else f"{span[0]:.3f} to {span[1]:.3f}" if span else "—"

    def change(r, base) -> str:
        return "—" if r["v_hz"] is None or r[base] is None or r["link"] != ts.FOLLOWED else _percent(100.0 * (r["v_hz"] / r[base] - 1.0))

    return tuple((str(r["record"]), USE[r["role"]], f"{mode(r, 'u')} → {mode(r, 'v')}", hertz(r, "u"), _hz(r["u_a_hz"]), hertz(r, "v"),
                  change(r, "u_hz"), change(r, "u_a_hz"), f"{LINKS[r['link']]} ({r['link_mac']:.2f})"
                  + (f", {r['why']}" if r.get("why") else "")) for r in item["rows"])


def values_text(values: Mapping) -> str:
    return ", ".join(f"{NAMES.get(k, k) if k in ('nu12', 'nu') else 'E1 = E2' if k == 'E' and 'G12' in values else k} "
                     + (f"{v:.4g}" if k.startswith("nu") else f"{v / 1000.0:.4g} GPa") for k, v in values.items())


INFLUENCE_HEADERS = ("Thickness points", "Area mean, mm", "Largest frequency change", "Constants then", "Calculation")


def influence_rows(study: Mapping, number: int = 1) -> tuple:
    return tuple((r["scenario"], "—" if r["area_mean_mm"] is None else f"{r['area_mean_mm']:.4f}",
                  ("—" if r["frequency_change"] is None else f"{r['frequency_change']:.3%}")
                  + (f"; not followed: record {', '.join(map(str, r['unresolved_records']))}" if r.get("unresolved_records") else ""),
                  "—" if r["values"] is None else values_text(r["values"]), r["status"])
                 for r in (study["influence"] or {}).get(number, ()))


BASIS_HEADERS = ("Record", "Mode", "Frequency, Hz", "Finer basis, Hz", "Change, %", "Mode link")


def basis_rows(check: Optional[Mapping]) -> tuple:
    return () if not check else tuple((str(r["record"]), str(r["rank"]), _hz(r["hz"]), _hz(r["finer_hz"]), "—" if r["change"] is None else
                                       f"{100.0 * r['change']:+.4f}", LINKS[r["link"]]) for r in check["rows"])


def basis_text(check: Optional[Mapping]) -> str:
    return "" if not check else (f"Ritz basis degree {check['degrees'][0]} against {check['degrees'][1]}: " + (
        "no mode was followed. " if check["largest_change"] is None else f"largest change {check['largest_change']:.3%}. ") + check["note"])


DIAGNOSTIC_HEADERS = ("Diagnostic", "This solution")


def diagnostic_rows(minimum: Mapping, names) -> tuple:
    """What a solution's own Jacobian, residuals and range say; () for a result saved without them."""
    d = minimum.get("diagnostics") or {}
    if d.get("problem"):
        return (("Not evaluated", d["problem"]),)
    if not d:
        return ()
    turned = minimum.get("orientation") == rft.TURNED
    rows = [("Material axis 1", "along the width (turned by 90°)" if turned else "along the length, as stated"),
            ("ν12 of the material", f"{minimum['nu12_material']:.4g}"), ("ν12 along the length", f"{minimum['nu12']:.4g}"),
            ("Independent combinations", f"{d['practical_rank']} of {d['of']}"),
            ("Condition number", "—" if d["condition_number"] is None else f"{d['condition_number']:.3g}"),
            ("At a limit", ", ".join(d["active_bounds"]) or "none")]
    if d["log_sd"] is not None:
        rows.append(("Fit scatter, 1σ", ", ".join(f"{n} ±{math.expm1(d['log_sd'][n]):.2%}" for n in names)))
        rows.append(("Correlation", ", ".join(f"{a}–{b} {d['correlation'][i][j]:+.3f}" for i, a in enumerate(names)
                                                for j, b in enumerate(names) if i < j)))
    else:
        rows.append(("Fit scatter, correlation", "not defined: the frequencies do not separate the parameters"))
    return tuple(rows)


COUNT_HEADERS = ("Estimation records", "State", "This solution", "Estimation error", "Prediction error", "Lowest-error solution",
                 "Rank", "Condition", "At a limit", "Attempts")


def count_rows(counts: Mapping) -> tuple:
    def text(value, form) -> str:
        return "—" if value is None else form.format(value)

    rows = []
    for r in counts["rows"]:
        own = r["candidate"]
        rows.append((str(r["fit_records"]), "assessed" if r["status"] == mcs.ASSESSED else "not assessed: " + r["reason"],
                     "—" if own is None else values_text(own["values"]), "—" if own is None else text(own["fit_rms_ln"], "{:.3%}"),
                     "—" if own is None else text(own["holdout_rms_ln"], "{:.3%}"),
                     "—" if r["best"] is None else "the same" if r.get("candidate_is_best") else values_text(r["best"]["values"]),
                     text(r["rank"], "{}"), text(r["condition"], "{:.3g}"), ", ".join(map(str, r["at_bound"])) or "—", "—" if not r.get("attempts") else
                     f"{len(r['attempts'])}, {sum(not a['success'] for a in r['attempts'])} unsuccessful"))
    return tuple(rows)


ATTEMPT_HEADERS = ("Start from", "Start values", "End values", "Estimation error", "Solves", "State")


def attempt_rows(result: rft.TuningResult) -> tuple:
    """Every attempt of the search with its end, the unsuccessful ones included; () for a result saved without them."""
    fit = sum(1 for o in result.request.get("observations", ()) if o["role"] == rft.FIT) or 1
    rows = []
    for s in result.starts:
        if "start" not in s or "values" not in s:
            continue
        cost = s.get("cost")
        rows.append((str(s.get("source") or "data-scaled start") + (", axes turned" if s.get("rotated") else ""), values_text(s["start"]),
                     values_text(s["values"]), "—" if cost is None or not math.isfinite(cost) else f"{math.sqrt(2.0 * cost / fit):.3%}",
                     str(s.get("solves", "—")), "unsuccessful: " + str(s.get("message", "")) if not s.get("success") else
                     "converged, came back to the stated axes" if "came back" in str(s.get("message", "")) else "converged"))
    return tuple(rows)


# ------------------------------------------------------------------------------------------------------------ drawings


def _figure(width: int, height: int, scale: float) -> Figure:
    return Figure(figsize=(width / DPI, height / DPI), dpi=DPI * scale, facecolor="#ffffff", layout="constrained")


def _png(figure) -> bytes:
    FigureCanvasAgg(figure)
    out = io.BytesIO()
    figure.savefig(out, format="png", dpi=figure.dpi)
    return out.getvalue()


def _plain(axis, x: str = "", y: str = "", title: str = "") -> None:
    axis.tick_params(colors=MUTED, labelsize=8, length=0)
    for side in ("top", "right"):
        axis.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        axis.spines[side].set_color("#cfd4db")
    axis.grid(True, color=LINE, linewidth=0.8)
    axis.set_axisbelow(True)
    axis.set_xlabel(x, fontsize=9, color=MUTED, fontfamily=FONT)
    axis.set_ylabel(y, fontsize=9, color=MUTED, fontfamily=FONT)
    if title:
        axis.set_title(title, fontsize=10, loc="left", color=INK, fontfamily=FONT)


def profile_picture(profile: td.Profile, facts: Mapping, width: int, height: int, scale: float) -> Optional[bytes]:
    """The fitted thickness over the plate with the measured places, and the four sides with the measured values."""
    terms = facts["fit"]["terms"] if facts.get("fit") else None
    if terms is None:
        return None
    a, b = profile.length_mm, profile.width_mm
    figure = _figure(width, height, scale)
    grid = figure.add_gridspec(1, 2, width_ratios=(1.15, 1.0))
    axis = figure.add_subplot(grid[0])
    x, y = np.linspace(0.0, a, 61), np.linspace(0.0, b, 61)
    field = evaluate_terms(terms, 2.0 * x[None, :] / a - 1.0, 2.0 * y[:, None] / b - 1.0)
    low, high = float(field.min()), float(field.max())
    if high - low < 1.0e-9 * high:
        low, high = low * 0.99, high * 1.01
    image = axis.contourf(x, y, field, levels=np.linspace(low, high, 15), cmap="Blues")
    px, py = [p["x_mm"] for p in facts["places"]], [p["y_mm"] for p in facts["places"]]
    axis.plot(px, py, "o", markersize=6, markerfacecolor="#ffffff", markeredgecolor=INK, markeredgewidth=1.2, clip_on=False, zorder=5)
    axis.plot([0.0], [0.0], "s", markersize=7, color=WARN, clip_on=False, zorder=6)
    axis.set(xlim=(0, a), ylim=(0, b), aspect="equal")
    _plain(axis, "x along the length a, mm", "y along the width b, mm", "Thickness, mm (○ measured, ■ origin)")
    axis.grid(False)
    bar = figure.colorbar(image, ax=axis, shrink=0.85, pad=0.02, ticks=np.linspace(low, high, 4))
    bar.ax.tick_params(labelsize=8, colors=MUTED, length=0)
    bar.ax.set_yticklabels([f"{v:.3f}" for v in np.linspace(low, high, 4)])
    bar.outline.set_visible(False)
    sides = grid[1].subgridspec(2, 2)
    measured = [p["mean_mm"] for p in facts["places"]]
    bottom, top = min([low, *measured]), max([high, *measured])
    room = 0.08 * (top - bottom) or 0.01
    first = None
    for k, edge in enumerate(td.EDGES):
        part = figure.add_subplot(sides[k // 2, k % 2], sharey=first)
        first = first or part
        along, values = td.side_profile(terms, edge)
        part.plot(along, values, color=ACCENT, linewidth=2.0)
        for p in facts["places"]:
            near = {"y=0": p["y_mm"], "x=a": a - p["x_mm"], "y=b": b - p["y_mm"], "x=0": p["x_mm"]}[edge]
            if abs(near) <= td.SAME_PLACE_MM:
                part.plot([p["x_mm"] / a if edge[0] == "y" else p["y_mm"] / b], [p["mean_mm"]], "o", markersize=5,
                          markerfacecolor="#ffffff", markeredgecolor=INK, clip_on=False)
        part.set(xlim=(0, 1), ylim=(bottom - room, top + room))
        part.set_xticks([0, 1], ["0", "a" if edge[0] == "y" else "b"])
        _plain(part, title=f"Side {edge}, mm")
    return _png(figure)


def error_picture(study: Mapping, u: int, v: int, width: int, height: int, scale: float) -> Optional[bytes]:
    """The signed frequency errors of both methods at their own constants; HOLDOUT records are shaded."""
    rows = [r for r in ts.method_rows(study, u, v) if r["u_percent"] is not None and r["v_percent"] is not None]
    if not rows:
        return None
    figure = _figure(width, height, scale)
    axis, place = figure.add_subplot(111), np.arange(len(rows))
    kept = [k for k, r in enumerate(rows) if r["role"] == rft.HOLDOUT]
    for n, k in enumerate(kept):
        axis.axvspan(k - 0.5, k + 0.5, color="#f3f4f6", zorder=0, label=None if n else "kept back, not fitted")
    axis.bar(place - 0.19, [r["u_percent"] for r in rows], 0.34, color=GREY, label="U, uniform")
    axis.bar(place + 0.19, [r["v_percent"] for r in rows], 0.34, color=ACCENT, label="V, measured profile")
    axis.axhline(0.0, color=MUTED, linewidth=1.0)
    axis.set_xticks(place, [f"{r['record']}\n{r['exp_hz']:.0f} Hz" for r in rows])
    axis.set_xlim(-0.6, len(rows) - 0.4)
    _plain(axis, "Experimental record", "Frequency error, %")
    axis.grid(False, axis="x")
    axis.legend(fontsize=8, frameon=False, ncols=3, loc="lower left", bbox_to_anchor=(0.0, 1.0), borderaxespad=0.3)
    return _png(figure)


def count_picture(counts: Mapping, width: int, height: int, scale: float) -> Optional[bytes]:
    """Every parameter and the prediction error against the number of fitted records; a record set that is not assessed has no
    point."""
    good = [r for r in counts["rows"] if r["status"] == mcs.ASSESSED]
    if not good:
        return None
    names = list(counts["parameters"])
    figure = _figure(width, height, scale)
    parts = figure.subplots(1, len(names) + 1, squeeze=False)[0]
    at = [r["fit_records"] for r in good]
    everywhere = [r["fit_records"] for r in counts["rows"]]
    for axis, name in zip(parts, names):
        unit = 1.0 if name.startswith("nu") else 1000.0
        axis.plot(at, [r["candidate"]["values"][name] / unit for r in good], "-o", color=ACCENT, linewidth=2.0, markersize=6,
                  label="this solution")
        other = [(r["fit_records"], r["best"]["values"][name] / unit) for r in good if not r.get("candidate_is_best")]
        if other:
            axis.plot(*zip(*other), "D", color=WARN, markersize=6, label="lowest error there")
            axis.legend(fontsize=7, frameon=False)
        _plain(axis, "Estimation records", "", {"nu": "ν", "nu12": "ν12", "E": "E, GPa" if "nu" in names or names == ["E"] else "E1 = E2, GPa"}.get(
            name, f"{name}, GPa"))
        centre = np.mean([r["candidate"]["values"][name] / unit for r in good])
        low, high = axis.get_ylim()
        if high - low < 0.02 * abs(centre):  # a stable value is a flat line, not magnified noise
            axis.set_ylim(centre - 0.01 * abs(centre), centre + 0.01 * abs(centre))
        axis.ticklabel_format(axis="y", useOffset=False)
    for key, colour, text in (("fit_rms_ln", GREY, "estimated"), ("holdout_rms_ln", ACCENT, "kept back")):
        found = [(r["fit_records"], 100.0 * r["candidate"][key]) for r in good if r["candidate"][key] is not None]
        if found:
            parts[-1].plot(*zip(*found), "-o", color=colour, linewidth=2.0, markersize=6, label=text)
    _plain(parts[-1], "Estimation records", "", "RMS error, %")
    parts[-1].set_ylim(bottom=0.0, top=max(parts[-1].get_ylim()[1], 0.1))
    parts[-1].legend(fontsize=7, frameon=False)
    for axis in parts:
        axis.set_xticks(everywhere)
    return _png(figure)


def survey_of(result: Optional[rft.TuningResult]) -> Optional[dict]:
    survey = (result.initialization or {}).get("survey") if result is not None else None
    return survey if survey and survey.get("fit_rms_ln") else None


def survey_picture(result: rft.TuningResult, minima, width: int, height: int, scale: float) -> Optional[bytes]:
    """The computed points of the survey that placed the starts, and the refined solutions. Only computed points are drawn: nothing
    is interpolated. Inadmissible points are crosses."""
    survey = survey_of(result)
    if survey is None:
        return None
    ratio, shear = np.asarray(survey["ln_E2_over_E1"], float), np.asarray(survey["ln_G12_over_sqrt_E1E2"], float)
    rms = np.array([[np.nan if v is None else 100.0 * v for v in row] for row in survey["fit_rms_ln"]], dtype=float)
    figure = _figure(width, height, scale)
    axis = figure.add_subplot(111)
    marks = []
    for m in minima:
        E1, E2 = float(m["E1"]), float(m["E2"])
        marks.append((math.log(E2 / E1), math.log(float(m["G12"]) / math.sqrt(E1 * E2)), float(m["fit_rms_ln"] or 0.0) * 100.0))
    if ratio.size == 1:  # E1 = E2: one line of computed points
        axis.plot(shear, rms.reshape(-1), "-o", color=ACCENT, linewidth=1.2, markersize=4, label="computed points, common factor fitted")
        for k, (_x, y, value) in enumerate(marks):
            axis.plot([y], [value], "D", color=WARN, markersize=7, label="solution" if not k else None)
        axis.set_ylim(bottom=0.0)
        _plain(axis, "ln (G12 / E)", "Estimation error, %")
        axis.legend(fontsize=8, frameon=False)
        return _png(figure)
    x, y = np.meshgrid(ratio, shear, indexing="ij")
    if rms.shape != x.shape:
        return None
    good = np.isfinite(rms)
    points = axis.scatter(x[good], y[good], c=np.minimum(rms[good], 20.0), cmap="Blues_r", s=26, marker="s", vmin=0.0, vmax=20.0)
    axis.plot(x[~good], y[~good], "x", color=GREY, markersize=4, label="inadmissible or not solved")
    for k, (at, up, _v) in enumerate(marks):
        axis.plot([at], [up], "D", color=WARN, markersize=8, markeredgecolor="#ffffff", label="solution" if not k else None)
        axis.annotate(chr(65 + k), (at, up), xytext=(7, 4), textcoords="offset points", fontsize=9, color=INK)
    _plain(axis, "ln (E2 / E1)", "ln (G12 / √(E1·E2))")
    bar = figure.colorbar(points, ax=axis, pad=0.02, extend="max")
    bar.set_label("Estimation error, %", fontsize=9, color=MUTED)
    bar.ax.tick_params(labelsize=8, colors=MUTED, length=0)
    bar.outline.set_visible(False)
    axis.legend(fontsize=8, frameon=False, loc="lower left", bbox_to_anchor=(0.0, 1.0), ncols=2)
    return _png(figure)


def shape_picture(study: Mapping, u: int, v: int, record: int, width: int, height: int, scale: float) -> Optional[bytes]:
    """Experiment, U and V of one record at the same points, in one colour scale; the calculated signs follow the experiment."""
    first, second = ts.solution(study, ts.UNIFORM, u), ts.solution(study, ts.VARIABLE, v)
    display = (study["comparisons"].get(ts.UNIFORM) or {}).get("display")
    if not display or not first or not second or not first.get("shapes") or not second.get("shapes"):
        return None
    records = [int(r) for r, _hz in first["shapes"]["records"]]
    if record not in records:
        return None
    at, panels = records.index(record), []
    measured = np.asarray(display["measured"][at], float)
    panels.append((f"Experiment, record {record}", measured))
    for name, item in (("U", first), ("V", second)):
        rank = next((r["rank"] for r in item["rows"] if r["record"] == record), None)
        if rank is None or rank not in item["shapes"]["ranks"]:
            return None
        k = item["shapes"]["ranks"].index(rank)
        shape, mac = np.asarray(item["ritz"][k], float), item["shapes"]["mac"][at][k]
        panels.append((f"{name}, mode {rank}, {item['shapes']['ritz_hz'][k]:.1f} Hz, MAC {_share(mac)}",
                       -shape if float(shape @ measured) < 0.0 else shape))
    x, y = np.asarray(display["x_mm"], float), np.asarray(display["y_mm"], float)
    try:
        mesh = Triangulation(x, y)
    except (ValueError, RuntimeError):
        return None
    figure = _figure(width, height, scale)
    image, axes = None, figure.subplots(1, 3)
    for axis, (title, shape) in zip(axes, panels):
        image = axis.tricontourf(mesh, np.clip(shape, -1.0, 1.0), levels=np.linspace(-1.0, 1.0, 21), cmap="RdBu_r")
        axis.set_aspect("equal")
        axis.axis("off")
        axis.set_title("\n".join(textwrap.wrap(title, max(18, int(width / 24)))), fontsize=9, color=INK, fontfamily=FONT)
    bar = figure.colorbar(image, ax=axes, shrink=0.7, pad=0.01, ticks=[-1, 0, 1])
    bar.outline.set_visible(False)
    bar.ax.tick_params(labelsize=8, colors=MUTED, length=0)
    return _png(figure)


__all__ = ["ThicknessEntry", "attempt_rows", "confirmation_text", "count_picture", "control_text", "count_rows", "basis_rows", "basis_text", "diagnostic_rows", "direct_rows", "error_picture",
           "fit_rows", "influence_rows", "method_rows", "parameter_rows", "profile_picture", "residual_rows", "shape_picture",
           "statistics_rows", "summary_rows", "survey_picture"]
