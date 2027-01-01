# HexReview — Passive Match Recorder (Chrome MV3)

An unofficial, strictly read-only Chrome extension that records completed 4-player games on Colonist.io locally for post-game review.

> **Disclaimer:** HexReview is an independent, unofficial open-source project and is **not** affiliated with, endorsed by, or sponsored by Colonist.io or Catan GmbH / Asmodee.

## Fair-Play Guarantee

- **Zero in-game UI:** Renders no overlays, counters, hints, or side panels on Colonist.io.
- **Zero automation:** Never clicks, builds, trades, or wraps/touches `WebSocket.prototype.send`.
- **Read-only capture:** Passively decodes incoming MessagePack WebSocket frames via a `MAIN`-world observer and reads visible game-log/chat DOM rows into `chrome.storage.local`.
- **Strictly post-game:** The popup and background worker lock **Sync & Review** while a match is in progress (`recording`). Recordings unlock automatically once the match finishes (`game_over` or active game socket close), with a **Mark Finished** escape hatch shown only after you leave Colonist.io for disconnected or abandoned games.

## Least-Privilege Permissions

- `storage` & `unlimitedStorage` — buffer completed match captures locally in `chrome.storage.local` (capped at the 20 most recent games).
- `activeTab` — inspect only the currently active tab when you open the popup to show live hook diagnostics and offer a quick refresh if the tab predates the extension.
- Host access limited strictly to `colonist.io` (read-only capture) and `http://127.0.0.1:8000` / `http://localhost:8000` (local review backend). No `"tabs"` browsing-history permission.

## Build & Load Unpacked in Chrome

Running `make install` from the repository root automatically builds `extension/dist/`. To rebuild manually:

```bash
npm install
npm test
npm run typecheck
npm run build
```

1. Open `chrome://extensions` in Chrome.
2. Toggle **Developer mode** on.
3. Click **Load unpacked** and select `extension/dist/` (or extract a `hexreview-extension-vX.Y.Z.zip` release archive).
4. Open the extension popup and optionally set your **Active Colonist Account** if you play across multiple accounts.
5. Play a 4-player match on Colonist.io — finished matches auto-sync straight into your local HexReview sidebar (or click **Sync & Review** in the popup after the match ends).
