# Privacy Policy — Royal Roader Browser Extension

**Last updated:** December 2026

**Royal Roader — Send to Grimmory** is a companion browser extension for a user-controlled, self-hosted **Royal Roader** server.

## 1. Data Collected & Transmitted
- The extension **does not** collect, sell, rent, or send any data to the extension developer or any third-party analytics, tracking, or advertising service.
- When you explicitly click **Send** / **Check** (or opt in to periodic background checks in extension settings), the extension reads the title, author, chapter list, and chapter HTML from `royalroad.com` pages using your browser session and sends that content **exclusively** to the self-hosted Royal Roader server URL you configured.

## 2. Local Storage
The extension stores only the following settings locally in your browser (`chrome.storage.local` / `browser.storage.local`):
- Your configured Royal Roader server URL
- Optional API token (`X-API-Key`) if you enabled authentication on your server
- Author-note stripping preference and optional background check schedule
- Temporary batch queue of chapters you chose to bundle before sending
- Recent check summary and notification click links

## 3. Data Sharing & Retention
- All settings and queued items stay on your device until you clear the queue or uninstall the extension.
- Sent chapters are written directly to your own self-hosted Royal Roader server and Grimmory library under your control.

## 4. Removing Your Data
Uninstalling the extension immediately removes all locally stored settings and queued items from your browser.

## 5. Contact
For questions or issues, please use the repository issue tracker at:
https://github.com/mcpijnappel/royal_roader
