import { extractApiError, isTerminalJobEvent } from "./core.js";

export class ApiError extends Error {
  constructor(status, message, job = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.job = job;
  }
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    headers: {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
    ...options,
  });

  let body = null;
  const text = await response.text();
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = { detail: text };
    }
  }

  if (!response.ok) {
    const parsed = extractApiError(response.status, body);
    throw new ApiError(response.status, parsed.message, parsed.job);
  }
  return body;
}

export function getHealth() {
  return requestJson("/api/health", { method: "GET" });
}

export function getPresets() {
  return requestJson("/api/presets", { method: "GET" });
}

export function getJobs(limit = 20) {
  return requestJson(`/api/jobs?limit=${encodeURIComponent(limit)}`, {
    method: "GET",
  });
}

export function getJob(jobId) {
  return requestJson(`/api/jobs/${encodeURIComponent(jobId)}`, {
    method: "GET",
  });
}

export async function getJobTextFile(jobId, filename) {
  const response = await fetch(
    `/api/jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(filename)}`,
    { method: "GET" },
  );
  if (!response.ok) return null;
  return response.text();
}

export function previewPoem(payload) {
  return requestJson("/api/preview", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function suggestIntro(payload) {
  return requestJson("/api/intro/suggest", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function startRender(payload) {
  return requestJson("/api/render", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function selectTake(jobId, payload) {
  return requestJson(`/api/jobs/${encodeURIComponent(jobId)}/select`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function appendTakes(jobId, count = 1) {
  return requestJson(`/api/jobs/${encodeURIComponent(jobId)}/takes`, {
    method: "POST",
    body: JSON.stringify({ count }),
  });
}

export function retryIntro(jobId, payload = {}) {
  return requestJson(`/api/jobs/${encodeURIComponent(jobId)}/intro/retry`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function subscribeJobEvents(jobId, { onEvent, onDone, onError } = {}) {
  const source = new EventSource(
    `/api/jobs/${encodeURIComponent(jobId)}/events`,
  );
  let closed = false;

  const close = () => {
    if (closed) return;
    closed = true;
    source.close();
  };

  source.onmessage = (msg) => {
    let data;
    try {
      data = JSON.parse(msg.data);
    } catch {
      return;
    }
    if (onEvent) onEvent(data);
    if (isTerminalJobEvent(data)) {
      close();
      if (onDone) onDone(data);
    }
  };

  source.onerror = (err) => {
    if (closed) return;
    close();
    if (onError) onError(err);
  };

  return close;
}
