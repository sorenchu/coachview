"""Matplotlib charts shared by the statistics window and the exported reports.

Functions draw into a given `Figure`, so the same code feeds the on-screen
canvas and the PNG images embedded in PDF/Excel reports.
"""

import io

import matplotlib
import numpy as np
from matplotlib.cm import ScalarMappable
from matplotlib.colors import Normalize
from matplotlib.figure import Figure
from matplotlib.patches import Circle, Rectangle

from ..models.pitch import PitchSpec, primitives

POSITIVE = {"éxito", "exito", "acierto", "ganado", "bien", "sí", "si", "success", "ok"}
NEGATIVE = {"fallo", "error", "perdido", "mal", "no", "failure", "ko"}
PALETTE = ["#0a84ff", "#ff9500", "#af52de", "#5ac8fa", "#ffcc00", "#ff2d55", "#8e8e93", "#30b0c7", "#a2845e"]


def new_figure(width=6.4, height=4.0) -> Figure:
    fig = Figure(figsize=(width, height), layout="constrained")
    return fig


def figure_png(fig: Figure, dpi=150) -> bytes:
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=dpi, facecolor="white")
    return buffer.getvalue()


def _empty(ax, message):
    ax.text(0.5, 0.5, message, ha="center", va="center", fontsize=11, color="#888888", transform=ax.transAxes)
    ax.set_axis_off()


def draw_bars(fig: Figure, counts, colors=None, title="Eventos por categoría"):
    fig.clear()
    ax = fig.add_subplot()
    ax.set_title(title, fontweight="bold")
    if not counts:
        _empty(ax, "Sin eventos registrados")
        return
    labels = [c for c, _ in counts]
    values = [n for _, n in counts]
    bar_colors = [(colors or {}).get(c, PALETTE[i % len(PALETTE)]) for i, c in enumerate(labels)]
    y = np.arange(len(labels))
    bars = ax.barh(y, values, color=bar_colors, edgecolor="#333333", linewidth=0.5)
    ax.set_yticks(y, labels)
    ax.invert_yaxis()
    ax.bar_label(bars, padding=3, fontsize=9)
    ax.set_xlabel("Ocurrencias")
    ax.xaxis.get_major_locator().set_params(integer=True)
    ax.set_xlim(0, max(values) * 1.15)
    ax.spines[["top", "right"]].set_visible(False)


def value_color(value, index):
    key = value.strip().lower()
    if key in POSITIVE:
        return "#34c759"
    if key in NEGATIVE:
        return "#ff3b30"
    if key == "sin valor":
        return "#d1d1d6"
    return PALETTE[index % len(PALETTE)]


def draw_pie(fig: Figure, distribution, title):
    fig.clear()
    ax = fig.add_subplot()
    ax.set_title(title, fontweight="bold")
    total = sum(n for _, n in distribution)
    if not total:
        _empty(ax, "Sin datos para este descriptor")
        return
    labels = [v for v, _ in distribution]
    values = [n for _, n in distribution]
    colors = [value_color(v, i) for i, v in enumerate(labels)]
    ax.pie(values, labels=[f"{label}\n({n})" for label, n in distribution], colors=colors,
           autopct=lambda p: f"{p:.1f} %", startangle=90, counterclock=False,
           wedgeprops={"edgecolor": "white", "linewidth": 1.5}, textprops={"fontsize": 9})
    ax.axis("equal")


def draw_pitch(ax, spec: PitchSpec, line="white", grass="#2e7d32"):
    """Draw the field in meters, origin top-left, y growing downwards."""
    T, W = spec.total_length, spec.width_m
    ax.add_patch(Rectangle((-3, -3), T + 6, W + 6, color=grass, zorder=0))
    for prim in primitives(spec):
        kind, style = prim[0], prim[-1]
        if kind == "rect":
            _, x, y, w, h, _ = prim
            if style == "fill":
                ax.add_patch(Rectangle((x, y), w, h, color="#256b29", zorder=1))
            else:
                ax.add_patch(Rectangle((x, y), w, h, fill=False, edgecolor=line, linewidth=1.2, zorder=3))
        elif kind == "line":
            _, x1, y1, x2, y2, _ = prim
            ax.plot([x1, x2], [y1, y2], color=line, zorder=3,
                    linewidth=3 if style == "post" else 1.2, linestyle="--" if style == "dashed" else "-")
        elif kind == "circle":
            _, cx, cy, radius, _ = prim
            ax.add_patch(Circle((cx, cy), radius, fill=False, edgecolor=line, linewidth=1.2, zorder=3))
        elif kind == "dot":
            _, x, y, _ = prim
            ax.plot([x], [y], marker="o", markersize=2, color=line, zorder=3)
    ax.set_xlim(-3, T + 3)
    ax.set_ylim(W + 3, -3)  # y grows downwards, like the tagging pitch
    ax.set_aspect("equal")
    ax.set_axis_off()


def density_grid(xs, ys, length, width, sigma_m=5.0, cells_per_m=2):
    """Gaussian kernel density on a grid covering the pitch, normalized to 0..1."""
    gx = np.linspace(0, length, int(length * cells_per_m))
    gy = np.linspace(0, width, int(width * cells_per_m))
    grid = np.zeros((gy.size, gx.size))
    for x, y in zip(xs, ys):
        grid += np.exp(-((gy[:, None] - y) ** 2 + (gx[None, :] - x) ** 2) / (2 * sigma_m ** 2))
    return grid / grid.max() if grid.max() > 0 else grid


def draw_heatmap(fig: Figure, points, spec: PitchSpec, title="Mapa de calor"):
    """`points`: normalized (x, y) in 0..1, x along the pitch length, y downwards."""
    fig.clear()
    ax = fig.add_subplot()
    ax.set_title(f"{title} ({len(points)} eventos)", fontweight="bold")
    draw_pitch(ax, spec)
    length, width = spec.total_length, spec.width_m
    if not points:
        ax.text(length / 2, width / 2, "Sin posiciones registradas", ha="center", va="center",
                color="white", fontsize=11, zorder=5)
        return
    xs = np.array([p[0] for p in points]) * length
    ys = np.array([p[1] for p in points]) * width
    density = density_grid(xs, ys, length, width)
    cmap = matplotlib.colormaps["inferno"]
    rgba = cmap(density)
    rgba[..., 3] = np.clip(density * 1.1, 0, 0.85)  # fade out where there is no activity
    ax.imshow(rgba, extent=(0, length, width, 0), interpolation="bilinear", zorder=2)
    ax.scatter(xs, ys, s=12, c="white", edgecolors="black", linewidths=0.4, zorder=4)
    fig.colorbar(ScalarMappable(Normalize(0, 1), cmap), ax=ax, shrink=0.7, label="Densidad relativa")
