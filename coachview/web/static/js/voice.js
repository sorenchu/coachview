// Dictation with Safari's own speech recognition (Web Speech API).
//
// Safari only allows it on HTTPS pages (start the server with --https). It stops listening
// after a silence or about a minute: while the user keeps dictation on, it is restarted.
// What is said is interpreted on the server, with the desktop's rules (core/voice.py).

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;

export class Dictation extends EventTarget {
  static supported() { return !!Recognition; }

  /** Why dictation cannot work here, or null. */
  static problem() {
    if (!window.isSecureContext) {
      return "El dictado por voz necesita HTTPS: arranca el servidor con --https e instala su certificado en el iPad.";
    }
    if (!Recognition) return "Este navegador no tiene reconocimiento de voz (usa Safari en el iPad).";
    return null;
  }

  constructor(lang = "es-ES") {
    super();
    this.lang = lang;
    this.active = false;     // the user wants to listen
    this.recognition = null;
    this.restartTimer = null;
  }

  start() {
    const problem = Dictation.problem();
    if (problem) { this.emit("error", problem); return false; }
    this.active = true;
    this.listen();
    this.emit("state", true);
    return true;
  }

  stop() {
    this.active = false;
    clearTimeout(this.restartTimer);
    const recognition = this.recognition;
    this.recognition = null;
    if (recognition) {
      recognition.onend = null;
      try { recognition.abort(); } catch { /* already stopped */ }
    }
    this.emit("state", false);
  }

  listen() {
    const recognition = new Recognition();
    recognition.lang = this.lang;
    recognition.continuous = true;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;
    recognition.onresult = (event) => {
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const result = event.results[i];
        const text = result[0]?.transcript?.trim() || "";
        if (!text) continue;
        this.emit(result.isFinal ? "final" : "partial", text);
      }
    };
    recognition.onerror = (event) => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        this.emit("error", "Safari no deja usar el micrófono: permítelo para esta página (aA › Ajustes del sitio web).");
        this.stop();
      } else if (event.error === "network") {
        this.emit("error", "El reconocimiento de voz del iPad necesita conexión a internet.");
      }
      // "no-speech" and "aborted" just end this round; onend restarts it.
    };
    recognition.onend = () => {
      if (!this.active || this.recognition !== recognition) return;
      this.restartTimer = setTimeout(() => this.active && this.listen(), 250);
    };
    this.recognition = recognition;
    try {
      recognition.start();
    } catch (error) {
      this.emit("error", `No se pudo iniciar el dictado: ${error.message || error}`);
      this.stop();
    }
  }

  emit(type, detail) {
    this.dispatchEvent(new CustomEvent(type, { detail }));
  }
}
