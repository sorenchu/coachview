"""Options for exporting a clip playlist to MP4."""

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from ..core.clip_export import MODES


class ExportDialog(QDialog):
    def __init__(self, settings, suggested_path, clip_count, total_ms, drawing_count, track_count=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Exportar clips a MP4")
        self.resize(560, 0)
        self.settings = settings

        self.output = QLineEdit(str(suggested_path))
        browse = QPushButton("Examinar…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.output, 1)
        row.addWidget(browse)

        self.merge = QCheckBox("Unir clips solapados")
        self.merge.setChecked(settings.get("merge_overlaps"))

        found = [f"{drawing_count} fotogramas con dibujos"]
        if track_count:
            found.append(f"{track_count} {'jugador seguido' if track_count == 1 else 'jugadores seguidos'}")
        self.drawings = QGroupBox(f"Incluir los dibujos ({' y '.join(found)} en estos clips)")
        self.drawings.setCheckable(True)
        has_any = drawing_count > 0 or track_count > 0
        self.drawings.setChecked(settings.get("export_drawings") and has_any)
        self.drawings.setEnabled(has_any)
        self.mode = QComboBox()
        for key, name in MODES.items():
            self.mode.addItem(name, key)
        self.mode.setCurrentIndex(max(0, self.mode.findData(settings.get("drawing_mode"))))
        self.hold = QDoubleSpinBox()
        self.hold.setRange(0.5, 30)
        self.hold.setSingleStep(0.5)
        self.hold.setDecimals(1)
        self.hold.setSuffix(" s")
        self.hold.setValue(settings.get("drawing_hold_s"))
        self.mode.currentIndexChanged.connect(self._update_hint)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        form = QFormLayout(self.drawings)
        form.addRow("Modo:", self.mode)
        form.addRow("Pausa / duración mínima:", self.hold)
        form.addRow(self.hint)
        if track_count:
            form.addRow(QLabel("<small>Los círculos y focos que siguen a jugadores se mueven con ellos en el "
                               "vídeo exportado.</small>"))
        if not has_any:
            form.addRow(QLabel("<small>Los clips seleccionados no tienen dibujos.</small>"))

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"<b>{clip_count} clips</b> · {total_ms / 1000:.1f} s de vídeo"))
        layout.addWidget(QLabel("Archivo de salida:"))
        layout.addLayout(row)
        layout.addWidget(self.merge)
        layout.addWidget(self.drawings)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Exportar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._update_hint()

    def _update_hint(self):
        if self.mode.currentData() == "freeze":
            text = ("El vídeo se detiene ese tiempo en cada fotograma dibujado (audio en silencio) y luego sigue; "
                    "los dibujos con duración continúan visibles el tiempo que indica cada uno.")
        else:
            text = ("Cada dibujo aparece sobre el vídeo en marcha el tiempo que indica su duración; "
                    "los de «solo este fotograma» se ven durante este tiempo.")
        self.hint.setText(f"<small>{text}</small>")

    def _browse(self):
        path, _ = QFileDialog.getSaveFileName(self, "Exportar clips a vídeo", self.output.text(), "Vídeo MP4 (*.mp4)")
        if path:
            self.output.setText(path if path.lower().endswith(".mp4") else path + ".mp4")
            self._confirmed = path

    def values(self) -> dict:
        path = self.output.text().strip()
        if path and not path.lower().endswith(".mp4"):
            path += ".mp4"
        return {
            "output": path,
            "merge": self.merge.isChecked(),
            "drawings": self.drawings.isEnabled() and self.drawings.isChecked(),
            "mode": self.mode.currentData(),
            "hold_ms": round(self.hold.value() * 1000),
        }

    def accept(self):
        values = self.values()
        if not values["output"]:
            QMessageBox.warning(self, "Exportar", "Indica el archivo de salida.")
            return
        if Path(values["output"]).exists() and getattr(self, "_confirmed", None) != values["output"]:
            answer = QMessageBox.question(self, "Exportar", f"{values['output']} ya existe. ¿Sobrescribirlo?",
                                          QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        self.settings.update({
            "merge_overlaps": values["merge"],
            "drawing_mode": values["mode"],
            "drawing_hold_s": values["hold_ms"] / 1000,
            **({"export_drawings": values["drawings"]} if self.drawings.isEnabled() else {}),
        })
        super().accept()
