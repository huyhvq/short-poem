import {
  appendTakes,
  getHealth,
  getJob,
  getJobTextFile,
  getJobs,
  getPresets,
  previewPoem,
  retryIntro,
  selectTake,
  startRender,
  subscribeJobEvents,
  suggestIntro,
} from "./api.js";
import {
  DEFAULT_STYLE,
  STAGE_META,
  applySseEvent,
  buildRenderPayload,
  collectJobDiagnostics,
  countPoemLines,
  createInitialProgress,
  formatDuration,
  formatPauseKind,
  formatUsd,
  progressFromJob,
} from "./core.js";

const state = {
  presets: null,
  health: null,
  jobs: [],
  activeJobId: null,
  activeJob: null,
  progress: createInitialProgress(3, true, null),
  busy: false,
  unsubscribeSse: null,
  pollTimer: null,
  takesModule: null,
  recentModule: null,
};

const el = {
  healthBanner: document.getElementById("health-banner"),
  renderForm: document.getElementById("render-form"),
  poemInput: document.getElementById("poem-input"),
  poemLineCount: document.getElementById("poem-line-count"),
  titleInput: document.getElementById("title-input"),
  authorInput: document.getElementById("author-input"),
  voiceSelect: document.getElementById("voice-select"),
  styleInput: document.getElementById("style-input"),
  rhythmSelect: document.getElementById("rhythm-select"),
  mixPresetSelect: document.getElementById("mix-preset-select"),
  takesInput: document.getElementById("takes-input"),
  introEnabled: document.getElementById("intro-enabled"),
  introText: document.getElementById("intro-text"),
  suggestIntroBtn: document.getElementById("suggest-intro-btn"),
  introSuggestStatus: document.getElementById("intro-suggest-status"),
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
  finalDownloads: document.getElementById("final-downloads"),
  downloadWav: document.getElementById("download-wav"),
  downloadMp3: document.getElementById("download-mp3"),
  costTotalBadge: document.getElementById("cost-total-badge"),
  costTts: document.getElementById("cost-tts"),
  costAsr: document.getElementById("cost-asr"),
  costText: document.getElementById("cost-text"),
  costTotal: document.getElementById("cost-total"),
  costAttemptNote: document.getElementById("cost-attempt-note"),
  errorsPanel: document.getElementById("errors-panel"),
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

function readFormValues() {
  return {
    poem: el.poemInput.value,
    title: el.titleInput.value,
    author: el.authorInput.value,
    voice: el.voiceSelect.value,
    style: el.styleInput.value || DEFAULT_STYLE,
    rhythm: el.rhythmSelect.value,
    mix_preset: el.mixPresetSelect.value,
    takes: Number(el.takesInput.value || 3),
    introEnabled: el.introEnabled.checked,
    introText: el.introText.value,
  };
}

function updateLineCount() {
  const count = countPoemLines(el.poemInput.value);
  el.poemLineCount.textContent = `${count} Dòng`;
  el.poemLineCount.className =
    count >= 4 && count <= 8 ? "badge ok" : "badge warn";
}

function renderHealth(health) {
  state.health = health;
  if (!health) {
    el.healthBanner.className = "health-banner degraded";
    el.healthBanner.textContent = "Không kiểm tra được /api/health.";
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

  el.healthBanner.innerHTML =
    pills
      .map(
        (item) =>
          `<span class="pill ${item.ok ? "pill-ok" : "pill-bad"}">${escapeHtml(
            item.label,
          )}: ${item.ok ? "OK" : "Thiếu"}</span>`,
      )
      .join("") +
    (warnings.length
      ? `<span class="muted">${escapeHtml(warnings.join(" • "))}</span>`
      : "");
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

function renderPresets(presets) {
  state.presets = presets;
  const voices = presets?.voices?.voices || [];
  const selectedVoice = presets?.voices?.selected || "";
  if (voices.length > 0) {
    populateSelect(el.voiceSelect, voices, selectedVoice, (v) => ({
      value: v.voice_id,
      label: v.label ? `${v.label} (${v.voice_id})` : v.voice_id,
    }));
  } else {
    populateSelect(
      el.voiceSelect,
      [{ voice_id: selectedVoice || "default", label: selectedVoice || "Mặc định" }],
      selectedVoice || "default",
      (v) => ({ value: v.voice_id, label: v.label }),
    );
  }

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
}

function renderPreview(preview) {
  if (!preview) return;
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

  const pauseItems = (preview.pause_plan || [])
    .map(
      (p) =>
        `<li>Dòng ${Number(p.line_index) + 1}, sau Tiếng ${
          p.syllable_position
        }: <strong>${escapeHtml(formatPauseKind(p.kind))}</strong> (${Number(
          p.target_seconds,
        ).toFixed(2)}s)</li>`,
    )
    .join("");

  const costText = preview.pricing_available
    ? `${formatUsd(preview.estimated_cost_usd)} (${
        preview.cost_basis?.takes || 1
      } Take • ${escapeHtml(preview.cost_basis?.model || "TTS")})`
    : "Chưa có bảng giá TTS";

  el.previewPanel.innerHTML = `
    <div class="hint-line">
      Tiếng mỗi Dòng: <strong>${escapeHtml(
        (preview.syllable_counts || []).join(" / ") || "0",
      )}</strong>
      • Thời lượng ước tính: <strong>${escapeHtml(
        formatDuration(preview.estimated_duration_s),
      )}</strong>
      • Cost ước tính: <strong>${costText}</strong>
    </div>
    ${warningsHtml}
    <div>
      <div class="field-label">Văn bản đọc</div>
      <pre class="code-block">${escapeHtml(preview.speech_text || "")}</pre>
    </div>
    <div>
      <div class="field-label">Pause plan (${(preview.pause_plan || []).length} điểm)</div>
      <ol class="pause-list">${pauseItems || '<li class="muted">Không có điểm nghỉ.</li>'}</ol>
    </div>
  `;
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
  el.jobStateBadge.className = `badge ${badgeClass}`.trim();

  if (prog.job_id) {
    const title = state.activeJob?.title ? ` — ${state.activeJob.title}` : "";
    el.jobMeta.textContent = `Job: ${prog.job_id}${title}`;
    el.jobMeta.classList.remove("muted");
  } else {
    el.jobMeta.textContent = "Chưa chọn hoặc khởi chạy Job nào.";
    el.jobMeta.classList.add("muted");
  }

  el.progressBarFill.style.width = `${prog.percent}%`;
  el.progressPercent.textContent = `${prog.percent}%`;
  el.progressCost.textContent = `Chi phí hiện tại: ${formatUsd(prog.cost_usd)}`;

  el.stageList.innerHTML = STAGE_META.map(({ key, label }) => {
    const st = prog.stages[key] || { status: "pending", done: 0, total: 1 };
    const countStr =
      key === "takes" ? `${st.done}/${st.total}` : `${st.done}/${st.total}`;
    const errPart = st.error ? ` — ${escapeHtml(st.error)}` : "";
    return `
      <li class="stage-item">
        <span class="stage-name">${escapeHtml(label)}</span>
        <span class="stage-detail">${escapeHtml(st.status)} (${escapeHtml(
          countStr,
        )})${errPart}</span>
      </li>
    `;
  }).join("");
}

function renderFinalPanel(job) {
  if (!job) {
    el.finalModeBadge.classList.add("hidden");
    el.finalSummary.textContent = "Chưa có Final audio.";
    el.finalPlayer.removeAttribute("src");
    el.finalPlayer.load();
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

  if (playUrl) {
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
    el.finalPlayer.src = `${playUrl}?v=${versionTag}`;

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
    el.finalDownloads.classList.remove("hidden");
  } else {
    el.finalSummary.textContent =
      job.state === "running" || job.state === "queued"
        ? "Đang xử lý Final…"
        : "Job này chưa có Final audio.";
    el.finalPlayer.removeAttribute("src");
    el.finalPlayer.load();
    el.finalDownloads.classList.add("hidden");
  }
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
    el.errorsPanel.innerHTML =
      '<p class="muted">Chưa có lỗi hoặc lý do Score nào.</p>';
    return;
  }

  const diag = collectJobDiagnostics(job);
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
    chunks.push(`
      <div class="retry-intro-box">
        <div class="diag-head">
          <span>Thử lại Dẫn thơ (giữ nguyên các Take đã sinh)</span>
        </div>
        <textarea id="retry-intro-text" rows="2">${escapeHtml(prefill)}</textarea>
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
      retryBtn.addEventListener("click", handleRetryIntro);
    }
  }
}

function renderTakesSection() {
  if (state.takesModule?.renderTakesPanel) {
    state.takesModule.renderTakesPanel(el.takesPanel, {
      job: state.activeJob,
      presets: state.presets,
      busy: state.busy,
      onSelectTake: handleSelectTake,
      onRemix: handleRemix,
      onAppendTakes: handleAppendTakes,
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
  if (state.recentModule?.renderRecentPanel) {
    const outerHead = el.recentPanel.previousElementSibling;
    if (outerHead) outerHead.classList.add("hidden");
    state.recentModule.renderRecentPanel(el.recentPanel, {
      jobs: state.jobs,
      activeJobId: state.activeJobId,
      onSelectJob: openJob,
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

function setActiveJob(job) {
  state.activeJob = job;
  state.activeJobId = job?.job_id || null;
  if (
    job?.mix_preset &&
    [...el.mixPresetSelect.options].some((o) => o.value === job.mix_preset)
  ) {
    el.mixPresetSelect.value = job.mix_preset;
  }
  state.progress = progressFromJob(job);
  renderProgress();
  renderFinalPanel(job);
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
  renderTakesSection();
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
    const data = await getJobs(20);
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
  if (job.voice && [...el.voiceSelect.options].some((o) => o.value === job.voice)) {
    el.voiceSelect.value = job.voice;
  }
  if (job.style) el.styleInput.value = job.style;
  if (job.rhythm && [...el.rhythmSelect.options].some((o) => o.value === job.rhythm)) {
    el.rhythmSelect.value = job.rhythm;
  }
  if (
    job.mix_preset &&
    [...el.mixPresetSelect.options].some((o) => o.value === job.mix_preset)
  ) {
    el.mixPresetSelect.value = job.mix_preset;
  }
  const count = job.takes_requested ?? job.takes?.length;
  if (count) el.takesInput.value = String(count);
  if (job.intro) {
    el.introEnabled.checked = Boolean(job.intro.enabled);
    el.introText.value = job.intro.text || "";
  }
}

async function openJob(jobId) {
  if (!jobId) return;
  showFormError("");
  stopSse();
  try {
    const [job, poemText] = await Promise.all([
      getJob(jobId),
      getJobTextFile(jobId, "poem.txt").catch(() => null),
    ]);
    hydrateFormFromJob(job, poemText);
    setActiveJob(job);
    if (!job.worker_finished && (job.state === "queued" || job.state === "running")) {
      setBusy(true);
      attachSse(jobId);
    }
  } catch (err) {
    showFormError(err.message);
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
    });
    el.introText.value = res.draft || "";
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

async function handlePreview() {
  showFormError("");
  const form = readFormValues();
  if (!form.poem.trim()) {
    showFormError("Vui lòng nhập Bài thơ để xem trước.");
    return;
  }
  el.previewBtn.disabled = true;
  try {
    const data = await previewPoem({
      poem: form.poem,
      title: form.title,
      author: form.author,
      rhythm: form.rhythm || null,
      takes: Number(form.takes) || 1,
    });
    renderPreview(data);
  } catch (err) {
    showFormError(err.message);
  } finally {
    el.previewBtn.disabled = state.busy;
  }
}

async function handleRenderSubmit(event) {
  event.preventDefault();
  showFormError("");
  const maxTakes = Number(state.presets?.takes?.max || el.takesInput.max || 5);
  const built = buildRenderPayload(readFormValues(), { maxTakes });
  if (!built.ok) {
    showFormError(built.error);
    return;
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
    renderFinalPanel(null);
    renderCostPanel(null);
    renderErrorsAndScoresPanel(null);
    attachSse(created.job_id);
    await refreshRecentJobs();
  } catch (err) {
    setBusy(false);
    showFormError(err.message);
  }
}

async function handleSelectTake(takeIndex, mixPreset) {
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
    const res = await selectTake(state.activeJobId, {
      take_index: takeIndex,
      mix_preset: chosenPreset,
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

async function handleRemix(mixPreset) {
  if (!state.activeJobId || state.busy) return;
  const chosenPreset = mixPreset || el.mixPresetSelect.value || null;
  if (mixPreset && el.mixPresetSelect.value !== mixPreset) {
    el.mixPresetSelect.value = mixPreset;
  }
  const fallbackTake =
    state.activeJob?.selected_take ?? state.activeJob?.takes?.[0]?.index ?? null;
  if (fallbackTake === null || fallbackTake === undefined) {
    showFormError("Job chưa có Take nào để remix.");
    return;
  }
  await handleSelectTake(fallbackTake, chosenPreset);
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

async function handleRetryIntro() {
  if (!state.activeJobId || state.busy) return;
  showFormError("");
  const retryTextEl = document.getElementById("retry-intro-text");
  const text = retryTextEl ? retryTextEl.value.trim() : el.introText.value.trim();
  setBusy(true);
  try {
    const res = await retryIntro(state.activeJobId, {
      text: text || null,
      mix_preset: el.mixPresetSelect.value || null,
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

async function init() {
  el.poemInput.addEventListener("input", updateLineCount);
  el.suggestIntroBtn.addEventListener("click", handleSuggestIntro);
  el.previewBtn.addEventListener("click", handlePreview);
  el.renderForm.addEventListener("submit", handleRenderSubmit);
  el.recentRefreshBtn.addEventListener("click", refreshRecentJobs);

  updateLineCount();
  renderProgress();

  // Tải song song module #11 nếu đã có, fallback nhẹ nếu chưa có
  const [takesMod, recentMod, health, presets] = await Promise.all([
    import("./takes.js").catch(() => null),
    import("./recent.js").catch(() => null),
    getHealth().catch(() => null),
    getPresets().catch(() => null),
  ]);

  state.takesModule = takesMod;
  state.recentModule = recentMod;

  renderHealth(health);
  if (presets) renderPresets(presets);
  renderTakesSection();
  await refreshRecentJobs();
}

init();
