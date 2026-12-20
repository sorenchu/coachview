// Entry point: two views (library and analysis) switched by the URL hash.

import { AnalysisView } from "./analysis.js";
import { LibraryView } from "./library.js";

const libraryRoot = document.getElementById("library");
const analysisRoot = document.getElementById("analysis");

const library = new LibraryView(libraryRoot, { onOpen: (id) => { location.hash = `#/video/${id}`; } });
const analysis = new AnalysisView(analysisRoot, { onClose: () => { if (location.hash !== "#/") location.hash = "#/"; } });

let currentVideo = null;

async function route() {
  const match = location.hash.match(/^#\/video\/([\w-]+)/);
  if (match) {
    libraryRoot.classList.add("hidden");
    analysisRoot.classList.remove("hidden");
    library.stop();
    if (currentVideo !== match[1]) {
      currentVideo = match[1];
      await analysis.open(match[1]);
    }
  } else {
    if (currentVideo) {
      currentVideo = null;
      if (analysis.doc) await analysis.close();
    }
    analysisRoot.classList.add("hidden");
    libraryRoot.classList.remove("hidden");
    document.title = "CoachView";
    library.load();
  }
}

window.addEventListener("hashchange", route);
route();

// Keep a double tap on buttons from zooming the page on iPad.
document.addEventListener("dblclick", (e) => e.preventDefault(), { passive: false });
