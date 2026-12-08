import {
  getChatSession,
  getJobChat,
  streamChat,
  updateChatConfirmation,
} from "./api.js";
import {
  buildChatStreamRequest,
  formatAssistantTextHtml,
  getConfirmationMeta,
} from "./chat_core.js";
import { formatUsd } from "./core.js";

const DRAFT_SESSION_STORAGE_KEY = "short-poem-chat-session";

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function readStoredSessionId() {
  try {
    return window.sessionStorage.getItem(DRAFT_SESSION_STORAGE_KEY) || null;
  } catch {
    return null;
  }
}

function writeStoredSessionId(sessionId) {
  try {
    if (sessionId) {
      window.sessionStorage.setItem(DRAFT_SESSION_STORAGE_KEY, sessionId);
    } else {
      window.sessionStorage.removeItem(DRAFT_SESSION_STORAGE_KEY);
    }
  } catch {
    // Ignore storage errors in restricted contexts.
  }
}

function extractPatchFields(msg) {
  if (Array.isArray(msg?.changedFields) && msg.changedFields.length > 0) {
    return msg.changedFields;
  }
  const actions = Array.isArray(msg?.ui_actions) ? msg.ui_actions : [];
  const fields = [];
  for (const act of actions) {
    if (act?.type === "apply_form_patch" && act.patch && typeof act.patch === "object") {
      for (const key of Object.keys(act.patch)) {
        if (!fields.includes(key)) fields.push(key);
      }
    }
  }
  return fields;
}

export function createChatController(deps = {}) {
  const dom = {
    drawerBtn: document.getElementById("chat-drawer-btn"),
    activeDot: document.getElementById("chat-active-dot"),
    backdrop: document.getElementById("chat-drawer-backdrop"),
    drawer: document.getElementById("chat-drawer"),
    closeBtn: document.getElementById("chat-drawer-close"),
    newBtn: document.getElementById("chat-new-btn"),
    contextBadge: document.getElementById("chat-context-badge"),
    totalCost: document.getElementById("chat-total-cost"),
    messages: document.getElementById("chat-messages"),
    toolStatus: document.getElementById("chat-tool-status"),
    errorBox: document.getElementById("chat-error"),
    form: document.getElementById("chat-form"),
    input: document.getElementById("chat-input"),
    sendBtn: document.getElementById("chat-send-btn"),
    stopBtn: document.getElementById("chat-stop-btn"),
  };

  const state = {
    isOpen: false,
    isStreaming: false,
    abortController: null,
    sessionId: null,
    jobId: null,
    jobTitle: "",
    messages: [],
    totalCostUsd: 0,
    undoSnapshots: new Map(),
    contextLoadToken: 0,
    emptyTemplateHtml: dom.messages ? dom.messages.innerHTML : "",
  };

  function setError(message) {
    if (!dom.errorBox) return;
    if (!message) {
      dom.errorBox.textContent = "";
      dom.errorBox.classList.add("hidden");
      return;
    }
    dom.errorBox.textContent = String(message);
    dom.errorBox.classList.remove("hidden");
  }

  function setToolStatus(label, visible = false) {
    if (!dom.toolStatus) return;
    if (!visible || !label) {
      dom.toolStatus.classList.add("hidden");
      dom.toolStatus.replaceChildren();
      return;
    }
    dom.toolStatus.classList.remove("hidden");
    dom.toolStatus.innerHTML = `<span class="chat-tool-spinner" aria-hidden="true"></span><span>${escapeHtml(
      label,
    )}</span>`;
  }

  function syncHeaderMeta() {
    if (dom.contextBadge) {
      const label = state.jobId
        ? state.jobTitle
          ? `${state.jobTitle} (${state.jobId})`
          : state.jobId
        : "Bản thảo mới";
      dom.contextBadge.textContent = label;
      dom.contextBadge.title = label;
    }
    if (dom.totalCost) {
      dom.totalCost.textContent = formatUsd(state.totalCostUsd || 0);
    }
    if (dom.activeDot) {
      const hasActivity = state.isStreaming || state.messages.length > 0;
      dom.activeDot.classList.toggle("hidden", !hasActivity);
    }
  }

  function syncComposerControls() {
    if (dom.sendBtn) dom.sendBtn.disabled = state.isStreaming;
    if (dom.stopBtn) dom.stopBtn.classList.toggle("hidden", !state.isStreaming);
    syncHeaderMeta();
  }

  function scrollMessagesToBottom() {
    if (!dom.messages) return;
    dom.messages.scrollTop = dom.messages.scrollHeight;
  }

  function buildToolChipsHtml(toolCalls) {
    const list = Array.isArray(toolCalls) ? toolCalls : [];
    if (list.length === 0) return "";
    return `<div class="chat-tool-chips">${list
      .map((tc) => {
        const errCls = tc.status === "error" ? " is-error" : "";
        const label = tc.label || tc.tool || "tool";
        return `<span class="chat-tool-chip${errCls}">${escapeHtml(label)}</span>`;
      })
      .join("")}</div>`;
  }

  function buildPatchCardHtml(msg) {
    const fields = extractPatchFields(msg);
    const hasPatch =
      fields.length > 0 ||
      (Array.isArray(msg?.ui_actions) &&
        msg.ui_actions.some((a) => a?.type === "apply_form_patch"));
    if (!hasPatch) return "";

    const canUndo = state.undoSnapshots.has(msg.id) && !msg.undone;
    const undoHtml = msg.undone
      ? '<span class="chat-confirm-badge is-dismissed">Đã hoàn tác</span>'
      : canUndo
        ? `<button type="button" class="btn btn-secondary btn-xs" data-chat-undo="${escapeHtml(
            msg.id,
          )}">Hoàn tác</button>`
        : "";

    const chips = fields
      .map((f) => `<span class="chat-patch-field">${escapeHtml(f)}</span>`)
      .join("");

    return `
      <div class="chat-patch-card">
        <div class="chat-patch-head">
          <span class="chat-patch-title">Đã cập nhật Form</span>
          ${undoHtml}
        </div>
        ${chips ? `<div class="chat-patch-fields">${chips}</div>` : ""}
      </div>
    `;
  }

  function buildConfirmationCardHtml(msg) {
    const conf = msg?.pending_confirmation;
    if (!conf || typeof conf !== "object") return "";
    const meta = getConfirmationMeta(conf);
    const status = conf.status || "pending";
    const costNum = Number(conf.payload?.estimated_cost_usd);
    const costBadge =
      Number.isFinite(costNum) && costNum > 0
        ? `<span class="badge mono-num">${escapeHtml(formatUsd(costNum))}</span>`
        : "";

    let actionsHtml = "";
    if (status === "executed") {
      actionsHtml = '<span class="chat-confirm-badge is-executed">Đã thực hiện</span>';
    } else if (status === "dismissed") {
      actionsHtml = '<span class="chat-confirm-badge is-dismissed">Đã bỏ qua</span>';
    } else {
      actionsHtml = `
        <div class="chat-confirm-actions">
          <button type="button" class="btn btn-primary btn-xs" data-chat-confirm-run="${escapeHtml(
            conf.id,
          )}" data-chat-msg-id="${escapeHtml(msg.id)}">${escapeHtml(meta.actionLabel)}</button>
          <button type="button" class="btn btn-ghost btn-xs" data-chat-confirm-dismiss="${escapeHtml(
            conf.id,
          )}" data-chat-msg-id="${escapeHtml(msg.id)}">Bỏ qua</button>
        </div>
      `;
    }

    return `
      <div class="chat-confirm-card" data-confirm-id="${escapeHtml(conf.id)}">
        <div class="chat-confirm-head">
          <span class="chat-confirm-title">${escapeHtml(meta.title)}</span>
          ${costBadge}
        </div>
        ${
          conf.summary
            ? `<div class="chat-confirm-summary">${escapeHtml(conf.summary)}</div>`
            : ""
        }
        ${actionsHtml}
      </div>
    `;
  }

  function renderMessageNode(msg) {
    const node = document.createElement("article");
    node.className = `chat-msg ${msg.role === "user" ? "chat-msg-user" : "chat-msg-assistant"}`;
    node.dataset.msgId = msg.id;

    if (msg.role === "user") {
      node.innerHTML = `
        <div class="chat-msg-meta">
          <span class="chat-msg-role">Bạn</span>
        </div>
        <div class="chat-msg-body">${escapeHtml(msg.text || "")}</div>
      `;
      return node;
    }

    const costNum = Number(msg.cost_usd);
    const costText =
      Number.isFinite(costNum) && costNum > 0
        ? `<span class="chat-msg-cost">${escapeHtml(formatUsd(costNum))}</span>`
        : "";
    const cursorHtml = msg.streaming
      ? '<span class="chat-streaming-cursor" aria-hidden="true"></span>'
      : "";
    const bodyHtml = msg.text
      ? formatAssistantTextHtml(msg.text, escapeHtml)
      : msg.streaming
        ? '<p class="muted">Đang suy nghĩ…</p>'
        : "";

    node.innerHTML = `
      <div class="chat-msg-meta">
        <span class="chat-msg-role">Trợ lý Gemini</span>
        ${costText}
      </div>
      ${buildToolChipsHtml(msg.tool_calls)}
      <div class="chat-msg-body">${bodyHtml}${cursorHtml}</div>
      ${buildPatchCardHtml(msg)}
      ${buildConfirmationCardHtml(msg)}
    `;
    return node;
  }

  function bindStarterChips() {
    if (!dom.messages) return;
    for (const chip of dom.messages.querySelectorAll("[data-chat-starter]")) {
      chip.addEventListener("click", () => {
        const prompt = chip.getAttribute("data-chat-starter") || "";
        if (prompt) sendMessage(prompt);
      });
    }
  }

  function bindMessageActions(container) {
    if (!container) return;
    for (const undoBtn of container.querySelectorAll("[data-chat-undo]")) {
      undoBtn.addEventListener("click", () => {
        const msgId = undoBtn.getAttribute("data-chat-undo");
        handleUndoClick(msgId);
      });
    }
    for (const runBtn of container.querySelectorAll("[data-chat-confirm-run]")) {
      runBtn.addEventListener("click", () => {
        const msgId = runBtn.getAttribute("data-chat-msg-id");
        handleConfirmationRun(msgId, runBtn);
      });
    }
    for (const dismissBtn of container.querySelectorAll("[data-chat-confirm-dismiss]")) {
      dismissBtn.addEventListener("click", () => {
        const msgId = dismissBtn.getAttribute("data-chat-msg-id");
        handleConfirmationDismiss(msgId);
      });
    }
  }

  function refreshSingleMessage(msgId) {
    if (!dom.messages) return;
    const msg = state.messages.find((m) => m.id === msgId);
    if (!msg) return;
    const existing = dom.messages.querySelector(`[data-msg-id="${CSS.escape(msgId)}"]`);
    const nextNode = renderMessageNode(msg);
    bindMessageActions(nextNode);
    if (existing) {
      existing.replaceWith(nextNode);
    } else {
      dom.messages.appendChild(nextNode);
    }
    scrollMessagesToBottom();
  }

  function renderMessages() {
    if (!dom.messages) return;
    if (state.messages.length === 0) {
      dom.messages.innerHTML = state.emptyTemplateHtml;
      bindStarterChips();
      syncHeaderMeta();
      return;
    }
    const frag = document.createDocumentFragment();
    for (const msg of state.messages) {
      frag.appendChild(renderMessageNode(msg));
    }
    dom.messages.replaceChildren(frag);
    bindMessageActions(dom.messages);
    scrollMessagesToBottom();
    syncHeaderMeta();
  }

  function handleUndoClick(msgId) {
    const msg = state.messages.find((m) => m.id === msgId);
    const snapshot = state.undoSnapshots.get(msgId);
    if (!msg || !snapshot || typeof deps.restoreFormSnapshot !== "function") return;
    deps.restoreFormSnapshot(snapshot);
    state.undoSnapshots.delete(msgId);
    msg.undone = true;
    refreshSingleMessage(msgId);
    if (snapshot.poem && String(snapshot.poem).trim() && typeof deps.runPreview === "function") {
      Promise.resolve(deps.runPreview()).catch(() => {});
    }
  }

  async function handleConfirmationRun(msgId, triggerBtn) {
    const msg = state.messages.find((m) => m.id === msgId);
    const conf = msg?.pending_confirmation;
    if (!msg || !conf || conf.status !== "pending") return;
    if (typeof deps.executeConfirmation !== "function") return;

    setError("");
    const card = triggerBtn?.closest?.(".chat-confirm-card");
    const buttons = card ? [...card.querySelectorAll("button")] : [];
    const originalText = triggerBtn ? triggerBtn.textContent : "";
    for (const b of buttons) b.disabled = true;
    if (triggerBtn) triggerBtn.textContent = "Đang thực hiện…";

    try {
      await deps.executeConfirmation(conf);
      conf.status = "executed";
      refreshSingleMessage(msgId);
      updateChatConfirmation(conf.id, {
        status: "executed",
        session_id: state.sessionId,
        job_id: state.jobId,
      }).catch(() => {});
    } catch (err) {
      setError(err?.message || "Không thể thực hiện hành động xác nhận.");
      for (const b of buttons) b.disabled = false;
      if (triggerBtn) triggerBtn.textContent = originalText;
    }
  }

  function handleConfirmationDismiss(msgId) {
    const msg = state.messages.find((m) => m.id === msgId);
    const conf = msg?.pending_confirmation;
    if (!msg || !conf || conf.status !== "pending") return;
    conf.status = "dismissed";
    refreshSingleMessage(msgId);
    updateChatConfirmation(conf.id, {
      status: "dismissed",
      session_id: state.sessionId,
      job_id: state.jobId,
    }).catch(() => {});
  }

  function openDrawer() {
    if (!dom.drawer || !dom.backdrop) return;
    deps.onDrawerOpen?.();
    state.isOpen = true;
    dom.backdrop.classList.remove("hidden");
    requestAnimationFrame(() => {
      dom.backdrop.classList.add("is-open");
      dom.drawer.classList.add("is-open");
    });
    dom.drawer.setAttribute("aria-hidden", "false");
    dom.drawerBtn?.setAttribute("aria-expanded", "true");
    dom.input?.focus?.();
  }

  function closeDrawer() {
    if (!dom.drawer || !dom.backdrop) return;
    state.isOpen = false;
    dom.drawer.classList.remove("is-open");
    dom.backdrop.classList.remove("is-open");
    dom.drawer.setAttribute("aria-hidden", "true");
    dom.drawerBtn?.setAttribute("aria-expanded", "false");
    setTimeout(() => {
      if (!dom.drawer.classList.contains("is-open")) {
        dom.backdrop.classList.add("hidden");
      }
    }, 220);
  }

  function abortActiveStream() {
    if (state.abortController) {
      state.abortController.abort();
      state.abortController = null;
    }
  }

  function startNewConversation() {
    abortActiveStream();
    state.isStreaming = false;
    state.sessionId = null;
    state.jobId = null;
    state.jobTitle = "";
    state.messages = [];
    state.totalCostUsd = 0;
    state.undoSnapshots.clear();
    writeStoredSessionId(null);
    setError("");
    setToolStatus("", false);
    syncComposerControls();
    renderMessages();
    dom.input?.focus?.();
  }

  async function sendMessage(overrideText = null) {
    const rawText = overrideText !== null ? overrideText : dom.input?.value || "";
    const trimmed = String(rawText).trim();
    if (!trimmed || state.isStreaming) return;

    setError("");
    setToolStatus("", false);
    if (overrideText === null && dom.input) {
      dom.input.value = "";
    }

    const userMsg = {
      id: `user-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
      role: "user",
      text: trimmed,
    };
    const tempAssistantId = `assistant-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const assistantMsg = {
      id: tempAssistantId,
      role: "assistant",
      text: "",
      streaming: true,
      cost_usd: 0,
      tool_calls: [],
      ui_actions: [],
      changedFields: [],
      pending_confirmation: null,
      undone: false,
    };

    const wasEmpty = state.messages.length === 0;
    state.messages.push(userMsg, assistantMsg);
    if (wasEmpty) {
      renderMessages();
    } else if (dom.messages) {
      const userNode = renderMessageNode(userMsg);
      const astNode = renderMessageNode(assistantMsg);
      dom.messages.append(userNode, astNode);
      scrollMessagesToBottom();
    }

    state.isStreaming = true;
    const controller = new AbortController();
    state.abortController = controller;
    syncComposerControls();

    let reqBody;
    try {
      const formState =
        typeof deps.getFormState === "function" ? deps.getFormState() : {};
      reqBody = buildChatStreamRequest({
        message: trimmed,
        sessionId: state.jobId ? null : state.sessionId,
        jobId: state.jobId,
        formState,
      });
    } catch (err) {
      assistantMsg.streaming = false;
      state.isStreaming = false;
      state.abortController = null;
      setError(err.message);
      syncComposerControls();
      refreshSingleMessage(assistantMsg.id);
      return;
    }

    try {
      await streamChat(
        reqBody,
        {
          onSession: (data) => {
            if (!state.jobId && data?.session_id) {
              state.sessionId = data.session_id;
              writeStoredSessionId(state.sessionId);
            }
            if (data?.job_id) {
              state.jobId = data.job_id;
            }
            syncHeaderMeta();
          },
          onToolStatus: (data) => {
            if (!data) return;
            const toolName = data.tool || "tool";
            const label = data.label || toolName;
            if (data.status === "running") {
              setToolStatus(label, true);
            } else {
              setToolStatus("", false);
            }
            const existing = assistantMsg.tool_calls.find((t) => t.tool === toolName);
            if (existing) {
              existing.status = data.status || "done";
              existing.label = label;
            } else {
              assistantMsg.tool_calls.push({
                tool: toolName,
                status: data.status || "done",
                label,
              });
            }
            refreshSingleMessage(assistantMsg.id);
          },
          onDelta: (data) => {
            const chunk = typeof data?.text === "string" ? data.text : "";
            if (!chunk) return;
            assistantMsg.text += chunk;
            const msgNode = dom.messages?.querySelector(
              `[data-msg-id="${CSS.escape(assistantMsg.id)}"] .chat-msg-body`,
            );
            if (msgNode) {
              msgNode.innerHTML = `${formatAssistantTextHtml(
                assistantMsg.text,
                escapeHtml,
              )}<span class="chat-streaming-cursor" aria-hidden="true"></span>`;
              scrollMessagesToBottom();
            } else {
              refreshSingleMessage(assistantMsg.id);
            }
          },
          onUiActions: (data) => {
            const actions = Array.isArray(data?.actions) ? data.actions : [];
            if (actions.length === 0) return;
            assistantMsg.ui_actions.push(...actions);
            let patchedForm = false;
            for (const action of actions) {
              if (action?.type === "apply_form_patch" && action.patch) {
                if (typeof deps.applyFormPatch === "function") {
                  const res = deps.applyFormPatch(action.patch, {
                    messageId: assistantMsg.id,
                  });
                  if (res?.undoSnapshot && !state.undoSnapshots.has(assistantMsg.id)) {
                    state.undoSnapshots.set(assistantMsg.id, res.undoSnapshot);
                  }
                  if (Array.isArray(res?.changedFields)) {
                    for (const f of res.changedFields) {
                      if (!assistantMsg.changedFields.includes(f)) {
                        assistantMsg.changedFields.push(f);
                      }
                    }
                  }
                  patchedForm = true;
                }
              }
            }
            refreshSingleMessage(assistantMsg.id);
            if (patchedForm && typeof deps.runPreview === "function") {
              const nextForm =
                typeof deps.getFormState === "function" ? deps.getFormState() : {};
              if (String(nextForm?.poem || "").trim()) {
                Promise.resolve(deps.runPreview()).catch(() => {});
              }
            }
          },
          onConfirmation: (data) => {
            if (!data?.confirmation) return;
            assistantMsg.pending_confirmation = data.confirmation;
            refreshSingleMessage(assistantMsg.id);
          },
          onDone: (data) => {
            assistantMsg.streaming = false;
            const prevId = assistantMsg.id;
            if (data?.message_id && data.message_id !== prevId) {
              if (state.undoSnapshots.has(prevId)) {
                const snap = state.undoSnapshots.get(prevId);
                state.undoSnapshots.delete(prevId);
                state.undoSnapshots.set(data.message_id, snap);
              }
              assistantMsg.id = data.message_id;
              const domNode = dom.messages?.querySelector(
                `[data-msg-id="${CSS.escape(prevId)}"]`,
              );
              if (domNode) domNode.dataset.msgId = data.message_id;
            }
            if (typeof data?.text === "string" && data.text) {
              assistantMsg.text = data.text;
            }
            if (typeof data?.cost_usd === "number") {
              assistantMsg.cost_usd = data.cost_usd;
            }
            if (data?.usage) assistantMsg.usage = data.usage;
            if (typeof data?.total_cost_usd === "number") {
              state.totalCostUsd = data.total_cost_usd;
            }
            if (!state.jobId && data?.session_id) {
              state.sessionId = data.session_id;
              writeStoredSessionId(state.sessionId);
            }
            setToolStatus("", false);
            refreshSingleMessage(assistantMsg.id);
          },
          onError: (data) => {
            setError(data?.detail || "Trợ lý Gemini gặp lỗi khi phản hồi.");
            assistantMsg.streaming = false;
            setToolStatus("", false);
            refreshSingleMessage(assistantMsg.id);
          },
        },
        { signal: controller.signal },
      );
    } catch (err) {
      if (err?.name === "AbortError") {
        assistantMsg.streaming = false;
        if (!assistantMsg.text) {
          assistantMsg.text = "_(Đã dừng phản hồi)_";
        }
      } else {
        assistantMsg.streaming = false;
        setError(err?.message || "Không thể kết nối Trợ lý Gemini.");
      }
      setToolStatus("", false);
      refreshSingleMessage(assistantMsg.id);
    } finally {
      assistantMsg.streaming = false;
      state.isStreaming = false;
      if (state.abortController === controller) {
        state.abortController = null;
      }
      setToolStatus("", false);
      syncComposerControls();
    }
  }

  async function onJobOpened(job) {
    const jobId = job?.job_id || null;
    if (!jobId) return;
    abortActiveStream();
    state.isStreaming = false;
    state.contextLoadToken += 1;
    const token = state.contextLoadToken;
    state.jobId = jobId;
    state.jobTitle = String(job.title || "").trim();
    state.sessionId = null;
    state.undoSnapshots.clear();
    setError("");
    setToolStatus("", false);
    syncComposerControls();

    try {
      const chatData = await getJobChat(jobId);
      if (token !== state.contextLoadToken || state.jobId !== jobId) return;
      state.messages = Array.isArray(chatData?.messages) ? chatData.messages : [];
      state.totalCostUsd = Number(chatData?.total_cost_usd) || 0;
      renderMessages();
      syncComposerControls();
    } catch {
      if (token !== state.contextLoadToken || state.jobId !== jobId) return;
      state.messages = [];
      state.totalCostUsd = 0;
      renderMessages();
      syncComposerControls();
    }
  }

  function onJobCreated(jobId, title = "") {
    if (!jobId) return;
    state.jobId = jobId;
    state.jobTitle = String(title || "").trim();
    state.sessionId = null;
    writeStoredSessionId(null);
    syncHeaderMeta();
  }

  function onJobCleared() {
    abortActiveStream();
    state.isStreaming = false;
    state.contextLoadToken += 1;
    state.jobId = null;
    state.jobTitle = "";
    state.sessionId = null;
    state.messages = [];
    state.totalCostUsd = 0;
    state.undoSnapshots.clear();
    writeStoredSessionId(null);
    setError("");
    setToolStatus("", false);
    syncComposerControls();
    renderMessages();
  }

  function getDraftSessionId() {
    return !state.jobId && state.sessionId ? state.sessionId : null;
  }

  async function init() {
    dom.drawerBtn?.addEventListener("click", () => {
      if (state.isOpen) closeDrawer();
      else openDrawer();
    });
    dom.closeBtn?.addEventListener("click", closeDrawer);
    dom.backdrop?.addEventListener("click", closeDrawer);
    dom.newBtn?.addEventListener("click", startNewConversation);
    dom.stopBtn?.addEventListener("click", abortActiveStream);

    dom.form?.addEventListener("submit", (ev) => {
      ev.preventDefault();
      sendMessage();
    });

    dom.input?.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) {
        ev.preventDefault();
        sendMessage();
      }
    });

    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && state.isOpen) {
        closeDrawer();
      }
    });

    bindStarterChips();
    syncComposerControls();

    const savedSessionId = readStoredSessionId();
    if (savedSessionId && !deps.getActiveJobId?.()) {
      const token = ++state.contextLoadToken;
      try {
        const data = await getChatSession(savedSessionId);
        if (token !== state.contextLoadToken || deps.getActiveJobId?.()) return;
        state.sessionId = data?.session_id || savedSessionId;
        state.messages = Array.isArray(data?.messages) ? data.messages : [];
        state.totalCostUsd = Number(data?.total_cost_usd) || 0;
        renderMessages();
        syncComposerControls();
      } catch {
        writeStoredSessionId(null);
      }
    }
  }

  return {
    init,
    openDrawer,
    closeDrawer,
    onJobOpened,
    onJobCreated,
    onJobCleared,
    getDraftSessionId,
    startNewConversation,
  };
}
