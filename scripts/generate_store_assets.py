"""Generate Chrome Web Store listing assets into dist/chrome-store-assets/."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "dist" / "chrome-store-assets"
POPUP_CSS = (ROOT / "extension" / "popup.css").read_text(encoding="utf-8")
DASHBOARD_CSS = (ROOT / "app" / "static" / "style.css").read_text(encoding="utf-8")
ICON_128 = ROOT / "extension" / "icons" / "icon128.png"
EXT_VERSION = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))["version"]


def _render_html_to_rgb_png(html_content: str, out_png: Path, width: int, height: int) -> None:
    with tempfile.TemporaryDirectory(prefix="rr_store_") as tmp:
        tmp_path = Path(tmp)
        html_file = tmp_path / "scene.html"
        raw_png = tmp_path / "raw.png"
        ff_home = tmp_path / "ff_home"
        ff_home.mkdir()
        html_file.write_text(html_content, encoding="utf-8")

        env = os.environ.copy()
        env["HOME"] = str(ff_home)
        env["MOZ_HEADLESS"] = "1"

        subprocess.run(
            [
                "firefox",
                "--headless",
                f"--window-size={width},{height}",
                f"--screenshot={raw_png}",
                html_file.as_uri(),
            ],
            env=env,
            check=True,
            capture_output=True,
            text=True,
            timeout=60,
        )

        # Chrome Web Store requires 24-bit RGB PNGs without alpha transparency
        subprocess.run(
            [
                "convert",
                str(raw_png),
                "-resize",
                f"{width}x{height}!",
                "-background",
                "#0f141b",
                "-alpha",
                "remove",
                "-alpha",
                "off",
                "-type",
                "TrueColor",
                f"PNG24:{out_png}",
            ],
            check=True,
            capture_output=True,
            text=True,
        )


def _popup_screenshot_html() -> str:
    icon_uri = ICON_128.as_uri()
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
{POPUP_CSS}
html, body {{
  width: 1280px;
  height: 800px;
  margin: 0;
  padding: 0;
  overflow: hidden;
  background: radial-gradient(circle at 20% 20%, #1a2636 0%, #0f141b 65%);
  display: flex;
  align-items: center;
  justify-content: center;
}}
.stage {{
  width: 1120px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 72px;
}}
.pitch {{
  flex: 1;
  color: #e6edf5;
}}
.brand-row {{
  display: flex;
  align-items: center;
  gap: 16px;
  margin-bottom: 22px;
}}
.brand-row img {{
  width: 56px;
  height: 56px;
  border-radius: 12px;
}}
.pitch h1 {{
  font-size: 46px;
  line-height: 1.12;
  margin: 0 0 18px;
  letter-spacing: -0.02em;
}}
.pitch p {{
  font-size: 19px;
  color: #9bb0c6;
  margin: 0 0 26px;
  max-width: 520px;
}}
.features {{
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  font-size: 17px;
  color: #d7e2ee;
}}
.features li::before {{
  content: "✓";
  color: #6ee7b7;
  font-weight: 700;
  margin-right: 10px;
}}
.popup-frame {{
  width: 388px;
  padding: 14px;
  border-radius: 14px;
  background: #0f141b;
  border: 1px solid #33455c;
  box-shadow: 0 26px 70px rgba(0, 0, 0, 0.55);
  transform: scale(1.12);
  transform-origin: center right;
}}
</style>
</head>
<body>
  <div class="stage">
    <div class="pitch">
      <div class="brand-row">
        <img src="{icon_uri}" alt="Royal Roader" />
        <span style="font-size:20px;font-weight:700;color:#93c5fd;">Royal Roader</span>
      </div>
      <h1>Send Royal Road chapters straight to your Kobo.</h1>
      <p>Companion extension for your self-hosted Royal Roader &amp; Grimmory server — check tracked serials from any tab in one click.</p>
      <ul class="features">
        <li>1-click single chapter or batch queue export</li>
        <li>Check all tracked stories from any browser tab</li>
        <li>Clean grayscale e-ink CSS for stat tables</li>
        <li>Optional auto-add to your Grimmory Kobo shelf</li>
      </ul>
    </div>

    <div class="popup-frame">
      <header class="header">
        <div>
          <div class="title-row">
            <div class="title">Royal Roader</div>
            <span class="version-tag">v{EXT_VERSION}</span>
          </div>
          <div class="subtitle">Send to Grimmory &amp; Kobo</div>
        </div>
        <button class="btn-icon" type="button">⚙</button>
      </header>

      <div class="card">
        <div class="card-label">Current Tab</div>
        <div class="story-title">The Primal Hunter</div>
        <div class="muted">by Zogarth · Fiction #36049</div>
        <div class="tracker-pill">Last synced: Ch 1444</div>
      </div>

      <div class="card">
        <div class="summary-line">5 new chapter(s) ready (Ch 1445 → Ch 1449)</div>
        <button class="btn btn-primary" type="button">Send 5 New Chapter(s) (1 EPUB)</button>
        <div class="range-details"><summary>Custom Range (TOC index)</summary></div>
      </div>

      <div class="card">
        <div class="tracked-header">
          <strong>Tracked Stories</strong>
          <button class="btn btn-primary btn-sm" type="button">Check All</button>
        </div>
        <div class="tracked-list">
          <div class="tracked-row">
            <div class="tracked-info">
              <div class="tracked-name">The Primal Hunter</div>
              <div class="tracked-sub">Ch 1444</div>
            </div>
            <div class="tracked-btns">
              <button class="btn btn-secondary btn-sm" type="button">Check</button>
              <button class="btn btn-secondary btn-sm" type="button">↗</button>
            </div>
          </div>
          <div class="tracked-row">
            <div class="tracked-info">
              <div class="tracked-name">Zenith of Sorcery</div>
              <div class="tracked-sub">Ch 85</div>
            </div>
            <div class="tracked-btns">
              <button class="btn btn-secondary btn-sm" type="button">Check</button>
              <button class="btn btn-secondary btn-sm" type="button">↗</button>
            </div>
          </div>
        </div>
        <div class="hint">Last check 19:33 (2) · Exported: The Primal Hunter - Ch 1444.epub</div>
      </div>
    </div>
  </div>
</body>
</html>"""


def _dashboard_screenshot_html() -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
{DASHBOARD_CSS}
html, body {{
  width: 1280px;
  height: 800px;
  overflow: hidden;
}}
.container {{
  margin: 28px auto;
}}
</style>
</head>
<body>
  <header class="topbar">
    <div class="topbar-inner">
      <div class="brand">
        <div class="brand-title">Royal Roader</div>
        <div class="brand-sub">Royal Road → Grimmory Bookdrop → Kobo</div>
      </div>
      <div class="topbar-actions">
        <span class="pill pill-ok">Live</span>
        <span class="pill pill-ok">Bookdrop: writable</span>
        <button class="btn btn-secondary" type="button">Check All Now</button>
        <button class="btn btn-secondary" type="button">Get Extension</button>
        <button class="btn btn-secondary" type="button">Settings</button>
        <button class="btn btn-primary" type="button">+ Add Story</button>
      </div>
    </div>
  </header>

  <main class="container">
    <section class="panel">
      <div class="panel-header">
        <h2>Tracked Serials</h2>
        <span class="meta-hint">Timezone: Europe/Amsterdam · Output: <code>/bookdrop</code></span>
      </div>
      <div class="stories-grid">
        <article class="story-card">
          <div class="story-main">
            <div class="story-title-row">
              <a class="story-title" href="#">The Primal Hunter</a>
              <span class="story-author">by Zogarth</span>
              <span class="pill pill-ok">ok</span>
              <span class="pill pill-muted">Notes stripped</span>
            </div>
            <div class="story-meta">
              <span>Last synced: <strong>Ch 1444</strong> (Chapter 1444)</span>
              <span>Latest known: <strong>Ch 1444</strong></span>
              <span>Schedule: <strong>Weekly (Sat) @ 07:00</strong></span>
              <span>Last checked: <strong>Dec 15, 7:33 PM</strong></span>
            </div>
          </div>
          <div class="story-actions">
            <button class="btn btn-primary btn-small" type="button">Check / Fetch Now</button>
            <button class="btn btn-secondary btn-small" type="button">Custom Range</button>
            <button class="btn btn-secondary btn-small" type="button">Edit</button>
            <button class="btn btn-danger btn-small" type="button">Delete</button>
          </div>
        </article>

        <article class="story-card">
          <div class="story-main">
            <div class="story-title-row">
              <a class="story-title" href="#">Zenith of Sorcery</a>
              <span class="story-author">by nobody103</span>
              <span class="pill pill-ok">ok</span>
              <span class="pill pill-warn">Notes kept</span>
            </div>
            <div class="story-meta">
              <span>Last synced: <strong>Ch 85</strong> (Chapter 85: Fractured)</span>
              <span>Latest known: <strong>Ch 85</strong></span>
              <span>Schedule: <strong>Daily @ 08:30</strong></span>
              <span>Last checked: <strong>Dec 15, 7:15 PM</strong></span>
            </div>
          </div>
          <div class="story-actions">
            <button class="btn btn-primary btn-small" type="button">Check / Fetch Now</button>
            <button class="btn btn-secondary btn-small" type="button">Custom Range</button>
            <button class="btn btn-secondary btn-small" type="button">Edit</button>
            <button class="btn btn-danger btn-small" type="button">Delete</button>
          </div>
        </article>
      </div>
    </section>

    <section class="panel">
      <div class="panel-header">
        <h2>Recent Sync History</h2>
        <button class="btn btn-small btn-secondary" type="button">Refresh</button>
      </div>
      <div class="table-wrap">
        <table class="history-table">
          <thead>
            <tr>
              <th>Started</th>
              <th>Story</th>
              <th>Trigger</th>
              <th>Range</th>
              <th>Status</th>
              <th>Output EPUB</th>
              <th></th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>Dec 15, 7:33 PM</td>
              <td><strong>The Primal Hunter</strong></td>
              <td>extension</td>
              <td>Ch 1444</td>
              <td><span class="pill pill-ok">success</span></td>
              <td><code>The Primal Hunter - Ch 1444.epub</code></td>
              <td><button class="btn btn-secondary btn-small" type="button">Logs</button></td>
            </tr>
            <tr>
              <td>Dec 15, 7:15 PM</td>
              <td><strong>Zenith of Sorcery</strong></td>
              <td>extension</td>
              <td>Ch 85</td>
              <td><span class="pill pill-ok">success</span></td>
              <td><code>Zenith of Sorcery - Ch 85.epub</code></td>
              <td><button class="btn btn-secondary btn-small" type="button">Logs</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </main>
</body>
</html>"""


def _promo_small_html() -> str:
    icon_uri = ICON_128.as_uri()
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
html, body {{
  width: 440px;
  height: 280px;
  margin: 0;
  padding: 0;
  overflow: hidden;
  background: radial-gradient(circle at 20% 25%, #1e3148 0%, #0f141b 75%);
  color: #e6edf5;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 12px;
}}
img {{
  width: 78px;
  height: 78px;
  border-radius: 16px;
  box-shadow: 0 12px 28px rgba(0, 0, 0, 0.45);
}}
h1 {{
  margin: 0;
  font-size: 30px;
  letter-spacing: -0.02em;
}}
p {{
  margin: 0;
  font-size: 14px;
  color: #93a4b8;
}}
</style>
</head>
<body>
  <img src="{icon_uri}" alt="Royal Roader" />
  <h1>Royal Roader</h1>
  <p>Royal Road → Grimmory &amp; Kobo in 1 click</p>
</body>
</html>"""


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    _render_html_to_rgb_png(_popup_screenshot_html(), OUT_DIR / "screenshot-1-popup.png", 1280, 800)
    _render_html_to_rgb_png(_dashboard_screenshot_html(), OUT_DIR / "screenshot-2-dashboard.png", 1280, 800)
    _render_html_to_rgb_png(_promo_small_html(), OUT_DIR / "promo-small-440x280.png", 440, 280)
    shutil.copy2(ICON_128, OUT_DIR / "icon-128x128.png")
    shutil.copy2(ROOT / "PRIVACY.md", OUT_DIR / "PRIVACY.md")
    print(f"Generated Chrome Web Store assets in {OUT_DIR}")


if __name__ == "__main__":
    main()
