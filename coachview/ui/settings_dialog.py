"""Preferences dialog."""

from pathlib import Path

from PySide6.QtGui import QColor, QGuiApplication, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QKeySequenceEdit,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.clip_export import MODES
from ..core.settings import PRESETS, default_data_dir
from ..core.tracking import ALGORITHMS
from ..exporter.ffmpeg_wrapper import find_ffmpeg
from .toolbars import HOLD_CHOICES

SPEEDS = [0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0]


class SettingsDialog(QDialog):
    def __init__(self, settings, dashboard_library, parent=None, mode_key_problem=None):
        super().__init__(parent)
        self.mode_key_problem = mode_key_problem  # key -> reason it cannot switch modes, or None
        self.setWindowTitle("Preferencias")
        self.resize(560, 420)
        self.settings = settings
        self.library = dashboard_library
        self.tabs = QTabWidget()
        self.tabs.addTab(self._general(), "General")
        self.tabs.addTab(self._playback(), "Reproducción")
        self.tabs.addTab(self._drawing(), "Dibujo")
        self.tabs.addTab(self._tagging(), "Etiquetado")
        self.tabs.addTab(self._export(), "Exportación")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.RestoreDefaults).setText("Restablecer valores predeterminados")
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(self.restore_defaults)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs)
        layout.addWidget(buttons)
        self.load(self.settings.get)

    # --- pages --------------------------------------------------------------

    @staticmethod
    def _page():
        page = QWidget()
        return page, QFormLayout(page)

    def _general(self):
        page, form = self._page()
        self.data_dir = QLineEdit()
        self.data_dir.setPlaceholderText(default_data_dir())
        browse = QPushButton("Examinar…")
        browse.clicked.connect(self._browse_data_dir)
        row = QHBoxLayout()
        row.addWidget(self.data_dir, 1)
        row.addWidget(browse)
        form.addRow("Carpeta de datos:", row)
        note = QLabel("<small>Aquí se guardan la biblioteca de vídeos y los tableros. Vacío = ubicación "
                      "predeterminada. Al cambiarla no se mueven los datos existentes.</small>")
        note.setWordWrap(True)
        form.addRow(note)
        self.reopen = QCheckBox("Abrir el último vídeo al iniciar")
        form.addRow(self.reopen)
        self.autosave = QSpinBox()
        self.autosave.setRange(0, 120)
        self.autosave.setSuffix(" min")
        self.autosave.setSpecialValueText("Desactivado")
        form.addRow("Autoguardado del análisis:", self.autosave)
        self.prefer_x11 = QCheckBox("En escritorios Wayland, usar el modo compatible X11 (recomendado)")
        self.prefer_x11.setToolTip("Permite mover y acoplar paneles flotantes y recordar la posición de las "
                                   "ventanas. Se aplica al reiniciar CoachView.")
        form.addRow(self.prefer_x11)
        platform = QGuiApplication.platformName()
        names = {"xcb": "X11", "wayland": "Wayland nativo"}
        current = QLabel(f"<small>Modo actual: {names.get(platform, platform)}. "
                         "Los cambios en esta opción se aplican al reiniciar.</small>")
        current.setWordWrap(True)
        form.addRow(current)
        return page

    def _playback(self):
        page, form = self._page()
        self.speed = QComboBox()
        for speed in SPEEDS:
            self.speed.addItem(f"{speed:g}x", speed)
        form.addRow("Velocidad inicial:", self.speed)
        self.freeze = QComboBox()
        self.freeze.addItem("Ocultar dibujos", False)
        self.freeze.addItem("Congelar dibujos", True)
        form.addRow("Al reanudar la reproducción:", self.freeze)
        self.seek_step = QDoubleSpinBox()
        self.seek_step.setRange(0.5, 60)
        self.seek_step.setSingleStep(0.5)
        self.seek_step.setSuffix(" s")
        form.addRow("Salto con Mayús+← / Mayús+→:", self.seek_step)
        self.mode_key = QKeySequenceEdit()
        self.mode_key.setMaximumSequenceLength(1)
        self.mode_key.setClearButtonEnabled(True)
        self.mode_key.setToolTip("Haz clic y pulsa la tecla. Vacío = Tab")
        form.addRow("Cambiar entre estadísticas y dibujo:", self.mode_key)
        note = QLabel("<small>Alterna los dos modos del panel lateral. Déjalo vacío (✕) para usar Tab. "
                      "No puede ser una tecla del tablero ni una que ya use CoachView.</small>")
        note.setWordWrap(True)
        form.addRow(note)
        return page

    def _drawing(self):
        page, form = self._page()
        self._color = QColor("#ff3b30")
        self.color = QPushButton()
        self.color.clicked.connect(self._pick_color)
        form.addRow("Color inicial:", self.color)
        self.width = QSpinBox()
        self.width.setRange(1, 40)
        form.addRow("Grosor inicial:", self.width)
        self.font_size = QSpinBox()
        self.font_size.setRange(8, 160)
        self.font_size.setSuffix(" px")
        form.addRow("Tamaño de texto inicial:", self.font_size)
        self.hold = QComboBox()
        for value, text in HOLD_CHOICES:
            self.hold.addItem(text, value)
        self.hold.setToolTip("Cuánto se ve un dibujo nuevo al avanzar o reproducir el vídeo")
        form.addRow("Duración en pantalla inicial:", self.hold)
        note = QLabel("<small>Cada herramienta recuerda además el último estilo que usaste con ella.</small>")
        note.setWordWrap(True)
        form.addRow(note)
        self.tracking_algorithm = QComboBox()
        for key, name in ALGORITHMS.items():
            self.tracking_algorithm.addItem(name, key)
        self.tracking_algorithm.setToolTip("Preciso aguanta mejor cruces y oclusiones; rápido va unas 4 veces más deprisa")
        form.addRow("Seguimiento de jugadores:", self.tracking_algorithm)
        self.tracking_run = QDoubleSpinBox()
        self.tracking_run.setRange(2, 120)
        self.tracking_run.setSuffix(" s")
        self.tracking_run.setToolTip("Cuánto vídeo se analiza de cada vez; se amplía solo al acercarse la reproducción")
        form.addRow("Tramo de seguimiento:", self.tracking_run)
        return page

    def _tagging(self):
        page, form = self._page()
        self.default_dashboard = QComboBox()
        for entry in self.library.entries():
            if not entry.error:
                self.default_dashboard.addItem(entry.name, entry.path.name)
        form.addRow("Tablero al iniciar:", self.default_dashboard)
        self.before = QDoubleSpinBox()
        self.after = QDoubleSpinBox()
        for spin in (self.before, self.after):
            spin.setRange(0, 60)
            spin.setSingleStep(0.5)
            spin.setDecimals(1)
            spin.setSuffix(" s")
        form.addRow("Clip de evento puntual, antes:", self.before)
        form.addRow("Clip de evento puntual, después:", self.after)
        note = QLabel("<small>Los márgenes se aplican a los análisis nuevos; cada análisis guarda los suyos.</small>")
        note.setWordWrap(True)
        form.addRow(note)
        self.pause_on_tag = QCheckBox("Pausar el vídeo al etiquetar un evento")
        form.addRow(self.pause_on_tag)
        self.ask_descriptors = QCheckBox("Mostrar la ventana de descriptores al etiquetar")
        form.addRow(self.ask_descriptors)
        self.keep_video_front = QCheckBox("Con el vídeo en ventana aparte, mantenerlo en primer plano al etiquetar")
        self.keep_video_front.setToolTip("La ventana de descriptores se abre sobre el vídeo y, al cerrarla, el vídeo "
                                         "sigue delante. Si no, se trae al frente la ventana principal.")
        form.addRow(self.keep_video_front)
        self.descriptor_autoclose = QCheckBox("Cerrar esa ventana al completar todos los descriptores")
        form.addRow(self.descriptor_autoclose)
        self.voice_key = QKeySequenceEdit()
        self.voice_key.setMaximumSequenceLength(1)
        self.voice_key.setClearButtonEnabled(True)
        form.addRow("Dictado por voz:", self.voice_key)
        note = QLabel("<small>Esta tecla (o el botón 🎤) activa el micrófono en cualquier momento: di un evento "
                      "del tablero para etiquetarlo, «pausa» o «continuar» para el vídeo, «fin» para terminar una "
                      "grabación y «deshacer» para quitar el último. En la ventana de descriptores, di sus opciones y «listo» (el vídeo sigue). "
                      "Vacío = F2. La primera vez se descarga el modelo de voz en español (unos 40 MB).</small>")
        note.setWordWrap(True)
        form.addRow(note)
        return page

    def _export(self):
        page, form = self._page()
        self.ffmpeg = QLineEdit()
        self.ffmpeg.setPlaceholderText("Buscar en el PATH")
        self.ffmpeg.textChanged.connect(self._update_ffmpeg_status)
        browse = QPushButton("Examinar…")
        browse.clicked.connect(self._browse_ffmpeg)
        row = QHBoxLayout()
        row.addWidget(self.ffmpeg, 1)
        row.addWidget(browse)
        form.addRow("Ejecutable de FFmpeg:", row)
        self.ffmpeg_status = QLabel()
        form.addRow(self.ffmpeg_status)
        self.crf = QSpinBox()
        self.crf.setRange(0, 51)
        self.crf.setToolTip("Menor = más calidad y archivos más grandes (18–23 es lo habitual)")
        form.addRow("Calidad de vídeo (CRF):", self.crf)
        self.preset = QComboBox()
        self.preset.addItems(PRESETS)
        self.preset.setToolTip("Más lento = archivos más pequeños con la misma calidad")
        form.addRow("Velocidad de codificación:", self.preset)
        self.merge = QCheckBox("Unir clips solapados al exportar")
        form.addRow(self.merge)
        self.export_drawings = QCheckBox("Incluir los dibujos en los vídeos exportados")
        form.addRow(self.export_drawings)
        self.drawing_mode = QComboBox()
        for key, name in MODES.items():
            self.drawing_mode.addItem(name, key)
        form.addRow("Modo de los dibujos:", self.drawing_mode)
        self.drawing_hold = QDoubleSpinBox()
        self.drawing_hold.setRange(0.5, 30)
        self.drawing_hold.setSingleStep(0.5)
        self.drawing_hold.setSuffix(" s")
        form.addRow("Duración del dibujo:", self.drawing_hold)
        return page

    # --- helpers ------------------------------------------------------------

    def _browse_data_dir(self):
        path = QFileDialog.getExistingDirectory(self, "Carpeta de datos", self.data_dir.text() or default_data_dir())
        if path:
            self.data_dir.setText(path)

    def _browse_ffmpeg(self):
        path, _ = QFileDialog.getOpenFileName(self, "Ejecutable de FFmpeg", str(Path("/usr/bin")))
        if path:
            self.ffmpeg.setText(path)

    def _update_ffmpeg_status(self):
        ffmpeg, ffprobe = find_ffmpeg(self.ffmpeg.text().strip())
        if ffmpeg:
            text = f"✔ ffmpeg: {ffmpeg}" + (f"<br>✔ ffprobe: {ffprobe}" if ffprobe else "<br>⚠ ffprobe no encontrado")
        else:
            text = "⚠ No se encuentra ffmpeg: no se podrán exportar vídeos ni crear miniaturas."
        self.ffmpeg_status.setText(f"<small>{text}</small>")

    def _show_color(self):
        pixmap = QPixmap(40, 16)
        pixmap.fill(self._color)
        self.color.setIcon(QIcon(pixmap))
        self.color.setText(self._color.name())

    def _pick_color(self):
        color = QColorDialog.getColor(self._color, self, "Color inicial de dibujo")
        if color.isValid():
            self._color = color
            self._show_color()

    @staticmethod
    def _select(combo, value):
        index = combo.findData(value)
        combo.setCurrentIndex(max(0, index))

    # --- values -------------------------------------------------------------

    def load(self, get):
        self.data_dir.setText(get("data_dir"))
        self.reopen.setChecked(get("reopen_last_video"))
        self.autosave.setValue(get("autosave_minutes"))
        self.prefer_x11.setChecked(get("prefer_x11"))
        self._select(self.speed, get("default_speed"))
        self._select(self.freeze, get("freeze_drawings"))
        self.seek_step.setValue(get("seek_step_s"))
        self.mode_key.setKeySequence(QKeySequence(get("mode_key")))
        self._color = QColor(get("draw_color"))
        self._show_color()
        self.width.setValue(round(get("draw_width")))
        self.font_size.setValue(get("draw_font_size"))
        self._select(self.hold, get("draw_hold_ms"))
        self._select(self.tracking_algorithm, get("tracking_algorithm"))
        self.tracking_run.setValue(get("tracking_run_s"))
        self._select(self.default_dashboard, get("default_dashboard"))
        self.before.setValue(get("point_before_ms") / 1000)
        self.after.setValue(get("point_after_ms") / 1000)
        self.pause_on_tag.setChecked(get("pause_on_tag"))
        self.ask_descriptors.setChecked(get("ask_descriptors"))
        self.keep_video_front.setChecked(get("keep_video_front"))
        self.descriptor_autoclose.setChecked(get("descriptor_autoclose"))
        self.voice_key.setKeySequence(QKeySequence(get("voice_key")))
        self.ffmpeg.setText(get("ffmpeg_path"))
        self._update_ffmpeg_status()
        self.crf.setValue(get("video_crf"))
        self.preset.setCurrentText(get("video_preset"))
        self.merge.setChecked(get("merge_overlaps"))
        self.export_drawings.setChecked(get("export_drawings"))
        self._select(self.drawing_mode, get("drawing_mode"))
        self.drawing_hold.setValue(get("drawing_hold_s"))

    def restore_defaults(self):
        defaults = self.settings.defaults()
        self.load(lambda name: defaults[name])

    def values(self) -> dict:
        return {
            "data_dir": self.data_dir.text().strip(),
            "reopen_last_video": self.reopen.isChecked(),
            "autosave_minutes": self.autosave.value(),
            "prefer_x11": self.prefer_x11.isChecked(),
            "default_speed": self.speed.currentData(),
            "freeze_drawings": self.freeze.currentData(),
            "seek_step_s": self.seek_step.value(),
            "mode_key": self.mode_key.keySequence().toString() or "Tab",
            "draw_color": self._color.name(),
            "draw_width": float(self.width.value()),
            "draw_font_size": self.font_size.value(),
            "draw_hold_ms": self.hold.currentData(),
            "tracking_algorithm": self.tracking_algorithm.currentData(),
            "tracking_run_s": self.tracking_run.value(),
            "default_dashboard": self.default_dashboard.currentData() or "",
            "point_before_ms": round(self.before.value() * 1000),
            "point_after_ms": round(self.after.value() * 1000),
            "pause_on_tag": self.pause_on_tag.isChecked(),
            "ask_descriptors": self.ask_descriptors.isChecked(),
            "keep_video_front": self.keep_video_front.isChecked(),
            "descriptor_autoclose": self.descriptor_autoclose.isChecked(),
            "voice_key": self.voice_key.keySequence().toString() or "F2",
            "ffmpeg_path": self.ffmpeg.text().strip(),
            "video_crf": self.crf.value(),
            "video_preset": self.preset.currentText(),
            "merge_overlaps": self.merge.isChecked(),
            "export_drawings": self.export_drawings.isChecked(),
            "drawing_mode": self.drawing_mode.currentData(),
            "drawing_hold_s": self.drawing_hold.value(),
        }

    def accept(self):
        key = self.mode_key.keySequence().toString() or "Tab"
        problem = self.mode_key_problem(key) if self.mode_key_problem else None
        if problem:
            self.tabs.setCurrentWidget(self.mode_key.parentWidget())
            self.mode_key.setFocus()
            QMessageBox.warning(self, "Preferencias", f"No se puede usar ese atajo para cambiar de modo:\n{problem}")
            return
        self.settings.update(self.values())
        super().accept()
