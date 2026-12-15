const ext = globalThis.browser ?? globalThis.chrome;

let appState = {
  serverUrl: "http://127.0.0.1:8085",
  apiToken: "",
  excludeNotes: true,
  bgEnabled: false,
  bgIntervalMinutes: 360,
  queue: [],
  pageInfo: null,
  trackedStory: null,
  tabId: null,
};

function setBanner(msg, kind = "info") {
  const el = document.getElementById("status-banner");
  if (!msg) {
    el.classList.add("hidden");
    el.textContent = "";
    return;
  }
  el.textContent = msg;
  el.className = "banner";
  if (kind === "ok") el.classList.add("banner-ok");
  if (kind === "err") el.classList.add("banner-err");
}

function parseChapterNumber(title) {
  const s = String(title || "").trim();
  for (const re of [
    /\bchapter\s*#?\s*(\d+)\b/i,
    /\bch\.?\s*#?\s*(\d+)\b/i,
    /\bep\.?\s*#?\s*(\d+)\b/i,
    /(?:^|\s)#(\d+)\b/,
  ]) {
    const m = s.match(re);
    if (m) return parseInt(m[1], 10);
  }
  if (/^\s*(?:book|volume|vol\.?|arc|part)\s+\d+\b/i.test(s)) return null;
  const lead = s.match(/^\s*(\d+)\s*(?:[:.\-–—]|\s|$)/);
  return lead ? parseInt(lead[1], 10) : null;
}

async function loadDefaultConfig() {
  try {
    const res = await fetch(ext.runtime.getURL("config.json"));
    if (res.ok) return await res.json();
  } catch {
    // ignore missing config.json
  }
  return { defaultServerUrl: "http://127.0.0.1:8085", requiresToken: false };
}

async function storageGet(keys) {
  return new Promise((resolve) => ext.storage.local.get(keys, resolve));
}

async function storageSet(data) {
  return new Promise((resolve) => ext.storage.local.set(data, resolve));
}

async function apiRequest(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (appState.apiToken) headers["X-API-Key"] = appState.apiToken;
  const base = appState.serverUrl.replace(/\/+$/, "");
  const res = await fetch(`${base}${path}`, { ...opts, headers });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    const trimmed = text.trim();
    data = {
      detail: trimmed.startsWith("<")
        ? `Server returned HTTP ${res.status} error`
        : trimmed,
    };
  }
  if (!res.ok) throw new Error(data?.detail || `HTTP ${res.status}`);
  return data;
}

function renderQueue() {
  const card = document.getElementById("queue-card");
  const list = document.getElementById("queue-list");
  const title = document.getElementById("queue-title");

  if (!appState.queue.length) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");
  title.textContent = `Batch Queue (${appState.queue.length})`;
  list.innerHTML = appState.queue
    .map((c, idx) => `<div>${idx + 1}. ${c.title.replace(/</g, "&lt;")}</div>`)
    .join("");
}

function resolveNewChapters(chapters, trackedStory) {
  if (!chapters || !chapters.length) return [];
  if (!trackedStory) return chapters;

  const lastId = trackedStory.last_chapter_id;
  if (lastId) {
    const pos = chapters.findIndex((c) => c.chapterId === String(lastId));
    if (pos >= 0) return chapters.slice(pos + 1);
  }
  if (trackedStory.last_chapter_number != null) {
    const target = Number(trackedStory.last_chapter_number);
    const pos = chapters.findIndex((c) => {
      const n = parseChapterNumber(c.title);
      return n !== null && n > target;
    });
    if (pos >= 0) return chapters.slice(pos);
    if (chapters.some((c) => parseChapterNumber(c.title) !== null)) return [];
  }
  return chapters;
}

async function sendIngestBatch(storyUrl, title, author, chapters) {
  const res = await apiRequest("/api/ingest/chapters", {
    method: "POST",
    body: JSON.stringify({
      story_url: storyUrl,
      title,
      author,
      exclude_author_notes: appState.excludeNotes,
      update_tracker: true,
      chapters: chapters.map((c) => ({
        url: c.url,
        chapter_id: c.chapterId,
        title: c.title,
        chapter_number: parseChapterNumber(c.title),
        html: c.html,
        hidden_classes: c.hiddenClasses || [],
      })),
    }),
  });
  return res;
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function fetchChaptersFromTab(chaptersList) {
  const fetched = [];
  for (let i = 0; i < chaptersList.length; i++) {
    const item = chaptersList[i];
    setBanner(`Fetching chapter ${i + 1} of ${chaptersList.length}: ${item.title}...`);
    const resp = await new Promise((resolve) =>
      ext.tabs.sendMessage(
        appState.tabId,
        { type: "FETCH_CHAPTER_FROM_TAB", url: item.url, fictionId: appState.pageInfo.fictionId },
        resolve
      )
    );
    if (!resp || !resp.ok) {
      throw new Error(resp?.error || `Failed to fetch ${item.title}`);
    }
    fetched.push(resp.chapter);
    if (i < chaptersList.length - 1) await sleep(600);
  }
  return fetched;
}

async function refreshTrackedStory() {
  if (!appState.pageInfo?.fictionId) return;
  try {
    const info = await apiRequest(`/api/stories/by-fiction/${appState.pageInfo.fictionId}`);
    appState.trackedStory = info.tracked ? info.story : null;
    const pill = document.getElementById("tracker-info");
    if (appState.trackedStory) {
      const ch =
        appState.trackedStory.last_chapter_number != null
          ? `Ch ${appState.trackedStory.last_chapter_number}`
          : "Tracked";
      pill.textContent = `Last synced: ${ch}`;
    } else {
      pill.textContent = "Not yet tracked (will auto-add on send)";
    }
  } catch (err) {
    document.getElementById("tracker-info").textContent = `Server unreachable (${err.message})`;
  }
}

function renderBgStatus(bgLastRun) {
  const el = document.getElementById("cfg-bg-status");
  if (!bgLastRun) {
    el.textContent = "No background check run yet.";
    return;
  }
  const when = new Date(bgLastRun.timestamp).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  const parts = [`Checked ${bgLastRun.checked} @ ${when}`];
  if (bgLastRun.exported?.length) parts.push(`Exported: ${bgLastRun.exported.join(", ")}`);
  if (bgLastRun.needsVisit?.length) parts.push(`Needs visit: ${bgLastRun.needsVisit.join(", ")}`);
  if (bgLastRun.errors?.length) parts.push(`Errors: ${bgLastRun.errors.join("; ")}`);
  el.textContent = parts.join(" · ");
}

async function initPopup() {
  const defaults = await loadDefaultConfig();
  const saved = await storageGet([
    "serverUrl",
    "apiToken",
    "excludeNotes",
    "bgEnabled",
    "bgIntervalMinutes",
    "bgLastRun",
    "queue",
  ]);
  appState.serverUrl = saved.serverUrl || defaults.defaultServerUrl || "http://127.0.0.1:8085";
  appState.apiToken = saved.apiToken || "";
  appState.excludeNotes = saved.excludeNotes !== undefined ? Boolean(saved.excludeNotes) : true;
  appState.bgEnabled = Boolean(saved.bgEnabled);
  appState.bgIntervalMinutes = Number(saved.bgIntervalMinutes) || 360;
  appState.queue = Array.isArray(saved.queue) ? saved.queue : [];

  document.getElementById("cfg-server-url").value = appState.serverUrl;
  document.getElementById("cfg-api-token").value = appState.apiToken;
  document.getElementById("cfg-exclude-notes").checked = appState.excludeNotes;
  document.getElementById("cfg-bg-enabled").checked = appState.bgEnabled;
  document.getElementById("cfg-bg-interval").value = String(appState.bgIntervalMinutes);
  renderBgStatus(saved.bgLastRun);
  renderQueue();

  const tabs = await new Promise((resolve) =>
    ext.tabs.query({ active: true, currentWindow: true }, resolve)
  );
  const activeTab = tabs?.[0];
  if (!activeTab?.id) {
    document.getElementById("unsupported-view").classList.remove("hidden");
    return;
  }
  appState.tabId = activeTab.id;

  const pageInfo = await new Promise((resolve) =>
    ext.tabs.sendMessage(activeTab.id, { type: "GET_PAGE_INFO" }, (res) => {
      if (ext.runtime.lastError) resolve(null);
      else resolve(res);
    })
  );

  if (!pageInfo || pageInfo.pageType === "unsupported") {
    document.getElementById("unsupported-view").classList.remove("hidden");
    if (pageInfo?.reason) setBanner(pageInfo.reason, "err");
    return;
  }

  appState.pageInfo = pageInfo;
  document.getElementById("story-card").classList.remove("hidden");
  document.getElementById("story-title").textContent = pageInfo.storyTitle;
  document.getElementById("story-meta").textContent = pageInfo.author
    ? `by ${pageInfo.author} · Fiction #${pageInfo.fictionId}`
    : `Fiction #${pageInfo.fictionId}`;

  await refreshTrackedStory();

  if (pageInfo.pageType === "chapter") {
    document.getElementById("chapter-actions").classList.remove("hidden");
    document.getElementById("chapter-title").textContent = pageInfo.chapter.title;
  } else if (pageInfo.pageType === "fiction") {
    document.getElementById("fiction-actions").classList.remove("hidden");
    const newChaps = resolveNewChapters(pageInfo.chapters, appState.trackedStory);
    const summaryEl = document.getElementById("new-chapters-summary");
    const sendNewBtn = document.getElementById("btn-send-new");

    if (newChaps.length === 0) {
      summaryEl.textContent = `Up to date (${pageInfo.chapters.length} live chapters).`;
      sendNewBtn.disabled = true;
      sendNewBtn.textContent = "No New Chapters";
    } else {
      summaryEl.textContent = `${newChaps.length} new chapter(s) ready (${newChaps[0].title} -> ${
        newChaps[newChaps.length - 1].title
      })`;
      sendNewBtn.textContent = `Send ${newChaps.length} New Chapter(s) (1 EPUB)`;
    }
    document.getElementById("range-from").value = String(
      Math.max(1, pageInfo.chapters.length - Math.max(0, newChaps.length - 1))
    );
    document.getElementById("range-to").value = String(pageInfo.chapters.length);
  }
}

document.addEventListener("DOMContentLoaded", () => {
  initPopup();

  document.getElementById("btn-toggle-settings").addEventListener("click", () => {
    document.getElementById("settings-panel").classList.toggle("hidden");
  });

  document.getElementById("btn-save-cfg").addEventListener("click", async () => {
    appState.serverUrl = document.getElementById("cfg-server-url").value.trim();
    appState.apiToken = document.getElementById("cfg-api-token").value.trim();
    appState.excludeNotes = document.getElementById("cfg-exclude-notes").checked;
    appState.bgEnabled = document.getElementById("cfg-bg-enabled").checked;
    appState.bgIntervalMinutes = parseInt(document.getElementById("cfg-bg-interval").value, 10) || 360;
    await storageSet({
      serverUrl: appState.serverUrl,
      apiToken: appState.apiToken,
      excludeNotes: appState.excludeNotes,
      bgEnabled: appState.bgEnabled,
      bgIntervalMinutes: appState.bgIntervalMinutes,
    });
    document.getElementById("cfg-status").textContent = appState.bgEnabled
      ? `Saved (auto-check every ${appState.bgIntervalMinutes / 60}h while browser is open).`
      : "Saved.";
    await refreshTrackedStory();
  });

  document.getElementById("btn-run-bg-now").addEventListener("click", async () => {
    const btn = document.getElementById("btn-run-bg-now");
    const st = document.getElementById("cfg-bg-status");
    btn.disabled = true;
    st.textContent = "Checking enabled stories in background...";
    try {
      const summary = await new Promise((resolve) =>
        ext.runtime.sendMessage({ type: "RUN_BG_CHECK_NOW" }, resolve)
      );
      if (summary?.skipped) {
        st.textContent = summary.reason;
      } else {
        renderBgStatus(summary);
      }
      await refreshTrackedStory();
    } catch (err) {
      st.textContent = `Error: ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("btn-test-conn").addEventListener("click", async () => {
    appState.serverUrl = document.getElementById("cfg-server-url").value.trim();
    appState.apiToken = document.getElementById("cfg-api-token").value.trim();
    const st = document.getElementById("cfg-status");
    try {
      const h = await apiRequest("/health");
      st.textContent = h.output_dir_writable
        ? "Connected (Bookdrop writable)"
        : "Connected (Bookdrop NOT writable)";
    } catch (err) {
      st.textContent = `Failed: ${err.message}`;
    }
  });

  document.getElementById("btn-send-chapter").addEventListener("click", async () => {
    const btn = document.getElementById("btn-send-chapter");
    btn.disabled = true;
    setBanner("Building EPUB and dropping into Bookdrop...");
    try {
      const p = appState.pageInfo;
      const res = await sendIngestBatch(p.storyUrl, p.storyTitle, p.author, [p.chapter]);
      setBanner(`Exported: ${res.output_filename}`, "ok");
      await refreshTrackedStory();
    } catch (err) {
      setBanner(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("btn-queue-chapter").addEventListener("click", async () => {
    const p = appState.pageInfo;
    if (appState.queue.length && appState.queue[0].fictionId !== p.fictionId) {
      setBanner("Queue holds another story. Send or clear it first.", "err");
      return;
    }
    if (!appState.queue.some((c) => c.url === p.chapter.url)) {
      appState.queue.push({
        fictionId: p.fictionId,
        storyUrl: p.storyUrl,
        storyTitle: p.storyTitle,
        author: p.author,
        ...p.chapter,
      });
      await storageSet({ queue: appState.queue });
      renderQueue();
      setBanner(`Queued: ${p.chapter.title}`, "ok");
    } else {
      setBanner("Chapter is already in the queue.");
    }
  });

  document.getElementById("btn-clear-queue").addEventListener("click", async () => {
    appState.queue = [];
    await storageSet({ queue: [] });
    renderQueue();
  });

  document.getElementById("btn-send-queue").addEventListener("click", async () => {
    if (!appState.queue.length) return;
    const btn = document.getElementById("btn-send-queue");
    btn.disabled = true;
    setBanner(`Sending ${appState.queue.length} queued chapter(s)...`);
    try {
      const first = appState.queue[0];
      const res = await sendIngestBatch(first.storyUrl, first.storyTitle, first.author, appState.queue);
      appState.queue = [];
      await storageSet({ queue: [] });
      renderQueue();
      setBanner(`Exported: ${res.output_filename}`, "ok");
      await refreshTrackedStory();
    } catch (err) {
      setBanner(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("btn-send-new").addEventListener("click", async () => {
    const p = appState.pageInfo;
    const newChaps = resolveNewChapters(p.chapters, appState.trackedStory);
    if (!newChaps.length) return;
    const btn = document.getElementById("btn-send-new");
    btn.disabled = true;
    try {
      const fetched = await fetchChaptersFromTab(newChaps);
      setBanner("Building EPUB and dropping into Bookdrop...");
      const res = await sendIngestBatch(p.storyUrl, p.storyTitle, p.author, fetched);
      setBanner(`Exported: ${res.output_filename}`, "ok");
      await refreshTrackedStory();
    } catch (err) {
      setBanner(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("btn-send-range").addEventListener("click", async () => {
    const p = appState.pageInfo;
    const fromIdx = parseInt(document.getElementById("range-from").value, 10);
    const toIdx = parseInt(document.getElementById("range-to").value, 10);
    if (!fromIdx || !toIdx || fromIdx > toIdx || fromIdx < 1 || toIdx > p.chapters.length) {
      setBanner(`Enter a valid TOC range between 1 and ${p.chapters.length}`, "err");
      return;
    }
    const slice = p.chapters.slice(fromIdx - 1, toIdx);
    const btn = document.getElementById("btn-send-range");
    btn.disabled = true;
    try {
      const fetched = await fetchChaptersFromTab(slice);
      setBanner("Building EPUB and dropping into Bookdrop...");
      const res = await sendIngestBatch(p.storyUrl, p.storyTitle, p.author, fetched);
      setBanner(`Exported: ${res.output_filename}`, "ok");
      await refreshTrackedStory();
    } catch (err) {
      setBanner(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });
});
