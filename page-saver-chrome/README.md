# page-saver-chrome

Chrome MV3 extension that saves the current page as **self-contained HTML**,
**Markdown**, or **PDF**. Research build for studying how DOM-capture
extensions work; see `DETECTION-SURFACE.md` for the catalog of artifacts
it leaves (input for a future plugin-detector project).

## Layout

```
manifest.json        MV3; activeTab + scripting + storage + downloads
popup.html/js        format buttons + Full page / Article mode toggle
background.js        SW: on-demand injection + chrome.downloads handoff
capture.js           DOM clone, cleaning, lazy-load forcing, asset inlining
markdown.js          'md' handler: Turndown + GFM conversion
pdf.js               'pdf' handler: iframe render -> html2canvas -> jsPDF
vendor/              html2canvas, jsPDF, Turndown, turndown-plugin-gfm
test-fixtures/       local page exercising every capture path
tests/smoke.test.js  jsdom end-to-end tests (no browser needed)
```

No declared content scripts: nothing is injected until you click Save.

## Load it

1. `chrome://extensions` -> Developer mode ON -> **Load unpacked** ->
   select this directory.
2. Open any http(s) page, click the Page Saver icon, pick a format.

## How it works

- **capture.js** clones `document.documentElement` (the live page is never
  mutated), strips `script/nav/aside/footer/form/iframe`, inline event
  handlers, HTML comments, `javascript:` URLs, and CSP/refresh metas.
  On long pages it first pre-scrolls to force lazy-loaded content, then
  picks the highest-res `srcset` candidate (or `data-src`) per image.
  Stylesheets are fetched, `@import` chains resolved recursively, every
  CSS `url()` and `<img>` converted to `data:` URLs -> one portable file.
- **HTML** output: the serialized clone with provenance meta tags.
- **Markdown** (`markdown.js`): article-root extraction, then
  Turndown with GFM tables/task lists, custom `figure` and
  `language-*` fenced-code rules.
- **PDF** (`pdf.js`): renders the self-contained HTML in a hidden iframe
  (isolates html2canvas from host-page `oklch()/lab()` colors that abort
  it), captures at scale 2, slices the canvas into A4 pages. Text is
  rasterized (image-only PDF).

## Verify

```sh
npm install
npm test                  # jsdom end-to-end: 42 assertions
node --check background.js capture.js markdown.js pdf.js popup.js
```

Manual: serve the fixture and save it in all 3 formats —

```sh
cd test-fixtures && python3 -m http.server 8123
# open http://localhost:8123/capture-test.html, use the popup
# then: open the saved .html offline (network off) to confirm portability
```

Medium pages work: progressive `data-src` images, srcset picking, and
article-mode extraction handle the layout; clap buttons, sidebar, and
footer are stripped by the cleaner.

## Known limitations

- Cross-origin assets without CORS headers fall back to absolute URLs in
  HTML (image fetch failure = `img.remove()` or absolute-src fallback).
- PDF is raster (no selectable text); very tall pages produce big JPEGs.
- `chrome.downloads` names files from `document.title`; the SW cannot
  offer a Save As dialog reliably in MV3, so `saveAs` is off.
- `file://` pages cannot be injected into unless the user enables
  "Allow access to file URLs" for the extension.