"""Build store-ready unlisted ZIP packages for Chrome Web Store and Mozilla AMO."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = ROOT / "extension"
DIST_DIR = ROOT / "dist"


def build_zip(browser: str) -> Path:
    manifest_src = json.loads((EXT_DIR / "manifest.json").read_text(encoding="utf-8"))
    version = manifest_src["version"]

    if browser == "firefox":
        manifest_src["background"] = {"scripts": ["background.js"]}
        out_path = DIST_DIR / f"royal-roader-firefox-v{version}.zip"
    elif browser == "chrome":
        manifest_src.pop("browser_specific_settings", None)
        manifest_src["background"] = {"service_worker": "background.js"}
        out_path = DIST_DIR / f"royal-roader-chrome-v{version}.zip"
    else:
        raise ValueError(f"Unsupported browser target: {browser}")

    store_config = json.dumps(
        {"defaultServerUrl": "", "requiresToken": False},
        indent=2,
    ).encode("utf-8")

    DIST_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(EXT_DIR.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(EXT_DIR).as_posix()
            if rel in ("config.json", "manifest.json") or rel.startswith("."):
                continue
            zf.write(path, arcname=rel)
        zf.writestr("manifest.json", json.dumps(manifest_src, indent=2).encode("utf-8"))
        zf.writestr("config.json", store_config)

    return out_path


def main() -> None:
    chrome_zip = build_zip("chrome")
    firefox_zip = build_zip("firefox")
    print(f"Built Chrome Web Store ZIP: {chrome_zip}")
    print(f"Built Mozilla AMO ZIP:      {firefox_zip}")


if __name__ == "__main__":
    main()
