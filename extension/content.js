(() => {
  const ext = globalThis.browser ?? globalThis.chrome;

  function extractFictionId(pathname) {
    const m = pathname.match(/^\/fiction\/(\d+)/);
    return m ? m[1] : null;
  }

  function extractChapterId(urlOrPath) {
    const m = String(urlOrPath || "").match(/\/chapter\/(\d+)(?:\/|$)/);
    return m ? m[1] : null;
  }

  function buildStoryUrl(fictionId, pathname) {
    const parts = pathname.split("/").filter(Boolean);
    if (parts.length >= 3 && parts[0] === "fiction" && parts[2] !== "chapter") {
      return `https://www.royalroad.com/fiction/${fictionId}/${parts[2]}`;
    }
    return `https://www.royalroad.com/fiction/${fictionId}`;
  }

  function extractHiddenClasses(doc) {
    const hidden = new Set();
    const styles = doc.querySelectorAll("style");
    const re = /\.([A-Za-z0-9_-]+)\s*\{[^}]*display\s*:\s*none\s*;?[^}]*\}/gi;
    for (const styleEl of styles) {
      const text = styleEl.textContent || "";
      let match;
      while ((match = re.exec(text)) !== null) {
        hidden.add(match[1]);
      }
    }
    return Array.from(hidden);
  }

  function extractChapterPayload(doc, pageUrl, fictionId) {
    const contentEl = doc.querySelector("div.chapter-inner.chapter-content");
    if (!contentEl) {
      return null;
    }

    const hiddenClasses = extractHiddenClasses(doc);
    const clone = contentEl.cloneNode(true);

    // Include Royal Road author note portlets around the chapter so the server
    // can strip or keep them cleanly according to the story/user setting.
    const wrapper = doc.createElement("div");
    const prevNote = contentEl.previousElementSibling?.classList?.contains("author-note-portlet")
      ? contentEl.previousElementSibling
      : doc.querySelector(".chapter-content")?.parentElement?.querySelector(".author-note-portlet");
    const allNotes = Array.from(doc.querySelectorAll("div.author-note-portlet"));
    const frontNote = allNotes.find(
      (n) => Boolean(n.compareDocumentPosition(contentEl) & Node.DOCUMENT_POSITION_FOLLOWING)
    );
    const endNote = allNotes.find(
      (n) => Boolean(contentEl.compareDocumentPosition(n) & Node.DOCUMENT_POSITION_FOLLOWING)
    );

    if (frontNote && frontNote !== prevNote) {
      wrapper.appendChild(frontNote.cloneNode(true));
    } else if (prevNote) {
      wrapper.appendChild(prevNote.cloneNode(true));
    }
    while (clone.firstChild) {
      wrapper.appendChild(clone.firstChild);
    }
    if (endNote) {
      wrapper.appendChild(endNote.cloneNode(true));
    }

    const titleEl =
      doc.querySelector(".fic-header h1") ||
      doc.querySelector("h1.font-white") ||
      doc.querySelector("h1");
    const chapTitle = (titleEl?.textContent || doc.title || "Chapter").trim();

    const storyLink =
      doc.querySelector(`.fic-header a[href*="/fiction/${fictionId}"]`) ||
      doc.querySelector(`a[href^="/fiction/${fictionId}/"]:not([href*="/chapter/"])`);
    const storyTitle = (
      storyLink?.textContent ||
      doc.querySelector(".fic-header h2")?.textContent ||
      ""
    ).trim();

    const authorEl =
      doc.querySelector('.fic-header a[href^="/profile/"]') ||
      doc.querySelector('meta[name="author"]');
    const author = (
      authorEl?.getAttribute("content") ||
      authorEl?.textContent ||
      ""
    ).trim();

    return {
      url: pageUrl.split("?")[0].split("#")[0],
      chapterId: extractChapterId(pageUrl),
      title: chapTitle,
      storyTitle,
      author,
      html: wrapper.innerHTML,
      hiddenClasses,
    };
  }

  function extractJsonLd(doc) {
    const scripts = doc.querySelectorAll('script[type="application/ld+json"]');
    for (const sc of scripts) {
      try {
        const parsed = JSON.parse(sc.textContent || "");
        if (parsed && parsed.name) return parsed;
      } catch {
        // ignore invalid JSON-LD
      }
    }
    return null;
  }

  function extractWindowChapters(doc) {
    const scripts = doc.querySelectorAll("script");
    for (const sc of scripts) {
      const txt = sc.textContent || "";
      const m = txt.match(/^\s*window\.chapters\s*=\s*(\[[\s\S]*?\])\s*;\s*$/m);
      if (m) {
        try {
          const arr = JSON.parse(m[1]);
          if (Array.isArray(arr)) {
            return arr
              .filter((c) => !c.subscriptionTiers)
              .map((c, idx) => ({
                index: idx + 1,
                chapterId: c.id != null ? String(c.id) : extractChapterId(c.url),
                title: String(c.title || `Chapter ${idx + 1}`).trim(),
                url: new URL(c.url, "https://www.royalroad.com").toString(),
              }));
          }
        } catch {
          // ignore JSON parse failure
        }
      }
    }
    return null;
  }

  function extractFictionInfo(doc, fictionId) {
    const jsonLd = extractJsonLd(doc);
    const storyTitle = (
      jsonLd?.name ||
      doc.querySelector(".fic-header h1")?.textContent ||
      doc.querySelector("h1")?.textContent ||
      `Royal Road Fiction ${fictionId}`
    ).trim();

    const author = (
      jsonLd?.author?.name ||
      doc.querySelector('meta[property="books:author"]')?.getAttribute("content") ||
      doc.querySelector('.fic-header a[href^="/profile/"]')?.textContent ||
      ""
    ).trim();

    let chapters = extractWindowChapters(doc);
    if (!chapters || !chapters.length) {
      const links = Array.from(doc.querySelectorAll('#chapters tbody tr a[href*="/chapter/"]'));
      chapters = links.map((a, idx) => {
        const href = new URL(a.getAttribute("href"), "https://www.royalroad.com").toString();
        return {
          index: idx + 1,
          chapterId: extractChapterId(href),
          title: (a.textContent || `Chapter ${idx + 1}`).trim(),
          url: href,
        };
      });
    }

    return { storyTitle, author, chapters };
  }

  function getPageInfo() {
    const fictionId = extractFictionId(location.pathname);
    if (!fictionId) {
      return { pageType: "unsupported" };
    }
    const storyUrl = buildStoryUrl(fictionId, location.pathname);
    const chapterId = extractChapterId(location.pathname);

    if (chapterId) {
      const chap = extractChapterPayload(document, location.href, fictionId);
      if (!chap) {
        return { pageType: "unsupported", reason: "Could not locate chapter content on this page." };
      }
      return {
        pageType: "chapter",
        fictionId,
        storyUrl,
        storyTitle: chap.storyTitle || `Royal Road Fiction ${fictionId}`,
        author: chap.author,
        chapter: {
          url: chap.url,
          chapterId: chap.chapterId,
          title: chap.title,
          html: chap.html,
          hiddenClasses: chap.hiddenClasses,
        },
      };
    }

    const info = extractFictionInfo(document, fictionId);
    return {
      pageType: "fiction",
      fictionId,
      storyUrl,
      storyTitle: info.storyTitle,
      author: info.author,
      chapters: info.chapters,
    };
  }

  async function fetchChapterFromTab(chapterUrl, fictionId) {
    const resp = await fetch(chapterUrl, { credentials: "same-origin" });
    if (!resp.ok) {
      return {
        ok: false,
        blocked: resp.status === 403 || resp.status === 503,
        error: `HTTP ${resp.status} while loading chapter in browser tab`,
      };
    }
    const htmlText = await resp.text();
    const doc = new DOMParser().parseFromString(htmlText, "text/html");
    const chap = extractChapterPayload(doc, chapterUrl, fictionId);
    if (!chap) {
      return {
        ok: false,
        blocked: true,
        error: "Royal Road returned a challenge or missing chapter content. Open the chapter directly in your tab and retry.",
      };
    }
    return { ok: true, chapter: chap };
  }

  ext.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg?.type === "GET_PAGE_INFO") {
      sendResponse(getPageInfo());
      return false;
    }
    if (msg?.type === "FETCH_CHAPTER_FROM_TAB") {
      fetchChapterFromTab(msg.url, msg.fictionId)
        .then(sendResponse)
        .catch((err) => sendResponse({ ok: false, error: err?.message || String(err) }));
      return true;
    }
    return false;
  });

  function isChallengePage() {
    const title = String(document.title || "").toLowerCase();
    if (title.includes("just a moment") || title.includes("attention required")) {
      return true;
    }
    return Boolean(
      document.querySelector("#challenge-running, #cf-challenge-running, form#challenge-form")
    );
  }

  if (!isChallengePage()) {
    try {
      ext.runtime.sendMessage({ type: "ROYALROAD_PAGE_VISITED" }, () => {
        void ext.runtime?.lastError;
      });
    } catch {
      // ignore if extension context was invalidated
    }
  }
})();
