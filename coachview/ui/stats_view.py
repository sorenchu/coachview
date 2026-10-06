"""Statistics window: bar, pie and heatmap charts plus report exports."""

from contextlib import contextmanager

from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QTabWidget,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from ..core import stats
from ..exporter import charts, tabular
from ..exporter.pdf_generator import export_pdf

ALL = "__all__"


class ChartTab(QWidget):
    def __init__(self, controls=(), parent=None):
        super().__init__(parent)
        self.figure = charts.new_figure()
        self.canvas = FigureCanvasQTAgg(self.figure)
        layout = QVBoxLayout(self)
        if controls:
            row = QHBoxLayout()
            for label, widget in controls:
                row.addWidget(QLabel(label))
                row.addWidget(widget)
            row.addStretch(1)
            layout.addLayout(row)
        layout.addWidget(self.canvas, 1)

    def redraw(self):
        self.canvas.draw_idle()


class StatsWindow(QMainWindow):
    def __init__(self, manager, dashboard_provider, video_path_provider, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Estadísticas e informes")
        self.resize(900, 650)
        self.manager = manager
        self.dashboard_provider = dashboard_provider
        self.video_path_provider = video_path_provider

        self.bars = ChartTab()

        self.pie_descriptor = QComboBox()
        self.pie_category = QComboBox()
        self.pies = ChartTab([("Descriptor:", self.pie_descriptor), ("Categoría:", self.pie_category)])
        self.heat_category = QComboBox()
        self.heatmap = ChartTab([("Categoría:", self.heat_category)])
        for combo in (self.pie_descriptor, self.pie_category, self.heat_category):
            combo.currentIndexChanged.connect(lambda _: self.refresh())

        self.tabs = QTabWidget()
        self.tabs.addTab(self.bars, "Frecuencia por categoría")
        self.tabs.addTab(self.pies, "Porcentajes por descriptor")
        self.tabs.addTab(self.heatmap, "Mapa de calor")
        self.tabs.currentChanged.connect(lambda _: self.refresh())
        self.setCentralWidget(self.tabs)

        bar = QToolBar("Exportar")
        self.addToolBar(bar)
        bar.addWidget(QLabel(" Exportar informe: "))
        for text, slot in (("PDF…", self.export_pdf), ("CSV…", self.export_csv), ("Excel…", self.export_excel)):
            action = QAction(text, self)
            action.triggered.connect(slot)
            bar.addAction(action)

        manager.eventsChanged.connect(self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    @staticmethod
    def _fill(combo, items, first=None):
        current = combo.currentData()
        combo.blockSignals(True)
        combo.clear()
        if first:
            combo.addItem(first, ALL)
        for item in items:
            combo.addItem(item, item)
        combo.setCurrentIndex(max(0, combo.findData(current)))
        combo.blockSignals(False)

    def refresh(self):
        if not self.isVisible():
            return
        dashboard = self.dashboard_provider()
        events = self.manager.events()
        categories = stats.categories(events, dashboard)
        self._fill(self.pie_descriptor, stats.descriptor_names(events, dashboard))
        self._fill(self.pie_category, categories, "Todas")
        self._fill(self.heat_category, categories, "Todas")

        tab = self.tabs.currentWidget()
        if tab is self.bars:
            charts.draw_bars(self.bars.figure, stats.category_counts(events, dashboard),
                             stats.category_colors(events))
        elif tab is self.pies:
            name = self.pie_descriptor.currentData()
            category = self.pie_category.currentData()
            subset = events if category in (None, ALL) else [e for e in events if e.category == category]
            if name:
                distribution = stats.qualifier_distribution(subset, name, dashboard, include_missing=True)
                scope = "todas las categorías" if category in (None, ALL) else category
                charts.draw_pie(self.pies.figure, distribution, f"{name} — {scope}")
            else:
                charts.draw_pie(self.pies.figure, [], "Sin descriptores")
        else:
            category = self.heat_category.currentData()
            points = stats.locations(events, None if category in (None, ALL) else category)
            length, width = tabular.pitch_size(dashboard)
            charts.draw_heatmap(self.heatmap.figure, points, length, width,
                                "Mapa de calor" + ("" if category in (None, ALL) else f" — {category}"))
        tab.redraw()

    # --- exports ------------------------------------------------------------

    def _ask_path(self, title, suffix, file_filter):
        default = tabular.default_report_name(self.video_path_provider(), suffix)
        path, _ = QFileDialog.getSaveFileName(self, title, default, file_filter)
        if path and not path.lower().endswith(suffix):
            path += suffix
        return path

    def _run(self, title, func, path):
        events = self.manager.events()
        if not events:
            QMessageBox.information(self, title, "Todavía no hay eventos registrados.")
            return
        video = self.video_path_provider()
        try:
            with busy_cursor():
                func(path, events, self.dashboard_provider(), video.name if video else None)
        except Exception as exc:  # report any I/O or library failure to the user
            QMessageBox.critical(self, title, f"No se pudo exportar:\n{exc}")
            return
        self.statusBar().showMessage(f"Informe guardado en {path}", 8000)

    def export_pdf(self):
        path = self._ask_path("Exportar informe PDF", ".pdf", "PDF (*.pdf)")
        if path:
            self._run("Exportar PDF", export_pdf, path)

    def export_csv(self):
        path = self._ask_path("Exportar eventos a CSV", ".csv", "CSV (*.csv)")
        if path:
            self._run("Exportar CSV", tabular.export_csv, path)

    def export_excel(self):
        path = self._ask_path("Exportar informe Excel", ".xlsx", "Excel (*.xlsx)")
        if path:
            self._run("Exportar Excel", tabular.export_excel, path)


@contextmanager
def busy_cursor():
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()
