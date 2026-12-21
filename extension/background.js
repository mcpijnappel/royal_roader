const ext = globalThis.browser ?? globalThis.chrome;
const ALARM_NAME = "royal-roader-bg-check";
const VISIT_CHECK_COOLDOWN_MS = 30 * 60 * 1000;
let isChecking = false;

function storageGet(keys) {
  return new Promise((resolve) => ext.storage.local.get(keys, resolve));
}

function storageSet(data) {
  return new Promise((resolve) => ext.storage.local.set(data, resolve));
}

async function loadSettings() {
  let defaults = { defaultServerUrl: "" };
  try {
    const res = await fetch(ext.runtime.getURL("config.json"));
    if (res.ok) defaults = await res.json();
  } catch {
    // ignore missing config.json
  }
  const saved = await storageGet([
    "serverUrl",
    "apiToken",
    "checkOnVisit",
    "bgEnabled",
    "bgIntervalMinutes",
  ]);
  const rawUrl = saved.serverUrl !== undefined ? saved.serverUrl : defaults.defaultServerUrl || "";
  return {
    serverUrl: String(rawUrl).trim().replace(/\/+$/, ""),
    apiToken: saved.apiToken || "",
    checkOnVisit: saved.checkOnVisit !== undefined ? Boolean(saved.checkOnVisit) : true,
    bgEnabled: Boolean(saved.bgEnabled),
    bgIntervalMinutes: Math.max(15, Number(saved.bgIntervalMinutes) || 360),
  };
}

async function reconcileAlarm() {
  const cfg = await loadSettings();
  await new Promise((resolve) => ext.alarms.clear(ALARM_NAME, resolve));
  if (cfg.bgEnabled && cfg.serverUrl) {
    ext.alarms.create(ALARM_NAME, { periodInMinutes: cfg.bgIntervalMinutes });
  }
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

function extractChapterId(urlOrPath) {
  const m = String(urlOrPath || "").match(/\/chapter\/(\d+)(?:\/|$)/);
  return m ? m[1] : null;
}

function parseChaptersFromHtml(html) {
  const m = String(html || "").match(/^\s*window\.chapters\s*=\s*(\[[\s\S]*?\])\s*;\s*$/m);
  if (!m) return null;
  try {
    const arr = JSON.parse(m[1]);
    if (!Array.isArray(arr)) return null;
    return arr
      .filter((c) => !c.subscriptionTiers)
      .map((c, idx) => ({
        index: idx + 1,
        chapterId: c.id != null ? String(c.id) : extractChapterId(c.url),
        title: String(c.title || `Chapter ${idx + 1}`).trim(),
        url: new URL(c.url, "https://www.royalroad.com").toString(),
      }));
  } catch {
    return null;
  }
}

function resolveNewChapters(chapters, story) {
  if (!chapters || !chapters.length) return [];
  const lastId = story.last_chapter_id;
  if (lastId) {
    const pos = chapters.findIndex((c) => c.chapterId === String(lastId));
    if (pos >= 0) return chapters.slice(pos + 1);
  }
  if (story.last_chapter_number != null) {
    const target = Number(story.last_chapter_number);
    const pos = chapters.findIndex((c) => {
      const n = parseChapterNumber(c.title);
      return n !== null && n > target;
    });
    if (pos >= 0) return chapters.slice(pos);
    if (chapters.some((c) => parseChapterNumber(c.title) !== null)) return [];
  }
  return chapters;
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function notify(idSuffix, title, message, clickUrl) {
  const notifId = `rr_${idSuffix}_${Date.now()}`;
  if (clickUrl) {
    const { notifUrls = {} } = await storageGet(["notifUrls"]);
    const trimmed = Object.fromEntries(Object.entries(notifUrls).slice(-15));
    trimmed[notifId] = clickUrl;
    await storageSet({ notifUrls: trimmed });
  }
  ext.notifications.create(notifId, {
    type: "basic",
    iconUrl: ext.runtime.getURL("icons/icon128.png"),
    title,
    message,
  });
}

async function apiJson(cfg, path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
  if (cfg.apiToken) headers["X-API-Key"] = cfg.apiToken;
  const res = await fetch(`${cfg.serverUrl}${path}`, { ...opts, headers });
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

async function checkSingleStory(cfg, story) {
  try {
    const tocResp = await fetch(story.url, { credentials: "include" });
    if (!tocResp.ok) {
      await notify(
        `visit_${story.fiction_id}`,
        "Royal Roader: Visit needed",
        `Open "${story.title}" in your browser to refresh the Royal Road session (HTTP ${tocResp.status}).`,
        story.url
      );
      return {
        status: "needs_visit",
        storyId: story.id,
        storyTitle: story.title,
        storyUrl: story.url,
        message: `HTTP ${tocResp.status} — open story tab once to refresh session`,
      };
    }

    const tocHtml = await tocResp.text();
    const chapters = parseChaptersFromHtml(tocHtml);
    if (!chapters) {
      await notify(
        `visit_${story.fiction_id}`,
        "Royal Roader: Visit needed",
        `Open "${story.title}" in your browser to refresh the Royal Road session.`,
        story.url
      );
      return {
        status: "needs_visit",
        storyId: story.id,
        storyTitle: story.title,
        storyUrl: story.url,
        message: "Royal Road session needs a quick browser visit",
      };
    }

    const newChaps = resolveNewChapters(chapters, story);
    const minNew = Math.max(1, Number(story.min_new_chapters) || 1);
    if (newChaps.length < minNew) {
      return {
        status: "up_to_date",
        storyId: story.id,
        storyTitle: story.title,
        storyUrl: story.url,
        liveChapters: chapters.length,
        message: newChaps.length === 0
          ? "Up to date"
          : `${newChaps.length} new chapter(s), waiting for min batch (${minNew})`,
      };
    }

    const fetched = [];
    let blocked = false;
    for (let i = 0; i < newChaps.length; i++) {
      const ch = newChaps[i];
      const chResp = await fetch(ch.url, { credentials: "include" });
      if (!chResp.ok) {
        blocked = true;
        break;
      }
      const chHtml = await chResp.text();
      if (!chHtml.includes("chapter-inner") || !chHtml.includes("chapter-content")) {
        blocked = true;
        break;
      }
      fetched.push({
        url: ch.url,
        chapter_id: ch.chapterId,
        title: ch.title,
        chapter_number: parseChapterNumber(ch.title),
        html: chHtml,
        hidden_classes: [],
        is_full_page: true,
      });
      if (i < newChaps.length - 1) await sleep(800);
    }

    if (blocked) {
      await notify(
        `visit_${story.fiction_id}`,
        "Royal Roader: Visit needed",
        `Royal Road paused background fetch for "${story.title}". Click to open in a tab.`,
        story.url
      );
      return {
        status: "needs_visit",
        storyId: story.id,
        storyTitle: story.title,
        storyUrl: story.url,
        message: "Royal Road paused chapter fetch — open tab to refresh",
      };
    }

    const res = await apiJson(cfg, "/api/ingest/chapters", {
      method: "POST",
      body: JSON.stringify({
        story_url: story.url,
        title: story.title,
        author: story.author || "",
        exclude_author_notes: Boolean(story.exclude_author_notes),
        update_tracker: true,
        chapters: fetched,
      }),
    });
    await notify(
      `ok_${story.fiction_id}`,
      "Royal Roader: New EPUB Ready",
      `${res.output_filename} dropped into Grimmory.`,
      cfg.serverUrl
    );
    return {
      status: "exported",
      storyId: story.id,
      storyTitle: story.title,
      storyUrl: story.url,
      outputFilename: res.output_filename,
      chaptersDownloaded: res.chapters_downloaded,
      chapterRangeLabel: res.chapter_range_label,
    };
  } catch (err) {
    return {
      status: "error",
      storyId: story.id,
      storyTitle: story.title,
      storyUrl: story.url,
      message: err?.message || String(err),
    };
  }
}

async function runSingleStoryCheck(storyId) {
  if (isChecking) {
    return { status: "skipped", message: "Another check is already running" };
  }
  isChecking = true;
  try {
    const cfg = await loadSettings();
    if (!cfg.serverUrl) {
      return { status: "error", message: "Server URL is not configured" };
    }
    const stories = await apiJson(cfg, "/api/stories");
    const story = (stories || []).find((s) => Number(s.id) === Number(storyId));
    if (!story) {
      return { status: "error", message: "Story not found on Royal Roader" };
    }
    const result = await checkSingleStory(cfg, story);
    const summary = {
      timestamp: new Date().toISOString(),
      checked: 1,
      exported: result.status === "exported" ? [result.outputFilename] : [],
      needsVisit: result.status === "needs_visit" ? [result.storyTitle] : [],
      errors: result.status === "error" ? [`${result.storyTitle}: ${result.message}`] : [],
      results: [result],
    };
    await storageSet({ bgLastRun: summary });
    return result;
  } catch (err) {
    return { status: "error", message: err?.message || String(err) };
  } finally {
    isChecking = false;
  }
}

async function runBackgroundCheck() {
  if (isChecking) {
    return { skipped: true, reason: "Background check already running" };
  }
  isChecking = true;
  const summary = {
    timestamp: new Date().toISOString(),
    checked: 0,
    exported: [],
    needsVisit: [],
    errors: [],
    results: [],
  };

  try {
    const cfg = await loadSettings();
    if (!cfg.serverUrl) {
      summary.errors.push("Server URL is not configured");
      return summary;
    }
    const stories = await apiJson(cfg, "/api/stories");
    const enabledStories = (stories || []).filter((s) => s.enabled);

    for (const story of enabledStories) {
      summary.checked += 1;
      const res = await checkSingleStory(cfg, story);
      summary.results.push(res);
      if (res.status === "exported") {
        summary.exported.push(res.outputFilename);
      } else if (res.status === "needs_visit") {
        summary.needsVisit.push(res.storyTitle);
      } else if (res.status === "error") {
        summary.errors.push(`${res.storyTitle}: ${res.message}`);
      }
    }
  } catch (err) {
    summary.errors.push(err?.message || String(err));
  } finally {
    await storageSet({ bgLastRun: summary });
    isChecking = false;
  }

  return summary;
}

async function handleRoyalRoadVisit() {
  if (isChecking) {
    return { skipped: true, reason: "Background check already running" };
  }
  const cfg = await loadSettings();
  if (!cfg.checkOnVisit || !cfg.serverUrl) {
    return { skipped: true, reason: "Auto-check on visit disabled or server URL missing" };
  }
  const { lastVisitCheckAt = 0, bgLastRun } = await storageGet([
    "lastVisitCheckAt",
    "bgLastRun",
  ]);
  const lastBgMs = bgLastRun?.timestamp ? Date.parse(bgLastRun.timestamp) : 0;
  const lastAnyMs = Math.max(
    Number(lastVisitCheckAt) || 0,
    Number.isFinite(lastBgMs) ? lastBgMs : 0
  );
  const now = Date.now();
  if (lastAnyMs && now - lastAnyMs < VISIT_CHECK_COOLDOWN_MS) {
    return { skipped: true, reason: "Visit check cooldown active" };
  }
  await storageSet({ lastVisitCheckAt: now });
  return runBackgroundCheck();
}

ext.runtime.onInstalled.addListener(() => {
  reconcileAlarm();
});

ext.runtime.onStartup.addListener(() => {
  reconcileAlarm();
});

ext.storage.onChanged.addListener((changes, area) => {
  if (area === "local" && (changes.serverUrl || changes.bgEnabled || changes.bgIntervalMinutes)) {
    reconcileAlarm();
  }
});

ext.alarms.onAlarm.addListener((alarm) => {
  if (alarm?.name === ALARM_NAME) {
    runBackgroundCheck();
  }
});

ext.notifications.onClicked.addListener(async (notifId) => {
  const { notifUrls = {} } = await storageGet(["notifUrls"]);
  const url = notifUrls[notifId];
  if (url) {
    ext.tabs.create({ url });
  }
});

ext.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type === "RUN_BG_CHECK_NOW") {
    runBackgroundCheck().then(sendResponse);
    return true;
  }
  if (msg?.type === "RUN_BG_CHECK_STORY") {
    runSingleStoryCheck(msg.storyId).then(sendResponse);
    return true;
  }
  if (msg?.type === "ROYALROAD_PAGE_VISITED") {
    handleRoyalRoadVisit().then(sendResponse);
    return true;
  }
  return false;
});
