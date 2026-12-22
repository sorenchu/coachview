// Thin wrapper over the server's JSON API.

export class ApiError extends Error {
  constructor(status, message, body) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

async function request(method, url, body) {
  const options = { method, headers: {} };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(url, options);
  } catch {
    throw new ApiError(0, "No hay conexión con el servidor");
  }
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  if (!response.ok) {
    throw new ApiError(response.status, (data && data.error) || `Error ${response.status}`, data);
  }
  return data;
}

export const api = {
  info: () => request("GET", "/api/info"),
  videos: () => request("GET", "/api/videos"),
  video: (id) => request("GET", `/api/videos/${id}`),
  updateVideo: (id, values) => request("PATCH", `/api/videos/${id}`, values),
  deleteVideo: (id, deleteFile) => request("DELETE", `/api/videos/${id}${deleteFile ? "?file=1" : ""}`),
  opened: (id) => request("POST", `/api/videos/${id}/opened`),
  scan: () => request("POST", "/api/videos/scan"),
  jobs: () => request("GET", "/api/jobs"),
  interpretVoice: (context) => request("POST", "/api/voice/interpret", context),
  analysis: (id) => request("GET", `/api/videos/${id}/analysis`),
  saveAnalysis: (id, document, revision, force = false) =>
    request("PUT", `/api/videos/${id}/analysis`, { document, revision, force }),
  dashboards: () => request("GET", "/api/dashboards"),
  dashboard: (file) => request("GET", `/api/dashboards/${encodeURIComponent(file)}`),
  mediaUrl: (id) => `/media/${id}`,
  exportUrl: (id, fmt) => `/api/videos/${id}/export.${fmt}`,

  /** Upload a File with progress (fetch cannot report upload progress). */
  upload(file, onProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open("PUT", `/api/upload?name=${encodeURIComponent(file.name)}`);
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress && onProgress(e.loaded / e.total);
      xhr.onload = () => {
        let data = null;
        try { data = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else reject(new ApiError(xhr.status, (data && data.error) || `Error ${xhr.status}`, data));
      };
      xhr.onerror = () => reject(new ApiError(0, "Se perdió la conexión durante la subida"));
      xhr.send(file);
    });
  },
};
