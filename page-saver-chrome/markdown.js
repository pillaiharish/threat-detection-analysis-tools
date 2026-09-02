/* =====================================================================
 * Page Saver - markdown.js (injected after capture.js)
 *
 * Registers the 'md' handler on __pageSaver.handlers. Reuses capture.js's
 * pipeline (which already inlined images as data: URLs), extracts the
 * content root, and converts it to GitHub-Flavored Markdown via the
 * vendored Turndown + turndown-plugin-gfm.
 * ===================================================================== */

(() => {
  if (!window.__pageSaver) return;
  window.__pageSaver.handlers = window.__pageSaver.handlers || {};
  if (window.__pageSaver.handlers.md) return; // idempotent injection

  function buildMarkdown(result) {
    const doc = result.doc;
    const root = pickMarkdownRoot(doc);

    const turndown = new TurndownService({
      headingStyle: 'atx',
      codeBlockStyle: 'fenced',
      bulletListMarker: '-',
      emDelimiter: '*',
      hr: '---',
      br: '  \n',
    });

    // GFM: tables, strikethrough, task lists, highlighted code blocks.
    turndown.use(turndownPluginGfm.gfm);

    // Drop elements Turndown should not even descend into.
    turndown.remove(['script', 'style', 'noscript', 'template', 'iframe',
                     'nav', 'aside', 'form', 'button', 'svg']);

    // Figures: render as image + caption on its own line.
    turndown.addRule('figure', {
      filter: 'figure',
      replacement: (content, node) => {
        const img = node.querySelector('img');
        const figcaption = node.querySelector('figcaption');
        const alt = (img && img.getAttribute('alt')) || '';
        const src = (img && img.getAttribute('src')) || '';
        const cap = figcaption ? figcaption.textContent.trim() : '';
        let out = '';
        if (src) out += `![${alt || cap || 'image'}](${src})\n\n`;
        if (cap) out += `*${cap}*\n\n`;
        return out || content;
      },
    });

    // Code blocks: preserve the language class <code class="language-x">.
    turndown.addRule('fencedCodeBlock', {
      filter: node => node.nodeName === 'PRE' &&
                      node.firstChild && node.firstChild.nodeName === 'CODE',
      replacement: (_content, node) => {
        const code = node.firstChild;
        const m = (code.className || '').match(/language-([\w+#-]+)/);
        const lang = m ? m[1] : '';
        const text = code.textContent.replace(/\n$/, '');
        return '```' + lang + '\n' + text + '\n```\n\n';
      },
    });

    let md = turndown.turndown(root);

    // Collapse 3+ blank lines down to one.
    md = md.replace(/\n{3,}/g, '\n\n').trim() + '\n';

    // Front matter with provenance.
    const header =
      `# ${result.title || 'Untitled page'}\n\n` +
      `> Saved from ${result.url} on ${new Date().toISOString()}\n\n---\n\n`;

    return header + md;
  }

  // For markdown, always use article extraction if the page has a clear
  // article container; otherwise fall back to body. Full-page markdown of
  // a modern web app is mostly noise, so this differs from HTML mode.
  function pickMarkdownRoot(doc) {
    const candidates = [
      doc.querySelector('article'),
      doc.querySelector('[itemprop="articleBody"]'),
      doc.querySelector('main'),
      doc.querySelector('[role="main"]'),
    ].filter(Boolean);
    for (const el of candidates) {
      if ((el.textContent || '').trim().length > 200) return el;
    }
    return doc.body || doc.documentElement;
  }

  window.__pageSaver.handlers.md = async ({ mode }) => {
    // Reuse the shared capture (image inlining etc.).
    const result = await window.__pageSaver.capture({ mode: mode === 'article' ? 'article' : 'full' });
    const md = buildMarkdown(result);
    const blob = new Blob([md], { type: 'text/markdown' });
    const dataUrl = await window.__pageSaver.toDataUrl(blob);
    return {
      dataUrl,
      filename: result.filenameBase + '.md',
      bytes: md.length,
    };
  };
})();