/**
 * Pure ESM helpers for Gemini Chat Assistant (zero DOM dependencies).
 * Follows GLOSSARY.md domain terms verbatim.
 */

function defaultEscapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function parseSseBlock(block) {
  const lines = block.split("\n");
  let eventName = "message";
  const dataLines = [];
  let hasField = false;

  for (const line of lines) {
    if (!line || line.startsWith(":")) continue;
    const colonIdx = line.indexOf(":");
    let field = line;
    let value = "";
    if (colonIdx !== -1) {
      field = line.slice(0, colonIdx);
      value = line.slice(colonIdx + 1);
      if (value.startsWith(" ")) value = value.slice(1);
    }
    if (field === "event") {
      eventName = value || "message";
      hasField = true;
    } else if (field === "data") {
      dataLines.push(value);
      hasField = true;
    }
  }

  if (!hasField || dataLines.length === 0) {
    return null;
  }

  const rawData = dataLines.join("\n");
  let data = rawData;
  if (rawData) {
    try {
      data = JSON.parse(rawData);
    } catch {
      data = rawData;
    }
  }
  return { event: eventName, data };
}

/**
 * Parse complete SSE `event:` + `data:` blocks from a text buffer.
 * Returns `{ events, remainder }`.
 */
export function parseSseLines(buffer, { flush = false } = {}) {
  const normalized = String(buffer ?? "")
    .replaceAll("\r\n", "\n")
    .replaceAll("\r", "\n");
  const blocks = normalized.split("\n\n");
  const remainder = flush ? "" : blocks.pop() || "";
  const events = [];

  for (const block of blocks) {
    if (!block.trim()) continue;
    const parsed = parseSseBlock(block);
    if (parsed) events.push(parsed);
  }
  return { events, remainder };
}

/**
 * Incrementally consume an incoming SSE text chunk against `{ buffer }`.
 */
export function consumeSseChunk(state, chunk) {
  const prevBuffer = typeof state?.buffer === "string" ? state.buffer : "";
  const combined = prevBuffer + String(chunk ?? "");
  const { events, remainder } = parseSseLines(combined);
  return {
    state: { buffer: remainder },
    events,
  };
}

/**
 * Flush any trailing SSE block when the stream closes without a trailing blank line.
 */
export function flushSseBuffer(state) {
  const prevBuffer = typeof state?.buffer === "string" ? state.buffer : "";
  if (!prevBuffer.trim()) {
    return { state: { buffer: "" }, events: [] };
  }
  const { events } = parseSseLines(prevBuffer, { flush: true });
  return { state: { buffer: "" }, events };
}

/**
 * Build request payload for `POST /api/chat/stream`.
 */
export function buildChatStreamRequest({
  message,
  sessionId = null,
  jobId = null,
  formState = {},
} = {}) {
  const text = String(message ?? "").trim();
  if (!text) {
    throw new Error("Vui lòng nhập nội dung tin nhắn.");
  }
  const cleanJobId = jobId ? String(jobId).trim() : null;
  const cleanSessionId = sessionId ? String(sessionId).trim() : null;
  return {
    message: text,
    session_id: cleanSessionId || null,
    job_id: cleanJobId || null,
    form_state: formState && typeof formState === "object" ? { ...formState } : {},
  };
}

function cloneJsonValue(value, fallback = null) {
  if (value === undefined || value === null) return fallback;
  if (Array.isArray(value)) {
    return value.map((item) =>
      item && typeof item === "object" ? { ...item } : item,
    );
  }
  if (typeof value === "object") {
    return { ...value };
  }
  return value;
}

/**
 * Capture a deep-enough snapshot of Composer form state for Undo.
 */
export function captureFormSnapshot(formState = {}) {
  const src = formState && typeof formState === "object" ? formState : {};
  return {
    poem: typeof src.poem === "string" ? src.poem : "",
    title: typeof src.title === "string" ? src.title : "",
    author: typeof src.author === "string" ? src.author : "",
    voice: src.voice ? String(src.voice) : "",
    voiceLabel: typeof src.voiceLabel === "string" ? src.voiceLabel : "",
    voiceGender: typeof src.voiceGender === "string" ? src.voiceGender : "",
    voicePitch: typeof src.voicePitch === "string" ? src.voicePitch : "",
    style: typeof src.style === "string" ? src.style : "",
    rhythm: src.rhythm ? String(src.rhythm) : "",
    rhythmConfig: cloneJsonValue(src.rhythmConfig, null),
    emphasis: cloneJsonValue(src.emphasis, null),
    speechText: typeof src.speechText === "string" ? src.speechText : "",
    speechTextEdited: Boolean(src.speechTextEdited),
    normalizedSpeechText:
      typeof src.normalizedSpeechText === "string" ? src.normalizedSpeechText : "",
    mix_preset: src.mix_preset ? String(src.mix_preset) : "",
    music: src.music ? String(src.music) : null,
    takes: Number.isInteger(Number(src.takes)) ? Number(src.takes) : 3,
    introEnabled: Boolean(src.introEnabled),
    introText: typeof src.introText === "string" ? src.introText : "",
    introStyle: typeof src.introStyle === "string" ? src.introStyle : "",
    respell: cloneJsonValue(src.respell, {}),
    applyGlobalRespell: src.applyGlobalRespell !== false,
    bypassCache: Boolean(src.bypassCache),
  };
}

function areRespellEqual(a, b) {
  const mapA = a && typeof a === "object" ? a : {};
  const mapB = b && typeof b === "object" ? b : {};
  const keysA = Object.keys(mapA);
  const keysB = Object.keys(mapB);
  if (keysA.length !== keysB.length) return false;
  return keysA.every((k) => mapA[k] === mapB[k]);
}

/**
 * Apply structured `apply_form_patch` onto `formState` without mutating input.
 * Resets `rhythmConfig`/`emphasis`/`speechTextEdited` only when `poem` or `rhythm` changes
 * unless preserved explicitly.
 */
export function applyFormPatchToState(formState, patch) {
  const prev = captureFormSnapshot(formState);
  const next = captureFormSnapshot(prev);
  const p = patch && typeof patch === "object" ? patch : {};
  const changedFields = [];

  const markChanged = (field) => {
    if (!changedFields.includes(field)) changedFields.push(field);
  };

  if (p.poem !== undefined && p.poem !== null) {
    const val = String(p.poem);
    if (val !== prev.poem) {
      next.poem = val;
      markChanged("poem");
    }
  }
  if (p.title !== undefined && p.title !== null) {
    const val = String(p.title);
    if (val !== prev.title) {
      next.title = val;
      markChanged("title");
    }
  }
  if (p.author !== undefined && p.author !== null) {
    const val = String(p.author);
    if (val !== prev.author) {
      next.author = val;
      markChanged("author");
    }
  }

  const patchVoiceLabel = p.voice_label ?? p.voiceLabel;
  const patchVoiceGender = p.voice_gender ?? p.voiceGender;
  const patchVoicePitch = p.voice_pitch ?? p.voicePitch;

  if (p.voice !== undefined && p.voice !== null) {
    const val = String(p.voice).trim();
    if (val && val !== prev.voice) {
      next.voice = val;
      markChanged("voice");
      if (patchVoiceLabel === undefined) next.voiceLabel = "";
      if (patchVoiceGender === undefined) next.voiceGender = "";
      if (patchVoicePitch === undefined) next.voicePitch = "";
    }
  }
  if (patchVoiceLabel !== undefined && patchVoiceLabel !== null) {
    const val = String(patchVoiceLabel);
    if (val !== next.voiceLabel) {
      next.voiceLabel = val;
      markChanged("voice_label");
    }
  }
  if (patchVoiceGender !== undefined && patchVoiceGender !== null) {
    const val = String(patchVoiceGender);
    if (val !== next.voiceGender) {
      next.voiceGender = val;
      markChanged("voice_gender");
    }
  }
  if (patchVoicePitch !== undefined && patchVoicePitch !== null) {
    const val = String(patchVoicePitch);
    if (val !== next.voicePitch) {
      next.voicePitch = val;
      markChanged("voice_pitch");
    }
  }

  if (p.style !== undefined && p.style !== null) {
    const val = String(p.style);
    if (val !== prev.style) {
      next.style = val;
      markChanged("style");
    }
  }
  if (p.rhythm !== undefined && p.rhythm !== null) {
    const val = String(p.rhythm).trim();
    if (val && val !== prev.rhythm) {
      next.rhythm = val;
      markChanged("rhythm");
    }
  }
  if (p.mix_preset !== undefined && p.mix_preset !== null) {
    const val = String(p.mix_preset).trim();
    if (val && val !== prev.mix_preset) {
      next.mix_preset = val;
      markChanged("mix_preset");
    }
  }
  if (p.music !== undefined) {
    const val = p.music ? String(p.music) : null;
    if (val !== prev.music) {
      next.music = val;
      markChanged("music");
    }
  }
  if (p.takes !== undefined && p.takes !== null) {
    const num = Number(p.takes);
    if (Number.isInteger(num) && num >= 1 && num !== prev.takes) {
      next.takes = num;
      markChanged("takes");
    }
  }

  const patchIntroEnabled = p.intro_enabled ?? p.introEnabled;
  if (patchIntroEnabled !== undefined && patchIntroEnabled !== null) {
    const val = Boolean(patchIntroEnabled);
    if (val !== prev.introEnabled) {
      next.introEnabled = val;
      markChanged("intro_enabled");
    }
  }
  const patchIntroText = p.intro_text ?? p.introText;
  if (patchIntroText !== undefined && patchIntroText !== null) {
    const val = String(patchIntroText);
    if (val !== prev.introText) {
      next.introText = val;
      markChanged("intro_text");
    }
  }
  const patchIntroStyle = p.intro_style ?? p.introStyle;
  if (patchIntroStyle !== undefined && patchIntroStyle !== null) {
    const val = String(patchIntroStyle);
    if (val !== prev.introStyle) {
      next.introStyle = val;
      markChanged("intro_style");
    }
  }

  if (p.respell !== undefined) {
    const clean = {};
    if (p.respell && typeof p.respell === "object") {
      for (const [k, v] of Object.entries(p.respell)) {
        const src = String(k || "").trim();
        const tgt = String(v || "").trim();
        if (src && tgt) clean[src] = tgt;
      }
    }
    if (!areRespellEqual(clean, prev.respell)) {
      next.respell = clean;
      markChanged("respell");
    }
  }

  const patchApplyGlobal = p.apply_global_respell ?? p.applyGlobalRespell;
  if (patchApplyGlobal !== undefined && patchApplyGlobal !== null) {
    const val = Boolean(patchApplyGlobal);
    if (val !== prev.applyGlobalRespell) {
      next.applyGlobalRespell = val;
      markChanged("apply_global_respell");
    }
  }

  const patchBypassCache = p.bypass_cache ?? p.bypassCache;
  if (patchBypassCache !== undefined && patchBypassCache !== null) {
    const val = Boolean(patchBypassCache);
    if (val !== prev.bypassCache) {
      next.bypassCache = val;
      markChanged("bypass_cache");
    }
  }

  const poemOrRhythmChanged = next.poem !== prev.poem || next.rhythm !== prev.rhythm;
  const preserveRhythm = Boolean(p.preserve_rhythm_config ?? p.preserveRhythmConfig);
  const preserveSpeech = Boolean(p.preserve_speech_text ?? p.preserveSpeechText);

  if (poemOrRhythmChanged && !preserveRhythm) {
    next.rhythmConfig = null;
    next.emphasis = null;
  }
  if (poemOrRhythmChanged && !preserveSpeech) {
    next.speechTextEdited = false;
    next.speechText = "";
  }

  return { nextState: next, changedFields };
}

/**
 * Determine whether `patch.voice` already exists in saved `voices.yaml` entries
 * or requires a temporary catalog `<option>` in `#voice-select`.
 */
export function mergeCatalogVoiceOption(voices, patch) {
  const voiceId =
    typeof patch === "string"
      ? patch.trim()
      : String(patch?.voice ?? patch?.voice_id ?? "").trim();

  if (!voiceId) {
    return {
      voiceId: "",
      isSaved: false,
      needsTempOption: false,
      option: null,
      sampleAvailable: false,
      savedVoice: null,
    };
  }

  const list = Array.isArray(voices) ? voices : [];
  const saved = list.find((v) => v?.voice_id === voiceId) || null;
  if (saved) {
    return {
      voiceId,
      isSaved: true,
      needsTempOption: false,
      option: null,
      sampleAvailable: Boolean(saved.sample_available),
      savedVoice: saved,
    };
  }

  const rawLabel =
    typeof patch === "object" && patch
      ? String(patch.voice_label ?? patch.voiceLabel ?? "").trim()
      : "";
  const gender =
    typeof patch === "object" && patch
      ? String(patch.voice_gender ?? patch.voiceGender ?? "").trim()
      : "";
  const pitch =
    typeof patch === "object" && patch
      ? String(patch.voice_pitch ?? patch.voicePitch ?? "").trim()
      : "";

  const baseName = rawLabel || voiceId;
  const meta = [gender, pitch].filter(Boolean).join("/");
  const idSuffix = baseName === voiceId ? "" : ` (${voiceId})`;
  const label = `${baseName}${meta ? ` [${meta}]` : ""}${idSuffix} — Catalog (tạm)`;

  return {
    voiceId,
    isSaved: false,
    needsTempOption: true,
    option: {
      value: voiceId,
      label,
      isCatalogTemp: true,
      voiceLabel: baseName,
      voiceGender: gender,
      voicePitch: pitch,
    },
    sampleAvailable: false,
    savedVoice: null,
  };
}

/**
 * XSS-safe basic formatting for assistant chat text:
 * escapes HTML first, then formats inline `` `code` ``, `**bold**`, and line breaks.
 */
export function formatAssistantTextHtml(text, escapeHtml = defaultEscapeHtml) {
  const raw = String(text ?? "");
  if (!raw) return "";

  const escapeFn = typeof escapeHtml === "function" ? escapeHtml : defaultEscapeHtml;
  const escaped = escapeFn(raw)
    .replaceAll("\r\n", "\n")
    .replaceAll("\r", "\n");

  const codeSpans = [];
  const withPlaceholders = escaped.replace(/`([^`\n]+)`/g, (_match, code) => {
    const idx = codeSpans.length;
    codeSpans.push(`<code>${code}</code>`);
    return `\u0000CODE_${idx}\u0000`;
  });

  const withBold = withPlaceholders.replace(
    /\*\*([^*\n]+?)\*\*/g,
    "<strong>$1</strong>",
  );

  const paragraphs = withBold
    .split(/\n{2,}/)
    .map((para) => `<p>${para.replaceAll("\n", "<br />")}</p>`)
    .join("");

  return paragraphs.replace(
    /\u0000CODE_(\d+)\u0000/g,
    (_match, idx) => codeSpans[Number(idx)] ?? "",
  );
}

/**
 * Resolve display metadata for chat confirmation cards.
 */
export function getConfirmationMeta(confirmation) {
  const rawKind = confirmation?.kind || "";
  const payload = confirmation?.payload || {};
  const kind = rawKind === "job_action" ? payload.action || "remix" : rawKind;

  if (kind === "render") {
    return {
      kind: "render",
      title: "Xác nhận Render",
      actionLabel: "Render ngay",
    };
  }
  if (kind === "select_take") {
    const takeNum = Number(payload.take_index ?? 0) + 1;
    return {
      kind: "select_take",
      title: `Chọn Take #${takeNum} & Remix`,
      actionLabel: `Chọn Take #${takeNum} & Remix`,
    };
  }
  if (kind === "retry_intro") {
    return {
      kind: "retry_intro",
      title: "Tạo lại Dẫn thơ",
      actionLabel: "Regenerate Dẫn thơ",
    };
  }
  return {
    kind: "remix",
    title: "Xác nhận Remix",
    actionLabel: "Remix ngay",
  };
}
