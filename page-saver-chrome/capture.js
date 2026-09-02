/* =====================================================================
 * Page Saver - capture.js (injected into the page on demand)
 *
 * Clones the live DOM (never mutating it), strips non-content elements,
 * forces lazy-loaded content to materialize, then inlines every asset
 * (stylesheets, images, fonts) as data: URLs so the exported HTML is a
 * single portable file readable offline.
 *
 * Exported entry points (attached to window.__pageSaver so the markdown
 * and pdf modules can reuse the capture pipeline):
 *   __pageSaver.capture({mode:'full'|'article'}) ->
 *     { html, title, url, filenameBase, doc }  (doc = cleaned Document)
 *   __pageSaver.toDataUrl(string|Blob, mime) -> data: URL string
 * ===================================================================== */

(() => {
  if (window.__pageSaver) return; // already injected

  /* ---------------- utilities ---------------- */

  const FETCH_TIMEOUT_MS = 8000;

  async function fetchAsDataUrl(url, mimeHint) {
    if (!url || /^(data|javascript|mailto|about|chrome|chrome-extension|blob):/i.test(url)) {
      return url || null;
    }
    const abs = new URL(url, document.baseURI).href;
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), FETCH_TIMEOUT_MS);
    try {
      const res = await fetch(abs, { credentials: 'include', signal: ctrl.signal });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      const blob = await res.blob();
      // Re-encode as data: URL (blob->dataURL is a pure page-side operation).
      return await blobToDataUrl(blob, mimeHint);
    } catch (e) {
      console.warn('[page-saver] asset fetch failed:', abs, e.message);
      return null;
    } finally {
      clearTimeout(timer);
    }
  }

  function blobToDataUrl(blob) {
    return new Promise((resolve, reject) => {
      const fr = new FileReader();
      fr.onload = () => resolve(fr.result);
      fr.onerror = () => reject(fr.error);
      fr.readAsDataURL(blob);
    });
  }

  function extOf(url, fallback) {
    try {
      const m = new URL(url, 'https://x.invalid').pathname.match(/\.([a-z0-9]{2,5})$/i);
      if (m) return m[1].toLowerCase();
    } catch { /* ignore */ }
    return fallback || 'bin';
  }

  function guessMime(ext, blobType) {
    if (blobType && !/^text\/plain$|^application\/octet-stream$/.test(blobType)) return blobType;
    const map = {
      png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif',
      webp: 'image/webp', svg: 'image/svg+xml', ico: 'image/x-icon',
      woff: 'font/woff', woff2: 'font/woff2', ttf: 'font/ttf', otf: 'font/otf',
      css: 'text/css', js: 'text/javascript',
    };
    return map[ext] || 'application/octet-stream';
  }

  function sanitizeFilenameBase(title, url) {
    let base = (title || '').trim() || (url || '').replace(/^https?:\/\/[^/]+\//, '');
    base = base.toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 60);
    return base || 'page';
  }

  // Simple concurrency limiter so we do not fire hundreds of parallel fetches.
  async function mapLimit(items, limit, worker) {
    const results = new Array(items.length);
    let next = 0;
    async function run() {
      while (next < items.length) {
        const i = next++;
        results[i] = await worker(items[i], i);
      }
    }
    await Promise.all(Array.from({ length: Math.min(limit, items.length) }, run));
    return results;
  }

  /* ---------------- DOM cleaning ---------------- */

  // Elements never useful in a saved page. Deliberately conservative for
  // "full" mode (we keep most layout containers); "article" mode narrows
  // the root instead of stripping more tags.
  const STRIP_SELECTORS = [
    'script', 'noscript', 'template',
    'nav', 'aside', 'footer',
    'form', 'input', 'textarea', 'select', 'button[type="submit"]',
    'iframe', 'embed', 'object',
    '[role="navigation"]', '[role="banner"]', '[role="contentinfo"]',
    '[aria-hidden="true"]',
    'link[rel="preload"]', 'link[rel="prefetch"]', 'link[rel="manifest"]',
    'link[rel="chrome-webstore-item"]',
    'meta[http-equiv="Content-Security-Policy"]',
    'meta[http-equiv="refresh"]',
    'style[data-emotion]', // CSS-in-JS runtime cache markers
  ];

  function cleanDoc(doc) {
    for (const sel of STRIP_SELECTORS) {
      let els;
      try { els = doc.querySelectorAll(sel); } catch { continue; }
      els.forEach(el => el.remove());
    }
    // Strip all inline event handlers (saved pages must be inert).
    doc.querySelectorAll('*').forEach(el => {
      for (const attr of Array.from(el.attributes)) {
        if (/^on/i.test(attr.name)) el.removeAttribute(attr.name);
      }
      // Kill javascript: URLs.
      if (/^javascript:/i.test(el.getAttribute('href') || '')) el.removeAttribute('href');
      if (/^javascript:/i.test(el.getAttribute('src') || '')) el.removeAttribute('src');
    });
    // Remove HTML comments (conditional hacks, dead code).
    const walker = doc.createTreeWalker(doc.documentElement, NodeFilter.SHOW_COMMENT);
    const comments = [];
    while (walker.nextNode()) comments.push(walker.currentNode);
    comments.forEach(c => c.remove());
    return doc;
  }

  /* ---------------- lazy-load forcing ---------------- */

  // Many pages (Medium included) ship <img> with srcset or a tiny
  // placeholder src + data-attrs holding the real URL. Attempt to
  // materialize the highest-resolution candidate *before* cloning.
  async function forceLazyContent() {
    const scrollH = Math.max(
      document.documentElement.scrollHeight,
      document.body ? document.body.scrollHeight : 0
    );
    // Only pre-scroll long pages, and cap the effort.
    if (scrollH <= window.innerHeight * 1.5) return;

    const step = Math.floor(window.innerHeight * 0.9);
    const maxSteps = 60; // ~60 viewports max
    let y = 0, steps = 0;
    while (y < scrollH && steps < maxSteps) {
      window.scrollTo(0, y);
      await sleep(150);
      y += step;
      steps++;
    }
    window.scrollTo(0, 0);
    await sleep(250);

    // Fire the standard lazy-load events some frameworks listen for.
    try {
      window.dispatchEvent(new Event('resize'));
      window.dispatchEvent(new Event('scroll'));
    } catch { /* ignore */ }
  }

  function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

  /* ---------------- article extraction ---------------- */

  // Heuristic root picker: <article> -> [itemprop=articleBody] -> main ->
  // largest text-heavy <div>. Mirrors what reader modes do.
  function pickArticleRoot(doc) {
    const candidates = [
      doc.querySelector('article'),
      doc.querySelector('[itemprop="articleBody"]'),
      doc.querySelector('main'),
      doc.querySelector('[role="main"]'),
      doc.querySelector('#content, .content, .post, .article-body'),
    ].filter(Boolean);

    let best = null, bestScore = 0;
    for (const el of candidates) {
      const score = scoreRoot(el);
      if (score > bestScore) { best = el; bestScore = score; }
    }
    if (best) return best;

    // Fallback: score every <div> by text length and pick the winner.
    for (const div of doc.querySelectorAll('div')) {
      const score = scoreRoot(div);
      if (score > bestScore) { best = div; bestScore = score; }
    }
    return best || doc.body;
  }

  function scoreRoot(el) {
    if (!el) return 0;
    const text = (el.textContent || '').trim();
    if (!text) return 0;
    let score = text.length;
    const paragraphs = el.querySelectorAll('p').length;
    score += paragraphs * 50;
    // Penalize containers that are mostly links/nav.
    const links = el.querySelectorAll('a').length;
    const linkText = Array.from(el.querySelectorAll('a'))
      .reduce((n, a) => n + (a.textContent || '').length, 0);
    if (linkText > text.length * 0.5) score *= 0.3;
    // Deeply nested everything-catchers get a mild penalty.
    if (el.tagName === 'DIV' && el.querySelectorAll('*').length > 3000) score *= 0.7;
    return score;
  }

  /* ---------------- stylesheet inlining ---------------- */

  // Fetch every same/any-origin stylesheet, resolve its url(...) refs and
  // @import rules relative to the sheet URL, inline them into <style>.
  async function inlineStylesheets(doc) {
    const links = Array.from(doc.querySelectorAll('link[rel~="stylesheet"]'));
    const jobs = links.map(link => async () => {
      const href = link.getAttribute('href');
      if (!href) return;
      try {
        const abs = new URL(href, document.baseURI).href;
        let css = await fetchText(abs);
        css = await inlineCssImports(css, abs); // resolve @import chains first
        const resolved = await resolveCssUrls(css, abs);
        const style = doc.createElement('style');
        style.setAttribute('data-pagesaver-src', abs);
        style.textContent = resolved;
        link.replaceWith(style);
      } catch (e) {
        console.warn('[page-saver] stylesheet failed:', href, e.message);
        link.remove(); // keep a broken link out of the export
      }
    });
    await mapLimit(jobs, 4, job => job());
  }

  async function fetchText(url) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), FETCH_TIMEOUT_MS);
    try {
      const res = await fetch(url, { credentials: 'include', signal: ctrl.signal });
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return await res.text();
    } finally {
      clearTimeout(timer);
    }
  }

  // Rewrite url(...) refs and @imports in CSS to data: URLs (or absolute
  // URLs when inlining fails). sheetUrl is the stylesheet's own absolute
  // URL, used to resolve relative refs.
  async function resolveCssUrls(css, sheetUrl) {
    // Strip sourcemap comments first (they can contain dangling urls).
    css = css.replace(/\/\*#\s*sourceMappingURL=[^*]*\*\//g, '');

    // url(...) without quotes, single, or double quotes.
    const urlRe = /url\(\s*(['"]?)([^'")]+)\1\s*\)/gi;
    const tasks = [];
    css.replace(urlRe, (m, q, ref) => {
      if (!/^data:|^about:|^#/i.test(ref)) {
        tasks.push({ ref: ref.trim(), m, q });
      }
      return m;
    });

    const seen = new Map();
    const resolved = await mapLimit(tasks, 6, async ({ ref }) => {
      if (seen.has(ref)) return seen.get(ref);
      const abs = new URL(ref, sheetUrl).href;
      const out = await fetchAsDataUrl(abs) || abs; // fall back to absolute URL
      seen.set(ref, out);
      return out;
    });

    let i = 0;
    css = css.replace(urlRe, (m, q, ref) => {
      if (/^data:|^about:|^#/i.test(ref)) return m;
      const out = resolved[i++];
      if (!out) return m;
      return `url("${String(out).replace(/"/g, '\\"')}")`;
    });

    // @import "sheet.css"; -> drop; we already inline the importing tree
    // lazily: imports *within* fetched sheets are resolved by recursion.
    css = css.replace(/@import\s+[^;]+;/g, '');
    return css;
  }

  // Recursively fetch @import-ed sheets inside a CSS string.
  async function inlineCssImports(css, sheetUrl, depth = 0) {
    if (depth > 3) return css;
    // Mask comment bodies first: an @import mentioned inside /* ... */
    // must not be resolved (it may swallow real rules up to the next ;).
    css = css.replace(/\/\*[\s\S]*?\*\//g, '');
    const importRe = /@import\s+(?:url\()?\s*['"]?([^'")\s]+)['"]?\s*\)?\s*;/gi;
    let m;
    const imports = [];
    while ((m = importRe.exec(css))) imports.push(m);
    for (const im of imports) {
      try {
        const abs = new URL(im[1], sheetUrl).href;
        let sub = await fetchText(abs);
        sub = await inlineCssImports(sub, abs, depth + 1);
        sub = await resolveCssUrls(sub, abs);
        css = css.replace(im[0], sub);
      } catch (e) {
        console.warn('[page-saver] @import failed:', im[1], e.message);
        css = css.replace(im[0], '');
      }
    }
    return css;
  }

  /* ---------------- image inlining ---------------- */

  async function inlineImages(doc) {
    const imgs = Array.from(doc.querySelectorAll('img'));
    await mapLimit(imgs, 6, async img => {
      // Prefer the largest srcset candidate if present.
      const best = bestSrcset(img) ||
                   img.getAttribute('data-src') ||
                   img.getAttribute('data-original') ||
                   img.currentSrc ||
                   img.getAttribute('src');
      if (!best) { img.remove(); return; }
      if (best.startsWith('data:')) { img.setAttribute('src', best); return; }
      const dataUrl = await fetchAsDataUrl(best);
      if (dataUrl) {
        img.setAttribute('src', dataUrl);
      } else {
        // Fall back to an absolute URL so the export at least renders online.
        try { img.setAttribute('src', new URL(best, document.baseURI).href); } catch { img.remove(); }
      }
      // Drop attributes that reference now-dead responsive machinery.
      img.removeAttribute('srcset');
      img.removeAttribute('data-src');
      img.removeAttribute('data-original');
      img.removeAttribute('loading');
      img.removeAttribute('sizes');
    });

    // <picture><source srcset=...></picture> -> keep only the <img> child.
    doc.querySelectorAll('picture source').forEach(s => s.remove());
  }

  function bestSrcset(img) {
    const ss = img.getAttribute('srcset') || img.getAttribute('data-srcset');
    if (!ss) return null;
    let best = null, bestW = -1;
    for (const part of ss.split(',')) {
      const bits = part.trim().split(/\s+/);
      const url = bits[0];
      const w = bits[1] ? parseFloat(bits[1]) : 1;
      if (!url) continue;
      if (w > bestW) { bestW = w; best = url; }
    }
    return best;
  }

  /* ---------------- assembly ---------------- */

  async function capture({ mode } = {}) {
    const startedAt = Date.now();

    // 1. Force lazy content (pre-scroll) on long pages.
    await forceLazyContent();

    // 2. Clone the entire live DOM; we never touch the page itself.
    const clone = document.documentElement.cloneNode(true);
    const doc = document.implementation.createHTMLDocument(document.title || 'Page');
    doc.documentElement.replaceWith(clone);
    cleanDoc(doc);

    // 3. Narrow to article root if requested.
    if (mode === 'article') {
      const root = pickArticleRoot(doc);
      if (root && root !== doc.body) {
        const body = doc.createElement('body');
        const wrap = doc.createElement('article');
        wrap.setAttribute('data-pagesaver-root', 'article');
        wrap.appendChild(root.cloneNode(true));
        body.appendChild(wrap);
        doc.documentElement.replaceChild(body, doc.documentElement.lastElementChild);
      }
    }

    // 4. Inline assets (works on the clone; fetches run in page origin).
    await inlineStylesheets(doc);
    await inlineImages(doc);

    // 5. Absolutify remaining hrefs so links still work.
    doc.querySelectorAll('a[href]').forEach(a => {
      const href = a.getAttribute('href');
      if (href && !/^(data:|#|javascript:|mailto:|tel:)/i.test(href)) {
        try { a.setAttribute('href', new URL(href, document.baseURI).href); } catch { /* keep */ }
      }
    });

    // 6. Stamp provenance meta.
    addProvenance(doc, mode, startedAt);

    const html = serializeDoc(doc);
    return {
      html,
      title: document.title || '',
      url: location.href,
      filenameBase: sanitizeFilenameBase(document.title, location.href),
      doc,
    };
  }

  function addProvenance(doc, mode, startedAt) {
    const meta = doc.createElement('meta');
    meta.setAttribute('name', 'generator');
    meta.setAttribute('content', 'page-saver-chrome 0.1.0');
    doc.head.appendChild(meta);

    const src = doc.createElement('meta');
    src.setAttribute('name', 'source-url');
    src.setAttribute('content', location.href);
    doc.head.appendChild(src);

    const modeMeta = doc.createElement('meta');
    modeMeta.setAttribute('name', 'pagesaver-mode');
    modeMeta.setAttribute('content', mode || 'full');
    doc.head.appendChild(modeMeta);

    const dateMeta = doc.createElement('meta');
    dateMeta.setAttribute('name', 'pagesaver-date');
    dateMeta.setAttribute('content', new Date(startedAt).toISOString());
    doc.head.appendChild(dateMeta);
  }

  function serializeDoc(doc) {
    const dt = doc.doctype ? `<!DOCTYPE ${doc.doctype.name}>\n` : '';
    return dt + doc.documentElement.outerHTML;
  }

  /* ---------------- public API ---------------- */

  window.__pageSaver = {
    capture,
    toDataUrl: blobToDataUrl,
    fetchAsDataUrl,
    sanitizeFilenameBase,
  };

  /* ---------------- message dispatch ---------------- */

  // The background SW injects capture.js (+ format-specific files) then
  // sends 'capture'. Each format module registers a handler for its
  // format name on __pageSaver.handlers; we dispatch here so all message
  // wiring lives in one place.
  chrome.runtime.onMessage.addListener((request, _sender, sendResponse) => {
    if (request?.action !== 'capture') return;
    const handler = (window.__pageSaver.handlers || {})[request.format];
    if (!handler) {
      sendResponse({ ok: false, error: 'No handler for format ' + request.format });
      return;
    }
    Promise.resolve()
      .then(() => handler({ mode: request.mode }))
      .then(result => sendResponse({ ok: true, ...result }))
      .catch(e => {
        console.error('[page-saver] capture failed', e);
        sendResponse({ ok: false, error: String(e && e.message || e) });
      });
    return true; // async
  });
})();