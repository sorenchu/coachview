"""CSV and Excel exports of the tagged events."""

import csv
import io
from pathlib import Path

from ..core import stats
from ..models.event import format_time
from . import charts


def pitch_size(dashboard):
    pitch = dashboard.pitch() if dashboard else None
    return (pitch.length_m, pitch.width_m) if pitch else (105.0, 68.0)


def event_rows(events, dashboard=None):
    """Header and rows shared by CSV and Excel."""
    names = stats.descriptor_names(events, dashboard)
    length, width = pitch_size(dashboard)
    header = ["id", "categoria", "tipo", "timestamp_ms", "inicio_ms", "fin_ms", "inicio", "fin",
              "duracion_ms", *names, "x_m", "y_m", "num_dibujos", "dibujos"]
    rows = []
    for e in events:
        x = round(e.location[0] * length, 2) if e.location else None
        y = round(e.location[1] * width, 2) if e.location else None
        rows.append([
            e.id, e.category, "duración" if e.kind == "duration" else "puntual",
            e.timestamp_ms, e.start_ms, e.end_ms, format_time(e.start_ms), format_time(e.end_ms),
            e.duration_ms, *[e.qualifiers.get(n, "") for n in names],
            x, y, len(e.drawings), " ".join(e.drawings),
        ])
    return header, rows


def export_csv(path, events, dashboard=None, video_name=None):
    header, rows = event_rows(events, dashboard)
    # UTF-8 with BOM so spreadsheet programs detect the accents correctly.
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for row in rows:
            writer.writerow(["" if v is None else v for v in row])


def export_excel(path, events, dashboard=None, video_name=None):
    from openpyxl import Workbook
    from openpyxl.drawing.image import Image as XLImage
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    bold = Font(bold=True)
    header_fill = PatternFill("solid", fgColor="DDE7F5")
    wb = Workbook()

    # Summary
    ws = wb.active
    ws.title = "Resumen"
    ws["A1"] = "Informe de análisis — CoachView"
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"Vídeo: {video_name or '—'}"
    ws["A3"] = f"Tablero: {dashboard.name if dashboard else '—'}"
    ws["A4"] = f"Eventos registrados: {len(events)}"
    ws.append([])
    ws.append(["Categoría", "Ocurrencias", "% del total"])
    for cell in ws[6]:
        cell.font, cell.fill = bold, header_fill
    total = len(events) or 1
    for category, count in stats.category_counts(events, dashboard):
        ws.append([category, count, round(100 * count / total, 1)])
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 14
    ws.column_dimensions["C"].width = 14

    # Events
    ws = wb.create_sheet("Eventos")
    header, rows = event_rows(events, dashboard)
    ws.append(header)
    for row in rows:
        ws.append(row)
    for cell in ws[1]:
        cell.font, cell.fill = bold, header_fill
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for i, name in enumerate(header, start=1):
        widest = max([len(str(name))] + [len(str(r[i - 1])) for r in rows if r[i - 1] is not None])
        ws.column_dimensions[get_column_letter(i)].width = min(40, widest + 2)

    # Matrix
    ws = wb.create_sheet("Matriz")
    rows_ = stats.categories(events, dashboard)
    columns = stats.matrix_columns(events, dashboard)
    table = stats.cross_table(events, rows_, columns)
    ws.append(["Categoría", "Total"] + [f"{n}: {v}" for n, v in columns])
    for cell in ws[1]:
        cell.font, cell.fill = bold, header_fill
        cell.alignment = Alignment(wrap_text=True, horizontal="center")
    for category in rows_:
        ws.append([category, sum(1 for e in events if e.category == category)]
                  + [len(table[(category, c)]) for c in columns])
    ws.append(["Total", len(events)] + [sum(1 for e in events if stats.matches(e, c)) for c in columns])
    for cell in ws[ws.max_row]:
        cell.font = bold
    ws.column_dimensions["A"].width = 26

    # Charts
    ws = wb.create_sheet("Gráficos")
    anchor_row = 1
    for png in report_charts(events, dashboard):
        image = XLImage(io.BytesIO(png))
        image.width, image.height = image.width * 0.5, image.height * 0.5
        ws.add_image(image, f"A{anchor_row}")
        anchor_row += int(image.height / 20) + 2

    wb.save(path)


def report_charts(events, dashboard=None) -> list[bytes]:
    """PNG images: category bars, one pie per descriptor, and the heatmap if any positions."""
    images = []
    fig = charts.new_figure(7, max(2.5, 0.45 * len(stats.categories(events, dashboard)) + 1.2))
    charts.draw_bars(fig, stats.category_counts(events, dashboard), stats.category_colors(events))
    images.append(charts.figure_png(fig))
    for name in stats.descriptor_names(events, dashboard):
        distribution = stats.qualifier_distribution(events, name, dashboard)
        if distribution:
            fig = charts.new_figure(5.5, 4)
            charts.draw_pie(fig, distribution, f"{name} (todas las categorías)")
            images.append(charts.figure_png(fig))
    points = stats.locations(events)
    if points:
        length, width = pitch_size(dashboard)
        fig = charts.new_figure(7, 4.6)
        charts.draw_heatmap(fig, points, length, width)
        images.append(charts.figure_png(fig))
    return images


def default_report_name(video_path, suffix):
    if not video_path:
        return str(Path.home() / f"informe{suffix}")
    video_path = Path(video_path)
    return str(video_path.with_name(f"{video_path.stem} - informe{suffix}"))
