const ext = globalThis.browser ?? globalThis.chrome;

let appState = {
  serverUrl: "",
  apiToken: "",
  excludeNotes: true,
  checkOnVisit: true,
  bgEnabled: false,
  bgIntervalMinutes: 360,
  queue: [],
  stories: [],
  pageInfo: null,
  trackedStory: null,
  tabId: null,
};

function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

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
  if (kind === "warn") el.classList.add("banner-warn");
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
  return { defaultServerUrl: "", requiresToken: false };
}

function storageGet(keys) {
  return new Promise((resolve) => ext.storage.local.get(keys, resolve));
}

function storageSet(data) {
  return new Promise((resolve) => ext.storage.local.set(data, resolve));
}

async function apiRequest(path, opts = {}) {
  if (!appState.serverUrl) {
    throw new Error("Configure your Royal Roader Server URL in ⚙ Settings first.");
  }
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
    .map((c, idx) => `<div>${idx + 1}. ${esc(c.title)}</div>`)
    .join("");
}

function renderBgStatus(bgLastRun) {
  const el = document.getElementById("cfg-bg-status");
  if (!bgLastRun || !bgLastRun.timestamp) {
    el.textContent = "Ready — click Check All to scan stories from any tab.";
    return;
  }
  const when = new Date(bgLastRun.timestamp).toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  });
  const parts = [`Last check ${when} (${bgLastRun.checked})`];
  if (bgLastRun.exported?.length) parts.push(`Exported: ${bgLastRun.exported.join(", ")}`);
  if (bgLastRun.needsVisit?.length) parts.push(`Needs visit: ${bgLastRun.needsVisit.join(", ")}`);
  if (bgLastRun.errors?.length) parts.push(`Errors: ${bgLastRun.errors.join("; ")}`);
  el.textContent = parts.join(" · ");
}

function renderTrackedStories() {
  const card = document.getElementById("tracked-card");
  const list = document.getElementById("tracked-list");
  if (!appState.serverUrl) {
    card.classList.add("hidden");
    return;
  }
  card.classList.remove("hidden");

  if (!appState.stories.length) {
    list.innerHTML = '<div class="muted">No tracked stories yet. Add one in Royal Roader or send a chapter.</div>';
    return;
  }

  list.innerHTML = appState.stories
    .map((s) => {
      const chLabel =
        s.last_chapter_number != null
          ? `Ch ${s.last_chapter_number}`
          : s.last_chapter_index != null
          ? `Part ${s.last_chapter_index}`
          : "Not synced";
      const subParts = [chLabel];
      if (!s.enabled) subParts.push("disabled");
      return `
        <div class="tracked-row">
          <div class="tracked-info">
            <div class="tracked-name" title="${esc(s.title)}">${esc(s.title)}</div>
            <div class="tracked-sub">${esc(subParts.join(" · "))}</div>
          </div>
          <div class="tracked-btns">
            <button class="btn btn-secondary btn-sm" data-check-story="${s.id}" type="button">Check</button>
            <button class="btn btn-secondary btn-sm" data-open-url="${esc(s.url)}" title="Open on Royal Road" type="button">↗</button>
          </div>
        </div>
      `;
    })
    .join("");
}

async function refreshStories() {
  if (!appState.serverUrl) {
    appState.stories = [];
    renderTrackedStories();
    return;
  }
  try {
    const stories = await apiRequest("/api/stories");
    appState.stories = Array.isArray(stories) ? stories : [];
    renderTrackedStories();
  } catch (err) {
    const card = document.getElementById("tracked-card");
    const list = document.getElementById("tracked-list");
    card.classList.remove("hidden");
    list.innerHTML = `<div class="muted">Server unreachable: ${esc(err.message)}</div>`;
  }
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
  return apiRequest("/api/ingest/chapters", {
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

async function refreshTrackedStoryForCurrentTab() {
  if (!appState.pageInfo?.fictionId || !appState.serverUrl) return;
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

async function updateCurrentTabFictionSummary() {
  const p = appState.pageInfo;
  if (!p || p.pageType !== "fiction") return;
  const newChaps = resolveNewChapters(p.chapters, appState.trackedStory);
  const summaryEl = document.getElementById("new-chapters-summary");
  const sendNewBtn = document.getElementById("btn-send-new");

  if (newChaps.length === 0) {
    summaryEl.textContent = `Up to date (${p.chapters.length} live chapters).`;
    sendNewBtn.disabled = true;
    sendNewBtn.textContent = "No New Chapters";
  } else {
    summaryEl.textContent = `${newChaps.length} new chapter(s) ready (${newChaps[0].title} -> ${
      newChaps[newChaps.length - 1].title
    })`;
    sendNewBtn.disabled = false;
    sendNewBtn.textContent = `Send ${newChaps.length} New Chapter(s) (1 EPUB)`;
  }
  document.getElementById("range-from").value = String(
    Math.max(1, p.chapters.length - Math.max(0, newChaps.length - 1))
  );
  document.getElementById("range-to").value = String(p.chapters.length);
}

async function initPopup() {
  const manifestVersion = ext.runtime?.getManifest?.()?.version;
  const versionEl = document.getElementById("ext-version");
  if (versionEl && manifestVersion) {
    versionEl.textContent = `v${manifestVersion}`;
  }

  const defaults = await loadDefaultConfig();
  const saved = await storageGet([
    "serverUrl",
    "apiToken",
    "excludeNotes",
    "checkOnVisit",
    "bgEnabled",
    "bgIntervalMinutes",
    "bgLastRun",
    "queue",
  ]);
  const rawUrl = saved.serverUrl !== undefined ? saved.serverUrl : defaults.defaultServerUrl || "";
  appState.serverUrl = String(rawUrl).trim().replace(/\/+$/, "");
  appState.apiToken = saved.apiToken || "";
  appState.excludeNotes = saved.excludeNotes !== undefined ? Boolean(saved.excludeNotes) : true;
  appState.checkOnVisit = saved.checkOnVisit !== undefined ? Boolean(saved.checkOnVisit) : true;
  appState.bgEnabled = Boolean(saved.bgEnabled);
  appState.bgIntervalMinutes = Number(saved.bgIntervalMinutes) || 360;
  appState.queue = Array.isArray(saved.queue) ? saved.queue : [];

  document.getElementById("cfg-server-url").value = appState.serverUrl;
  document.getElementById("cfg-api-token").value = appState.apiToken;
  document.getElementById("cfg-exclude-notes").checked = appState.excludeNotes;
  document.getElementById("cfg-check-on-visit").checked = appState.checkOnVisit;
  document.getElementById("cfg-bg-enabled").checked = appState.bgEnabled;
  document.getElementById("cfg-bg-interval").value = String(appState.bgIntervalMinutes);
  renderBgStatus(saved.bgLastRun);
  renderQueue();

  if (!appState.serverUrl) {
    document.getElementById("settings-panel").classList.remove("hidden");
    setBanner("Enter your Royal Roader Server URL and click Save to get started.", "warn");
  }

  await refreshStories();

  const tabs = await new Promise((resolve) =>
    ext.tabs.query({ active: true, currentWindow: true }, resolve)
  );
  const activeTab = tabs?.[0];
  if (!activeTab?.id) return;
  appState.tabId = activeTab.id;

  const pageInfo = await new Promise((resolve) =>
    ext.tabs.sendMessage(activeTab.id, { type: "GET_PAGE_INFO" }, (res) => {
      if (ext.runtime.lastError) resolve(null);
      else resolve(res);
    })
  );

  if (!pageInfo || pageInfo.pageType === "unsupported") {
    if (pageInfo?.reason) setBanner(pageInfo.reason, "err");
    return;
  }

  appState.pageInfo = pageInfo;
  document.getElementById("story-card").classList.remove("hidden");
  document.getElementById("story-title").textContent = pageInfo.storyTitle;
  document.getElementById("story-meta").textContent = pageInfo.author
    ? `by ${pageInfo.author} · Fiction #${pageInfo.fictionId}`
    : `Fiction #${pageInfo.fictionId}`;

  await refreshTrackedStoryForCurrentTab();

  if (pageInfo.pageType === "chapter") {
    document.getElementById("chapter-actions").classList.remove("hidden");
    document.getElementById("chapter-title").textContent = pageInfo.chapter.title;
  } else if (pageInfo.pageType === "fiction") {
    document.getElementById("fiction-actions").classList.remove("hidden");
    await updateCurrentTabFictionSummary();
  }
}

async function runCheckAll() {
  const btn = document.getElementById("btn-check-all-main");
  btn.disabled = true;
  setBanner("Checking all enabled stories...");
  try {
    const summary = await new Promise((resolve) =>
      ext.runtime.sendMessage({ type: "RUN_BG_CHECK_NOW" }, resolve)
    );
    if (summary?.skipped) {
      setBanner(summary.reason, "warn");
    } else {
      renderBgStatus(summary);
      if (summary.exported?.length) {
        setBanner(`Exported: ${summary.exported.join(", ")}`, "ok");
      } else if (summary.needsVisit?.length) {
        setBanner(
          `Session refresh needed for: ${summary.needsVisit.join(", ")}. Click ↗ to open once.`,
          "warn"
        );
      } else if (summary.errors?.length) {
        setBanner(summary.errors.join("; "), "err");
      } else {
        setBanner(`Checked ${summary.checked} story(ies) — all up to date.`, "ok");
      }
    }
    await refreshStories();
    await refreshTrackedStoryForCurrentTab();
    await updateCurrentTabFictionSummary();
  } catch (err) {
    setBanner(err.message, "err");
  } finally {
    btn.disabled = false;
  }
}

async function runCheckSingle(storyId, btnEl) {
  btnEl.disabled = true;
  const orig = btnEl.textContent;
  btnEl.textContent = "...";
  setBanner("Checking story...");
  try {
    const res = await new Promise((resolve) =>
      ext.runtime.sendMessage({ type: "RUN_BG_CHECK_STORY", storyId }, resolve)
    );
    if (res?.status === "exported") {
      setBanner(`Exported: ${res.outputFilename}`, "ok");
    } else if (res?.status === "up_to_date") {
      setBanner(`${res.storyTitle}: ${res.message}`, "ok");
    } else if (res?.status === "needs_visit") {
      setBanner(`${res.storyTitle}: ${res.message}`, "warn");
    } else if (res?.status === "skipped") {
      setBanner(res.message, "warn");
    } else {
      setBanner(res?.message || "Check failed", "err");
    }
    const { bgLastRun } = await storageGet(["bgLastRun"]);
    renderBgStatus(bgLastRun);
    await refreshStories();
    await refreshTrackedStoryForCurrentTab();
    await updateCurrentTabFictionSummary();
  } catch (err) {
    setBanner(err.message, "err");
  } finally {
    btnEl.disabled = false;
    btnEl.textContent = orig;
  }
}

document.addEventListener("DOMContentLoaded", () => {
  initPopup();

  document.getElementById("btn-toggle-settings").addEventListener("click", () => {
    document.getElementById("settings-panel").classList.toggle("hidden");
  });

  document.getElementById("btn-save-cfg").addEventListener("click", async () => {
    appState.serverUrl = document.getElementById("cfg-server-url").value.trim().replace(/\/+$/, "");
    appState.apiToken = document.getElementById("cfg-api-token").value.trim();
    appState.excludeNotes = document.getElementById("cfg-exclude-notes").checked;
    appState.checkOnVisit = document.getElementById("cfg-check-on-visit").checked;
    appState.bgEnabled = document.getElementById("cfg-bg-enabled").checked;
    appState.bgIntervalMinutes = parseInt(document.getElementById("cfg-bg-interval").value, 10) || 360;
    await storageSet({
      serverUrl: appState.serverUrl,
      apiToken: appState.apiToken,
      excludeNotes: appState.excludeNotes,
      checkOnVisit: appState.checkOnVisit,
      bgEnabled: appState.bgEnabled,
      bgIntervalMinutes: appState.bgIntervalMinutes,
    });
    document.getElementById("cfg-status").textContent = appState.bgEnabled
      ? `Saved (auto-check every ${appState.bgIntervalMinutes / 60}h while browser is open).`
      : "Saved.";
    setBanner("");
    await refreshStories();
    await refreshTrackedStoryForCurrentTab();
    await updateCurrentTabFictionSummary();
  });

  document.getElementById("btn-test-conn").addEventListener("click", async () => {
    appState.serverUrl = document.getElementById("cfg-server-url").value.trim().replace(/\/+$/, "");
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

  document.getElementById("btn-check-all-main").addEventListener("click", runCheckAll);

  document.getElementById("tracked-list").addEventListener("click", (e) => {
    const checkBtn = e.target.closest("button[data-check-story]");
    if (checkBtn) {
      runCheckSingle(parseInt(checkBtn.dataset.checkStory, 10), checkBtn);
      return;
    }
    const openBtn = e.target.closest("button[data-open-url]");
    if (openBtn) {
      ext.tabs.create({ url: openBtn.dataset.openUrl });
    }
  });

  document.getElementById("btn-send-chapter").addEventListener("click", async () => {
    const btn = document.getElementById("btn-send-chapter");
    btn.disabled = true;
    setBanner("Building EPUB and sending to Grimmory...");
    try {
      const p = appState.pageInfo;
      const res = await sendIngestBatch(p.storyUrl, p.storyTitle, p.author, [p.chapter]);
      setBanner(`Exported: ${res.output_filename}`, "ok");
      await refreshStories();
      await refreshTrackedStoryForCurrentTab();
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
      await refreshStories();
      await refreshTrackedStoryForCurrentTab();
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
      setBanner("Building EPUB and sending to Grimmory...");
      const res = await sendIngestBatch(p.storyUrl, p.storyTitle, p.author, fetched);
      setBanner(`Exported: ${res.output_filename}`, "ok");
      await refreshStories();
      await refreshTrackedStoryForCurrentTab();
      await updateCurrentTabFictionSummary();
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
      setBanner("Building EPUB and sending to Grimmory...");
      const res = await sendIngestBatch(p.storyUrl, p.storyTitle, p.author, fetched);
      setBanner(`Exported: ${res.output_filename}`, "ok");
      await refreshStories();
      await refreshTrackedStoryForCurrentTab();
      await updateCurrentTabFictionSummary();
    } catch (err) {
      setBanner(err.message, "err");
    } finally {
      btn.disabled = false;
    }
  });
});
