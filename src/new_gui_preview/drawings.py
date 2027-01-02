"""One measured shape beside one calculated shape: the same points, view and colour scale."""

from __future__ import annotations

import io
from typing import Optional

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.tri import Triangulation

from new_gui_preview import style

DPI = 100
FONT = ["Segoe UI", "DejaVu Sans"]


def aligned(measured, model) -> tuple:
    """(measured, model) scaled to ±1; the model shape gets the sign that agrees with the measured one (a mode shape has
    none of its own)."""
    measured, model = (v / (float(np.max(np.abs(v))) or 1.0) for v in (np.asarray(measured, float), np.asarray(model, float)))
    return measured, -model if float(measured @ model) < 0.0 else model


def view_text(comparison: dict) -> str:
    plate = comparison["plate"]
    return (f"Seen from the measured side. Length ({plate['length_mm']:g} mm) to the right, width ({plate['width_mm']:g} mm) up, "
            "origin at the dot. Each shape scaled to ±1.")


def shape_pair(comparison: dict, number: int, record: int, rank: int, names: tuple, width: int, height: int,
               scale: float) -> Optional[bytes]:
    """The measured shape of ``record`` and the shape of model mode ``rank`` of solution ``number`` as a PNG; None when the
    comparison holds none. Both are drawn at the measurement points; the colour between points is interpolated."""
    display = comparison.get("display")
    item = next((s for s in comparison["solutions"] if s["number"] == number), None)
    if not display or item is None or item["shapes"] is None:
        return None
    records = [r for r, _hz in item["shapes"]["records"]]
    if record not in records or rank not in item["shapes"]["ranks"]:
        return None
    x, y = np.asarray(display["x_mm"], float), np.asarray(display["y_mm"], float)
    values = aligned(display["measured"][records.index(record)], item["ritz"][item["shapes"]["ranks"].index(rank)])
    a, b = comparison["plate"]["length_mm"], comparison["plate"]["width_mm"]
    figure = Figure(figsize=(width / DPI, height / DPI), dpi=DPI * scale, facecolor=style.SURFACE)
    room = 78.0 / width  # for the colour scale
    each = (1.0 - room) / 2.0
    levels, mesh = np.linspace(-1.0, 1.0, 21), None
    triangles = Triangulation(x, y)
    for k, (shape, name) in enumerate(zip(values, names)):
        axis = figure.add_axes([k * each + 0.004, 8.0 / height, each - 0.012, 1.0 - 36.0 / height])
        mesh = axis.tricontourf(triangles, np.clip(shape, -1.0, 1.0), levels=levels, cmap="RdBu_r")
        axis.tricontour(triangles, shape, levels=[0.0], colors="#5f6b7a", linewidths=0.7, linestyles="dashed")
        axis.plot(x, y, ".", color="#1c2430", markersize=1.4, alpha=0.45)
        axis.plot([0, a, a, 0, 0], [0, 0, b, b, 0], color="#5f6b7a", linewidth=1.0)
        axis.plot([0], [0], "o", color=style.ACCENT, markersize=5, clip_on=False)
        axis.set(xlim=(-0.02 * a, 1.02 * a), ylim=(-0.02 * b, 1.02 * b), aspect="equal")
        axis.axis("off")
        axis.set_title(name, fontsize=10, color=style.INK, fontfamily=FONT)
    bar = figure.colorbar(mesh, cax=figure.add_axes([1.0 - 0.72 * room, 18.0 / height, 0.011, 1.0 - 56.0 / height]),
                          ticks=[-1, 0, 1])
    bar.outline.set_visible(False)
    bar.ax.tick_params(labelsize=8, colors=style.MUTED, length=0)
    FigureCanvasAgg(figure)
    out = io.BytesIO()
    figure.savefig(out, format="png", dpi=figure.dpi)
    return out.getvalue()


__all__ = ["aligned", "shape_pair", "view_text"]
