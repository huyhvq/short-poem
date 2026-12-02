/**
 * Recent Jobs panel ("Render gần đây") — lists recent Jobs from `GET /api/jobs`
 * with state, cost, timestamp, search/state filter, error indicators, delete, and reopen.
 */
import { filterRecentJobs } from "./core.js";

function formatCostUsd(value) {
  const num = Number(value);
  if (!Number.isFinite(num) || num <= 0) return "$0.0000";
  if (num < 0.0001) return `$${num.toFixed(6)}`;
  return `$${num.toFixed(4)}`;
}

function pad(value) {
  return String(value).padStart(2, "0");
}

function sameLocalDay(a, b) {
  return (
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate()
  );
}

function formatTimestampParts(raw) {
  const text = String(raw || "").trim();
  if (!text) return { timeText: "", dateText: "", displayTimeText: "" };
  const parsed = new Date(text);
  if (!Number.isNaN(parsed.getTime())) {
    const timeText = `${pad(parsed.getHours())}:${pad(parsed.getMinutes())}:${pad(
      parsed.getSeconds(),
    )}`;
    const dateText = `${pad(parsed.getDate())}/${pad(parsed.getMonth() + 1)}`;
    const isToday = sameLocalDay(parsed, new Date());
    // Yesterday's Job should not look like today's.
    const displayTimeText = isToday
      ? timeText
      : `${dateText} ${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
    return { timeText, dateText, displayTimeText };
  }
  const match = text.match(/(\d{2}:\d{2}:\d{2})/);
  const timeText = match ? match[1] : text;
  return { timeText, dateText: "", displayTimeText: timeText };
}

/**
 * Normalize a Job summary entry from `GET /api/jobs` for rendering and testing.
 * @param {object|null|undefined} entry
 */
export function formatRecentEntry(entry) {
  const jobId = String(entry?.job_id || "");
  const state = String(entry?.state || "unknown");
  const error = entry?.error ? String(entry.error) : "";
  const rawTitle = String(entry?.title || "").trim();
  const displayTitle = rawTitle || (error ? "(manifest lỗi)" : jobId || "(Không tiêu đề)");
  const costUsd = Number.isFinite(Number(entry?.cost_usd)) ? Number(entry.cost_usd) : 0;
  const createdAt = String(entry?.created_at || "");
  const { timeText, dateText, displayTimeText } = formatTimestampParts(createdAt);
  const isCorrupt = Boolean(error);
  const hasError = isCorrupt || state === "failed" || state === "invalid";

  return {
    jobId,
    title: rawTitle,
    author: String(entry?.author || "").trim(),
    voice: String(entry?.voice || ""),
    mixPreset: String(entry?.mix_preset || ""),
    music: String(entry?.music || ""),
    selectedMode: String(entry?.selected_mode || ""),
    createdBy:
      entry?.created_by && typeof entry.created_by === "object"
        ? {
            sub: String(entry.created_by.sub || ""),
            name: String(entry.created_by.name || ""),
            email: String(entry.created_by.email || ""),
          }
        : null,
    displayTitle,
    state,
    costUsd,
    costText: formatCostUsd(costUsd),
    createdAt,
    timeText,
    dateText,
    displayTimeText,
    error,
    isCorrupt,
    hasError,
    url: entry?.url || (jobId ? `/api/jobs/${jobId}` : ""),
  };
}

function clearContainer(container) {
  if (typeof container.replaceChildren === "function") {
    container.replaceChildren();
  } else {
    container.innerHTML = "";
  }
}

function createEl(doc, tag, attrs = {}, text = "") {
  const el = doc.createElement(tag);
  for (const [key, val] of Object.entries(attrs)) {
    if (key === "disabled") {
      el.disabled = Boolean(val);
      if (val) el.setAttribute("disabled", "");
      continue;
    }
    if (val === undefined || val === null || val === false) continue;
    if (key === "className") {
      el.className = val;
    } else if (key === "type") {
      el.type = String(val);
      el.setAttribute("type", String(val));
    } else {
      el.setAttribute(key, String(val));
    }
  }
  if (text !== "") {
    el.textContent = text;
  }
  return el;
}

/**
 * Render the "Render gần đây" panel with Job history and refresh control.
 * @param {HTMLElement|object} container
 * @param {{
 *   jobs?: Array<object>,
 *   activeJobId?: string|null,
 *   onSelectJob?: (jobId: string) => void,
 *   onRefresh?: () => void,
 * }} options
 */
export function renderRecentPanel(
  container,
  {
    jobs = [],
    activeJobId = null,
    query = "",
    stateFilter = "",
    showHeader = true,
    onSelectJob,
    onDeleteJob,
    onRefresh,
  } = {}
) {
  if (!container) return;
  const doc = container.ownerDocument || globalThis.document;
  clearContainer(container);

  if (showHeader) {
    const header = createEl(doc, "header", { className: "recent-header" });
    header.appendChild(createEl(doc, "h2", { className: "recent-heading" }, "Render gần đây"));
    const refreshBtn = createEl(
      doc,
      "button",
      {
        type: "button",
        className: "btn btn-secondary btn-sm recent-refresh-btn",
        "data-role": "recent-refresh-btn",
      },
      "Làm mới"
    );
    refreshBtn.addEventListener("click", () => {
      if (typeof onRefresh === "function") {
        onRefresh();
      }
    });
    header.appendChild(refreshBtn);
    container.appendChild(header);
  }

  const list = createEl(doc, "div", { className: "recent-list", "data-role": "recent-list" });
  const filtered = filterRecentJobs(jobs, { query, state: stateFilter });
  if (!Array.isArray(filtered) || filtered.length === 0) {
    const emptyMsg = Array.isArray(jobs) && jobs.length > 0
      ? "Không có Job khớp bộ lọc."
      : "Chưa có Job nào.";
    list.appendChild(createEl(doc, "p", { className: "recent-empty" }, emptyMsg));
    container.appendChild(list);
    return;
  }

  for (const rawEntry of filtered) {
    const entry = formatRecentEntry(rawEntry);
    const isActive = Boolean(activeJobId && entry.jobId === activeJobId);
    const isBusy = entry.state === "queued" || entry.state === "running";
    const itemClasses = ["recent-item"];
    if (isActive) itemClasses.push("is-active");
    if (entry.hasError) itemClasses.push("has-error");

    const itemRow = createEl(doc, "div", {
      role: "button",
      tabindex: "0",
      className: itemClasses.join(" "),
      "data-role": "recent-item",
      "data-job-id": entry.jobId,
      "aria-current": isActive ? "true" : undefined,
    });

    const topRow = createEl(doc, "div", { className: "recent-item-top" });
    const titleLabel = entry.author
      ? `${entry.displayTitle} — ${entry.author}`
      : entry.displayTitle;
    topRow.appendChild(createEl(doc, "span", { className: "recent-title" }, titleLabel));
    const rightGroup = createEl(doc, "span", { className: "recent-actions" });
    rightGroup.appendChild(
      createEl(
        doc,
        "span",
        { className: `recent-state state-${entry.state}`, "data-role": "recent-state" },
        entry.state
      )
    );
    if (typeof onDeleteJob === "function") {
      const delBtn = createEl(
        doc,
        "button",
        {
          type: "button",
          className: "btn btn-secondary btn-xs recent-delete-btn",
          "data-role": "recent-delete-btn",
          "data-job-id": entry.jobId,
          disabled: isBusy || !entry.jobId,
          title: isBusy ? "Không thể xoá Job đang chạy" : "Xoá Job này",
        },
        "Xoá"
      );
      delBtn.addEventListener("click", (ev) => {
        if (ev && typeof ev.stopPropagation === "function") {
          ev.stopPropagation();
        }
        if (delBtn.disabled || !entry.jobId) return;
        onDeleteJob(entry.jobId);
      });
      rightGroup.appendChild(delBtn);
    }
    topRow.appendChild(rightGroup);
    itemRow.appendChild(topRow);

    const metaRow = createEl(doc, "div", { className: "recent-item-meta" });
    const metaLeft = createEl(doc, "span", { className: "recent-meta-left" });
    metaLeft.appendChild(createEl(doc, "span", { className: "recent-job-id" }, entry.jobId));
    if (entry.displayTimeText || entry.createdAt) {
      metaLeft.appendChild(
        createEl(
          doc,
          "span",
          { className: "recent-created", title: entry.createdAt || undefined },
          entry.displayTimeText || entry.createdAt
        )
      );
    }
    const ownerLabel = entry.createdBy?.name || entry.createdBy?.email || "";
    if (ownerLabel) {
      metaLeft.appendChild(
        createEl(
          doc,
          "span",
          {
            className: "recent-owner",
            title: entry.createdBy?.email || ownerLabel,
          },
          ownerLabel
        )
      );
    }
    metaRow.appendChild(metaLeft);
    metaRow.appendChild(createEl(doc, "span", { className: "recent-cost" }, entry.costText));
    itemRow.appendChild(metaRow);

    if (entry.hasError) {
      itemRow.appendChild(
        createEl(
          doc,
          "div",
          { className: "recent-error", "data-role": "recent-error" },
          entry.error || "Job lỗi"
        )
      );
    }

    itemRow.addEventListener("click", () => {
      if (typeof onSelectJob === "function" && entry.jobId) {
        onSelectJob(entry.jobId);
      }
    });
    itemRow.addEventListener("keydown", (ev) => {
      if (!ev || (ev.key !== "Enter" && ev.key !== " ")) return;
      if (ev.target !== itemRow) return;
      if (typeof ev.preventDefault === "function") ev.preventDefault();
      if (typeof onSelectJob === "function" && entry.jobId) {
        onSelectJob(entry.jobId);
      }
    });

    list.appendChild(itemRow);
  }

  container.appendChild(list);
}
