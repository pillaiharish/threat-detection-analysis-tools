/* =====================================================================
 * page-saver-chrome smoke tests.
 *
 * Loads capture.js + markdown.js into a jsdom window seeded with the
 * test fixture DOM, stubs fetch to serve the fixture's CSS/images from
 * disk, and asserts the export pipeline end to end (minus PDF, which
 * needs a real rendering engine - that is verified manually in Chrome).
 *
 * Run: npm install && npm test
 * ===================================================================== */

const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..');
const FIX = path.join(ROOT, 'test-fixtures');

/* ---------- helpers ---------- */

function loadScript(win, file) {
  const src = fs.readFileSync(path.join(ROOT, file), 'utf8');
  // capture.js/markdown.js reference `chrome` at definition time; jsdom has
  // no chrome APIs, so provide a minimal stub.
  const wrapped = src; // they guard against re-injection, fine to run twice
  win.eval(wrapped);
}

function stubFetch(win) {
  const mime = {
    '.css': 'text/css',
    '.png': 'image/png',
    '.jpg': 'image/jpeg',
    '.svg': 'image/svg+xml',
    '.woff2': 'font/woff2',
  };
  // jsdom 24 has no fetch/Response implementation. Build a minimal
  // same-realm Response whose blob() returns a same-realm Blob so the
  // capture pipeline's FileReader round-trip works.
  class FakeResponse {
    constructor(body, opts = {}) {
      this._body = body;
      this.status = opts.status || 200;
      this.ok = this.status >= 200 && this.status < 300;
      this.headers = opts.headers || {};
    }
    async text() { return Buffer.from(this._body).toString('utf8'); }
    async blob() {
      const type = this.headers['Content-Type'] || 'application/octet-stream';
      return new win.Blob([this._body], { type });
    }
  }
  win.fetch = async (url) => {
    let p = String(url).replace(/^https?:\/\/localhost:8123\//, '');
    p = p.split('?')[0].split('#')[0];
    const file = path.join(FIX, p);
    if (!fs.existsSync(file)) {
      return new FakeResponse('not found', { status: 404 });
    }
    const buf = fs.readFileSync(file);
    const type = mime[path.extname(file)] || 'application/octet-stream';
    return new FakeResponse(buf, { status: 200, headers: { 'Content-Type': type } });
  };
}

function makeFixtureWindow() {
  const html = fs.readFileSync(path.join(FIX, 'capture-test.html'), 'utf8');
  const dom = new JSDOM(html, {
    url: 'https://localhost:8123/capture-test.html',
    runScripts: 'outside-only',
    pretendToBeVisual: true,
  });
  return dom;
}

let passed = 0, failed = 0;
function check(name, cond, extra) {
  if (cond) { passed++; console.log('  ok  -', name); }
  else {
    failed++;
    console.log('  FAIL-', name, extra !== undefined ? JSON.stringify(extra).slice(0, 300) : '');
  }
}

/* ---------- chrome stub (capture.js registers onMessage at inject) ---------- */

function installChromeStub(win) {
  const listeners = [];
  win.chrome = {
    runtime: {
      onMessage: {
        addListener: fn => listeners.push(fn),
        removeListener: () => {},
      },
      sendMessage: () => {},
      lastError: null,
    },
  };
  win.__chromeListeners = listeners;
}

/* ---------- tests ---------- */

async function main() {
  console.log('page-saver-chrome smoke tests\n');

  /* --- Test 1: HTML export is self-contained --- */
  {
    const dom = makeFixtureWindow();
    const win = dom.window;
    stubFetch(win);
    installChromeStub(win);
    loadScript(win, 'capture.js');

    const result = await win.__pageSaver.capture({ mode: 'full' });
    const html = result.html;

    check('capture returns html string', typeof html === 'string' && html.length > 500);
    check('no <script> survives', !/<script/i.test(html));
    check('no <nav> survives', !/<nav/i.test(html));
    check('no <aside> survives', !/<aside/i.test(html));
    check('no <iframe> survives', !/<iframe/i.test(html));
    check('HTML comments stripped', !/an HTML comment that must be stripped/.test(html));
    check('stylesheet link removed', !/<link[^>]+stylesheet/i.test(html));
    check('stylesheet inlined as <style data-pagesaver-src>', /<style[^>]+data-pagesaver-src="https:\/\/localhost:8123\/style\.css"/.test(html));
    check('@import chain inlined (style-extra content present)', /\.article-note\s*\{/.test(html));
    check('CSS url() inlined to data: URL', /url\("data:image\/png/.test(html));
    check('image src inlined to data: URL', /src="data:image\/png;base64/.test(html));
    check('data-src lazy image inlined', /alt="lazy green box"[^>]*src="data:image\/png;base64/.test(html) ||
                                          /src="data:image\/png;base64[^"]*"[^>]*alt="lazy green box/.test(html));
    check('srcset dropped', !/srcset=/i.test(html));
    check('article text survives', /A Deep Dive Into DOM Capture/.test(html));
    check('provenance meta generator', /name="generator"[^>]*page-saver-chrome/.test(html));
    check('provenance meta source-url', /name="source-url"[^>]*localhost:8123/.test(html));
    check('title derived', result.title.includes('Page Saver Capture Test'));
    check('filename sanitized', /^[a-z0-9-]+$/.test(result.filenameBase) && result.filenameBase.length > 0,
      result.filenameBase);
    check('inline event handlers stripped', !/\son\w+=/i.test(html));

    // data: URL round-trip: decode one image and verify PNG magic bytes.
    const m = html.match(/src="(data:image\/png;base64,([^"]+))"/);
    if (m) {
      const magic = Buffer.from(m[2], 'base64').subarray(0, 4);
      check('inlined PNG magic bytes valid', magic.equals(Buffer.from([0x89, 0x50, 0x4e, 0x47])), magic);
    } else {
      check('inlined PNG magic bytes valid', false, 'no data: png found');
    }
  }

  /* --- Test 2: article mode narrows the root --- */
  {
    const dom = makeFixtureWindow();
    const win = dom.window;
    stubFetch(win);
    installChromeStub(win);
    loadScript(win, 'capture.js');

    const result = await win.__pageSaver.capture({ mode: 'article' });
    const html = result.html;

    check('article mode keeps title', /A Deep Dive Into DOM Capture/.test(html));
    check('article mode stamped', /name="pagesaver-mode"[^>]*article/.test(html));
    // aside is stripped by STRIP_SELECTORS even without extraction, so a
    // stronger signal: the article wrapper attribute we add.
    check('article wrapper present', /data-pagesaver-root="article"/.test(html));
  }

  /* --- Test 3: Markdown export via Turndown --- */
  {
    const dom = makeFixtureWindow();
    const win = dom.window;
    stubFetch(win);
    installChromeStub(win);
    loadScript(win, 'capture.js');
    loadScript(win, 'vendor/turndown.js');
    loadScript(win, 'vendor/turndown-plugin-gfm.js');
    loadScript(win, 'markdown.js');

    const out = await win.__pageSaver.handlers.md({ mode: 'full' });
    const md = Buffer.from(out.dataUrl.split(',')[1], 'base64').toString('utf8');

    check('md: returns markdown dataUrl', out.filename.endsWith('.md'));
    check('md: header present', /^# Page Saver Capture Test/.test(md), md.slice(0, 80));
    check('md: source link', /Saved from https:\/\/localhost:8123/.test(md));
    check('md: bold/italic', /\*\*bold\*\*|\*italic\*/.test(md));
    check('md: link', /\[link\]\(https:\/\/example\.com\/docs\)/.test(md));
    check('md: inline code', /`inline code`/.test(md));
    check('md: fenced code with language', /```python\ndef hello\(\):/.test(md));
    check('md: GFM table', /\| Format \| Engine \|/.test(md));
    check('md: blockquote', /> Anyone who quotes a quote/.test(md));
    check('md: bullet list', /- {1,4}one/.test(md));
    check('md: ordered list', /1\. {1,4}first/.test(md));
    check('md: figure rendered with caption', /!\[red box\]\(data:image\/png;base64/.test(md));
    check('md: figcaption as italic line', /\*Figure 1: a red box/.test(md));
    check('md: no nav junk', !/\[Home\]/.test(md));
  }

  /* --- Test 4: live page is never mutated --- */
  {
    const dom = makeFixtureWindow();
    const win = dom.window;
    stubFetch(win);
    installChromeStub(win);
    loadScript(win, 'capture.js');

    const before = win.document.documentElement.outerHTML;
    await win.__pageSaver.capture({ mode: 'full' });
    // forceLazyContent scrolls, which changes no DOM. Scripts already ran
    // at parse time in this comparison too (before == after parse), so a
    // strict compare works for the fixture.
    const after = win.document.documentElement.outerHTML;
    check('live DOM unmutated by capture', before === after);
    check('no __pageSaver artifacts left on live page',
      !win.document.querySelector('[data-pagesaver-root]'));
  }

  /* --- Test 5: message dispatch wiring --- */
  {
    const dom = makeFixtureWindow();
    const win = dom.window;
    stubFetch(win);
    installChromeStub(win);
    loadScript(win, 'capture.js');
    loadScript(win, 'vendor/turndown.js');
    loadScript(win, 'vendor/turndown-plugin-gfm.js');
    loadScript(win, 'markdown.js');

    const listeners = win.__chromeListeners;
    check('capture.js registered a message listener', listeners.length >= 1);

    const resp = await new Promise(resolve => {
      let done = false;
      for (const l of listeners) {
        l({ action: 'capture', format: 'md', mode: 'full' }, {}, r => {
          if (!done) { done = true; resolve(r); }
        });
      }
    });
    check('message dispatch returns ok md response', resp && resp.ok === true, resp);
    check('message dispatch error for unknown format', await new Promise(resolve => {
      let done = false;
      for (const l of listeners) {
        l({ action: 'capture', format: 'bogus', mode: 'full' }, {}, r => {
          if (!done) { done = true; resolve(r && r.ok === false); }
        });
      }
    }));
  }

  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed ? 1 : 0);
}

main().catch(e => {
  console.error('smoke test crashed:', e);
  process.exit(1);
});