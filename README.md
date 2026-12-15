# Royal Roader — Royal Road → Grimmory Sync

Lightweight Docker container that tracks Royal Road web serials, periodically or manually fetches **only newly released chapters** via FanFicFare CLI, formats them cleanly for grayscale Kobo e-ink, and atomically writes incremental mini-EPUBs into Grimmory's Bookdrop folder for native Kobo sync.

## Why Incremental Mini-EPUBs?

1. **Native Kobo Sync** does not reliably re-download an existing EPUB modified in-place.
2. **Stubbed serials** (like *The Primal Hunter*) regularly remove older chapters for Amazon Kindle Unlimited, which breaks traditional in-place chapter-count updates.
3. Tracking the last downloaded chapter (anchored by immutable Royal Road chapter ID/URL with chapter-number fallback) lets each check generate a clean standalone mini-EPUB such as:
   - `The Primal Hunter - Ch 1231-1235.epub`
   - `Zenith of Sorcery - Ch 85.epub`

Each mini-EPUB gets a unique `<dc:title>`, a unique `<dc:identifier>`, and `calibre:series` / `calibre:series_index` metadata so Grimmory and your Kobo Libra 2 treat every batch as a distinct, ordered installment.

---

## Features

- **Stub-proof chapter tracking** anchored on chapter ID/URL + chapter number fallback.
- **Per-story schedules** (`weekly`, `daily`, or `manual`) plus **Check / Fetch Now** and **Check All Now** buttons.
- **Custom chapter range downloads** with a live chapter picker (and optional tracker update).
- **Kobo e-ink CSS** (`add_to_output_css`) overriding Royal Road's blue system/stat tables into crisp grayscale (`#efefef` background, `#111111` text, `1px solid #333333` borders).
- **Per-story author notes toggle** (`include_author_notes: false` / `true` in FanFicFare's `[www.royalroad.com]` config, plus DOM cleanup for browser extension sends).
- **1-click Browser Extension** downloadable directly from the web UI (`Get Extension` → `/api/extension/download`) with your server URL pre-filled in `config.json` — works in Chrome/Brave/Edge & Firefox whenever Royal Road serves a browser-side anti-bot challenge.
- **Atomic Bookdrop writes** (dot-prefixed temp file + `os.replace`) so Grimmory never ingests a half-written EPUB.
- **Optional Grimmory Kobo-Shelf Auto-Add**: configure `GRIMMORY_URL` (e.g. `http://booklore:6060`), credentials, and target shelf (`Kobo`) in **Settings** or Compose env vars so only Royal Road EPUBs are auto-added to your Kobo shelf while leaving Grimmory's global auto-add OFF.
- **Web UI** for managing stories, schedules, custom ranges, sync logs, and `personal.ini` / CSS overrides.

---

## Quick Start (Docker Compose + Grimmory)

Add the service from [`docker-compose.example.yml`](docker-compose.example.yml) into your existing Grimmory stack, sharing the same `./bookdrop` mount:

```yaml
  royal-roader:
    image: ghcr.io/mcpijnappel/royal_roader:latest
    container_name: royal-roader
    restart: unless-stopped
    environment:
      PUID: "1000"
      PGID: "1000"
      TZ: Europe/Amsterdam
      DATA_DIR: /data
      OUTPUT_DIR: /bookdrop
    ports:
      - "8085:8080"
    volumes:
      - ./royal-roader-data:/data
      - ./bookdrop:/bookdrop
    labels:
      - com.getarcaneapp.arcane.updater=true
```

Open `http://<your-host>:8085` to add stories (for example *The Primal Hunter* on a weekly Saturday schedule and *Zenith of Sorcery* on a daily or weekly schedule). Setting `PUID`/`PGID` (or `USER_ID`/`GROUP_ID`) automatically fixes `/data` permissions on startup and drops privileges before starting Uvicorn.

---

## Browser Extension (1-Click Send from Royal Road)

If Royal Road blocks headless server fetches with a Cloudflare challenge, use the bundled browser extension directly from your normal browser session:

1. Open Royal Roader in your browser (`http://<your-host>:8085`) and click **Get Extension** → **Download Extension (.zip)**. The downloaded archive automatically pre-populates `config.json` with the URL you opened Royal Roader from.
2. Load it in **Chrome / Brave / Edge** (`chrome://extensions` → **Developer mode** → **Load unpacked** on the unzipped folder) or **Firefox** (`about:debugging` → **Load Temporary Add-on**).
3. Visit any Royal Road chapter or fiction TOC page and click the **Royal Roader** extension icon:
   - On a chapter page: click **Send This Chapter to Grimmory** (or queue multiple chapters into one mini-EPUB).
   - On a fiction TOC page: see how many new chapters exist since your last synced chapter and click **Send N New Chapter(s) (1 EPUB)**.
4. **Optional background auto-check (while browser is open)**: open the extension's gear (`⚙`) menu, enable **Background auto-check**, pick an interval (e.g. every 6 hours), and click **Save**. While your laptop/browser stays open with an active Royal Road session, new chapters are automatically bundled and dropped into Grimmory's Bookdrop; if Cloudflare asks for a fresh check, the extension pauses and shows a clickable browser notification to open the story tab.
5. **Optional API token**: set `API_TOKEN` in your Compose environment and paste the same token into the extension's gear menu.

---

## GitHub Actions & GHCR Setup

Pushing to `main` runs `.github/workflows/docker-publish.yml`, which:
1. Installs dependencies and runs `pytest -v`.
2. Builds a multi-arch (`linux/amd64`, `linux/arm64`) image and pushes it to `ghcr.io/<owner>/<repo>:latest`.

If your repository is private (or you want public pulls without auth):
- Either set the GHCR package visibility to **Public** under GitHub → Packages → Package settings, **or**
- Add your `ghcr.io` credentials (GitHub username + PAT with `read:packages`) under **Images → Registries** in Arcane.

---

## Arcane Auto-Redeploy (Without Breaking Other Containers)

Because `royal-roader` runs inside your main Docker Compose stack, you do **not** need a GitSync webhook. Instead, use Arcane's built-in **Image Update Watcher** + **Auto Update** in **Include (opt-in)** mode:

1. In Arcane, go to **Settings → Automations**.
2. Enable **Image Update Watcher** and **Auto Update** on your preferred schedule (e.g. `@daily`).
3. Set **Auto Update Mode** to **`Include`** (opt-in).
4. Keep `com.getarcaneapp.arcane.updater=true` only on the `royal-roader` service in your `compose.yaml`.

With **Include** mode enabled, Arcane automatically pulls new `ghcr.io/.../royal_roader:latest` digests and redeploys `royal-roader` cleanly while leaving Grimmory and all other services in your stack untouched until you choose to update them manually.

---

## Local Development

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
DATA_DIR=./data OUTPUT_DIR=./bookdrop .venv/bin/uvicorn app.main:app --reload --port 8085
```

Run tests:

```bash
.venv/bin/pytest -v
```
