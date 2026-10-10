"""Options for saving drawings as PNG images."""

from pathlib import Path

from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
)

THIS_FRAME = "frame"
EVENT_FRAMES = "event"


class ImageExportDialog(QDialog):
    def __init__(self, default_dir, frame_name, event_label=None, event_frame_count=0, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Guardar imagen (PNG)")
        self.resize(540, 0)
        self.frame_name = frame_name
        self.default_dir = Path(default_dir)

        scope_box = QGroupBox("Qué guardar")
        scope = QVBoxLayout(scope_box)
        self.this_frame = QRadioButton("Este fotograma")
        self.event_frames = QRadioButton(
            f"Todos los fotogramas con dibujos del evento «{event_label}» ({event_frame_count})"
            if event_label else "Todos los fotogramas con dibujos del evento seleccionado")
        self.event_frames.setEnabled(bool(event_label) and event_frame_count > 0)
        self.this_frame.setChecked(True)
        for b in (self.this_frame, self.event_frames):
            scope.addWidget(b)
        self.scope_group = QButtonGroup(self)
        self.scope_group.addButton(self.this_frame)
        self.scope_group.addButton(self.event_frames)

        content_box = QGroupBox("Contenido")
        content = QVBoxLayout(content_box)
        self.with_video = QRadioButton("Imagen del vídeo con los dibujos")
        self.only_drawings = QRadioButton("Solo los dibujos, con fondo transparente")
        self.with_video.setChecked(True)
        content.addWidget(self.with_video)
        content.addWidget(self.only_drawings)

        self.target_label = QLabel()
        self.target = QLineEdit()
        browse = QPushButton("Examinar…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.target, 1)
        row.addWidget(browse)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("Guardar")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(scope_box)
        layout.addWidget(content_box)
        layout.addWidget(self.target_label)
        layout.addLayout(row)
        layout.addWidget(buttons)
        self.this_frame.toggled.connect(self._update_target)
        self._update_target()

    def scope(self):
        return EVENT_FRAMES if self.event_frames.isChecked() else THIS_FRAME

    def _update_target(self):
        if self.scope() == THIS_FRAME:
            self.target_label.setText("Archivo:")
            self.target.setText(str(self.default_dir / f"{self.frame_name}.png"))
        else:
            self.target_label.setText("Carpeta (se crea un PNG por fotograma):")
            self.target.setText(str(self.default_dir))

    def _browse(self):
        if self.scope() == THIS_FRAME:
            path, _ = QFileDialog.getSaveFileName(self, "Guardar imagen", self.target.text(), "Imagen PNG (*.png)")
        else:
            path = QFileDialog.getExistingDirectory(self, "Carpeta para las imágenes", self.target.text())
        if path:
            self.target.setText(path)

    def values(self) -> dict:
        target = self.target.text().strip()
        if self.scope() == THIS_FRAME and target and not target.lower().endswith(".png"):
            target += ".png"
        return {"scope": self.scope(), "with_video": self.with_video.isChecked(), "target": target}
