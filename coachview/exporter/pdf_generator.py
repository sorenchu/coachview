"""PDF analysis report: summary, charts, event matrix and timestamped timeline."""

from datetime import datetime
from html import escape
from pathlib import Path

from PySide6.QtCore import QMarginsF, QUrl
from PySide6.QtGui import QImage, QPageLayout, QPageSize, QPdfWriter, QTextDocument

from ..core import stats
from ..models.event import format_time
from .tabular import pitch_size, report_charts

CSS = """
body { font-family: 'DejaVu Sans', sans-serif; font-size: 9pt; color: #222; }
h1 { font-size: 18pt; margin-bottom: 2px; }
h2 { font-size: 13pt; color: #0a5bd6; margin-top: 18px; border-bottom: 1px solid #0a5bd6; }
.meta { color: #666; }
table { border-collapse: collapse; }
th { background: #dde7f5; padding: 3px 5px; text-align: left; }
td { padding: 2px 5px; border-bottom: 1px solid #e3e3e3; }
td.num { text-align: right; }
"""


def _table(header, rows, numeric=()):
    out = ['<table width="100%" cellspacing="0">', "<tr>"]
    out += [f"<th>{escape(str(h))}</th>" for h in header]
    out.append("</tr>")
    for row in rows:
        out.append("<tr>")
        for i, value in enumerate(row):
            cls = ' class="num"' if i in numeric else ""
            out.append(f"<td{cls}>{escape(str(value))}</td>")
        out.append("</tr>")
    out.append("</table>")
    return "".join(out)


def build_html(events, dashboard, video_name, chart_names):
    total = len(events)
    length, width = pitch_size(dashboard)
    parts = [
        f"<h1>Informe de análisis</h1>",
        f'<p class="meta">Vídeo: <b>{escape(video_name or "—")}</b> · '
        f'Tablero: <b>{escape(dashboard.name if dashboard else "—")}</b> · '
        f'Generado: {datetime.now():%d/%m/%Y %H:%M} · Eventos: <b>{total}</b></p>',
        "<h2>Resumen por categoría</h2>",
    ]
    rows = []
    for category, count in stats.category_counts(events, dashboard):
        in_cat = [e for e in events if e.category == category]
        seconds = sum(e.duration_ms for e in in_cat) / 1000
        rows.append([category, count, f"{100 * count / (total or 1):.1f} %",
                     f"{seconds:.1f} s" if seconds else "—"])
    parts.append(_table(["Categoría", "Ocurrencias", "% del total", "Tiempo total"], rows, numeric=(1, 2, 3)))

    parts.append("<h2>Gráficos</h2>")
    for name in chart_names:
        parts.append(f'<p align="center"><img src="{name}" width="560"></p>')

    columns = stats.matrix_columns(events, dashboard)
    if columns:
        parts.append("<h2>Matriz de eventos</h2>")
        categories = stats.categories(events, dashboard)
        table = stats.cross_table(events, categories, columns)
        header = ["Categoría", "Total"] + [f"{n}: {v}" for n, v in columns]
        rows = [[c, sum(1 for e in events if e.category == c)] + [len(table[(c, col)]) for col in columns]
                for c in categories]
        rows.append(["Total", total] + [sum(1 for e in events if stats.matches(e, col)) for col in columns])
        parts.append(_table(header, rows, numeric=tuple(range(1, len(header)))))

    parts.append("<h2>Cronología de eventos</h2>")
    names = stats.descriptor_names(events, dashboard)
    rows = []
    for e in events:
        position = f"{e.location[0] * length:.1f}, {e.location[1] * width:.1f} m" if e.location else ""
        rows.append([format_time(e.start_ms), format_time(e.end_ms), e.category,
                     f"{e.duration_ms / 1000:.1f} s" if e.kind == "duration" else "puntual",
                     "; ".join(f"{n}: {e.qualifiers[n]}" for n in names if n in e.qualifiers),
                     position, len(e.drawings) or ""])
    parts.append(_table(["Inicio", "Fin", "Categoría", "Duración", "Descriptores", "Posición", "Dibujos"],
                        rows, numeric=(6,)))
    return "".join(parts)


def export_pdf(path, events, dashboard=None, video_name=None):
    document = QTextDocument()
    document.setDefaultStyleSheet(CSS)
    chart_names = []
    for i, png in enumerate(report_charts(events, dashboard)):
        name = f"chart{i}.png"
        document.addResource(QTextDocument.ImageResource, QUrl(name), QImage.fromData(png))
        chart_names.append(name)
    document.setHtml(build_html(events, dashboard, video_name, chart_names))

    writer = QPdfWriter(str(Path(path)))
    writer.setTitle("Informe de análisis — CoachView")
    writer.setCreator("CoachView")
    writer.setPageLayout(QPageLayout(QPageSize(QPageSize.A4), QPageLayout.Portrait,
                                     QMarginsF(15, 15, 15, 15), QPageLayout.Millimeter))
    document.print_(writer)
