import {
  appendTakes,
  auditionVoice,
  deleteJob,
  deleteMusicTrack,
  getAuthMe,
  getGlobalRespell,
  getHealth,
  getJob,
  getJobTextFile,
  getJobs,
  getMusicTracks,
  getPresets,
  getVoiceCatalog,
  previewPoem,
  remixJob,
  retryIntro,
  retryScore,
  saveGlobalRespell,
  saveVoice,
  selectTake,
  setUnauthorizedHandler,
  startRender,
  subscribeJobEvents,
  suggestIntro,
  suggestRhythm,
  uploadIntroAudio,
  uploadMusicTrack,
  uploadTakeAudio,
} from "./api.js";
import {
  DEFAULT_STYLE,
  STAGE_META,
  applySseEvent,
  buildRenderPayload,
  cacheBustedUrl,
  canRegenerateIntro,
  collectJobDiagnostics,
  countPoemLines,
  createInitialProgress,
  formatDuration,
  formatPauseKind,
  formatRespellLines,
  formatUsd,
  manualAudioDownloadName,
  mergeRespellEntries,
  parseRespellLines,
  progressFromJob,
  resolveFinalRawDownloads,
} from "./core.js";
import { createChatController } from "./chat.js";
import {
  applyFormPatchToState,
  captureFormSnapshot,
  mergeCatalogVoiceOption,
} from "./chat_core.js";
import { drawWaveformCanvas, loadAndDrawWaveform } from "./waveform.js";

const state = {
  presets: null,
  health: null,
  jobs: [],
  musicTracks: [],
  voiceCatalog: [],
  lastAudition: null,
  globalRespell: {},
  activeJobId: null,
  activeJob: null,
  progress: createInitialProgress(3, true, null),
  busy: false,
  unsubscribeSse: null,
  pollTimer: null,
  takesModule: null,
  recentModule: null,
  chatModule: null,
  rhythmConfig: null,
  emphasis: null,
  speechText: "",
  normalizedSpeechText: "",
  speechTextEdited: false,
  mixPaddingEdited: false,
  lastPreview: null,
  recentQuery: "",
  recentStateFilter: "",
};

const el = {
  headerJobTitle: document.getElementById("header-job-title"),
  themeToggleBtn: document.getElementById("theme-toggle-btn"),
  historyDrawerBtn: document.getElementById("history-drawer-btn"),
  historyCountBadge: document.getElementById("history-count-badge"),
  historyDrawer: document.getElementById("history-drawer"),
  historyDrawerBackdrop: document.getElementById("history-drawer-backdrop"),
  historyDrawerClose: document.getElementById("history-drawer-close"),
  introAccordion: document.getElementById("intro-accordion"),
  costPopoverWrap: document.getElementById("cost-popover-wrap"),
  costPopoverBtn: document.getElementById("cost-popover-btn"),
  finalMoreWrap: document.getElementById("final-more-wrap"),
  finalMoreBtn: document.getElementById("final-more-btn"),
  errorsDetails: document.getElementById("errors-details"),
  errorsSummaryBadge: document.getElementById("errors-summary-badge"),
  healthBanner: document.getElementById("health-banner"),
  authUserBar: document.getElementById("auth-user-bar"),
  authUserLabel: document.getElementById("auth-user-label"),
  renderForm: document.getElementById("render-form"),
  poemInput: document.getElementById("poem-input"),
  poemGutter: document.getElementById("poem-gutter"),
  poemFontSwitcher: document.getElementById("poem-font-switcher"),
  poemLineCount: document.getElementById("poem-line-count"),
  titleInput: document.getElementById("title-input"),
  authorInput: document.getElementById("author-input"),
  voiceSelect: document.getElementById("voice-select"),
  voiceSampleBtn: document.getElementById("voice-sample-btn"),
  voiceSamplePlayer: document.getElementById("voice-sample-player"),
  catalogGenderFilter: document.getElementById("catalog-gender-filter"),
  catalogPitchFilter: document.getElementById("catalog-pitch-filter"),
  loadVoiceCatalogBtn: document.getElementById("load-voice-catalog-btn"),
  catalogVoiceSelect: document.getElementById("catalog-voice-select"),
  auditionVoiceBtn: document.getElementById("audition-voice-btn"),
  auditionSampleInput: document.getElementById("audition-sample-input"),
  auditionStatus: document.getElementById("audition-status"),
  auditionPlayer: document.getElementById("audition-player"),
  voiceSaveBox: document.getElementById("voice-save-box"),
  saveVoiceLabel: document.getElementById("save-voice-label"),
  saveVoiceF0Min: document.getElementById("save-voice-f0-min"),
  saveVoiceF0Max: document.getElementById("save-voice-f0-max"),
  saveVoiceNotes: document.getElementById("save-voice-notes"),
  saveVoiceBtn: document.getElementById("save-voice-btn"),
  styleInput: document.getElementById("style-input"),
  rhythmSelect: document.getElementById("rhythm-select"),
  suggestRhythmBtn: document.getElementById("suggest-rhythm-btn"),
  rhythmSuggestStatus: document.getElementById("rhythm-suggest-status"),
  markupGuideBody: document.getElementById("markup-guide-body"),
  mixPresetSelect: document.getElementById("mix-preset-select"),
  introDelayInput: document.getElementById("intro-delay-input"),
  outroTailInput: document.getElementById("outro-tail-input"),
  mixPaddingHint: document.getElementById("mix-padding-hint"),
  musicSelect: document.getElementById("music-select"),
  musicPreviewBtn: document.getElementById("music-preview-btn"),
  musicUploadBtn: document.getElementById("music-upload-btn"),
  musicUploadInput: document.getElementById("music-upload-input"),
  musicDeleteBtn: document.getElementById("music-delete-btn"),
  musicPreviewPlayer: document.getElementById("music-preview-player"),
  musicStatus: document.getElementById("music-status"),
  applyGlobalRespell: document.getElementById("apply-global-respell"),
  jobRespellInput: document.getElementById("job-respell-input"),
  respellMergedList: document.getElementById("respell-merged-list"),
  globalRespellInput: document.getElementById("global-respell-input"),
  saveGlobalRespellBtn: document.getElementById("save-global-respell-btn"),
  respellStatus: document.getElementById("respell-status"),
  takesInput: document.getElementById("takes-input"),
  bypassCache: document.getElementById("bypass-cache"),
  introEnabled: document.getElementById("intro-enabled"),
  introText: document.getElementById("intro-text"),
  introStyleInput: document.getElementById("intro-style-input"),
  suggestIntroBtn: document.getElementById("suggest-intro-btn"),
  introSuggestStatus: document.getElementById("intro-suggest-status"),
  introRegenerateRow: document.getElementById("intro-regenerate-row"),
  regenerateIntroBtn: document.getElementById("regenerate-intro-btn"),
  introRegenerateStatus: document.getElementById("intro-regenerate-status"),
  introAudioRow: document.getElementById("intro-audio-row"),
  introAudioPlayer: document.getElementById("intro-audio-player"),
  introAudioDownload: document.getElementById("intro-audio-download"),
  introAudioReplaceBtn: document.getElementById("intro-audio-replace-btn"),
  introAudioReplaceInput: document.getElementById("intro-audio-replace-input"),
  introAudioStatus: document.getElementById("intro-audio-status"),
  bootstrapError: document.getElementById("bootstrap-error"),
  formError: document.getElementById("form-error"),
  previewBtn: document.getElementById("preview-btn"),
  renderBtn: document.getElementById("render-btn"),
  previewMeterBadge: document.getElementById("preview-meter-badge"),
  previewPanel: document.getElementById("preview-panel"),
  jobStateBadge: document.getElementById("job-state-badge"),
  jobMeta: document.getElementById("job-meta"),
  progressBarFill: document.getElementById("progress-bar-fill"),
  progressPercent: document.getElementById("progress-percent"),
  progressCost: document.getElementById("progress-cost"),
  stageList: document.getElementById("stage-list"),
  takesPanel: document.getElementById("takes-panel"),
  takesControls: document.getElementById("takes-controls"),
  takesGrid: document.getElementById("takes-grid"),
  finalModeBadge: document.getElementById("final-mode-badge"),
  finalSummary: document.getElementById("final-summary"),
  finalPlayer: document.getElementById("final-player"),
  finalTransport: document.getElementById("final-transport"),
  finalPlayBtn: document.getElementById("final-play-btn"),
  finalScrubber: document.getElementById("final-scrubber"),
  finalWaveformCanvas: document.getElementById("final-waveform-canvas"),
  finalTimecode: document.getElementById("final-timecode"),
  finalDownloads: document.getElementById("final-downloads"),
  downloadWav: document.getElementById("download-wav"),
  downloadMp3: document.getElementById("download-mp3"),
  downloadRawIntro: document.getElementById("download-raw-intro"),
  downloadRawTake: document.getElementById("download-raw-take"),
  downloadRawTakeLabel: document.getElementById("download-raw-take-label"),
  costTotalBadge: document.getElementById("cost-total-badge"),
  costTts: document.getElementById("cost-tts"),
  costAsr: document.getElementById("cost-asr"),
  costText: document.getElementById("cost-text"),
  costTotal: document.getElementById("cost-total"),
  costAttemptNote: document.getElementById("cost-attempt-note"),
  errorsPanel: document.getElementById("errors-panel"),
  recentSearchInput: document.getElementById("recent-search-input"),
  recentStateFilter: document.getElementById("recent-state-filter"),
  recentPanel: document.getElementById("recent-panel"),
  recentRefreshBtn: document.getElementById("recent-refresh-btn"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function showFormError(message) {
  if (!message) {
    el.formError.textContent = "";
    el.formError.classList.add("hidden");
    return;
  }
  el.formError.textContent = message;
  el.formError.classList.remove("hidden");
}

function readJobRespellParsed() {
  return parseRespellLines(el.jobRespellInput ? el.jobRespellInput.value : "");
}

function readFormValues() {
  const respellParsed = readJobRespellParsed();
  return {
    poem: el.poemInput.value,
    title: el.titleInput.value,
    author: el.authorInput.value,
    voice: el.voiceSelect.value,
    style: el.styleInput.value || DEFAULT_STYLE,
    rhythm: el.rhythmSelect.value,
    rhythmConfig: state.rhythmConfig,
    respell: respellParsed.ok ? respellParsed.entries : {},
    respellError: respellParsed.ok ? null : respellParsed.error,
    applyGlobalRespell: el.applyGlobalRespell ? el.applyGlobalRespell.checked : true,
    speechText: state.speechText,
    speechTextEdited: state.speechTextEdited,
    emphasis: state.emphasis,
    mix_preset: el.mixPresetSelect.value,
    music: el.musicSelect && el.musicSelect.value ? el.musicSelect.value : null,
    introDelaySec:
      el.introDelayInput && !el.introDelayInput.disabled
        ? el.introDelayInput.value
        : null,
    outroTailSec:
      el.outroTailInput && !el.outroTailInput.disabled
        ? el.outroTailInput.value
        : null,
    takes: Number(el.takesInput.value || 3),
    bypassCache: Boolean(el.bypassCache && el.bypassCache.checked),
    introEnabled: el.introEnabled.checked,
    introText: el.introText.value,
    introStyle: el.introStyleInput ? el.introStyleInput.value : "",
  };
}

function syncPoemGutter() {
  if (!el.poemGutter || !el.poemInput) return;
  const lineCount = Math.max(6, String(el.poemInput.value || "").split(/\r?\n/).length);
  const nums = [];
  for (let i = 1; i <= lineCount; i += 1) {
    nums.push(String(i).padStart(2, "0"));
  }
  el.poemGutter.textContent = nums.join("\n");
  el.poemGutter.scrollTop = el.poemInput.scrollTop;
}

function updateLineCount() {
  const count = countPoemLines(el.poemInput.value);
  el.poemLineCount.textContent = count > 32 ? `${count}/32 Dòng` : `${count} Dòng`;
  el.poemLineCount.className =
    count >= 4 && count <= 32 ? "badge ok mono-num" : "badge warn mono-num";
  syncPoemGutter();
}

function renderHealth(health) {
  state.health = health;
  if (!el.healthBanner) return;
  if (!health) {
    el.healthBanner.className = "health-banner degraded";
    el.healthBanner.innerHTML = `
      <button type="button" class="health-trigger" aria-expanded="false">
        <span class="health-dot" aria-hidden="true"></span>
        <span>Lỗi kiểm tra</span>
      </button>
      <div class="health-popover">
        <div class="health-popover-title">Trạng thái hệ thống</div>
        <div class="health-warn-text">Không kiểm tra được /api/health.</div>
      </div>
    `;
    return;
  }

  const isOk = health.status === "ok";
  el.healthBanner.className = `health-banner ${isOk ? "ok" : "degraded"}`;

  const pills = [
    { label: "ffmpeg", ok: Boolean(health.ffmpeg), hint: "thiếu ffmpeg" },
    {
      label: "nhạc nền",
      ok: Boolean(health.music_ready),
      hint: "chưa có MUSIC_PATH (chỉ dùng được san_khau_kho)",
    },
    {
      label: "provider key",
      ok: Boolean(health.provider_key),
      hint: "thiếu GEMINI_API_KEY",
    },
  ];

  const warnings = pills
    .filter((item) => !item.ok)
    .map((item) => item.hint);

  el.healthBanner.innerHTML = `
    <button type="button" class="health-trigger" aria-expanded="false">
      <span class="health-dot" aria-hidden="true"></span>
      <span>${isOk ? "System OK" : "Cảnh báo"}</span>
      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="m6 9 6 6 6-6" />
      </svg>
    </button>
    <div class="health-popover">
      <div class="health-popover-title">Kiểm tra hệ thống</div>
      <div class="health-pills-col">
        ${pills
          .map(
            (item) =>
              `<div class="pill ${item.ok ? "pill-ok" : "pill-bad"}"><span class="pill-left"><span class="pill-dot" aria-hidden="true"></span>${escapeHtml(
                item.label,
              )}</span><span>${item.ok ? "OK" : "Thiếu"}</span></div>`,
          )
          .join("")}
      </div>
      ${
        warnings.length
          ? `<div class="health-warn-text">${escapeHtml(warnings.join(" • "))}</div>`
          : ""
      }
    </div>
  `;

  const trigger = el.healthBanner.querySelector(".health-trigger");
  trigger?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const open = el.healthBanner.classList.toggle("is-open");
    trigger.setAttribute("aria-expanded", open ? "true" : "false");
  });
}

function populateSelect(selectEl, items, selectedValue, mapOption) {
  selectEl.innerHTML = "";
  for (const item of items) {
    const { value, label } = mapOption(item);
    const opt = document.createElement("option");
    opt.value = value;
    opt.textContent = label;
    if (value === selectedValue) opt.selected = true;
    selectEl.appendChild(opt);
  }
}

function getSelectedVoiceMeta() {
  const opt = el.voiceSelect?.selectedOptions?.[0];
  if (!opt || opt.dataset.catalogTemp !== "true") {
    return { voiceLabel: "", voiceGender: "", voicePitch: "" };
  }
  return {
    voiceLabel: opt.dataset.voiceLabel || "",
    voiceGender: opt.dataset.voiceGender || "",
    voicePitch: opt.dataset.voicePitch || "",
  };
}

function getChatFormState() {
  return {
    ...readFormValues(),
    ...getSelectedVoiceMeta(),
    normalizedSpeechText: state.normalizedSpeechText,
  };
}

function ensureVoiceOption(voiceId, meta = {}) {
  if (!el.voiceSelect) return;
  const voices = state.presets?.voices?.voices || [];
  const merged = mergeCatalogVoiceOption(voices, {
    voice: voiceId,
    voice_label: meta.voice_label ?? meta.voiceLabel,
    voice_gender: meta.voice_gender ?? meta.voiceGender,
    voice_pitch: meta.voice_pitch ?? meta.voicePitch,
  });
  for (const stale of el.voiceSelect.querySelectorAll('option[data-catalog-temp="true"]')) {
    if (stale.value !== merged.voiceId) {
      stale.remove();
    }
  }
  if (!merged.voiceId) {
    syncVoiceSampleButton();
    return;
  }
  if (merged.needsTempOption && merged.option) {
    let opt = [...el.voiceSelect.options].find((o) => o.value === merged.voiceId);
    if (!opt) {
      opt = document.createElement("option");
      opt.value = merged.option.value;
      el.voiceSelect.appendChild(opt);
    }
    opt.textContent = merged.option.label;
    opt.dataset.catalogTemp = "true";
    opt.dataset.voiceLabel = merged.option.voiceLabel || "";
    opt.dataset.voiceGender = merged.option.voiceGender || "";
    opt.dataset.voicePitch = merged.option.voicePitch || "";
  }
  if ([...el.voiceSelect.options].some((o) => o.value === merged.voiceId)) {
    el.voiceSelect.value = merged.voiceId;
  }
  syncVoiceSampleButton();
}

function applyComposerState(nextState, changedFields = []) {
  if (!nextState) return;
  el.poemInput.value = nextState.poem ?? "";
  updateLineCount();
  el.titleInput.value = nextState.title ?? "";
  el.authorInput.value = nextState.author ?? "";
  if (nextState.voice) {
    ensureVoiceOption(nextState.voice, {
      voice_label: nextState.voiceLabel,
      voice_gender: nextState.voiceGender,
      voice_pitch: nextState.voicePitch,
    });
  }
  el.styleInput.value = nextState.style ?? "";
  if (
    nextState.rhythm &&
    [...el.rhythmSelect.options].some((o) => o.value === nextState.rhythm)
  ) {
    el.rhythmSelect.value = nextState.rhythm;
  }
  if (
    nextState.mix_preset &&
    [...el.mixPresetSelect.options].some((o) => o.value === nextState.mix_preset)
  ) {
    el.mixPresetSelect.value = nextState.mix_preset;
    syncMixPaddingInputs({ force: false });
  }
  if (nextState.music !== undefined) {
    renderMusicControls(state.musicTracks, nextState.music || "");
  }
  if (nextState.takes) {
    el.takesInput.value = String(nextState.takes);
  }
  el.introEnabled.checked = Boolean(nextState.introEnabled);
  el.introText.value = nextState.introText ?? "";
  if (el.introStyleInput) {
    el.introStyleInput.value = nextState.introStyle ?? "";
  }
  const touchedIntro = changedFields.some(
    (f) => f === "intro_enabled" || f === "intro_text" || f === "intro_style",
  );
  if (touchedIntro && nextState.introEnabled && el.introAccordion) {
    el.introAccordion.open = true;
  }
  if (el.applyGlobalRespell) {
    el.applyGlobalRespell.checked = nextState.applyGlobalRespell !== false;
  }
  if (el.jobRespellInput) {
    el.jobRespellInput.value = formatRespellLines(nextState.respell || {});
  }
  renderMergedRespellChips();
  if (el.bypassCache) {
    el.bypassCache.checked = Boolean(nextState.bypassCache);
  }
  state.rhythmConfig = nextState.rhythmConfig ?? null;
  state.emphasis = Array.isArray(nextState.emphasis) ? nextState.emphasis : null;
  state.speechText = nextState.speechText ?? "";
  state.speechTextEdited = Boolean(nextState.speechTextEdited);
  if (!state.activeJobId) {
    syncHeaderJobTitle(null);
  }
}

function applyChatFormPatch(patch) {
  const current = getChatFormState();
  const undoSnapshot = captureFormSnapshot(current);
  const { nextState, changedFields } = applyFormPatchToState(current, patch);
  applyComposerState(nextState, changedFields);
  return { undoSnapshot, changedFields };
}

function restoreChatFormSnapshot(snapshot) {
  applyComposerState(snapshot, ["intro_enabled", "intro_text", "intro_style"]);
}

function renderVoiceControls(voicesData) {
  const voices = voicesData?.voices || [];
  const selectedVoice = voicesData?.selected || el.voiceSelect.value || "";
  if (voices.length > 0) {
    populateSelect(el.voiceSelect, voices, selectedVoice, (v) => {
      const meta = [v.gender, v.pitch].filter(Boolean).join("/");
      const base = v.label || v.voice_id;
      return {
        value: v.voice_id,
        label: meta ? `${base} [${meta}] (${v.voice_id})` : `${base} (${v.voice_id})`,
      };
    });
  } else {
    populateSelect(
      el.voiceSelect,
      [{ voice_id: selectedVoice || "default", label: selectedVoice || "Mặc định" }],
      selectedVoice || "default",
      (v) => ({ value: v.voice_id, label: v.label }),
    );
  }
  syncVoiceSampleButton();
}

function syncVoiceSampleButton() {
  if (!el.voiceSampleBtn) return;
  const vid = el.voiceSelect.value;
  const entry = (state.presets?.voices?.voices || []).find((v) => v.voice_id === vid);
  el.voiceSampleBtn.disabled = !entry?.sample_available;
}

function renderMusicControls(tracks, preferredPath = null) {
  state.musicTracks = Array.isArray(tracks) ? tracks : [];
  if (!el.musicSelect) return;
  const chosen =
    preferredPath ||
    el.musicSelect.value ||
    state.musicTracks.find((t) => t.is_default)?.path ||
    state.musicTracks[0]?.path ||
    "";
  const options = [...state.musicTracks];
  if (chosen && !options.some((t) => t.path === chosen)) {
    options.push({
      path: chosen,
      name: String(chosen).split("/").pop() || chosen,
      is_default: false,
      url: null,
    });
  }
  if (options.length === 0) {
    populateSelect(el.musicSelect, [{ path: "", name: "(Chưa có nhạc nền)" }], "", (t) => ({
      value: t.path,
      label: t.name,
    }));
  } else {
    populateSelect(el.musicSelect, options, chosen, (t) => ({
      value: t.path,
      label: t.is_default ? `${t.name} (mặc định)` : t.name,
    }));
  }
  syncMusicActionButtons();
}

function syncMusicActionButtons() {
  if (!el.musicSelect) return;
  const track = state.musicTracks.find((t) => t.path === el.musicSelect.value);
  if (el.musicPreviewBtn) el.musicPreviewBtn.disabled = !track?.url;
  if (el.musicDeleteBtn) el.musicDeleteBtn.disabled = !track || Boolean(track.is_default);
}

function getMixPresetMeta(name) {
  const list = state.presets?.mix?.presets || [];
  return list.find((m) => m.name === name) || null;
}

function syncMixPaddingInputs({ force = false, introValue = null, outroValue = null } = {}) {
  if (!el.introDelayInput || !el.outroTailInput) return;
  const meta = getMixPresetMeta(el.mixPresetSelect?.value);
  const isDry = Boolean(meta && meta.music_db === null);
  el.introDelayInput.disabled = isDry;
  el.outroTailInput.disabled = isDry;

  if (introValue !== null && introValue !== undefined && Number.isFinite(Number(introValue))) {
    el.introDelayInput.value = String(isDry ? 0 : Number(introValue));
  } else if (force || !state.mixPaddingEdited || isDry) {
    const defIntro = meta?.intro_delay_sec ?? (isDry ? 0 : 2);
    el.introDelayInput.value = String(defIntro);
  }

  if (outroValue !== null && outroValue !== undefined && Number.isFinite(Number(outroValue))) {
    el.outroTailInput.value = String(isDry ? 0 : Number(outroValue));
  } else if (force || !state.mixPaddingEdited || isDry) {
    const defOutro = meta?.outro_tail_sec ?? (isDry ? 0 : 4);
    el.outroTailInput.value = String(defOutro);
  }

  if (isDry) {
    state.mixPaddingEdited = false;
  }
  if (el.mixPaddingHint) {
    el.mixPaddingHint.textContent = isDry
      ? "Preset khô (không nhạc nền) luôn đặt Intro/Outro nhạc = 0s."
      : "Nhạc solo trước/sau giọng đọc; preset khô tự đặt 0s.";
  }
}

function renderMergedRespellChips() {
  if (!el.respellMergedList) return;
  const parsed = readJobRespellParsed();
  if (!parsed.ok) {
    el.respellMergedList.innerHTML = `<span class="hint-line">${escapeHtml(parsed.error)}</span>`;
    return;
  }
  const applyGlobal = el.applyGlobalRespell ? el.applyGlobalRespell.checked : true;
  const { items } = mergeRespellEntries(state.globalRespell, parsed.entries, applyGlobal);
  if (items.length === 0) {
    el.respellMergedList.innerHTML =
      '<span class="hint-line">Chưa có quy tắc Respell nào đang áp dụng.</span>';
    return;
  }
  el.respellMergedList.innerHTML = items
    .map((item) => {
      const cls =
        item.origin === "disabled" ? "respell-chip is-disabled" : "respell-chip";
      const tag =
        item.origin === "global"
          ? "global"
          : item.origin === "overridden"
            ? "ghi đè"
            : item.origin === "disabled"
              ? "đã bỏ qua"
              : "bài này";
      const skipBtn =
        item.origin === "global"
          ? `<button type="button" class="btn btn-secondary btn-xs" data-skip-respell="${escapeHtml(item.source)}">Bỏ qua</button>`
          : "";
      return `<span class="${cls}"><strong>${escapeHtml(item.source)}</strong> → ${escapeHtml(
        item.target,
      )} <span class="muted">(${tag})</span>${skipBtn}</span>`;
    })
    .join("");

  for (const btn of el.respellMergedList.querySelectorAll("[data-skip-respell]")) {
    btn.addEventListener("click", () => {
      const source = btn.dataset.skipRespell;
      if (!source || !el.jobRespellInput) return;
      const existing = el.jobRespellInput.value.trim();
      el.jobRespellInput.value = existing ? `${existing}\n${source} = ${source}` : `${source} = ${source}`;
      renderMergedRespellChips();
    });
  }
}

function renderPresets(presets) {
  state.presets = presets;
  renderVoiceControls(presets?.voices);

  const rhythmPresets = presets?.rhythm?.presets || [];
  populateSelect(
    el.rhythmSelect,
    rhythmPresets,
    presets?.rhythm?.selected || "",
    (r) => ({ value: r.name, label: r.label ? `${r.label} (${r.name})` : r.name }),
  );

  const mixPresets = presets?.mix?.presets || [];
  populateSelect(
    el.mixPresetSelect,
    mixPresets,
    presets?.mix?.selected || "",
    (m) => ({ value: m.name, label: m.label ? `${m.label} (${m.name})` : m.name }),
  );
  syncMixPaddingInputs({ force: true });

  const takesMax = Number(presets?.takes?.max);
  const takesDefault = Number(presets?.takes?.default);
  if (Number.isInteger(takesMax) && takesMax >= 1) {
    el.takesInput.max = String(takesMax);
    const label = el.takesInput.previousElementSibling;
    if (label && label.classList.contains("field-label")) {
      label.textContent = `Số Take (1–${takesMax})`;
    }
  }
  if (Number.isInteger(takesDefault) && takesDefault >= 1) {
    el.takesInput.value = String(takesDefault);
  }

  renderMarkupGuide(presets?.markup_guide);
  renderTakesSection();
}

function renderMarkupGuide(guide) {
  if (!el.markupGuideBody || !guide) return;
  const tags = Array.isArray(guide.poetry_ai_tags) ? guide.poetry_ai_tags : [];
  const items = tags
    .map(
      (item) =>
        `<li><code>${escapeHtml(item.tag)}</code>: ${escapeHtml(item.role)}</li>`,
    )
    .join("");
  el.markupGuideBody.innerHTML = `
    <div>${escapeHtml(guide.syntax || "")}</div>
    ${items ? `<ul class="markup-guide-list">${items}</ul>` : ""}
    ${guide.emphasis_rule ? `<div>${escapeHtml(guide.emphasis_rule)}</div>` : ""}
  `;
}

function renderPreview(preview) {
  if (!preview) return;
  state.lastPreview = preview;
  state.normalizedSpeechText = preview.normalized_speech_text || preview.speech_text || "";
  if (!state.speechTextEdited) {
    state.speechText = preview.speech_text || "";
  } else if (preview.speech_text_edited && preview.speech_text) {
    state.speechText = preview.speech_text;
  }

  el.previewMeterBadge.textContent = `${preview.meter_label || preview.meter} • ${
    (preview.syllable_counts || []).length
  } Dòng`;
  el.previewMeterBadge.className = "badge ok";
  el.previewMeterBadge.classList.remove("hidden");

  const warningsHtml =
    Array.isArray(preview.warnings) && preview.warnings.length
      ? `<div class="alert alert-warn"><strong>Cảnh báo:</strong> ${preview.warnings
          .map((w) => escapeHtml(w))
          .join("<br />")}</div>`
      : "";

  const respellEntries = Object.entries(preview.respell_applied || {});
  const respellNoteHtml = respellEntries.length
    ? `<div class="hint-line">Respell đang áp (${respellEntries.length}): ${respellEntries
        .map(([k, v]) => `<code>${escapeHtml(k)} → ${escapeHtml(v)}</code>`)
        .join(", ")}</div>`
    : "";

  const pauseItems = (preview.pause_plan || [])
    .map(
      (p) =>
        `<li><span class="pause-pos">Dòng ${Number(p.line_index) + 1}, sau Tiếng ${
          p.syllable_position
        }</span><span class="pause-meta"><span class="pause-kind-pill">${escapeHtml(
          formatPauseKind(p.kind),
        )}</span><span class="pause-sec">${Number(p.target_seconds).toFixed(2)}s</span></span></li>`,
    )
    .join("");

  const costText = preview.pricing_available
    ? `${formatUsd(preview.estimated_cost_usd)} (${
        preview.cost_basis?.takes || 1
      } Take • ${escapeHtml(preview.cost_basis?.model || "TTS")})`
    : "Chưa có bảng giá TTS";

  const editedBadge = `<span id="speech-edited-badge" class="badge warn ${
    state.speechTextEdited ? "" : "hidden"
  }">Đang dùng Văn bản đọc sửa tay</span>`;

  el.previewPanel.innerHTML = `
    <div class="preview-kpis">
      <div class="preview-kpi">
        <span class="preview-kpi-label">Tiếng mỗi Dòng</span>
        <strong class="preview-kpi-value mono-num">${escapeHtml(
          (preview.syllable_counts || []).join(" / ") || "0",
        )}</strong>
      </div>
      <div class="preview-kpi">
        <span class="preview-kpi-label">Thời lượng ước tính</span>
        <strong class="preview-kpi-value mono-num">${escapeHtml(
          formatDuration(preview.estimated_duration_s),
        )}</strong>
      </div>
      <div class="preview-kpi">
        <span class="preview-kpi-label">Cost ước tính</span>
        <strong class="preview-kpi-value mono-num">${costText}</strong>
      </div>
    </div>
    ${warningsHtml}
    ${respellNoteHtml}
    <div>
      <div class="intro-head">
        <span class="field-label">Văn bản đọc (sửa trực tiếp được trước khi Render)</span>
        ${editedBadge}
      </div>
      <div class="speech-editor-bar">
        <button type="button" class="btn btn-secondary btn-xs" data-insert-tag="<short pause>">+ &lt;short pause&gt;</button>
        <button type="button" class="btn btn-secondary btn-xs" data-insert-tag="<long pause>">+ &lt;long pause&gt;</button>
        <button type="button" class="btn btn-secondary btn-xs" data-insert-tag="<breath>">+ &lt;breath&gt;</button>
        <button type="button" class="btn btn-secondary btn-xs" data-insert-tag="<sigh>">+ &lt;sigh&gt;</button>
        <button type="button" id="reset-speech-text-btn" class="btn btn-secondary btn-xs" ${
          state.speechTextEdited ? "" : "disabled"
        }>Tạo lại từ Normalize</button>
      </div>
      <textarea id="speech-text-editor" class="speech-editor-textarea" rows="4">${escapeHtml(
        state.speechText || "",
      )}</textarea>
    </div>
    <div>
      <div class="field-label">Pause plan (${(preview.pause_plan || []).length} điểm)</div>
      <ol class="pause-list">${pauseItems || '<li class="muted">Không có điểm nghỉ.</li>'}</ol>
    </div>
  `;

  const editor = document.getElementById("speech-text-editor");
  const editedBadgeEl = document.getElementById("speech-edited-badge");
  const resetBtn = document.getElementById("reset-speech-text-btn");
  if (editor) {
    editor.addEventListener("input", () => {
      state.speechText = editor.value;
      state.speechTextEdited = editor.value.trim() !== state.normalizedSpeechText.trim();
      if (editedBadgeEl) editedBadgeEl.classList.toggle("hidden", !state.speechTextEdited);
      if (resetBtn) resetBtn.disabled = !state.speechTextEdited;
    });
  }
  for (const btn of el.previewPanel.querySelectorAll("[data-insert-tag]")) {
    btn.addEventListener("click", () => {
      if (!editor) return;
      const tag = btn.dataset.insertTag || "";
      const start = editor.selectionStart ?? editor.value.length;
      const end = editor.selectionEnd ?? editor.value.length;
      const before = editor.value.slice(0, start);
      const after = editor.value.slice(end);
      const padLeft = before && !before.endsWith(" ") ? " " : "";
      const padRight = after && !after.startsWith(" ") ? " " : "";
      editor.value = `${before}${padLeft}${tag}${padRight}${after}`;
      const caret = (before + padLeft + tag).length;
      editor.focus();
      editor.setSelectionRange(caret, caret);
      editor.dispatchEvent(new Event("input"));
    });
  }
  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      state.speechTextEdited = false;
      state.speechText = "";
      handlePreview();
    });
  }
}

function renderStageNodeIcon(status) {
  if (status === "done") {
    return '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12" /></svg>';
  }
  if (status === "failed") {
    return '<svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>';
  }
  if (status === "skipped") {
    return '<svg width="9" height="9" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><line x1="5" y1="12" x2="19" y2="12" /></svg>';
  }
  return '<span class="stage-dot" aria-hidden="true"></span>';
}

function renderProgress() {
  const prog = state.progress;
  const badgeClass =
    prog.state === "done"
      ? "done"
      : prog.state === "failed"
        ? "failed"
        : prog.state === "partial"
          ? "partial"
          : prog.job_id
            ? "running"
            : "";

  el.jobStateBadge.textContent = prog.job_id ? prog.state : "Chưa có Job";
  el.jobStateBadge.className = `badge mono-num ${badgeClass}`.trim();

  if (prog.job_id) {
    const title = state.activeJob?.title ? ` — ${state.activeJob.title}` : "";
    const owner = state.activeJob?.created_by?.name || state.activeJob?.created_by?.email || "";
    const ownerText = owner ? ` · ${owner}` : "";
    el.jobMeta.textContent = `${prog.job_id}${title}${ownerText}`;
    el.jobMeta.classList.remove("muted");
  } else {
    el.jobMeta.textContent = "Chưa chọn hoặc khởi chạy Job nào.";
    el.jobMeta.classList.add("muted");
  }

  el.progressBarFill.style.width = `${prog.percent}%`;
  el.progressPercent.textContent = `${prog.percent}%`;
  el.progressCost.textContent = formatUsd(prog.cost_usd);

  el.stageList.innerHTML = STAGE_META.map(({ key, label }) => {
    const st = prog.stages[key] || { status: "pending", done: 0, total: 1 };
    const countStr = st.status === "skipped" ? "skip" : st.status === "failed" ? "lỗi" : `${st.done}/${st.total}`;
    const titleAttr = st.error ? `${label}: ${st.error}` : `${label}: ${st.status} (${st.done}/${st.total})`;
    return `
      <li class="stage-item" data-status="${escapeHtml(st.status)}" title="${escapeHtml(titleAttr)}">
        <span class="stage-node" aria-hidden="true">${renderStageNodeIcon(st.status)}</span>
        <span class="stage-name">${escapeHtml(label)}</span>
        <span class="stage-badge">${escapeHtml(countStr)}</span>
      </li>
    `;
  }).join("");
}

function getFinalWaveStyle() {
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  return {
    background: "transparent",
    color: isDark ? "#52525B" : "#C4C0B5",
    playedColor: isDark ? "#F59E0B" : "#D97706",
  };
}

const finalTransportState = {
  url: null,
  peaks: null,
  dragging: false,
};

// Peaks keyed by URL (the URL carries ?v=<updated_at>, so a new Final gets new peaks).
const finalPeaksCache = new Map();

function formatMmSs(seconds) {
  const num = Number(seconds);
  if (!Number.isFinite(num) || num < 0) return "00:00";
  const whole = Math.floor(num);
  const mins = Math.floor(whole / 60);
  const secs = whole % 60;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function syncFinalTransportUi() {
  const audio = el.finalPlayer;
  if (!audio) return;
  const hasSrc = Boolean(finalTransportState.url);
  const isPlaying = hasSrc && !audio.paused && !audio.ended;
  const duration =
    Number.isFinite(audio.duration) && audio.duration > 0
      ? audio.duration
      : Number(state.activeJob?.final?.duration_s || 0);
  const current = hasSrc && Number.isFinite(audio.currentTime) ? audio.currentTime : 0;
  const ratio = duration > 0 ? Math.min(1, Math.max(0, current / duration)) : 0;

  if (el.finalTransport) {
    el.finalTransport.classList.toggle("is-disabled", !hasSrc);
  }
  if (el.finalPlayBtn) {
    el.finalPlayBtn.disabled = !hasSrc;
    el.finalPlayBtn.classList.toggle("is-playing", isPlaying);
    const playIcon = el.finalPlayBtn.querySelector(".icon-play");
    const pauseIcon = el.finalPlayBtn.querySelector(".icon-pause");
    if (playIcon) playIcon.classList.toggle("hidden", isPlaying);
    if (pauseIcon) pauseIcon.classList.toggle("hidden", !isPlaying);
  }
  if (el.finalTimecode) {
    el.finalTimecode.textContent = `${formatMmSs(current)} / ${formatMmSs(duration)}`;
  }
  if (el.finalScrubber) {
    el.finalScrubber.setAttribute("aria-valuenow", String(Math.round(ratio * 100)));
  }
  if (el.finalWaveformCanvas) {
    // Empty peaks draw a flat baseline; never invent an audio shape.
    drawWaveformCanvas(el.finalWaveformCanvas, finalTransportState.peaks || [], {
      ...getFinalWaveStyle(),
      playedRatio: ratio,
    });
  }
}

function seekFinalAudioFromClientX(clientX) {
  const audio = el.finalPlayer;
  if (!audio || !el.finalScrubber || !finalTransportState.url) return;
  const duration = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0;
  if (!duration) return;
  const rect = el.finalScrubber.getBoundingClientRect();
  if (!rect || rect.width <= 0) return;
  const ratio = Math.min(1, Math.max(0, (clientX - rect.left) / rect.width));
  audio.currentTime = ratio * duration;
  syncFinalTransportUi();
}

function bindFinalTransport() {
  const audio = el.finalPlayer;
  if (!audio) return;

  el.finalPlayBtn?.addEventListener("click", () => {
    if (!finalTransportState.url) return;
    if (audio.paused) {
      audio.play?.().catch(() => {});
    } else {
      audio.pause?.();
    }
  });

  el.finalScrubber?.addEventListener("pointerdown", (ev) => {
    if (!finalTransportState.url) return;
    finalTransportState.dragging = true;
    el.finalScrubber.setPointerCapture?.(ev.pointerId);
    seekFinalAudioFromClientX(ev.clientX);
  });

  el.finalScrubber?.addEventListener("pointermove", (ev) => {
    if (!finalTransportState.dragging) return;
    seekFinalAudioFromClientX(ev.clientX);
  });

  el.finalScrubber?.addEventListener("pointerup", (ev) => {
    if (!finalTransportState.dragging) return;
    finalTransportState.dragging = false;
    el.finalScrubber.releasePointerCapture?.(ev.pointerId);
  });

  el.finalScrubber?.addEventListener("pointercancel", () => {
    finalTransportState.dragging = false;
  });

  el.finalScrubber?.addEventListener("keydown", (ev) => {
    if (!finalTransportState.url || !audio.duration) return;
    if (ev.key === "ArrowLeft") {
      ev.preventDefault();
      audio.currentTime = Math.max(0, audio.currentTime - 5);
      syncFinalTransportUi();
    } else if (ev.key === "ArrowRight") {
      ev.preventDefault();
      audio.currentTime = Math.min(audio.duration, audio.currentTime + 5);
      syncFinalTransportUi();
    } else if (ev.key === " " || ev.key === "Enter") {
      ev.preventDefault();
      if (audio.paused) audio.play?.().catch(() => {});
      else audio.pause?.();
    }
  });

  for (const evtName of ["play", "pause", "ended", "loadedmetadata", "timeupdate"]) {
    audio.addEventListener(evtName, syncFinalTransportUi);
  }
  syncFinalTransportUi();
}

function resetFinalTransport() {
  finalTransportState.url = null;
  finalTransportState.peaks = null;
  el.finalPlayer.removeAttribute("src");
  el.finalPlayer.load();
  syncFinalTransportUi();
}

function loadFinalTransportSource(srcUrl) {
  finalTransportState.url = srcUrl;
  finalTransportState.peaks = finalPeaksCache.get(srcUrl) || null;
  el.finalPlayer.src = srcUrl;
  syncFinalTransportUi();

  if (!el.finalWaveformCanvas || finalTransportState.peaks) return;

  loadAndDrawWaveform({
    audioUrl: srcUrl,
    canvas: el.finalWaveformCanvas,
    binCount: 96,
    style: getFinalWaveStyle(),
  })
    .then((res) => {
      if (finalTransportState.url !== srcUrl) return;
      if (res && Array.isArray(res.peaks)) {
        finalPeaksCache.set(srcUrl, res.peaks);
        finalTransportState.peaks = res.peaks;
      }
      syncFinalTransportUi();
    })
    .catch(() => {
      // Leave the flat baseline; a failed decode must not become a fake waveform.
      if (finalTransportState.url !== srcUrl) return;
      syncFinalTransportUi();
    });
}

function syncRawDownloadLink(linkEl, url, filename, version) {
  if (!linkEl) return false;
  if (!url) {
    linkEl.classList.add("hidden");
    return false;
  }
  linkEl.href = cacheBustedUrl(url, version);
  linkEl.setAttribute("download", filename);
  linkEl.classList.remove("hidden");
  return true;
}

function renderFinalPanel(job) {
  const finalPanelEl = document.getElementById("final-panel");
  if (!job) {
    if (finalPanelEl) finalPanelEl.classList.remove("is-ready");
    el.finalModeBadge.classList.add("hidden");
    el.finalSummary.textContent = "Chưa có Final audio.";
    resetFinalTransport();
    el.downloadWav?.classList.add("hidden");
    el.downloadMp3?.classList.add("hidden");
    el.downloadRawIntro?.classList.add("hidden");
    el.downloadRawTake?.classList.add("hidden");
    el.finalDownloads.classList.add("hidden");
    return;
  }

  const diag = collectJobDiagnostics(job);
  if (job.selected_mode) {
    el.finalModeBadge.textContent = diag.selectedModeLabel;
    el.finalModeBadge.className = `badge ${
      job.selected_mode === "best_effort" ? "warn" : "ok"
    }`;
    el.finalModeBadge.classList.remove("hidden");
  } else {
    el.finalModeBadge.classList.add("hidden");
  }

  const wavUrl = job.urls?.final_wav || null;
  const mp3Url = job.urls?.final_mp3 || null;
  const playUrl = mp3Url || wavUrl;
  const rawDownloads = resolveFinalRawDownloads(job);

  if (playUrl) {
    if (finalPanelEl) finalPanelEl.classList.add("is-ready");
    const takeLabel =
      job.selected_take !== null && job.selected_take !== undefined
        ? `Take #${Number(job.selected_take) + 1}`
        : "Chưa rõ Take";
    const presetLabel = job.final?.preset || job.mix_preset || "";
    const durLabel = job.final?.duration_s
      ? formatDuration(job.final.duration_s)
      : "";
    el.finalSummary.textContent = [takeLabel, presetLabel, durLabel]
      .filter(Boolean)
      .join(" • ");

    const versionTag = encodeURIComponent(job.updated_at || Date.now());
    loadFinalTransportSource(`${playUrl}?v=${versionTag}`);

    if (wavUrl) {
      el.downloadWav.href = wavUrl;
      el.downloadWav.classList.remove("hidden");
    } else {
      el.downloadWav.classList.add("hidden");
    }
    if (mp3Url) {
      el.downloadMp3.href = mp3Url;
      el.downloadMp3.classList.remove("hidden");
    } else {
      el.downloadMp3.classList.add("hidden");
    }
  } else {
    if (finalPanelEl) finalPanelEl.classList.remove("is-ready");
    el.finalSummary.textContent =
      job.state === "running" || job.state === "queued"
        ? "Đang xử lý Final…"
        : "Job này chưa có Final audio.";
    resetFinalTransport();
    el.downloadWav?.classList.add("hidden");
    el.downloadMp3?.classList.add("hidden");
  }

  const hasRawIntro = syncRawDownloadLink(
    el.downloadRawIntro,
    rawDownloads.introUrl,
    rawDownloads.introFilename,
    job.updated_at,
  );
  if (el.downloadRawTakeLabel && rawDownloads.takeDisplayIndex) {
    el.downloadRawTakeLabel.textContent = `Tải Take #${rawDownloads.takeDisplayIndex} gốc`;
  }
  const hasRawTake = syncRawDownloadLink(
    el.downloadRawTake,
    rawDownloads.takeUrl,
    rawDownloads.takeFilename,
    job.updated_at,
  );
  const hasAnySecondary = Boolean(wavUrl || hasRawIntro || hasRawTake);
  if (el.finalMoreWrap) {
    el.finalMoreWrap.classList.toggle("hidden", !hasAnySecondary);
  }
  const hasAnyDownload = Boolean(mp3Url || hasAnySecondary);
  el.finalDownloads.classList.toggle("hidden", !hasAnyDownload);
}

function renderCostPanel(job) {
  const cost = job?.cost || {};
  const tts = Number(cost.tts ?? 0);
  const asr = Number(cost.asr ?? 0);
  const text = Number(cost.text ?? 0);
  const total = Number(cost.total ?? job?.cost_usd ?? 0);
  const attemptTotal = Number(
    cost.attempt_cost_usd ?? job?.attempt_cost_usd ?? total,
  );

  el.costTts.textContent = formatUsd(tts);
  el.costAsr.textContent = formatUsd(asr);
  el.costText.textContent = formatUsd(text);
  el.costTotal.textContent = formatUsd(total);
  el.costTotalBadge.textContent = formatUsd(total);

  if (attemptTotal > total + 1e-9) {
    el.costAttemptNote.textContent = `Bao gồm attempt retry: ${formatUsd(attemptTotal)}`;
  } else {
    el.costAttemptNote.textContent = "";
  }
}

const CATEGORY_LABELS = {
  quota: "Lỗi Quota (429)",
  provider: "Lỗi Provider",
  intro: "Lỗi Dẫn thơ",
  mix: "Lỗi Mix",
  general: "Lỗi",
};

function renderErrorsAndScoresPanel(job) {
  if (!job) {
    if (el.errorsSummaryBadge) {
      el.errorsSummaryBadge.textContent = "Chưa có Job";
      el.errorsSummaryBadge.className = "badge";
    }
    if (el.errorsDetails) el.errorsDetails.open = false;
    el.errorsPanel.innerHTML =
      '<p class="muted">Chưa có lỗi hoặc lý do Score nào.</p>';
    return;
  }

  const diag = collectJobDiagnostics(job);
  if (el.errorsSummaryBadge) {
    if (diag.errors.length > 0 || diag.introFailed) {
      el.errorsSummaryBadge.textContent = `${Math.max(1, diag.errors.length)} lỗi`;
      el.errorsSummaryBadge.className = "badge failed";
    } else {
      el.errorsSummaryBadge.textContent = "Không có lỗi";
      el.errorsSummaryBadge.className = "badge ok";
    }
  }
  if (el.errorsDetails) {
    el.errorsDetails.open = Boolean(diag.errors.length > 0 || diag.introFailed);
  }
  const chunks = [];

  if (diag.selectedReason) {
    chunks.push(
      `<div class="alert alert-warn"><strong>${escapeHtml(
        diag.selectedModeLabel,
      )}:</strong> ${escapeHtml(diag.selectedReason)}</div>`,
    );
  }

  for (const err of diag.errors) {
    const isQuota = err.category === "quota";
    const badgeClass = isQuota ? "quota" : "error";
    const cardClass = isQuota ? "diag-card is-quota" : "diag-card is-error";
    const takeNote =
      err.takeIndex !== null && err.takeIndex !== undefined
        ? ` • Take #${Number(err.takeIndex) + 1}`
        : "";
    chunks.push(`
      <div class="${cardClass}">
        <div class="diag-head">
          <span class="badge ${badgeClass}">${escapeHtml(
            CATEGORY_LABELS[err.category] || "Lỗi",
          )}</span>
          <span class="muted">${escapeHtml(err.stage || "job")}${escapeHtml(
            takeNote,
          )}</span>
        </div>
        <div>${escapeHtml(err.message)}</div>
      </div>
    `);
  }

  if (diag.introFailed) {
    const prefill = job.intro?.text || el.introText.value || "";
    const prefillStyle =
      job.intro?.style ||
      job.intro?.provider?.style ||
      (el.introStyleInput ? el.introStyleInput.value : "") ||
      "";
    chunks.push(`
      <div class="retry-intro-box">
        <div class="diag-head">
          <span>Thử lại Dẫn thơ (giữ nguyên các Take đã sinh)</span>
        </div>
        <textarea id="retry-intro-text" rows="2">${escapeHtml(prefill)}</textarea>
        <input id="retry-intro-style" type="text" value="${escapeHtml(prefillStyle)}" placeholder="Prompt / Style TTS dẫn thơ (tuỳ chọn)…" />
        <div class="actions">
          <button type="button" id="retry-intro-btn" class="btn btn-primary btn-sm">
            Thử lại Dẫn thơ &amp; Mix
          </button>
        </div>
      </div>
    `);
  }

  if (diag.scoreReasons.length > 0) {
    const items = diag.scoreReasons
      .map((item) => {
        const badgeCls = item.hardFail
          ? "failed"
          : item.unscored
            ? "warn"
            : item.selected
              ? "ok"
              : "";
        const notesHtml =
          item.notes.length > 0
            ? `<ul class="notes-list">${item.notes
                .map((n) => `<li>${escapeHtml(n)}</li>`)
                .join("")}</ul>`
            : '<div class="muted">Không có lý do trừ điểm.</div>';
        return `
          <div class="diag-card">
            <div class="diag-head">
              <span>Take #${item.displayIndex}</span>
              <span class="badge ${badgeCls}">${escapeHtml(
                item.statusLabel,
              )}</span>
            </div>
            ${notesHtml}
          </div>
        `;
      })
      .join("");
    chunks.push(
      `<div class="field-label">Lý do Score theo Take</div>${items}`,
    );
  }

  if (chunks.length === 0) {
    el.errorsPanel.innerHTML =
      '<p class="muted">Không có lỗi. Tất cả stage hoàn tất bình thường.</p>';
  } else {
    el.errorsPanel.innerHTML = chunks.join("");
    const retryBtn = document.getElementById("retry-intro-btn");
    if (retryBtn) {
      retryBtn.addEventListener("click", () => runRetryIntro({ source: "errorPanel" }));
    }
  }
}

function renderTakesSection() {
  if (state.takesModule?.renderTakesPanel) {
    state.takesModule.renderTakesPanel(el.takesPanel, {
      job: state.activeJob,
      presets: state.presets,
      musicTracks: state.musicTracks,
      busy: state.busy,
      onSelectTake: handleSelectTake,
      onReplaceTakeAudio: handleReplaceTakeAudio,
      onRemix: handleRemix,
      onAppendTakes: handleAppendTakes,
      onRetryScore: handleRetryScore,
    });
    return;
  }

  // Fallback nhẹ khi #11 (takes.js) chưa có mặt
  if (!state.activeJob) {
    el.takesControls.innerHTML = "";
    el.takesGrid.innerHTML =
      '<p class="muted">Các Take sau khi render sẽ hiển thị tại đây.</p>';
    return;
  }
  const takes = state.activeJob.takes || [];
  el.takesControls.innerHTML = `<div class="hint-line">Đang có ${takes.length} Take.</div>`;
  el.takesGrid.innerHTML = takes
    .map(
      (t) => `
      <div class="diag-card">
        <div class="diag-head">
          <span>Take #${Number(t.index) + 1}</span>
          <span class="badge ${t.selected ? "ok" : ""}">${
            t.selected ? "Đã chọn" : "Take"
          }</span>
        </div>
        ${
          t.audio_url
            ? `<audio controls preload="metadata" src="${escapeHtml(
                t.audio_url,
              )}" class="audio-player"></audio>`
            : ""
        }
      </div>
    `,
    )
    .join("");
}

function renderRecentSection() {
  if (el.historyCountBadge) {
    el.historyCountBadge.textContent = String(state.jobs.length);
  }
  if (state.recentModule?.renderRecentPanel) {
    state.recentModule.renderRecentPanel(el.recentPanel, {
      jobs: state.jobs,
      activeJobId: state.activeJobId,
      query: state.recentQuery,
      stateFilter: state.recentStateFilter,
      showHeader: false,
      onSelectJob: openJob,
      onDeleteJob: handleDeleteJob,
      onRefresh: refreshRecentJobs,
    });
    return;
  }

  if (!state.jobs.length) {
    el.recentPanel.innerHTML = '<p class="muted">Chưa có Job nào.</p>';
    return;
  }
  el.recentPanel.innerHTML = `
    <ul class="recent-fallback-list">
      ${state.jobs
        .map(
          (j) => `
        <li class="recent-fallback-item ${
          j.job_id === state.activeJobId ? "active" : ""
        }" data-job-id="${escapeHtml(j.job_id)}">
          <span>${escapeHtml(j.title || j.job_id)}</span>
          <span class="badge ${escapeHtml(j.state || "")}">${escapeHtml(
            j.state || "",
          )}</span>
        </li>
      `,
        )
        .join("")}
    </ul>
  `;
  for (const li of el.recentPanel.querySelectorAll("[data-job-id]")) {
    li.addEventListener("click", () => openJob(li.dataset.jobId));
  }
}

function renderIntroAudioRow(job) {
  const hasTakes = Boolean(job && Array.isArray(job.takes) && job.takes.length > 0);
  if (el.introRegenerateRow) {
    el.introRegenerateRow.classList.toggle("hidden", !hasTakes);
    if (!job && el.introRegenerateStatus) {
      el.introRegenerateStatus.textContent = "";
    }
  }
  if (el.regenerateIntroBtn) {
    el.regenerateIntroBtn.disabled = !canRegenerateIntro(job, state.busy);
  }

  const row = el.introAudioRow;
  if (!row) return;
  const url = job?.urls?.intro;
  if (!url) {
    row.classList.add("hidden");
    if (el.introAudioPlayer) {
      el.introAudioPlayer.pause?.();
      el.introAudioPlayer.removeAttribute?.("src");
    }
    if (el.introAudioStatus) el.introAudioStatus.textContent = "";
    return;
  }
  row.classList.remove("hidden");
  const versioned = cacheBustedUrl(url, job.updated_at);
  if (el.introAudioPlayer && el.introAudioPlayer.getAttribute("src") !== versioned) {
    el.introAudioPlayer.src = versioned;
    el.introAudioPlayer.load?.();
  }
  if (el.introAudioDownload) {
    el.introAudioDownload.href = versioned;
    el.introAudioDownload.setAttribute(
      "download",
      manualAudioDownloadName(job.job_id, { kind: "intro" }),
    );
  }
  if (el.introAudioReplaceBtn) {
    const jobBusy = job.state === "queued" || job.state === "running";
    el.introAudioReplaceBtn.disabled = Boolean(state.busy || jobBusy);
  }
}

function syncHeaderJobTitle(job = state.activeJob) {
  if (!el.headerJobTitle) return;
  if (job && job.job_id) {
    const title = String(job.title || "").trim();
    const author = String(job.author || "").trim();
    const label = title
      ? author
        ? `${title} — ${author}`
        : title
      : job.job_id;
    el.headerJobTitle.textContent = label;
    el.headerJobTitle.title = label;
    return;
  }
  const draftTitle = el.titleInput?.value?.trim() || "";
  const draftAuthor = el.authorInput?.value?.trim() || "";
  const draftLabel = draftTitle
    ? draftAuthor
      ? `${draftTitle} — ${draftAuthor}`
      : draftTitle
    : "Bản thảo mới";
  el.headerJobTitle.textContent = draftLabel;
  el.headerJobTitle.title = draftLabel;
}

function setActiveJob(job) {
  state.activeJob = job;
  state.activeJobId = job?.job_id || null;
  syncHeaderJobTitle(job);
  if (
    job?.mix_preset &&
    [...el.mixPresetSelect.options].some((o) => o.value === job.mix_preset)
  ) {
    el.mixPresetSelect.value = job.mix_preset;
  }
  syncMixPaddingInputs({
    force: true,
    introValue: job?.intro_delay_sec,
    outroValue: job?.outro_tail_sec,
  });
  if (job?.music && el.musicSelect) {
    renderMusicControls(state.musicTracks, job.music);
  }
  state.progress = progressFromJob(job);
  renderProgress();
  renderFinalPanel(job);
  renderIntroAudioRow(job);
  renderCostPanel(job);
  renderErrorsAndScoresPanel(job);
  renderTakesSection();
  renderRecentSection();
}

function setBusy(nextBusy) {
  state.busy = nextBusy;
  el.renderBtn.disabled = nextBusy;
  el.previewBtn.disabled = nextBusy;
  el.suggestIntroBtn.disabled = nextBusy;
  el.suggestRhythmBtn.disabled = nextBusy;
  renderTakesSection();
  renderIntroAudioRow(state.activeJob);
}

function revealProgressOnNarrow() {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
  if (!window.matchMedia("(max-width: 1099px)").matches) return;
  const target = document.getElementById("progress-panel");
  if (!target || typeof target.scrollIntoView !== "function") return;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  target.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
}

function stopSse() {
  if (state.unsubscribeSse) {
    state.unsubscribeSse();
    state.unsubscribeSse = null;
  }
  if (state.pollTimer) {
    clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
}

async function syncAfterStreamEnd(jobId) {
  try {
    const job = await getJob(jobId);
    if (state.activeJobId !== jobId) return;
    setActiveJob(job);
    if (!job.worker_finished) {
      state.pollTimer = setTimeout(() => syncAfterStreamEnd(jobId), 800);
      return;
    }
    setBusy(false);
    await refreshRecentJobs();
  } catch (err) {
    showFormError(err.message);
    setBusy(false);
  }
}

function attachSse(jobId) {
  stopSse();
  state.unsubscribeSse = subscribeJobEvents(jobId, {
    onEvent(evt) {
      state.progress = applySseEvent(state.progress, evt);
      renderProgress();
    },
    async onDone() {
      state.unsubscribeSse = null;
      await syncAfterStreamEnd(jobId);
    },
    async onError() {
      state.unsubscribeSse = null;
      await syncAfterStreamEnd(jobId);
    },
  });
}

async function refreshRecentJobs() {
  try {
    const data = await getJobs({ limit: 50 });
    state.jobs = data?.jobs || [];
    renderRecentSection();
  } catch (err) {
    el.recentPanel.innerHTML = `<p class="muted">Lỗi tải danh sách Job: ${escapeHtml(
      err.message,
    )}</p>`;
  }
}

function hydrateFormFromJob(job, poemText) {
  if (!job) return;
  if (typeof poemText === "string" && poemText.trim()) {
    el.poemInput.value = poemText;
    updateLineCount();
  }
  el.titleInput.value = job.title || "";
  el.authorInput.value = job.author || "";
  if (job.voice) {
    ensureVoiceOption(job.voice, { voice_label: job.voice_label || "" });
  }
  if (job.style) el.styleInput.value = job.style;
  if (job.rhythm && [...el.rhythmSelect.options].some((o) => o.value === job.rhythm)) {
    el.rhythmSelect.value = job.rhythm;
  }
  state.rhythmConfig = job.rhythm_config || null;
  state.emphasis = Array.isArray(job.emphasis) ? job.emphasis : null;
  if (el.applyGlobalRespell) {
    el.applyGlobalRespell.checked = job.apply_global_respell !== false;
  }
  if (el.jobRespellInput) {
    el.jobRespellInput.value = formatRespellLines(job.respell || {});
  }
  renderMergedRespellChips();
  state.speechTextEdited = Boolean(job.speech_text_edited);
  state.speechText = job.speech_text || "";
  el.rhythmSuggestStatus.textContent = state.rhythmConfig
    ? "Đang dùng nhịp gợi ý AI của Job."
    : "";
  if (
    job.mix_preset &&
    [...el.mixPresetSelect.options].some((o) => o.value === job.mix_preset)
  ) {
    el.mixPresetSelect.value = job.mix_preset;
  }
  syncMixPaddingInputs({
    force: true,
    introValue: job.intro_delay_sec,
    outroValue: job.outro_tail_sec,
  });
  if (job.music) {
    renderMusicControls(state.musicTracks, job.music);
  }
  const count = job.takes_requested ?? job.takes?.length;
  if (count) el.takesInput.value = String(count);
  if (job.intro) {
    el.introEnabled.checked = Boolean(job.intro.enabled);
    el.introText.value = job.intro.text || "";
    if (el.introStyleInput) {
      el.introStyleInput.value =
        job.intro.style || job.intro.provider?.style || "";
    }
  }
}

function markJobLoading(jobId) {
  state.activeJobId = jobId;
  state.activeJob = null;
  // Mark the clicked history row active before the manifest arrives.
  renderRecentSection();
  el.jobMeta.textContent = `${jobId} — đang tải…`;
  el.jobMeta.classList.remove("muted");
  el.jobStateBadge.textContent = "Đang tải";
  el.jobStateBadge.className = "badge mono-num";
  el.progressPercent.textContent = "…";
  el.stageList.innerHTML = "";
  el.takesPanel.innerHTML = '<p class="muted empty-hint">Đang tải Job…</p>';
  el.finalSummary.textContent = "Đang tải Job…";
  resetFinalTransport();
  renderIntroAudioRow(null);
  el.finalDownloads.classList.add("hidden");
  el.errorsPanel.innerHTML = '<p class="muted">Đang tải Job…</p>';
}

async function openJob(jobId) {
  if (!jobId) return;
  closeHistoryDrawer();
  showFormError("");
  stopSse();
  setBusy(false);
  markJobLoading(jobId);
  try {
    const [job, poemText] = await Promise.all([
      getJob(jobId),
      getJobTextFile(jobId, "poem.txt").catch(() => null),
    ]);
    hydrateFormFromJob(job, poemText);
    setActiveJob(job);
    state.chatModule?.onJobOpened?.(job);
    if (!job.worker_finished && (job.state === "queued" || job.state === "running")) {
      setBusy(true);
      attachSse(jobId);
    }
  } catch (err) {
    showFormError(err.message);
    el.jobMeta.textContent = `${jobId} — tải lỗi`;
    el.takesPanel.innerHTML = `<p class="muted empty-hint">Không tải được Job ${escapeHtml(jobId)}.</p>`;
    el.finalSummary.textContent = "Không tải được Job.";
    el.errorsPanel.innerHTML = `<p class="muted">Không tải được Job ${escapeHtml(jobId)}.</p>`;
  }
}

async function handleSuggestIntro() {
  showFormError("");
  const form = readFormValues();
  if (!form.poem.trim()) {
    showFormError("Vui lòng nhập Bài thơ trước khi gợi ý Dẫn thơ.");
    return;
  }
  el.suggestIntroBtn.disabled = true;
  el.introSuggestStatus.textContent = "Đang gợi ý Dẫn thơ…";
  try {
    const res = await suggestIntro({
      poem: form.poem,
      title: form.title,
      author: form.author,
      style: form.style,
    });
    el.introText.value = res.draft || "";
    if (el.introStyleInput) {
      el.introStyleInput.value = res.intro_style || "";
    }
    el.introEnabled.checked = true;
    el.introSuggestStatus.textContent = `Đã gợi ý Dẫn thơ (${formatUsd(
      res.cost_usd,
    )}). Có thể chỉnh lại trước khi Render.`;
  } catch (err) {
    el.introSuggestStatus.textContent = `Gợi ý Dẫn thơ lỗi: ${err.message}`;
  } finally {
    el.suggestIntroBtn.disabled = state.busy;
  }
}

async function handleSuggestRhythm() {
  showFormError("");
  const form = readFormValues();
  if (!form.poem.trim()) {
    showFormError("Vui lòng nhập Bài thơ trước khi gợi ý nhịp.");
    return;
  }
  if (form.respellError) {
    showFormError(form.respellError);
    return;
  }
  el.suggestRhythmBtn.disabled = true;
  el.rhythmSuggestStatus.textContent = "Đang gợi ý nhịp tự nhiên…";
  try {
    const res = await suggestRhythm({
      poem: form.poem,
      title: form.title,
      author: form.author,
      respell: form.respell,
      apply_global_respell: form.applyGlobalRespell,
      takes: Number(form.takes) || 1,
    });
    if (res.preset && [...el.rhythmSelect.options].some((o) => o.value === res.preset)) {
      el.rhythmSelect.value = res.preset;
    }
    state.rhythmConfig = res.rhythm_config || null;
    state.emphasis = Array.isArray(res.emphasis) ? res.emphasis : null;
    let styleNote = "";
    if (
      res.style_hint &&
      (!el.styleInput.value.trim() || el.styleInput.value.trim() === DEFAULT_STYLE)
    ) {
      el.styleInput.value = res.style_hint;
      styleNote = " • đã chỉnh Style tiết chế";
    }
    if (res.preview) {
      renderPreview(res.preview);
    }
    const markupTags = Array.isArray(res.markup_tags) ? res.markup_tags : [];
    const markupNote = markupTags.length
      ? ` • +${markupTags.length} tag (${markupTags.map((t) => t.tag).join(", ")})`
      : "";
    const manualNote = state.speechTextEdited
      ? " • đang giữ Văn bản đọc sửa tay"
      : "";
    const reasonText = res.reason ? `: ${res.reason}` : "";
    el.rhythmSuggestStatus.textContent = `Đã gợi ý nhịp ${
      res.preset || "tu_nhien"
    } (${formatUsd(res.cost_usd)})${markupNote}${styleNote}${manualNote}${reasonText}`;
  } catch (err) {
    el.rhythmSuggestStatus.textContent = `Gợi ý nhịp lỗi: ${err.message}`;
  } finally {
    el.suggestRhythmBtn.disabled = state.busy;
  }
}

async function handlePreview() {
  showFormError("");
  const form = readFormValues();
  if (!form.poem.trim()) {
    showFormError("Vui lòng nhập Bài thơ để xem trước.");
    return;
  }
  if (form.respellError) {
    showFormError(form.respellError);
    return;
  }
  const previewLabelEl = el.previewBtn.querySelector("span");
  const originalPreviewLabel = previewLabelEl ? previewLabelEl.textContent : "";
  el.previewBtn.disabled = true;
  el.previewBtn.setAttribute("aria-busy", "true");
  if (previewLabelEl) previewLabelEl.textContent = "Đang xem trước…";
  try {
    const data = await previewPoem({
      poem: form.poem,
      title: form.title,
      author: form.author,
      rhythm: form.rhythm || null,
      rhythm_config: state.rhythmConfig,
      respell: form.respell,
      apply_global_respell: form.applyGlobalRespell,
      speech_text: state.speechTextEdited && state.speechText.trim() ? state.speechText : null,
      emphasis: state.emphasis,
      takes: Number(form.takes) || 1,
    });
    renderPreview(data);
    el.previewPanel.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  } catch (err) {
    showFormError(err.message);
  } finally {
    el.previewBtn.disabled = state.busy;
    el.previewBtn.removeAttribute("aria-busy");
    if (previewLabelEl) previewLabelEl.textContent = originalPreviewLabel;
  }
}

async function submitRenderFlow() {
  showFormError("");
  const form = readFormValues();
  if (form.respellError) {
    showFormError(form.respellError);
    return { ok: false, error: form.respellError };
  }
  const maxTakes = Number(state.presets?.takes?.max || el.takesInput.max || 5);
  const chatSessionId = state.chatModule?.getDraftSessionId?.() || null;
  const built = buildRenderPayload(form, { maxTakes, chatSessionId });
  if (!built.ok) {
    if (form.introEnabled && !String(form.introText || "").trim() && el.introAccordion) {
      el.introAccordion.open = true;
      el.introText?.focus?.();
    }
    showFormError(built.error);
    return { ok: false, error: built.error };
  }

  stopSse();
  setBusy(true);
  try {
    const created = await startRender(built.payload);
    state.activeJobId = created.job_id;
    state.activeJob = null;
    state.progress = createInitialProgress(
      built.payload.takes,
      built.payload.intro,
      created.job_id,
    );
    renderProgress();
    revealProgressOnNarrow();
    renderIntroAudioRow(null);
    renderFinalPanel(null);
    renderCostPanel(null);
    renderErrorsAndScoresPanel(null);
    state.chatModule?.onJobCreated?.(created.job_id, built.payload.title || "");
    attachSse(created.job_id);
    await refreshRecentJobs();
    return { ok: true, jobId: created.job_id };
  } catch (err) {
    setBusy(false);
    showFormError(err.message);
    return { ok: false, error: err.message };
  }
}

async function handleRenderSubmit(event) {
  event.preventDefault();
  await submitRenderFlow();
}

async function handleSaveGlobalRespell() {
  const parsed = parseRespellLines(el.globalRespellInput ? el.globalRespellInput.value : "");
  if (!parsed.ok) {
    if (el.respellStatus) el.respellStatus.textContent = parsed.error;
    return;
  }
  el.saveGlobalRespellBtn.disabled = true;
  try {
    const res = await saveGlobalRespell(parsed.entries);
    state.globalRespell = res?.entries || {};
    if (el.globalRespellInput) {
      el.globalRespellInput.value = formatRespellLines(state.globalRespell);
    }
    renderMergedRespellChips();
    if (el.respellStatus) {
      el.respellStatus.textContent = `Đã lưu ${Object.keys(state.globalRespell).length} cặp Respell Global.`;
    }
  } catch (err) {
    if (el.respellStatus) el.respellStatus.textContent = `Lỗi lưu Global: ${err.message}`;
  } finally {
    el.saveGlobalRespellBtn.disabled = false;
  }
}

async function refreshMusicLibrary(preferredPath = null) {
  try {
    const data = await getMusicTracks();
    renderMusicControls(data?.tracks || [], preferredPath);
    renderTakesSection();
  } catch (err) {
    if (el.musicStatus) el.musicStatus.textContent = `Không tải được kho nhạc: ${err.message}`;
  }
}

function handleMusicPreview() {
  if (!el.musicSelect || !el.musicPreviewPlayer) return;
  const track = state.musicTracks.find((t) => t.path === el.musicSelect.value);
  if (!track?.url) return;
  el.musicPreviewPlayer.src = track.url;
  el.musicPreviewPlayer.classList.remove("hidden");
  el.musicPreviewPlayer.play?.().catch(() => {});
}

async function handleMusicUpload(event) {
  const file = event.target?.files?.[0];
  if (!file) return;
  if (el.musicStatus) el.musicStatus.textContent = `Đang upload ${file.name}…`;
  try {
    const res = await uploadMusicTrack(file);
    const track = res?.track;
    await refreshMusicLibrary(track?.path || null);
    const health = await getHealth().catch(() => null);
    if (health) renderHealth(health);
    if (el.musicStatus) {
      el.musicStatus.textContent = `Đã upload: ${track?.name || file.name}`;
    }
  } catch (err) {
    if (el.musicStatus) el.musicStatus.textContent = `Upload lỗi: ${err.message}`;
  } finally {
    event.target.value = "";
  }
}

async function handleMusicDelete() {
  if (!el.musicSelect) return;
  const track = state.musicTracks.find((t) => t.path === el.musicSelect.value);
  if (!track || track.is_default) return;
  if (typeof window !== "undefined" && typeof window.confirm === "function") {
    if (!window.confirm(`Xoá nhạc nền "${track.name}" khỏi thư mục music/?`)) return;
  }
  try {
    await deleteMusicTrack(track.name);
    await refreshMusicLibrary();
    if (el.musicStatus) el.musicStatus.textContent = `Đã xoá ${track.name}.`;
  } catch (err) {
    if (el.musicStatus) el.musicStatus.textContent = `Xoá nhạc lỗi: ${err.message}`;
  }
}

function handleVoiceSamplePlay() {
  if (!el.voiceSelect || !el.voiceSamplePlayer) return;
  const entry = (state.presets?.voices?.voices || []).find(
    (v) => v.voice_id === el.voiceSelect.value,
  );
  if (!entry?.sample_url) return;
  el.voiceSamplePlayer.src = `${entry.sample_url}?t=${Date.now()}`;
  el.voiceSamplePlayer.classList.remove("hidden");
  el.voiceSamplePlayer.play?.().catch(() => {});
}

async function handleLoadVoiceCatalog() {
  if (!el.auditionStatus) return;
  el.loadVoiceCatalogBtn.disabled = true;
  el.auditionStatus.textContent = "Đang tải catalog giọng vi-VN…";
  try {
    const res = await getVoiceCatalog({
      gender: el.catalogGenderFilter?.value || "",
      pitch: el.catalogPitchFilter?.value || "",
    });
    const list = res?.voices || [];
    state.voiceCatalog = list;
    if (list.length === 0) {
      populateSelect(
        el.catalogVoiceSelect,
        [{ id: "", display_name: "(Không có giọng khớp bộ lọc)" }],
        "",
        (v) => ({ value: v.id, label: v.display_name }),
      );
      el.auditionVoiceBtn.disabled = true;
      el.auditionStatus.textContent = "Không tìm thấy giọng khớp bộ lọc.";
    } else {
      populateSelect(el.catalogVoiceSelect, list, list[0].id, (v) => {
        const meta = [v.gender, v.pitch, v.persona].filter(Boolean).join(" • ");
        const savedNote = v.saved ? " [đã lưu]" : "";
        const name = v.display_name || v.id;
        return {
          value: v.id,
          label: `${name} (${v.id})${meta ? ` — ${meta}` : ""}${savedNote}`,
        };
      });
      el.auditionVoiceBtn.disabled = false;
      el.auditionStatus.textContent = `Tìm thấy ${list.length} giọng vi-VN.`;
    }
  } catch (err) {
    el.auditionStatus.textContent = `Lỗi tải catalog: ${err.message}`;
  } finally {
    el.loadVoiceCatalogBtn.disabled = false;
  }
}

async function handleAuditionVoice() {
  const voiceId = el.catalogVoiceSelect?.value;
  if (!voiceId) return;
  el.auditionVoiceBtn.disabled = true;
  el.auditionStatus.textContent = `Đang sinh câu audition cho ${voiceId}…`;
  try {
    const res = await auditionVoice({
      voice_id: voiceId,
      style: el.styleInput.value.trim() || DEFAULT_STYLE,
      sample: el.auditionSampleInput?.value || "",
    });
    const candidate = state.voiceCatalog.find((v) => v.id === voiceId) || {};
    state.lastAudition = { ...res, candidate };
    if (el.auditionPlayer && res.audio_url) {
      el.auditionPlayer.src = `${res.audio_url}?t=${Date.now()}`;
      el.auditionPlayer.classList.remove("hidden");
      el.auditionPlayer.play?.().catch(() => {});
    }
    const band = Array.isArray(res.suggested_f0_band) ? res.suggested_f0_band : [120, 220];
    if (el.saveVoiceLabel) {
      el.saveVoiceLabel.value = candidate.display_name || voiceId;
    }
    if (el.saveVoiceF0Min) el.saveVoiceF0Min.value = String(band[0]);
    if (el.saveVoiceF0Max) el.saveVoiceF0Max.value = String(band[1]);
    if (el.saveVoiceNotes) el.saveVoiceNotes.value = candidate.description || "";
    if (el.voiceSaveBox) el.voiceSaveBox.classList.remove("hidden");
    const f0Text = res.f0_median_hz != null ? `${res.f0_median_hz} Hz` : "N/A";
    el.auditionStatus.textContent = `Audition xong (${formatUsd(
      res.cost_usd,
    )}) • F0 median: ${f0Text} • Gợi ý band: [${band[0]}, ${band[1]}] Hz`;
  } catch (err) {
    el.auditionStatus.textContent = `Audition lỗi: ${err.message}`;
  } finally {
    el.auditionVoiceBtn.disabled = false;
  }
}

async function handleSaveVoice() {
  const voiceId = state.lastAudition?.voice_id || el.catalogVoiceSelect?.value;
  if (!voiceId) return;
  const candidate = state.lastAudition?.candidate || {};
  const label = (el.saveVoiceLabel?.value || voiceId).trim();
  const f0Min = Number(el.saveVoiceF0Min?.value);
  const f0Max = Number(el.saveVoiceF0Max?.value);
  el.saveVoiceBtn.disabled = true;
  try {
    const res = await saveVoice({
      voice_id: voiceId,
      label,
      f0_band: [f0Min, f0Max],
      gender: candidate.gender || "",
      pitch: candidate.pitch || "",
      notes: el.saveVoiceNotes?.value || "",
      select: false,
    });
    if (res?.voices) {
      state.presets = { ...(state.presets || {}), voices: res.voices };
      renderVoiceControls({ ...res.voices, selected: voiceId });
    }
    el.auditionStatus.textContent = `Đã lưu giọng "${label}" (${voiceId}) vào voices.yaml và hot-reload.`;
  } catch (err) {
    el.auditionStatus.textContent = `Lỗi lưu giọng: ${err.message}`;
  } finally {
    el.saveVoiceBtn.disabled = false;
  }
}

function buildMixActionBody(extra, padding) {
  const body = { ...extra };
  if (padding && Number.isFinite(padding.intro_delay_sec)) {
    body.intro_delay_sec = padding.intro_delay_sec;
  }
  if (padding && Number.isFinite(padding.outro_tail_sec)) {
    body.outro_tail_sec = padding.outro_tail_sec;
  }
  return body;
}

async function handleSelectTake(
  takeIndex,
  mixPreset,
  musicPath,
  padding = null,
  { rethrow = false } = {},
) {
  if (!state.activeJobId || state.busy) return;
  const chosenPreset =
    mixPreset || state.activeJob?.mix_preset || el.mixPresetSelect.value || null;
  if (
    chosenPreset &&
    [...el.mixPresetSelect.options].some((o) => o.value === chosenPreset)
  ) {
    el.mixPresetSelect.value = chosenPreset;
  }
  showFormError("");
  setBusy(true);
  try {
    const res = await selectTake(
      state.activeJobId,
      buildMixActionBody(
        {
          take_index: takeIndex,
          mix_preset: chosenPreset,
          music: musicPath || null,
        },
        padding,
      ),
    );
    if (res?.job) setActiveJob(res.job);
    await refreshRecentJobs();
  } catch (err) {
    if (err.job) setActiveJob(err.job);
    showFormError(err.message);
    if (rethrow) throw err;
  } finally {
    setBusy(false);
  }
}

async function handleRemix(
  mixPreset,
  musicPath,
  padding = null,
  { rethrow = false } = {},
) {
  if (!state.activeJobId || state.busy) return;
  const chosenPreset = mixPreset || el.mixPresetSelect.value || null;
  if (mixPreset && el.mixPresetSelect.value !== mixPreset) {
    el.mixPresetSelect.value = mixPreset;
  }
  showFormError("");
  setBusy(true);
  try {
    const res = await remixJob(
      state.activeJobId,
      buildMixActionBody(
        {
          mix_preset: chosenPreset,
          music: musicPath || null,
        },
        padding,
      ),
    );
    if (res?.job) setActiveJob(res.job);
    await refreshRecentJobs();
  } catch (err) {
    if (err.job) setActiveJob(err.job);
    showFormError(err.message);
    if (rethrow) throw err;
  } finally {
    setBusy(false);
  }
}

async function handleRetryScore(forceAsr = false) {
  if (!state.activeJobId || state.busy) return;
  showFormError("");
  setBusy(true);
  try {
    const res = await retryScore(state.activeJobId, {
      force_asr: Boolean(forceAsr),
    });
    if (res?.job) setActiveJob(res.job);
    await refreshRecentJobs();
  } catch (err) {
    if (err.job) setActiveJob(err.job);
    showFormError(err.message);
  } finally {
    setBusy(false);
  }
}

async function handleDeleteJob(jobId) {
  if (!jobId) return;
  if (typeof window !== "undefined" && typeof window.confirm === "function") {
    if (!window.confirm(`Xoá vĩnh viễn Job ${jobId} (vẫn giữ cache TTS dùng chung)?`)) {
      return;
    }
  }
  showFormError("");
  try {
    await deleteJob(jobId);
    if (state.activeJobId === jobId) {
      stopSse();
      state.activeJob = null;
      state.activeJobId = null;
      syncHeaderJobTitle(null);
      state.progress = createInitialProgress(3, true, null);
      renderProgress();
      renderFinalPanel(null);
      renderIntroAudioRow(null);
      renderCostPanel(null);
      renderErrorsAndScoresPanel(null);
      renderTakesSection();
      state.chatModule?.onJobCleared?.();
    }
    await refreshRecentJobs();
  } catch (err) {
    showFormError(err.message);
  }
}

async function handleAppendTakes(count = 1) {
  if (!state.activeJobId || state.busy) return;
  showFormError("");
  setBusy(true);
  try {
    const res = await appendTakes(state.activeJobId, Number(count) || 1);
    if (res?.job) setActiveJob(res.job);
    await refreshRecentJobs();
  } catch (err) {
    if (err.job) setActiveJob(err.job);
    showFormError(err.message);
  } finally {
    setBusy(false);
  }
}

async function handleReplaceTakeAudio(takeIndex, file) {
  if (!state.activeJobId || state.busy || !file) return;
  showFormError("");
  setBusy(true);
  try {
    const res = await uploadTakeAudio(state.activeJobId, takeIndex, file);
    if (res?.job) setActiveJob(res.job);
    await refreshRecentJobs();
  } catch (err) {
    if (err.job) setActiveJob(err.job);
    showFormError(err.message);
  } finally {
    setBusy(false);
  }
}

async function handleReplaceIntroAudio(file) {
  if (!state.activeJobId || state.busy || !file) return;
  showFormError("");
  setBusy(true);
  if (el.introAudioStatus) el.introAudioStatus.textContent = "Đang thay audio Dẫn thơ…";
  try {
    const res = await uploadIntroAudio(state.activeJobId, file);
    if (res?.job) setActiveJob(res.job);
    if (el.introAudioStatus) el.introAudioStatus.textContent = "Đã thay audio Dẫn thơ.";
    await refreshRecentJobs();
  } catch (err) {
    if (err.job) setActiveJob(err.job);
    if (el.introAudioStatus) {
      el.introAudioStatus.textContent = `Thay audio lỗi: ${err.message}`;
    }
    showFormError(err.message);
  } finally {
    setBusy(false);
  }
}

async function runRetryIntro({ source = "errorPanel", rethrow = false } = {}) {
  if (!state.activeJobId || state.busy) return;
  showFormError("");
  const retryTextEl =
    source === "errorPanel" ? document.getElementById("retry-intro-text") : null;
  const retryStyleEl =
    source === "errorPanel" ? document.getElementById("retry-intro-style") : null;
  const text = (retryTextEl ? retryTextEl.value : el.introText.value).trim();
  const introStyle = (
    retryStyleEl
      ? retryStyleEl.value
      : el.introStyleInput
        ? el.introStyleInput.value
        : ""
  ).trim();

  if (source === "form" && !text) {
    const msg =
      'Vui lòng nhập hoặc bấm "Gợi ý Dẫn thơ" trước khi Regenerate Dẫn thơ.';
    if (el.introRegenerateStatus) el.introRegenerateStatus.textContent = msg;
    showFormError(msg);
    if (rethrow) throw new Error(msg);
    return;
  }

  if (
    state.activeJob?.intro?.manual_edit &&
    typeof window !== "undefined" &&
    typeof window.confirm === "function"
  ) {
    const ok = window.confirm(
      "Dẫn thơ đã được thay audio bằng tay. Regenerate Dẫn thơ sẽ render lại và ghi đè file đã sửa. Tiếp tục?",
    );
    if (!ok) {
      if (rethrow) throw new Error("Đã huỷ Regenerate Dẫn thơ.");
      return;
    }
  }

  if (source === "form") {
    el.introEnabled.checked = true;
    if (el.introRegenerateStatus) {
      el.introRegenerateStatus.textContent = "Đang regenerate Dẫn thơ & Remix…";
    }
  }

  setBusy(true);
  try {
    // Không gửi mix_preset/music từ form để giữ nguyên cấu hình mix hiện tại của Job.
    const res = await retryIntro(state.activeJobId, {
      text: text || null,
      intro_style: introStyle || null,
    });
    if (res?.job) {
      setActiveJob(res.job);
      if (res.job.intro) {
        el.introEnabled.checked = Boolean(res.job.intro.enabled);
        el.introText.value = res.job.intro.text || el.introText.value;
        if (el.introStyleInput) {
          el.introStyleInput.value =
            res.job.intro.style ||
            res.job.intro.provider?.style ||
            el.introStyleInput.value;
        }
      }
    }
    if (el.introRegenerateStatus) {
      el.introRegenerateStatus.textContent = "Đã regenerate Dẫn thơ & Remix Final.";
    }
    await refreshRecentJobs();
  } catch (err) {
    if (err.job) setActiveJob(err.job);
    if (el.introRegenerateStatus) {
      el.introRegenerateStatus.textContent = `Regenerate lỗi: ${err.message}`;
    }
    showFormError(err.message);
    if (rethrow) throw err;
  } finally {
    setBusy(false);
  }
}

async function executeChatConfirmation(confirmation) {
  if (state.busy) {
    throw new Error("Studio đang bận xử lý Job, vui lòng đợi.");
  }
  const rawKind = confirmation?.kind || "";
  const payload = confirmation?.payload || {};
  const kind = rawKind === "job_action" ? payload.action || "remix" : rawKind;

  if (kind === "render") {
    const res = await submitRenderFlow();
    if (!res.ok) {
      throw new Error(res.error || "Không thể bắt đầu Render.");
    }
    return res;
  }
  if (!state.activeJobId) {
    throw new Error("Chưa có Job đang mở để thực hiện thao tác hậu kỳ.");
  }
  if (kind === "select_take") {
    await handleSelectTake(
      Number(payload.take_index ?? 0),
      payload.mix_preset || null,
      payload.music || null,
      null,
      { rethrow: true },
    );
    return { ok: true };
  }
  if (kind === "remix") {
    await handleRemix(
      payload.mix_preset || null,
      payload.music || null,
      null,
      { rethrow: true },
    );
    return { ok: true };
  }
  if (kind === "retry_intro") {
    if (typeof payload.intro_text === "string" && payload.intro_text.trim()) {
      el.introEnabled.checked = true;
      el.introText.value = payload.intro_text.trim();
    }
    if (typeof payload.intro_style === "string" && el.introStyleInput) {
      el.introStyleInput.value = payload.intro_style.trim();
    }
    await runRetryIntro({ source: "form", rethrow: true });
    return { ok: true };
  }
  throw new Error(`Hành động xác nhận không được hỗ trợ: ${kind}`);
}

async function settle(promise) {
  try {
    return { value: await promise, error: null };
  } catch (error) {
    return { value: null, error };
  }
}

function renderBootstrapErrors(failures) {
  const box = el.bootstrapError;
  if (!box) return;
  if (!failures.length) {
    box.classList.add("hidden");
    box.replaceChildren();
    return;
  }
  const detail = failures
    .map((item) => `${item.label} (${item.error?.message || "lỗi không rõ"})`)
    .join(" • ");
  box.classList.remove("hidden");
  box.replaceChildren();
  const text = document.createElement("span");
  text.textContent = `Không tải được ${detail}.`;
  const retry = document.createElement("button");
  retry.type = "button";
  retry.className = "btn btn-secondary btn-xs alert-retry-btn";
  retry.textContent = "Thử lại";
  retry.addEventListener("click", () => {
    loadBootstrapConfig();
  });
  box.append(text, retry);
}

async function loadBootstrapConfig() {
  const [presetsRes, musicRes, respellRes] = await Promise.all([
    settle(getPresets()),
    settle(getMusicTracks()),
    settle(getGlobalRespell()),
  ]);

  if (presetsRes.value) renderPresets(presetsRes.value);
  if (musicRes.value) renderMusicControls(musicRes.value.tracks || []);
  if (respellRes.value) {
    state.globalRespell = respellRes.value.entries || {};
    if (el.globalRespellInput) {
      el.globalRespellInput.value = formatRespellLines(state.globalRespell);
    }
    renderMergedRespellChips();
  }

  const failures = [];
  if (presetsRes.error) {
    failures.push({ label: "presets (Giọng/Nhịp/Mix)", error: presetsRes.error });
  }
  if (musicRes.error) {
    failures.push({ label: "kho nhạc nền", error: musicRes.error });
  }
  if (respellRes.error) {
    failures.push({ label: "Respell Global", error: respellRes.error });
  }
  renderBootstrapErrors(failures);
  renderTakesSection();
}

function renderAuthUser(authInfo) {
  if (!el.authUserBar || !el.authUserLabel) return;
  if (!authInfo || !authInfo.oidc_enabled || !authInfo.user) {
    el.authUserBar.classList.add("hidden");
    el.authUserLabel.textContent = "";
    return;
  }
  const label = authInfo.user.name || authInfo.user.email || authInfo.user.sub;
  el.authUserLabel.textContent = label;
  el.authUserLabel.title = authInfo.user.email || label;
  el.authUserBar.classList.remove("hidden");
}

function openHistoryDrawer() {
  if (!el.historyDrawer || !el.historyDrawerBackdrop) return;
  state.chatModule?.closeDrawer?.();
  el.historyDrawerBackdrop.classList.remove("hidden");
  requestAnimationFrame(() => {
    el.historyDrawerBackdrop.classList.add("is-open");
    el.historyDrawer.classList.add("is-open");
  });
  el.historyDrawer.setAttribute("aria-hidden", "false");
  el.historyDrawerBtn?.setAttribute("aria-expanded", "true");
  el.recentSearchInput?.focus?.();
}

function closeHistoryDrawer() {
  if (!el.historyDrawer || !el.historyDrawerBackdrop) return;
  el.historyDrawer.classList.remove("is-open");
  el.historyDrawerBackdrop.classList.remove("is-open");
  el.historyDrawer.setAttribute("aria-hidden", "true");
  el.historyDrawerBtn?.setAttribute("aria-expanded", "false");
  setTimeout(() => {
    if (!el.historyDrawer.classList.contains("is-open")) {
      el.historyDrawerBackdrop.classList.add("hidden");
    }
  }, 220);
}

function syncThemeUi() {
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  if (el.themeToggleBtn) {
    el.themeToggleBtn.setAttribute("aria-pressed", isDark ? "true" : "false");
    el.themeToggleBtn.querySelector(".icon-moon")?.classList.toggle("hidden", isDark);
    el.themeToggleBtn.querySelector(".icon-sun")?.classList.toggle("hidden", !isDark);
  }
  syncFinalTransportUi();
  if (state.takesModule) {
    renderTakesSection();
  }
}

function toggleTheme() {
  const isDark = document.documentElement.getAttribute("data-theme") === "dark";
  const next = isDark ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try {
    localStorage.setItem("short-poem-theme", next);
  } catch (_) {}
  syncThemeUi();
}

function closeAllPopovers(exceptNode = null) {
  if (el.healthBanner && !el.healthBanner.contains(exceptNode)) {
    el.healthBanner.classList.remove("is-open");
    el.healthBanner.querySelector(".health-trigger")?.setAttribute("aria-expanded", "false");
  }
  if (el.costPopoverWrap && !el.costPopoverWrap.contains(exceptNode)) {
    el.costPopoverWrap.classList.remove("is-open");
    el.costPopoverBtn?.setAttribute("aria-expanded", "false");
  }
  if (el.finalMoreWrap && !el.finalMoreWrap.contains(exceptNode)) {
    el.finalMoreWrap.classList.remove("is-open");
    el.finalMoreBtn?.setAttribute("aria-expanded", "false");
  }
  for (const menu of document.querySelectorAll("details.take-more-menu[open], details.remix-popover[open]")) {
    if (!menu.contains(exceptNode)) {
      menu.open = false;
    }
  }
}

async function init() {
  setUnauthorizedHandler(() => {
    window.location.assign("/?error=" + encodeURIComponent("Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."));
  });

  syncThemeUi();
  syncHeaderJobTitle(null);
  el.themeToggleBtn?.addEventListener("click", toggleTheme);

  el.historyDrawerBtn?.addEventListener("click", openHistoryDrawer);
  el.historyDrawerClose?.addEventListener("click", closeHistoryDrawer);
  el.historyDrawerBackdrop?.addEventListener("click", closeHistoryDrawer);

  el.costPopoverBtn?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const open = el.costPopoverWrap.classList.toggle("is-open");
    el.costPopoverBtn.setAttribute("aria-expanded", open ? "true" : "false");
    closeAllPopovers(el.costPopoverWrap);
  });

  el.finalMoreBtn?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const open = el.finalMoreWrap.classList.toggle("is-open");
    el.finalMoreBtn.setAttribute("aria-expanded", open ? "true" : "false");
    closeAllPopovers(el.finalMoreWrap);
  });

  for (const stopper of document.querySelectorAll('[data-stop-summary="true"]')) {
    stopper.addEventListener("click", (ev) => {
      ev.stopPropagation();
    });
  }

  document.addEventListener("click", (ev) => {
    closeAllPopovers(ev.target);
  });

  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") {
      closeAllPopovers(null);
      if (el.historyDrawer?.classList.contains("is-open")) {
        closeHistoryDrawer();
      }
    }
  });

  el.titleInput?.addEventListener("input", () => {
    if (!state.activeJobId) syncHeaderJobTitle(null);
  });
  el.authorInput?.addEventListener("input", () => {
    if (!state.activeJobId) syncHeaderJobTitle(null);
  });
  el.poemInput.addEventListener("input", () => {
    updateLineCount();
    state.rhythmConfig = null;
    state.emphasis = null;
  });
  el.poemInput.addEventListener("scroll", syncPoemGutter);
  if (el.poemFontSwitcher) {
    for (const btn of el.poemFontSwitcher.querySelectorAll("[data-poem-font]")) {
      btn.addEventListener("click", () => {
        const mode = btn.dataset.poemFont || "sans";
        el.poemInput.classList.remove("font-serif", "font-mono");
        if (mode === "serif") el.poemInput.classList.add("font-serif");
        if (mode === "mono") el.poemInput.classList.add("font-mono");
        for (const b of el.poemFontSwitcher.querySelectorAll("[data-poem-font]")) {
          const active = b === btn;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-pressed", active ? "true" : "false");
        }
      });
    }
  }
  bindFinalTransport();
  el.rhythmSelect.addEventListener("change", () => {
    state.rhythmConfig = null;
    state.emphasis = null;
    el.rhythmSuggestStatus.textContent = "";
  });
  el.voiceSelect.addEventListener("change", syncVoiceSampleButton);
  el.voiceSampleBtn?.addEventListener("click", handleVoiceSamplePlay);
  el.loadVoiceCatalogBtn?.addEventListener("click", handleLoadVoiceCatalog);
  el.auditionVoiceBtn?.addEventListener("click", handleAuditionVoice);
  el.saveVoiceBtn?.addEventListener("click", handleSaveVoice);
  el.musicSelect?.addEventListener("change", syncMusicActionButtons);
  el.mixPresetSelect?.addEventListener("change", () => syncMixPaddingInputs({ force: false }));
  el.introDelayInput?.addEventListener("input", () => {
    state.mixPaddingEdited = true;
  });
  el.outroTailInput?.addEventListener("input", () => {
    state.mixPaddingEdited = true;
  });
  el.musicPreviewBtn?.addEventListener("click", handleMusicPreview);
  el.musicUploadBtn?.addEventListener("click", () => el.musicUploadInput?.click());
  el.musicUploadInput?.addEventListener("change", handleMusicUpload);
  el.musicDeleteBtn?.addEventListener("click", handleMusicDelete);
  el.introAudioReplaceBtn?.addEventListener("click", () =>
    el.introAudioReplaceInput?.click(),
  );
  el.introAudioReplaceInput?.addEventListener("change", () => {
    const file = el.introAudioReplaceInput.files?.[0];
    if (el.introAudioReplaceInput) el.introAudioReplaceInput.value = "";
    if (file) handleReplaceIntroAudio(file);
  });
  el.applyGlobalRespell?.addEventListener("change", renderMergedRespellChips);
  el.jobRespellInput?.addEventListener("input", renderMergedRespellChips);
  el.saveGlobalRespellBtn?.addEventListener("click", handleSaveGlobalRespell);
  el.recentSearchInput?.addEventListener("input", () => {
    state.recentQuery = el.recentSearchInput.value;
    renderRecentSection();
  });
  el.recentStateFilter?.addEventListener("change", () => {
    state.recentStateFilter = el.recentStateFilter.value;
    renderRecentSection();
  });

  el.suggestRhythmBtn.addEventListener("click", handleSuggestRhythm);
  el.suggestIntroBtn.addEventListener("click", handleSuggestIntro);
  el.regenerateIntroBtn?.addEventListener("click", () =>
    runRetryIntro({ source: "form" }),
  );
  el.previewBtn.addEventListener("click", handlePreview);
  el.renderForm.addEventListener("submit", handleRenderSubmit);
  el.recentRefreshBtn.addEventListener("click", refreshRecentJobs);

  updateLineCount();
  renderProgress();

  // Tải song song các module UI, health, auth, presets, nhạc nền & Respell Global
  const [takesMod, recentMod, healthRes, authRes] = await Promise.all([
    import("./takes.js").catch(() => null),
    import("./recent.js").catch(() => null),
    settle(getHealth()),
    settle(getAuthMe()),
  ]);

  state.takesModule = takesMod;
  state.recentModule = recentMod;
  state.chatModule = createChatController({
    getActiveJob: () => state.activeJob,
    getActiveJobId: () => state.activeJobId,
    getFormState: getChatFormState,
    applyFormPatch: (patch) => applyChatFormPatch(patch),
    restoreFormSnapshot: (snapshot) => restoreChatFormSnapshot(snapshot),
    runPreview: handlePreview,
    executeConfirmation: executeChatConfirmation,
    isBusy: () => state.busy,
    onDrawerOpen: closeHistoryDrawer,
  });

  renderAuthUser(authRes.value);
  renderHealth(healthRes.value);
  await loadBootstrapConfig();
  await Promise.all([refreshRecentJobs(), state.chatModule.init()]);
}

init();
