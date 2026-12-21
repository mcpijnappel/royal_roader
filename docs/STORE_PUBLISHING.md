# Publishing Unlisted Extensions (Chrome Web Store & Mozilla AMO)

This repo ships a packaging script ([scripts/package_extensions.py](../scripts/package_extensions.py)) that generates clean, store-compliant Manifest V3 ZIPs in `dist/` (gitignored):

```bash
.venv/bin/python3 scripts/package_extensions.py
```

Outputs:
- `dist/royal-roader-chrome-v1.1.0.zip` — Chrome / Brave / Edge (no `browser_specific_settings`, `service_worker` background, no wildcard host permissions)
- `dist/royal-roader-firefox-v1.1.0.zip` — Firefox Desktop & Android (`background.scripts`, `gecko.id`, `strict_min_version: "140.0"`, `data_collection_permissions: { "required": ["none"] }`)

> Note: Store builds set `defaultServerUrl` to `""` so no private URL is embedded in the package. On first open after installing, the popup automatically opens **Settings (⚙)** where you paste your Royal Roader server URL and click **Save**.

---

## 1. Chrome Web Store (Unlisted)

1. Go to the [Chrome Web Store Developer Dashboard](https://chrome.google.com/webstore/devconsole) → **New Item**.
2. Upload `dist/royal-roader-chrome-v1.1.0.zip`.
3. Under **Store Listing**:
   - **Category**: Productivity / Reading
   - **Icon**: `extension/icons/icon128.png`
   - **Visibility** (under **Distribution**): **Unlisted** (only people with the direct link can install it).
4. Under **Privacy practices** (copy-paste ready):
   - **Single purpose**:
     > Sends Royal Road fiction chapters selected or tracked by the user to their own self-hosted Royal Roader server so they can read them as formatted EPUBs on an e-reader.
   - **Permission justifications**:
     - `activeTab`: Reads the title, author, and chapter HTML/table of contents from the Royal Road page when the user clicks the extension popup.
     - `storage`: Stores the user's self-hosted server URL, optional API token, background check interval, author-note preference, and chapter batch queue locally in the browser.
     - `alarms`: Runs optional user-enabled periodic checks for newly released chapters of stories tracked on the user's Royal Roader server.
     - `notifications`: Notifies the user when a new EPUB is ready or when a Royal Road page needs to be opened manually to refresh the browser session.
     - `host_permissions` (`https://www.royalroad.com/*`, `https://royalroad.com/*`): Allows checking tracked Royal Road story pages and fetching newly released chapters using the user's own browser session.
   - **Remote code**: **No** (all extension code is bundled inside the ZIP).
   - **Data usage**: Check **No** for selling/transferring data to third parties. Data is sent only to the self-hosted Royal Roader endpoint explicitly entered by the user.
5. Submit for review (unlisted items still go through standard automated/human review).

> **Self-hosted server & CORS note**: Because `royal_roader` already sends CORS headers for `chrome-extension://*`, no broad `http://*/*` / `https://*/*` wildcard host permission is needed.

---

## 2. Mozilla Add-ons / AMO (Unlisted / Self-Distributed)

1. Go to the [Mozilla Add-on Developer Hub](https://addons.mozilla.org/developers/addons) → **Submit a New Add-on**.
2. Choose **On your own** (unlisted — Mozilla signs your add-on for permanent installation without listing it publicly).
3. Upload `dist/royal-roader-firefox-v1.1.0.zip`.
4. Confirm the target platforms (**Firefox** and **Firefox for Android**).
5. On the reviewer notes step (optional): note that users supply their own self-hosted companion server URL (`Royal Roader`), and all requests only go to `royalroad.com` and the user-configured server.
6. After automated validation/signing finishes (usually minutes for unlisted add-ons), download the signed **`.xpi`** file.
7. Install the `.xpi` permanently in Firefox Desktop (`about:addons` → gear → **Install Add-on From File…**) or share/install on Firefox for Android.

*(Note: `manifest.json` already includes `browser_specific_settings.gecko.data_collection_permissions: { "required": ["none"] }`, which Mozilla made mandatory for new AMO submissions.)*

---

## 3. Automated Publishing (GitHub Actions)

This repository includes two workflows:
- [`.github/workflows/docker-publish.yml`](../.github/workflows/docker-publish.yml) — tests, builds, and pushes multi-arch Docker images to `ghcr.io/mcpijnappel/royal_roader` automatically on pushes to `main` and `v*` tags.
- [`.github/workflows/extension-publish.yml`](../.github/workflows/extension-publish.yml) — packages both browser ZIPs, publishes updates to **Chrome Web Store** (via [scripts/publish_chrome.py](../scripts/publish_chrome.py), API v2) and signs unlisted **Mozilla AMO** `.xpi` builds via `web-ext sign` whenever `extension/**` changes on `main`, on `v*` tags, or manually via **Actions → Build & Publish Browser Extensions → Run workflow** (supports a `chrome_dry_run` toggle).

On `v*` tags, the workflow also attaches the Chrome ZIP, Firefox ZIP, and signed Firefox `.xpi` directly to the GitHub Release.

### GitHub Secrets to Configure

Add these under **Repo → Settings → Secrets and variables → Actions → New repository secret**:

#### Docker / GHCR (no setup needed)
Uses the built-in `GITHUB_TOKEN` automatically.

#### Mozilla AMO (works on the very first push)
Create API keys at [addons.mozilla.org/developers/addon/api/key/](https://addons.mozilla.org/developers/addon/api/key/) and add:
- `AMO_JWT_ISSUER` — JWT issuer (API key)
- `AMO_JWT_SECRET` — JWT secret

Signed `.xpi` files appear in the Actions run artifacts (`firefox-signed-xpi`) and on GitHub Releases for `v*` tags. If a version was already signed on AMO, the job logs a notice and exits cleanly.

#### Chrome Web Store API v2 (auto-updates after one-time manual upload)
Chrome's API cannot create a brand-new item, so perform the **first upload manually** in the Chrome Web Store Developer Dashboard (step 1 above) to get your `CHROME_EXTENSION_ID`. After that, every new version pushed to `main` (or tagged `v*`) uploads and submits automatically:

1. **Dashboard IDs**:
   - `CHROME_PUBLISHER_ID` — Developer Dashboard → **Account Settings** → **Publisher ID** (UUID)
   - `CHROME_EXTENSION_ID` — the 32-character ID of your uploaded extension
2. **OAuth credentials** (Google Cloud Console):
   - Enable the **Chrome Web Store API** in your Google Cloud project.
   - Configure the OAuth consent screen (External, add your Google account as a Test User if in Testing mode — note: Testing mode refresh tokens expire after 7 days; publish the app or use Internal/Production for permanent tokens).
   - Create an **OAuth 2.0 Client ID** (type: **Web application**), add `https://developers.google.com/oauthplayground` as an authorized redirect URI, and save:
     - `CHROME_CLIENT_ID`
     - `CHROME_CLIENT_SECRET`
3. **Refresh token** (OAuth 2.0 Playground):
   - Open [developers.google.com/oauthplayground](https://developers.google.com/oauthplayground/), click the gear icon → check **Use your own OAuth credentials** → enter your Client ID & Client Secret.
   - Authorize scope `https://www.googleapis.com/auth/chromewebstore`.
   - Click **Exchange authorization code for tokens** and save:
     - `CHROME_REFRESH_TOKEN`

> Any store whose secrets are not configured yet is **safely skipped** with a log message instead of failing the workflow. Remember to bump `"version"` in `extension/manifest.json` for each new store release.
