// Video library: list, upload from the iPad, edit match details, remove.

import { api } from "./api.js";
import { icon } from "./icons.js";
import { confirmDialog, dialog, el, formatDuration, menu, toast } from "./util.js";

const JOB_POLL_MS = 3000;

export class LibraryView {
  constructor(root, { onOpen }) {
    this.root = root;
    this.onOpen = onOpen;
    this.videos = [];
    this.uploads = new Map(); // name -> progress element
    this.query = "";
    this.pollTimer = null;
    this.build();
  }

  build() {
    this.fileInput = el("input", {
      type: "file", accept: "video/*,.mkv,.mts,.m2ts,.avi", multiple: true, class: "hidden",
      onchange: () => { this.uploadFiles([...this.fileInput.files]); this.fileInput.value = ""; },
    });
    this.search = el("input", {
      type: "search", class: "search", placeholder: "Buscar por título, equipo, competición…",
      oninput: () => { this.query = this.search.value.trim().toLowerCase(); this.renderGrid(); },
    });
    const refresh = el("button", { class: "icon-btn", title: "Buscar vídeos nuevos en la carpeta del servidor", onclick: () => this.scan() }, icon("refresh"));
    this.uploadList = el("div", { class: "uploads" });
    this.grid = el("div", { class: "video-grid" });
    this.root.append(
      el("header", { class: "topbar library-bar" },
        el("div", { class: "brand" }, el("span", { class: "brand-mark" }, "CV"), "CoachView"),
        this.search, refresh,
        el("button", { class: "btn primary", onclick: () => this.fileInput.click() }, icon("upload", 18), el("span", {}, "Subir vídeo")),
        this.fileInput),
      el("main", { class: "library-main" }, this.uploadList, this.grid));
  }

  async load() {
    try {
      this.videos = await api.videos();
    } catch (err) {
      toast(err.message, { error: true });
      this.videos = [];
    }
    this.renderGrid();
    this.schedulePoll();
  }

  schedulePoll() {
    clearTimeout(this.pollTimer);
    if (this.videos.some((v) => v.job) && !this.root.classList.contains("hidden")) {
      this.pollTimer = setTimeout(() => this.load(), JOB_POLL_MS);
    }
  }

  stop() { clearTimeout(this.pollTimer); }

  matches(v) {
    if (!this.query) return true;
    return [v.title, v.home, v.away, v.competition, v.date, v.notes, v.file].join(" ").toLowerCase().includes(this.query);
  }

  renderGrid() {
    const videos = this.videos.filter((v) => this.matches(v));
    if (!this.videos.length) {
      this.grid.replaceChildren(el("div", { class: "empty-state" },
        el("h2", {}, "Todavía no hay vídeos"),
        el("p", {}, "Sube un partido desde el iPad (Fotos o Archivos) con «Subir vídeo», o copia los archivos en la carpeta de vídeos del servidor y pulsa ", icon("refresh", 16), ".")));
      return;
    }
    this.grid.replaceChildren(...videos.map((v) => this.card(v)));
  }

  card(v) {
    const status = !v.exists ? el("span", { class: "status warn" }, "Falta el archivo")
      : v.job ? el("span", { class: "status" }, `${v.job.kind === "transcode" ? "Convirtiendo" : "Preparando"} ${Math.round(v.job.progress * 100)} %`)
        : v.needs ? el("span", { class: "status warn" }, "Formato no compatible") : null;
    const match = [v.home, v.away].filter(Boolean).join(" – ");
    const more = el("button", { class: "icon-btn card-more", title: "Opciones" }, icon("more"));
    more.addEventListener("click", (e) => {
      e.stopPropagation();
      menu(more, [
        { label: "Editar datos del partido…", action: () => this.edit(v) },
        { label: "Quitar de la biblioteca…", action: () => this.remove(v), danger: true },
      ]);
    });
    const thumb = v.thumbnail
      ? el("img", { src: `${v.thumbnail}?t=${encodeURIComponent(v.added)}`, alt: "", loading: "lazy" })
      : el("div", { class: "thumb-empty" }, icon("play", 36));
    return el("article", {
      class: `video-card${v.playable ? "" : " disabled"}`,
      onclick: () => v.exists && this.onOpen(v.id),
    },
    el("div", { class: "thumb" }, thumb, v.duration_ms ? el("span", { class: "duration" }, formatDuration(v.duration_ms)) : null, status),
    el("div", { class: "card-body" },
      el("div", { class: "card-title" }, el("strong", {}, v.title || v.file), more),
      match ? el("div", { class: "card-line" }, match) : null,
      el("div", { class: "card-line muted" }, [v.date, v.competition].filter(Boolean).join(" · ") || v.file),
      el("div", { class: "card-line muted" }, v.has_analysis ? `${v.events} eventos · ${v.drawings} dibujos` : "Sin análisis")));
  }

  async uploadFiles(files) {
    for (const file of files) {
      const bar = el("div", { class: "progress-bar" }, el("div", { class: "progress-fill" }));
      const label = el("span", {}, `Subiendo «${file.name}»…`);
      const row = el("div", { class: "upload-row" }, label, bar);
      this.uploadList.append(row);
      try {
        const video = await api.upload(file, (p) => {
          bar.firstChild.style.width = `${Math.round(p * 100)}%`;
          label.textContent = `Subiendo «${file.name}»… ${Math.round(p * 100)} %`;
        });
        row.remove();
        toast(video.needs ? `«${file.name}» subido; el servidor lo está convirtiendo para el iPad` : `«${file.name}» subido`);
        await this.load();
        if (!video.needs) await this.edit(video, true);
      } catch (err) {
        label.textContent = `«${file.name}»: ${err.message}`;
        row.classList.add("error");
        setTimeout(() => row.remove(), 8000);
      }
    }
  }

  async scan() {
    try {
      const { added } = await api.scan();
      toast(added.length ? `${added.length} vídeo(s) nuevo(s) añadido(s)` : "No hay vídeos nuevos en la carpeta del servidor");
      await this.load();
    } catch (err) {
      toast(err.message, { error: true });
    }
  }

  async edit(v, isNew = false) {
    const result = await dialog({
      title: isNew ? "Datos del partido" : "Editar datos del partido",
      fields: [
        { name: "title", label: "Título", value: v.title },
        { name: "date", label: "Fecha", type: "date", value: v.date },
        { name: "home", label: "Local", value: v.home },
        { name: "away", label: "Visitante", value: v.away },
        { name: "competition", label: "Competición", value: v.competition },
        { name: "notes", label: "Notas", type: "textarea", value: v.notes },
      ],
      ok: "Guardar", cancel: isNew ? "Más tarde" : "Cancelar",
    });
    if (!result) return;
    try {
      await api.updateVideo(v.id, result);
      await this.load();
    } catch (err) {
      toast(err.message, { error: true });
    }
  }

  async remove(v) {
    const result = await dialog({
      title: "Quitar de la biblioteca",
      message: `«${v.title}» dejará de aparecer en la biblioteca.`,
      fields: [{ name: "file", type: "checkbox", label: "Borrar también el archivo de vídeo subido y su análisis", value: false }],
      ok: "Quitar", danger: true,
    });
    if (!result) return;
    if (result.file && !(await confirmDialog("¿Seguro?", "El vídeo y su análisis se borrarán del servidor y no se podrán recuperar.", "Borrar", true))) return;
    try {
      await api.deleteVideo(v.id, result.file);
      await this.load();
    } catch (err) {
      toast(err.message, { error: true });
    }
  }
}
