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
