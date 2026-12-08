import { extractApiError, isTerminalJobEvent } from "./core.js";
import { consumeSseChunk, flushSseBuffer } from "./chat_core.js";

export class ApiError extends Error {
  constructor(status, message, job = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.job = job;
  }
}

let unauthorizedHandler = null;

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = typeof handler === "function" ? handler : null;
}

function handleUnauthorized(status) {
  if (status === 401 && unauthorizedHandler) {
    unauthorizedHandler();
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
    handleUnauthorized(response.status);
    const parsed = extractApiError(response.status, body);
    throw new ApiError(response.status, parsed.message, parsed.job);
  }
  return body;
}

export function getAuthMe() {
  return requestJson("/api/auth/me", { method: "GET" });
}

export function getHealth() {
  return requestJson("/api/health", { method: "GET" });
}

export function getPresets() {
  return requestJson("/api/presets", { method: "GET" });
}

export function getJobs(limitOrOptions = 20) {
  const opts =
    typeof limitOrOptions === "number"
      ? { limit: limitOrOptions }
      : limitOrOptions || {};
  const params = new URLSearchParams();
  params.set("limit", String(opts.limit ?? 20));
  if (opts.q) params.set("q", String(opts.q));
  if (opts.state) params.set("state", String(opts.state));
  return requestJson(`/api/jobs?${params.toString()}`, {
    method: "GET",
  });
}

export function deleteJob(jobId) {
  return requestJson(`/api/jobs/${encodeURIComponent(jobId)}`, {
    method: "DELETE",
  });
}

export function getGlobalRespell() {
  return requestJson("/api/respell", { method: "GET" });
}

export function saveGlobalRespell(entries) {
  return requestJson("/api/respell", {
    method: "PUT",
    body: JSON.stringify({ entries }),
  });
}

export function getMusicTracks() {
  return requestJson("/api/music", { method: "GET" });
}

async function uploadMultipart(url, file) {
  const form = new FormData();
  form.append("file", file);
  const response = await fetch(url, {
    method: "POST",
    body: form,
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
    handleUnauthorized(response.status);
    const parsed = extractApiError(response.status, body);
    throw new ApiError(response.status, parsed.message, parsed.job);
  }
  return body;
}

export function uploadMusicTrack(file) {
  return uploadMultipart("/api/music", file);
}

export function uploadTakeAudio(jobId, takeIndex, file) {
  return uploadMultipart(
    `/api/jobs/${encodeURIComponent(jobId)}/takes/${Number(takeIndex)}/audio`,
    file,
  );
}

export function uploadIntroAudio(jobId, file) {
  return uploadMultipart(
    `/api/jobs/${encodeURIComponent(jobId)}/intro/audio`,
    file,
  );
}

export function deleteMusicTrack(filename) {
  return requestJson(`/api/music/${encodeURIComponent(filename)}`, {
    method: "DELETE",
  });
}

export function getVoiceCatalog({ gender = "", pitch = "" } = {}) {
  const params = new URLSearchParams();
  if (gender) params.set("gender", gender);
  if (pitch) params.set("pitch", pitch);
  const qs = params.toString();
  return requestJson(`/api/voices/catalog${qs ? `?${qs}` : ""}`, {
    method: "GET",
  });
}

export function auditionVoice(payload) {
  return requestJson("/api/voices/audition", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function saveVoice(payload) {
  return requestJson("/api/voices", {
    method: "POST",
    body: JSON.stringify(payload),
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

export function suggestRhythm(payload) {
  return requestJson("/api/rhythm/suggest", {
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

export function remixJob(jobId, payload = {}) {
  return requestJson(`/api/jobs/${encodeURIComponent(jobId)}/mix`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function retryScore(jobId, payload = { force_asr: false }) {
  return requestJson(`/api/jobs/${encodeURIComponent(jobId)}/score`, {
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

function dispatchChatSseEvent(handlers, evt) {
  if (!evt || !handlers) return;
  const { event, data } = evt;
  handlers.onEvent?.(event, data);
  if (event === "session") handlers.onSession?.(data);
  else if (event === "tool_status") handlers.onToolStatus?.(data);
  else if (event === "delta") handlers.onDelta?.(data);
  else if (event === "ui_actions") handlers.onUiActions?.(data);
  else if (event === "confirmation") handlers.onConfirmation?.(data);
  else if (event === "done") handlers.onDone?.(data);
  else if (event === "error") handlers.onError?.(data);
}

export async function streamChat(body, handlers = {}, { signal } = {}) {
  const response = await fetch("/api/chat/stream", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
    },
    body: JSON.stringify(body),
    signal,
  });

  if (!response.ok) {
    handleUnauthorized(response.status);
    let parsedBody = null;
    const text = await response.text().catch(() => "");
    if (text) {
      try {
        parsedBody = JSON.parse(text);
      } catch {
        parsedBody = { detail: text };
      }
    }
    const parsed = extractApiError(response.status, parsedBody);
    throw new ApiError(response.status, parsed.message, parsed.job);
  }

  if (!response.body || typeof response.body.getReader !== "function") {
    throw new Error("Không nhận được SSE stream từ máy chủ.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let sseState = { buffer: "" };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      const chunk = decoder.decode(value, { stream: true });
      const step = consumeSseChunk(sseState, chunk);
      sseState = step.state;
      for (const evt of step.events) {
        dispatchChatSseEvent(handlers, evt);
      }
    }
    const tail = decoder.decode();
    if (tail) {
      const step = consumeSseChunk(sseState, tail);
      sseState = step.state;
      for (const evt of step.events) {
        dispatchChatSseEvent(handlers, evt);
      }
    }
    const flushed = flushSseBuffer(sseState);
    for (const evt of flushed.events) {
      dispatchChatSseEvent(handlers, evt);
    }
  } finally {
    reader.releaseLock();
  }
}

export function getChatSession(sessionId) {
  return requestJson(`/api/chat/sessions/${encodeURIComponent(sessionId)}`, {
    method: "GET",
  });
}

export function getJobChat(jobId) {
  return requestJson(`/api/jobs/${encodeURIComponent(jobId)}/chat`, {
    method: "GET",
  });
}

export function updateChatConfirmation(confirmationId, body) {
  return requestJson(
    `/api/chat/confirmations/${encodeURIComponent(confirmationId)}`,
    {
      method: "POST",
      body: JSON.stringify(body),
    },
  );
}
