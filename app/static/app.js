const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

let state = {
  stories: [],
  runs: [],
  settings: null,
  rangeChapters: [],
  pollTimer: null,
  eventSource: null,
  refreshDebounce: null,
  fallbackTimer: null,
  openLogRunId: null,
};

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function pad2(n) {
  return String(n ?? 0).padStart(2, "0");
}

function formatDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function showToast(msg, kind = "ok") {
  const area = document.getElementById("toast-area");
  const el = document.createElement("div");
  el.className = `toast ${kind === "err" ? "toast-err" : "toast-ok"}`;
  el.textContent = msg;
  area.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
    ...opts,
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    const trimmed = text.trim();
    data = {
      detail: trimmed.startsWith("<")
        ? `Server returned HTTP ${res.status} error page`
        : trimmed,
    };
  }
  if (!res.ok) {
    throw new Error(data?.detail || `Request failed (${res.status})`);
  }
  return data;
}

function statusPill(status) {
  const s = (status || "idle").toLowerCase();
  if (s === "ok" || s === "success") return `<span class="pill pill-ok">${esc(s)}</span>`;
  if (s === "running") return `<span class="pill pill-run">running</span>`;
  if (s === "error") return `<span class="pill pill-err">error</span>`;
  if (s === "no_new_chapters") return `<span class="pill pill-muted">up to date</span>`;
  return `<span class="pill pill-muted">${esc(s)}</span>`;
}

function formatSchedule(story) {
  if (!story.enabled) return "Disabled";
  const hhmm = `${pad2(story.schedule_hour)}:${pad2(story.schedule_minute)}`;
  if (story.schedule_type === "daily") return `Daily @ ${hhmm}`;
  if (story.schedule_type === "weekly") {
    return `Weekly (${DAYS[story.schedule_day] ?? "Sat"}) @ ${hhmm}`;
  }
  return "Manual";
}

function renderStories() {
  const container = document.getElementById("stories-list");
  if (!state.stories.length) {
    container.innerHTML =
      '<div class="empty-state">No stories tracked yet. Click <strong>+ Add Story</strong> to add a Royal Road serial.</div>';
    return;
  }

  container.innerHTML = state.stories
    .map((s) => {
      const running = s.is_running || s.last_status === "running";
      const lastCh =
        s.last_chapter_number != null
          ? `Ch ${s.last_chapter_number}`
          : s.last_chapter_index != null
          ? `Part ${s.last_chapter_index}`
          : "Not synced yet";
      const liveLatest =
        s.latest_known_chapter_number != null
          ? `Ch ${s.latest_known_chapter_number}`
          : s.latest_known_chapter_count != null
          ? `${s.latest_known_chapter_count} ch`
          : "—";
      const notesBadge = s.exclude_author_notes
        ? '<span class="pill pill-muted">Notes stripped</span>'
        : '<span class="pill pill-warn">Notes kept</span>';
      const pausedBadge = s.enabled ? "" : '<span class="pill pill-muted">Paused</span>';
      const showLatest = liveLatest !== "—" && liveLatest !== lastCh;
      const isStaleServer403 =
        !running &&
        s.last_status === "error" &&
        /HTTP Error in FFF.*403|403 Client Error: Forbidden/i.test(s.last_error || "");
      const displayStatus = running
        ? "running"
        : isStaleServer403
        ? s.last_chapter_number != null || s.last_chapter_index != null
          ? "ok"
          : "idle"
        : s.last_status;
      const displayError = isStaleServer403 ? "" : s.last_error;

      return `
        <article class="story-card">
          <div class="story-main">
            <div class="story-title-row">
              <a class="story-title" href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a>
              ${s.author ? `<span class="story-author">by ${esc(s.author)}</span>` : ""}
              ${statusPill(displayStatus)}
              ${notesBadge}
              ${pausedBadge}
            </div>
            <div class="story-meta">
              <span>Last synced: <strong>${esc(lastCh)}</strong>${s.last_chapter_title ? ` (${esc(s.last_chapter_title)})` : ""}</span>
              ${showLatest ? `<span>Latest known: <strong>${esc(liveLatest)}</strong></span>` : ""}
              <span>Last checked: <strong>${esc(formatDate(s.last_checked_at))}</strong></span>
            </div>
            ${displayError ? `<div class="story-error">${esc(displayError)}</div>` : ""}
          </div>
          <div class="story-actions">
            <button class="btn btn-primary btn-small hidden" data-action="sync" data-id="${s.id}" ${running ? "disabled" : ""}>
              ${running ? "Syncing..." : "Check / Fetch Now"}
            </button>
            <button class="btn btn-secondary btn-small hidden" data-action="range" data-id="${s.id}" ${running ? "disabled" : ""}>
              Custom Range
            </button>
            <button class="btn btn-secondary btn-small" data-action="edit" data-id="${s.id}">
              Edit
            </button>
            <button class="btn btn-danger btn-small" data-action="delete" data-id="${s.id}" ${running ? "disabled" : ""}>
              Delete
            </button>
          </div>
        </article>
      `;
    })
    .join("");
}

function renderRuns() {
  const tbody = document.getElementById("runs-tbody");
  if (!state.runs.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="empty-cell">No sync runs recorded yet.</td></tr>';
    return;
  }

  tbody.innerHTML = state.runs
    .map(
      (r) => `
      <tr>
        <td>${esc(formatDate(r.started_at))}</td>
        <td><strong>${esc(r.story_title)}</strong></td>
        <td>${esc(r.trigger)}</td>
        <td>${esc(r.chapter_range_label || "—")}</td>
        <td>${statusPill(r.status)}</td>
        <td>${r.output_filename ? `<code>${esc(r.output_filename)}</code>` : "—"}</td>
        <td><button class="btn btn-secondary btn-small" data-run-id="${r.id}">Logs</button></td>
      </tr>
    `
    )
    .join("");
}

function updatePolling() {
  const hasRunning =
    state.stories.some((s) => s.is_running || s.last_status === "running") ||
    state.runs.some((r) => r.status === "running");

  if (hasRunning && !state.pollTimer) {
    state.pollTimer = setInterval(refreshAll, 2500);
  } else if (!hasRunning && state.pollTimer) {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }
}

async function refreshHealth() {
  try {
    const health = await api("/health");
    const badge = document.getElementById("bookdrop-badge");
    if (health.output_dir_writable) {
      badge.className = "pill pill-ok";
      badge.textContent = "Bookdrop: writable";
    } else {
      badge.className = "pill pill-err";
      badge.textContent = "Bookdrop: not writable";
    }
  } catch {
    // ignore transient poll error
  }
}

async function refreshAll() {
  try {
    const [stories, runs] = await Promise.all([api("/api/stories"), api("/api/runs?limit=40")]);
    state.stories = stories;
    state.runs = runs;
    renderStories();
    renderRuns();
    updatePolling();
    refreshHealth();
  } catch (err) {
    showToast(err.message, "err");
  }
}

function toggleScheduleFields() {
  const type = document.getElementById("story-schedule-type").value;
  document.getElementById("field-schedule-day").classList.toggle("hidden", type !== "weekly");
  document.getElementById("field-schedule-time").classList.toggle("hidden", type === "manual");
}

function openStoryModal(story = null) {
  document.getElementById("story-form").reset();
  const inspectBox = document.getElementById("inspect-result");
  inspectBox.classList.add("hidden");
  inspectBox.innerHTML = "";

  if (story) {
    document.getElementById("story-modal-title").textContent = `Edit: ${story.title}`;
    document.getElementById("story-id").value = story.id;
    document.getElementById("story-url").value = story.url;
    document.getElementById("story-title").value = story.title;
    document.getElementById("story-author").value = story.author || "";
    document.getElementById("story-last-chap").value =
      story.last_chapter_number != null ? story.last_chapter_number : "";
    document.getElementById("story-min-chapters").value = story.min_new_chapters || 1;
    document.getElementById("story-schedule-type").value = story.schedule_type || "weekly";
    document.getElementById("story-schedule-day").value = String(story.schedule_day ?? 5);
    document.getElementById("story-schedule-time").value = `${pad2(story.schedule_hour)}:${pad2(
      story.schedule_minute
    )}`;
    document.getElementById("story-exclude-notes").checked = Boolean(story.exclude_author_notes);
    document.getElementById("story-enabled").checked = Boolean(story.enabled);
  } else {
    document.getElementById("story-modal-title").textContent = "Add Royal Road Story";
    document.getElementById("story-id").value = "";
    document.getElementById("story-schedule-type").value = "manual";
    document.getElementById("story-schedule-day").value = "5";
    document.getElementById("story-schedule-time").value = "06:00";
    document.getElementById("story-min-chapters").value = "1";
    document.getElementById("story-exclude-notes").checked = true;
    document.getElementById("story-enabled").checked = true;
  }
  toggleScheduleFields();
  document.getElementById("story-modal").showModal();
}

async function inspectUrl() {
  const url = document.getElementById("story-url").value.trim();
  if (!url) {
    showToast("Enter a Royal Road URL first", "err");
    return;
  }
  const btn = document.getElementById("btn-inspect-url");
  const box = document.getElementById("inspect-result");
  btn.disabled = true;
  btn.textContent = "Inspecting...";
  try {
    const info = await api("/api/stories/inspect", {
      method: "POST",
      body: JSON.stringify({ url }),
    });
    document.getElementById("story-url").value = info.url;
    if (!document.getElementById("story-title").value.trim()) {
      document.getElementById("story-title").value = info.title;
    }
    if (!document.getElementById("story-author").value.trim()) {
      document.getElementById("story-author").value = info.author || "";
    }
    box.classList.remove("hidden");
    if (info.blocked) {
      box.innerHTML = `
        <strong>${esc(info.title)}</strong>
        <div class="meta-hint">${esc(info.warning || "Could not inspect Royal Road directly.")}</div>
      `;
    } else {
      const lastPreview = info.chapters_preview?.[info.chapters_preview.length - 1];
      box.innerHTML = `
        <strong>${esc(info.title)}</strong> by ${esc(info.author || "Unknown")} ·
        ${info.chapter_count} live chapters
        ${info.latest_chapter_number != null ? ` (latest: Ch ${info.latest_chapter_number})` : ""}
        ${lastPreview ? `<div class="meta-hint">Newest: ${esc(lastPreview.title)}</div>` : ""}
      `;
    }
  } catch (err) {
    showToast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Inspect URL";
  }
}

async function saveStory(evt) {
  evt.preventDefault();
  const id = document.getElementById("story-id").value;
  const timeVal = document.getElementById("story-schedule-time").value || "06:00";
  const [hh, mm] = timeVal.split(":").map((x) => parseInt(x, 10) || 0);
  const lastChapRaw = document.getElementById("story-last-chap").value.trim();

  const payload = {
    url: document.getElementById("story-url").value.trim(),
    title: document.getElementById("story-title").value.trim() || null,
    author: document.getElementById("story-author").value.trim(),
    last_chapter_number: lastChapRaw === "" ? null : parseInt(lastChapRaw, 10),
    min_new_chapters: parseInt(document.getElementById("story-min-chapters").value, 10) || 1,
    schedule_type: document.getElementById("story-schedule-type").value,
    schedule_day: parseInt(document.getElementById("story-schedule-day").value, 10),
    schedule_hour: hh,
    schedule_minute: mm,
    exclude_author_notes: document.getElementById("story-exclude-notes").checked,
    enabled: document.getElementById("story-enabled").checked,
  };

  if (id && lastChapRaw === "") {
    payload.clear_last_chapter_number = true;
  }

  try {
    if (id) {
      await api(`/api/stories/${id}`, { method: "PUT", body: JSON.stringify(payload) });
      showToast("Story updated");
    } else {
      await api("/api/stories", { method: "POST", body: JSON.stringify(payload) });
      showToast("Story added");
    }
    document.getElementById("story-modal").close();
    await refreshAll();
  } catch (err) {
    showToast(err.message, "err");
  }
}

function openRangeModal(story) {
  document.getElementById("range-form").reset();
  document.getElementById("range-story-id").value = story.id;
  document.getElementById("range-modal-title").textContent = `Custom Range: ${story.title}`;
  document.getElementById("range-chapter-count").textContent = "";
  document.getElementById("range-chapters-box").classList.add("hidden");
  document.getElementById("range-chapters-list").innerHTML = "";
  state.rangeChapters = [];

  if (story.last_chapter_number != null) {
    document.getElementById("range-start").value = story.last_chapter_number + 1;
    document.getElementById("range-end").value =
      story.latest_known_chapter_number || story.last_chapter_number + 1;
  }
  document.getElementById("range-modal").showModal();
}

function renderRangeChapters(filterText = "") {
  const list = document.getElementById("range-chapters-list");
  const mode = document.getElementById("range-mode").value;
  const q = filterText.trim().toLowerCase();
  const rows = state.rangeChapters.filter(
    (c) => !q || c.title.toLowerCase().includes(q) || String(c.chapter_number ?? "").includes(q)
  );
  list.innerHTML = rows
    .map((c) => {
      const val = mode === "toc_index" ? c.index : c.chapter_number ?? c.index;
      return `
        <div class="chapter-row" data-val="${val}">
          <span>${esc(c.title)}</span>
          <span class="meta-hint">#${c.index}${c.chapter_number != null ? ` · Ch ${c.chapter_number}` : ""}</span>
        </div>
      `;
    })
    .join("");
}

async function loadRangeChapters() {
  const id = document.getElementById("range-story-id").value;
  const btn = document.getElementById("btn-load-chapters");
  btn.disabled = true;
  btn.textContent = "Loading...";
  try {
    const data = await api(`/api/stories/${id}/chapters`);
    state.rangeChapters = data.chapters || [];
    document.getElementById("range-chapter-count").textContent = `${data.chapter_count} live chapters`;
    document.getElementById("range-chapters-box").classList.remove("hidden");
    renderRangeChapters();
  } catch (err) {
    showToast(err.message, "err");
  } finally {
    btn.disabled = false;
    btn.textContent = "Load Live Chapters";
  }
}

async function submitCustomRange(evt) {
  evt.preventDefault();
  const id = document.getElementById("range-story-id").value;
  const payload = {
    mode: document.getElementById("range-mode").value,
    start: parseInt(document.getElementById("range-start").value, 10),
    end: parseInt(document.getElementById("range-end").value, 10),
    update_tracker: document.getElementById("range-update-tracker").checked,
  };
  try {
    await api(`/api/stories/${id}/custom-range`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
    document.getElementById("range-modal").close();
    showToast("Custom range fetch started");
    await refreshAll();
  } catch (err) {
    showToast(err.message, "err");
  }
}

async function loadRunLogsIntoModal(runId) {
  const run = await api(`/api/runs/${runId}`);
  document.getElementById("logs-modal-title").textContent = `Logs: ${run.story_title}`;
  document.getElementById("logs-meta").textContent = `${run.trigger} · ${run.status} · ${
    run.chapter_range_label || "—"
  } · Started ${formatDate(run.started_at)}`;
  document.getElementById("logs-content").textContent =
    run.log_output || run.error_message || "(No log output)";
}

async function openLogsModal(runId) {
  try {
    state.openLogRunId = runId;
    await loadRunLogsIntoModal(runId);
    document.getElementById("logs-modal").showModal();
  } catch (err) {
    state.openLogRunId = null;
    showToast(err.message, "err");
  }
}

function scheduleRefresh() {
  if (state.refreshDebounce) return;
  state.refreshDebounce = setTimeout(() => {
    state.refreshDebounce = null;
    refreshAll();
  }, 150);
}

function connectLiveEvents() {
  if (typeof EventSource === "undefined") return;
  const badge = document.getElementById("live-badge");
  const es = new EventSource("/api/events");
  state.eventSource = es;

  es.addEventListener("open", () => {
    if (badge) {
      badge.className = "pill pill-ok";
      badge.textContent = "Live";
    }
    if (state.fallbackTimer) {
      clearInterval(state.fallbackTimer);
      state.fallbackTimer = null;
    }
  });

  es.addEventListener("update", async (evt) => {
    scheduleRefresh();
    try {
      const payload = evt.data ? JSON.parse(evt.data) : {};
      const logsModal = document.getElementById("logs-modal");
      if (
        logsModal?.open &&
        state.openLogRunId != null &&
        payload.run_id === state.openLogRunId
      ) {
        await loadRunLogsIntoModal(state.openLogRunId);
      }
    } catch {
      // ignore malformed SSE payload
    }
  });

  es.addEventListener("error", () => {
    if (badge) {
      badge.className = "pill pill-warn";
      badge.textContent = "Live: reconnecting";
    }
    if (!state.fallbackTimer) {
      state.fallbackTimer = setInterval(() => {
        if (!document.hidden) refreshAll();
      }, 15000);
    }
  });
}

async function openSettingsModal() {
  try {
    const s = await api("/api/settings");
    state.settings = s;
    document.getElementById("settings-delay").value = s.slow_down_sleep_time || "2";
    document.getElementById("settings-css").value = s.custom_css || "";
    document.getElementById("settings-extra-ini").value = s.extra_personal_ini || "";
    document.getElementById("settings-grimmory-url").value = s.grimmory_url || "";
    document.getElementById("settings-grimmory-shelf").value = s.grimmory_shelf_name || "Kobo";
    document.getElementById("settings-grimmory-user").value = s.grimmory_username || "";
    const passInput = document.getElementById("settings-grimmory-pass");
    passInput.value = "";
    passInput.placeholder = s.grimmory_password_set
      ? "Saved (leave blank to keep)"
      : "Password";
    document.getElementById("grimmory-test-status").textContent = "";
    document.getElementById("settings-ini-preview").textContent = s.personal_ini_preview || "";
    document.getElementById("settings-output-status").innerHTML = s.output_dir_writable
      ? `<code>${esc(s.output_dir)}</code> <span class="pill pill-ok">writable</span>`
      : `<code>${esc(s.output_dir)}</code> <span class="pill pill-err">not writable</span>`;

    const files = s.bookdrop_epubs || [];
    document.getElementById("bookdrop-count").textContent = String(files.length);
    document.getElementById("bookdrop-files-list").innerHTML = files.length
      ? files.map((f) => `<li><code>${esc(f.name)}</code> (${f.size_kb} KB)</li>`).join("")
      : "<li>No EPUB files found yet.</li>";

    document.getElementById("settings-modal").showModal();
  } catch (err) {
    showToast(err.message, "err");
  }
}

async function saveSettings(evt) {
  evt.preventDefault();
  try {
    const updated = await api("/api/settings", {
      method: "PUT",
      body: JSON.stringify({
        slow_down_sleep_time: document.getElementById("settings-delay").value,
        custom_css: document.getElementById("settings-css").value,
        extra_personal_ini: document.getElementById("settings-extra-ini").value,
        grimmory_url: document.getElementById("settings-grimmory-url").value.trim(),
        grimmory_shelf_name: document.getElementById("settings-grimmory-shelf").value.trim() || "Kobo",
        grimmory_username: document.getElementById("settings-grimmory-user").value.trim(),
        grimmory_password: document.getElementById("settings-grimmory-pass").value,
      }),
    });
    state.settings = updated;
    document.getElementById("settings-ini-preview").textContent = updated.personal_ini_preview || "";
    showToast("Settings saved");
    document.getElementById("settings-modal").close();
  } catch (err) {
    showToast(err.message, "err");
  }
}

async function testGrimmory() {
  const btn = document.getElementById("btn-test-grimmory");
  const st = document.getElementById("grimmory-test-status");
  btn.disabled = true;
  st.textContent = "Testing connection...";
  try {
    const res = await api("/api/settings/test-grimmory", {
      method: "POST",
      body: JSON.stringify({
        grimmory_url: document.getElementById("settings-grimmory-url").value.trim(),
        grimmory_shelf_name: document.getElementById("settings-grimmory-shelf").value.trim() || "Kobo",
        grimmory_username: document.getElementById("settings-grimmory-user").value.trim(),
        grimmory_password: document.getElementById("settings-grimmory-pass").value || null,
      }),
    });
    st.textContent = res.shelf_found
      ? `Connected · Found shelf "${res.shelf_name}" (id ${res.shelf_id})`
      : `Connected, but shelf "${res.shelf_name}" not found (available: ${
          (res.available_shelves || []).join(", ") || "none"
        })`;
  } catch (err) {
    st.textContent = `Error: ${err.message}`;
  } finally {
    btn.disabled = false;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  refreshAll();
  connectLiveEvents();

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) {
      refreshAll();
    }
  });

  document.getElementById("logs-modal").addEventListener("close", () => {
    state.openLogRunId = null;
  });

  document.getElementById("btn-add-story").addEventListener("click", () => openStoryModal(null));
  document.getElementById("btn-extension").addEventListener("click", () => {
    const urlInput = document.getElementById("ext-server-url-copy");
    if (urlInput) {
      urlInput.value = window.location.origin;
    }
    document.getElementById("extension-modal").showModal();
  });

  document.getElementById("btn-copy-server-url").addEventListener("click", async () => {
    const urlInput = document.getElementById("ext-server-url-copy");
    const val = urlInput?.value || window.location.origin;
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(val);
      } else if (urlInput) {
        urlInput.focus();
        urlInput.select();
        document.execCommand("copy");
      }
      showToast("Server URL copied");
    } catch {
      if (urlInput) {
        urlInput.focus();
        urlInput.select();
      }
      showToast("Select and copy the URL manually", "err");
    }
  });
  document.getElementById("btn-settings").addEventListener("click", openSettingsModal);
  document.getElementById("btn-refresh-runs").addEventListener("click", refreshAll);
  document.getElementById("btn-inspect-url").addEventListener("click", inspectUrl);
  document.getElementById("story-schedule-type").addEventListener("change", toggleScheduleFields);
  document.getElementById("story-form").addEventListener("submit", saveStory);
  document.getElementById("range-form").addEventListener("submit", submitCustomRange);
  document.getElementById("settings-form").addEventListener("submit", saveSettings);
  document.getElementById("btn-test-grimmory").addEventListener("click", testGrimmory);
  document.getElementById("btn-load-chapters").addEventListener("click", loadRangeChapters);

  document.getElementById("range-chapter-filter").addEventListener("input", (e) => {
    renderRangeChapters(e.target.value);
  });

  document.getElementById("range-mode").addEventListener("change", () => {
    renderRangeChapters(document.getElementById("range-chapter-filter").value);
  });

  document.getElementById("range-chapters-list").addEventListener("click", (e) => {
    const row = e.target.closest(".chapter-row");
    if (!row) return;
    const val = parseInt(row.dataset.val, 10);
    const startEl = document.getElementById("range-start");
    const endEl = document.getElementById("range-end");
    if (!startEl.value || parseInt(startEl.value, 10) > val) {
      startEl.value = val;
      if (!endEl.value || parseInt(endEl.value, 10) < val) endEl.value = val;
    } else {
      endEl.value = val;
    }
  });

  document.getElementById("btn-reset-css").addEventListener("click", () => {
    if (state.settings?.default_css) {
      document.getElementById("settings-css").value = state.settings.default_css;
    }
  });

  document.getElementById("btn-sync-all").addEventListener("click", async () => {
    try {
      await api("/api/sync-all", { method: "POST" });
      showToast("Started sync for all enabled stories");
      await refreshAll();
    } catch (err) {
      showToast(err.message, "err");
    }
  });

  document.getElementById("stories-list").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-action]");
    if (!btn) return;
    const id = parseInt(btn.dataset.id, 10);
    const story = state.stories.find((s) => s.id === id);
    if (!story) return;

    const action = btn.dataset.action;
    if (action === "edit") {
      openStoryModal(story);
    } else if (action === "range") {
      openRangeModal(story);
    } else if (action === "sync") {
      try {
        await api(`/api/stories/${id}/sync`, { method: "POST" });
        showToast(`Checking ${story.title}...`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, "err");
      }
    } else if (action === "delete") {
      if (!confirm(`Remove "${story.title}" from tracking? (Existing EPUBs in Bookdrop are kept.)`)) {
        return;
      }
      try {
        await api(`/api/stories/${id}`, { method: "DELETE" });
        showToast(`Deleted ${story.title}`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, "err");
      }
    }
  });

  document.getElementById("runs-tbody").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-run-id]");
    if (!btn) return;
    openLogsModal(parseInt(btn.dataset.runId, 10));
  });

  document.querySelectorAll("[data-close]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.getElementById(btn.dataset.close).close();
    });
  });
});
