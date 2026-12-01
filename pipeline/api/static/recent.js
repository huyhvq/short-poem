/**
 * Recent Jobs panel ("Render gần đây") — lists recent Jobs from `GET /api/jobs`
 * with state, cost, timestamp, error indicators, and click-to-reopen.
 */

function formatCostUsd(value) {
  const num = Number(value);
  if (!Number.isFinite(num) || num <= 0) return "$0.0000";
  if (num < 0.0001) return `$${num.toFixed(6)}`;
  return `$${num.toFixed(4)}`;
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
  const isCorrupt = Boolean(error);
  const hasError = isCorrupt || state === "failed" || state === "invalid";

  return {
    jobId,
    title: rawTitle,
    displayTitle,
    state,
    costUsd,
    costText: formatCostUsd(costUsd),
    createdAt,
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
  { jobs = [], activeJobId = null, onSelectJob, onRefresh } = {}
) {
  if (!container) return;
  const doc = container.ownerDocument || globalThis.document;
  clearContainer(container);

  const header = createEl(doc, "header", { className: "recent-header" });
  header.appendChild(createEl(doc, "h2", { className: "recent-heading" }, "Render gần đây"));
  const refreshBtn = createEl(
    doc,
    "button",
    {
      type: "button",
      className: "btn btn-secondary recent-refresh-btn",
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

  const list = createEl(doc, "div", { className: "recent-list", "data-role": "recent-list" });
  if (!Array.isArray(jobs) || jobs.length === 0) {
    list.appendChild(createEl(doc, "p", { className: "recent-empty" }, "Chưa có Job nào."));
    container.appendChild(list);
    return;
  }

  for (const rawEntry of jobs) {
    const entry = formatRecentEntry(rawEntry);
    const isActive = Boolean(activeJobId && entry.jobId === activeJobId);
    const itemClasses = ["recent-item"];
    if (isActive) itemClasses.push("is-active");
    if (entry.hasError) itemClasses.push("has-error");

    const itemBtn = createEl(doc, "button", {
      type: "button",
      className: itemClasses.join(" "),
      "data-role": "recent-item",
      "data-job-id": entry.jobId,
      "aria-current": isActive ? "true" : undefined,
    });

    const topRow = createEl(doc, "div", { className: "recent-item-top" });
    topRow.appendChild(createEl(doc, "span", { className: "recent-title" }, entry.displayTitle));
    topRow.appendChild(
      createEl(
        doc,
        "span",
        { className: `recent-state state-${entry.state}`, "data-role": "recent-state" },
        entry.state
      )
    );
    itemBtn.appendChild(topRow);

    const metaRow = createEl(doc, "div", { className: "recent-item-meta" });
    metaRow.appendChild(createEl(doc, "span", { className: "recent-job-id" }, entry.jobId));
    metaRow.appendChild(createEl(doc, "span", { className: "recent-cost" }, entry.costText));
    if (entry.createdAt) {
      metaRow.appendChild(createEl(doc, "span", { className: "recent-created" }, entry.createdAt));
    }
    itemBtn.appendChild(metaRow);

    if (entry.hasError) {
      itemBtn.appendChild(
        createEl(
          doc,
          "div",
          { className: "recent-error", "data-role": "recent-error" },
          entry.error || "Job lỗi"
        )
      );
    }

    itemBtn.addEventListener("click", () => {
      if (typeof onSelectJob === "function" && entry.jobId) {
        onSelectJob(entry.jobId);
      }
    });

    list.appendChild(itemBtn);
  }

  container.appendChild(list);
}
