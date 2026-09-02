# Page Saver — Detection Surface

Every observable artifact this extension leaves on a page, catalogued so a
separate detector project can be built against it. Ordered by persistence:
**static** (present whenever the extension is installed), **on-capture**
(only while saving), **in-output** (visible in the saved files only).

The extension deliberately has **no declared content scripts** — nothing is
injected until the user clicks Save. That makes "on-capture" artifacts the
primary detection channel and keeps the idle-state surface near zero.

## Static (install-time)

| Artifact | Where | Detectable by page JS? |
|---|---|---|
| `manifest.json` declares no content scripts | extension bundle | No (invisible to pages) |
| No `web_accessible_resources` | extension bundle | No |
| Extension icon visible in toolbar | browser UI | No |

**Note:** with no content scripts and no web-accessible resources, the page
cannot detect this extension while idle via DOM/JS. (Chrome extension
fingerprinting via `chrome.runtime` probing requires knowing the extension
ID and is only possible from a page the extension explicitly exposes
resources to — this build exposes none.)

## On-capture (while the user saves)

These all run **in the page's own JS realm** (injected via
`chrome.scripting.executeScript`), so they are visible to the page:

1. **`window.__pageSaver` global** (capture.js:437) — object with
   `capture`, `toDataUrl`, `fetchAsDataUrl`, `sanitizeFilenameBase`,
   `handlers` keys. Persists after capture (page reload clears it).
   *Detector signal:* `typeof window.__pageSaver !== 'undefined'`.

2. **Injected vendor globals** — `TurndownService`,
   `turndownPluginGfm` (md export only); `html2canvas`, `jspdf`
   (pdf export only). *Detector signal:* presence of these constructors
   on a page that doesn't ship them.

3. **Asset fetch storm with `credentials: 'include'`** — capture fetches
   every `<img>`, stylesheet, `@import`, and CSS `url()` ref in quick
   succession (concurrency 4–6, capture.js `mapLimit`). Server-side signal:
   a client re-requesting many already-cached assets in a short window.
   Client-side signal: a service worker / fetch wrapper observing
   same-origin re-fetches of images already in the DOM.

4. **Smooth programmatic scroll to bottom and back** (capture.js
   `forceLazyContent`) — ~150 ms per viewport-height step, ~90% viewport
   stride, capped at 60 steps, then `scrollTo(0, 0)`. *Detector signal:*
   scroll events with perfectly uniform velocity + a snap-back to top;
   `wheel`/`touch` input absent during the motion.

5. **`resize` + `scroll` synthetic events** dispatched without user
   `isTrusted` (capture.js forceLazyContent tail). *Detector signal:*
   `event.isTrusted === false` listeners.

6. **Offscreen iframe** (pdf.js:33) — `position:fixed; left:-99999px;
   width:820px` appended to `document.body` for the duration of PDF
   rendering, removed in `finally`. *Detector signal:* a
   MutationObserver on body seeing an iframe with `left:-99999px`
   style that later disappears.

7. **`document.implementation.createHTMLDocument` + full
   `documentElement.cloneNode(true)`** — no observable DOM mutation of
   the live page (verified by tests/smoke.test.js test 4), but a
   synchronous long task proportional to DOM size. *Detector signal:*
   long-task observer firing right before the fetch storm.

8. **Anchor-click downloads are NOT used** — downloads go through
   `chrome.downloads.download` with a `data:` URL built in the SW.
   Unlike the cgpt-exporter approach, no synthetic `<a download>` click
   happens in the page. *No client-side signal for this step; the
   browser's download shelf/behavior is the only trace.*

## In-output (saved files)

- HTML: `<meta name="generator" content="page-saver-chrome 0.1.0">`,
  `<meta name="source-url">`, `<meta name="pagesaver-mode">`,
  `<meta name="pagesaver-date">`,
  `<style data-pagesaver-src="...">` on every inlined sheet,
  `[data-pagesaver-root="article"]` wrapper in article mode.
- MD: header line `> Saved from <url> on <iso-date>`; data-URL images.
- PDF: rasterized JPEG-in-PDF (no text layer) — identifiable by
  full-page images per page rather than text ops.

## Things this build intentionally does NOT do (anti-detection deltas)

- No synthetic anchor click for the download (SW-side `chrome.downloads`).
- No blob: URL created in the page for downloads.
- No `URL.createObjectURL` calls in the page realm (pdf output goes
  `Blob -> FileReader.readAsDataURL` — still an observable API call).
- No `window.print()` usage.
- No declared content script, so no `chrome-extension://` URLs appear
  in the performance log at page load.

## Detector test plan (for the future plugin-detector project)

1. Idle page: assert zero artifacts (no globals, no observers firing).
2. Trigger capture; assert `__pageSaver` global appears.
3. Assert untrusted `resize`/`scroll` events fire on long pages.
4. Assert iframe with `left:-99999px` appears during PDF export.
5. Server-side: count re-fetch of in-DOM assets during a capture window.
6. Check saved HTML for the `generator`/`source-url` meta tags.