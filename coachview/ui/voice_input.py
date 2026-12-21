"""Microphone + Vosk speech recognition for dictating descriptors (desktop).

The Spanish model (about 40 MB) is downloaded the first time, after asking, into
`<data dir>/models`. Recognition runs offline in a background thread, limited to the
phrases of the dialog that is listening (see `core.voice`).
"""

import json
import queue
import shutil
import threading
import zipfile
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEventLoop, QObject, Qt, QUrl, Signal
from PySide6.QtGui import QCursor
from PySide6.QtMultimedia import QAudioFormat, QAudioSource, QMediaDevices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

from ..core.voice import strip_accents, substitutes, tokens

MODEL_NAME = "vosk-model-small-es-0.42"
MODEL_URL = f"https://alphacephei.com/vosk/models/{MODEL_NAME}.zip"
MODEL_SIZE_MB = 40

try:
    import vosk
except ImportError:  # optional dependency
    vosk = None
else:
    vosk.SetLogLevel(-1)


def to_mono_int16(data: bytes, fmt: QAudioFormat) -> bytes:
    """16-bit mono PCM, whatever the microphone delivers."""
    kinds = {QAudioFormat.Int16: np.int16, QAudioFormat.Int32: np.int32,
             QAudioFormat.Float: np.float32, QAudioFormat.UInt8: np.uint8}
    samples = np.frombuffer(data, dtype=kinds.get(fmt.sampleFormat(), np.int16))
    channels = max(1, fmt.channelCount())
    if channels > 1:
        samples = samples[: len(samples) // channels * channels].reshape(-1, channels).mean(axis=1)
    if fmt.sampleFormat() == QAudioFormat.Float:
        samples = np.clip(samples, -1.0, 1.0) * 32767
    elif fmt.sampleFormat() == QAudioFormat.Int32:
        samples = samples / 65536
    elif fmt.sampleFormat() == QAudioFormat.UInt8:
        samples = (samples.astype(np.int16) - 128) * 256
    return np.asarray(samples, dtype=np.int16).tobytes()


class VoiceInput(QObject):
    """Shared by every descriptor dialog: the model is loaded once, the microphone opened on demand."""

    partial = Signal(str)          # text while the user is still speaking
    final = Signal(str)            # one finished utterance
    listeningChanged = Signal(bool)
    error = Signal(str)

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.settings = settings
        self._model = None
        self._source = None
        self._device_io = None
        self._format = None
        self._queue = None
        self._thread = None

    # --- model ------------------------------------------------------------------

    @staticmethod
    def available() -> bool:
        return vosk is not None

    def model_dir(self) -> Path:
        return Path(self.settings.data_dir) / "models" / MODEL_NAME

    def has_model(self) -> bool:
        return (self.model_dir() / "am" / "final.mdl").exists()

    def ensure_model(self, parent) -> bool:
        """Download the model if needed (asking first). True when it is ready."""
        if self.has_model():
            return True
        answer = QMessageBox.question(
            parent, "Dictado por voz",
            f"Para reconocer la voz sin conexión hace falta el modelo de español de Vosk "
            f"(unos {MODEL_SIZE_MB} MB). Se descarga una sola vez desde alphacephei.com y se guarda en\n"
            f"{self.model_dir().parent}\n\n¿Descargarlo ahora?")
        if answer != QMessageBox.Yes:
            return False
        return self._download(parent)

    def _download(self, parent) -> bool:
        folder = self.model_dir().parent
        folder.mkdir(parents=True, exist_ok=True)
        archive = folder / f"{MODEL_NAME}.zip.part"
        manager = QNetworkAccessManager(self)
        request = QNetworkRequest(QUrl(MODEL_URL))
        request.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.NoLessSafeRedirectPolicy)
        reply = manager.get(request)
        progress = QProgressDialog("Descargando el modelo de voz…", "Cancelar", 0, 100, parent)
        progress.setWindowTitle("Dictado por voz")
        progress.setMinimumDuration(0)
        handle = archive.open("wb")
        reply.readyRead.connect(lambda: handle.write(bytes(reply.readAll())))
        reply.downloadProgress.connect(lambda done, total: progress.setValue(int(100 * done / total) if total > 0 else 0))
        progress.canceled.connect(reply.abort)
        loop = QEventLoop()
        reply.finished.connect(loop.quit)
        loop.exec()
        handle.write(bytes(reply.readAll()))
        handle.close()
        progress.close()
        failed = reply.error() != QNetworkReply.NoError
        message = reply.errorString()
        reply.deleteLater()
        if failed:
            archive.unlink(missing_ok=True)
            if message and "cancel" not in message.lower():
                QMessageBox.warning(parent, "Dictado por voz", f"No se pudo descargar el modelo:\n{message}")
            return False
        try:
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(folder)
        except (zipfile.BadZipFile, OSError) as exc:
            shutil.rmtree(self.model_dir(), ignore_errors=True)
            QMessageBox.warning(parent, "Dictado por voz", f"El modelo descargado no es válido:\n{exc}")
            return False
        finally:
            archive.unlink(missing_ok=True)
        return self.has_model()

    def model(self):
        if self._model is None:
            QApplication.setOverrideCursor(QCursor(Qt.WaitCursor))  # loading takes a second or two
            try:
                self._model = vosk.Model(str(self.model_dir()))
            finally:
                QApplication.restoreOverrideCursor()
        return self._model

    def vocabulary(self, texts):
        """(known, aliases) for the words of `texts`: the accent-free words the model can
        recognise, and {unknown word: known word to say instead} (see core.voice.substitutes)."""
        model = self.model()

        def known(word):
            return model.vosk_model_find_word(word) >= 0

        words = {w for text in texts for w in tokens(str(text)) if not w.isdigit()}
        # The model spells with accents ("éxito"): try the label's own spelling too.
        spelled = {strip_accents(w): w for text in texts for w in str(text).lower().split()}
        found = {w for w in words if known(w) or known(spelled.get(w, w).strip(".,;:()º·"))}
        aliases = substitutes(words - found, known)
        return found | set(aliases.values()), aliases

    # --- listening --------------------------------------------------------------

    def is_listening(self) -> bool:
        return self._source is not None

    def start(self, phrases) -> bool:
        """Listen with a grammar limited to `phrases`. False (and `error`) if it cannot."""
        self.stop()
        device = QMediaDevices.defaultAudioInput()
        if device.isNull():
            self.error.emit("No se encuentra ningún micrófono.")
            return False
        fmt = QAudioFormat()
        fmt.setSampleRate(16000)
        fmt.setChannelCount(1)
        fmt.setSampleFormat(QAudioFormat.Int16)
        if not device.isFormatSupported(fmt):
            fmt = device.preferredFormat()
        self._format = fmt
        model = self.model()
        # Words the model does not know are left out (Vosk would warn about each of them).
        usable = {" ".join(w for w in phrase.split() if model.vosk_model_find_word(w) >= 0) for phrase in phrases}
        grammar = json.dumps(sorted(p for p in usable if p) + ["[unk]"], ensure_ascii=False)
        recognizer = vosk.KaldiRecognizer(model, float(fmt.sampleRate()), grammar)
        self._queue = queue.Queue()
        self._thread = threading.Thread(target=self._recognize, args=(recognizer, self._queue), daemon=True)
        self._thread.start()
        self._source = QAudioSource(device, fmt, self)
        self._device_io = self._source.start()
        if self._device_io is None:
            self.stop()
            self.error.emit("No se pudo abrir el micrófono.")
            return False
        self._device_io.readyRead.connect(self._read)
        self.listeningChanged.emit(True)
        return True

    def stop(self):
        if self._source is not None:
            self._source.stop()
            self._source.deleteLater()
            self._source = None
            self._device_io = None
            self.listeningChanged.emit(False)
        if self._queue is not None:
            self._queue.put(None)
            self._queue = None
            self._thread = None

    def _read(self):
        if self._device_io is None or self._queue is None:
            return
        data = bytes(self._device_io.readAll())
        if data:
            self._queue.put(to_mono_int16(data, self._format))

    def _recognize(self, recognizer, chunks):
        """Background thread: feeds audio to Vosk and reports text (signals reach the GUI thread queued)."""
        last_partial = ""
        while True:
            data = chunks.get()
            if data is None:
                text = json.loads(recognizer.FinalResult()).get("text", "")
                if text:
                    self.final.emit(text)
                return
            if recognizer.AcceptWaveform(data):
                text = json.loads(recognizer.Result()).get("text", "")
                last_partial = ""
                if text:
                    self.final.emit(text)
            else:
                text = json.loads(recognizer.PartialResult()).get("partial", "")
                if text != last_partial:
                    last_partial = text
                    self.partial.emit(text)
