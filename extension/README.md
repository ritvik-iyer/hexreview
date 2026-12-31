# CatanReview — Passive Match Recorder (Chrome MV3)

A strictly read-only Chrome extension that records completed 4-player Colonist.io matches locally for post-game review.

## Fair-Play Guarantee

- **Zero in-game UI:** Renders no overlays, counters, hints, or side panels on Colonist.io.
- **Zero automation:** Never clicks, builds, trades, or sends WebSocket frames.
- **Read-only capture:** Passively decodes incoming MessagePack WebSocket frames via a `MAIN`-world observer and reads visible game-log/chat DOM rows into `chrome.storage.local`.

## Build & Load Unpacked in Chrome

```bash
npm install
npm test
npm run typecheck
npm run build
```

1. Open `chrome://extensions` in Chrome.
2. Toggle **Developer mode** on.
3. Click **Load unpacked** and select `extension/dist/`.
4. After a Colonist.io match ends, click the extension toolbar icon and choose **Review Locally** (posts to `http://127.0.0.1:8000/api/matches/import` and opens the review app) or **Export JSON**.
