# HexReview extension

This is the Chrome extension that records your Colonist.io games so HexReview can review them afterwards.

It listens to the game's incoming WebSocket messages and the visible game log, and saves them in Chrome's local storage (it keeps your last 20 games). When a game ends, it sends the recording to the HexReview backend running on your machine. It doesn't add anything to the Colonist.io page, never sends messages to the game, and won't sync a game that's still going.

If a game gets cut off (you disconnect, or the tab crashes), a **Mark Finished** button shows up in the popup once you've left Colonist.io, so you can still sync it.

## Permissions

- `storage` / `unlimitedStorage`: to hold recordings until they're synced.
- `activeTab`: so the popup can check whether the current Colonist.io tab is being recorded.
- Host access to `colonist.io` (to read the game) and `localhost:8000` / `127.0.0.1:8000` (to send games to your local backend). Nothing else.

## Building

`make install` in the repo root builds it for you. To work on it directly:

```bash
npm install
npm test
npm run typecheck
npm run build
```

Then load `extension/dist/` as an unpacked extension in `chrome://extensions` (Developer mode needs to be on). If you're using a release zip instead, unzip it and load that folder.

If you play on more than one Colonist account, set the active one in the popup so the review is from the right player's point of view.
