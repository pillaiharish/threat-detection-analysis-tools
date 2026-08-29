/* =====================================================================
 * ChatGPT Full Conversation Exporter - content script
 *
 * Exports the currently open ChatGPT conversation to a downloadable ZIP.
 * Supported formats (one per click, chosen in the popup):
 *   - html  : self-contained, styled, offline-readable HTML
 *   - md    : Markdown
 *   - json  : structured JSON
 *   - pdf   : multi-page PDF (via lazily injected html2canvas + jsPDF)
 *
 * Every format produces:
 *   <conversationId>/
 *   ├── conversation.<ext>
 *   └── attachments/
 *       ├── image-1.jpeg
 *       ├── file-1.<ext>
 *       └── ...
 * packaged as <conversationId>.zip
 * ===================================================================== */

const ATTACHMENT_DIR = 'attachments';

/* ----------- URL / ID helpers --------------------------------------- */

function getConversationIdFromUrl() {
  const parts = window.location.pathname.split('/').filter(Boolean);
  return parts[parts.length - 1] || 'chatgpt-conversation';
}

function getChatContainer() {
  return document.querySelector('main') ||
         document.querySelector('#thread') ||
         document.querySelector('[data-testid^="conversation-turn-"]')?.closest(
           '[class*="thread"], [class*="composer-parent"]'
         );
}

/* ----------- DOM cleaning ------------------------------------------ */

// Elements that must never appear in the export.
const STRIP_SELECTORS = [
  // composer / input chrome
  'form',
  'textarea',
  '[aria-label="Start Voice"]',
  '[aria-label="Send prompt"]',
  '#upload-photos',
  '#upload-camera',
  '[data-testid="composer"]',
  '.wcDTda_fallbackTextarea',
  // action buttons on each turn
  '[data-testid="copy_button"]',
  '[data-testid="regenerate_button"]',
  '[data-testid="edit_button"]',
  '[data-testid="collapsible-user-message-toggle"]',
  'button[aria-label*="Copy"]',
  'button[aria-label*="Regenerate"]',
  'button[aria-label*="Edit"]',
  'button[aria-label*="Read aloud"]',
  'button[aria-label*="Good response"]',
  'button[aria-label*="Bad response"]',
  'button[aria-label="Run code"]',
  // new ChatGPT reasoning-trace UI (collapsible "Thinking" panel)
  'div.fKQ0lq_Layou',
  'div[class*="fKQ0lq_Layout"]',
  // image "open modal" buttons (we keep the wrapped <img> only)
  'button[aria-label^="Open image "]',
  // message-action bars (the div that wraps copy/regenerate/etc per turn)
  '[aria-label="Your message actions"]',
  '[aria-label="Response actions"]',
  // sources panel wrapper at the end of assistant turns
  // (keeps inline [1][2] citation chips inside the bubble text)
  '[aria-label="Sources"]',
  // citation-chip favicon imgs (decorative; we keep the surrounding <a> text,
  // just drop the favicon so collectAttachments doesn't try to CORS-fetch it)
  'img[src*="google.com/s2/favicons"]',
  'img[src*="gravatar.com/avatar"]',
  'img[src*="/favicon"]',
  // sidebar / nav
  'nav',
  'aside',
  '[data-testid="sidebar"]',
  // tooltips / popovers
  '[popover]',
  '[role="tooltip"]',
];

function stripDeadElements(root) {
  // Unwrap images from their "open-modal" button wrappers BEFORE the button loop
  // runs, so the <img> itself survives.
  root.querySelectorAll('button[aria-label^="Open image "]').forEach(btn => {
    const img = btn.querySelector('img');
    if (img) btn.replaceWith(img);
  });

  // Remove the new "Worked for Nm Ns" reasoning-time buttons and the
  // accompanying collapsible reasoning-trace div that immediately follows.
  // Run this before STRIP_SELECTORS so :has()-style sibling matching still
  // works even on browsers where :has() is unreliable.
  root.querySelectorAll('button').forEach(b => {
    if (/^\s*Worked for \d+m \d+s\s*$/.test(b.textContent)) {
      const next = b.nextElementSibling;
      if (next && (next.matches('div.fKQ0lq_Layou') ||
                   next.matches('div[class*="fKQ0lq_Layout"]') ||
                   /fKQ0lq_Layout/.test(next.className || ''))) {
        next.remove();
      }
      b.remove();
    }
  });

  for (const sel of STRIP_SELECTORS) {
    root.querySelectorAll(sel).forEach(el => el.remove());
  }
  // sr-only "You said:" / "ChatGPT said:" headers - capture then drop
  root.querySelectorAll('h4.sr-only, h2.sr-only').forEach(el => el.remove());
  // broken svg sprite <use href="/cdn/..."> - remove the whole <svg>
  root.querySelectorAll('use[href^="/cdn/"], use[href^="cdn/"]').forEach(u => {
    const svg = u.closest('svg');
    if (svg) svg.remove();
  });
  // leftover empty buttons (no text, no images)
  root.querySelectorAll('button').forEach(b => {
    if (!b.textContent.trim() && !b.querySelector('img')) b.remove();
  });

  // Final pass: scrub residual UI text nodes that survived element-level removal.
  stripResidualUiText(root);
}

// Remove specific UI-text artifacts from text nodes within cgpt-bubbles.
// We only touch text inside .cgpt-bubbles to avoid clobbering structural labels.
function stripResidualUiText(root) {
  const bubbleSelector = '.cgpt-bubble';
  const bubbles = root.querySelectorAll(bubbleSelector);
  if (!bubbles.length) return;

  // Strings that are always safe to drop when they're the entire text content
  // of a node (e.g. inside a leftover <span> or <div>):
  const exactDrop = [
    /^Worked for \d+m \d+s$/,
    /^Show more$/,
    /^Show less$/,
    /^Read more$/,
    /^Suggest edits$/,
    /^Sources$/,
  ];
  // Regex applied to the END of an assistant bubble: trailing "Sources" or
  // trailing "Show moreShow less"-style concatenated junk.
  const trailingDrop = /(?:Sources|Show moreShow less|Show lessShow more)$/;

  const walker = (root, cb) => {
    const nw = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
    const nodes = [];
    while (nw.nextNode()) nodes.push(nw.currentNode);
    nodes.forEach(cb);
  };

  bubbles.forEach(bubble => {
    walker(bubble, (tn) => {
      let v = tn.nodeValue;
      if (!v || !v.trim()) return;
      // whole-node drop
      const trimmed = v.trim();
      for (const re of exactDrop) {
        if (re.test(trimmed)) { tn.nodeValue = ''; return; }
      }
      // trailing junk removal on the bubble's last meaningful text node
      // (we apply the regex only to the last non-empty text node of the bubble)
    });
    // apply trailing-drop only to the last non-empty text node in the bubble
    const lastTn = (() => {
      const nw = document.createTreeWalker(bubble, NodeFilter.SHOW_TEXT, null);
      let last = null, cur;
      while ((cur = nw.nextNode())) {
        if (cur.nodeValue && cur.nodeValue.trim()) last = cur;
      }
      return last;
    })();
    if (lastTn && trailingDrop.test(lastTn.nodeValue)) {
      lastTn.nodeValue = lastTn.nodeValue.replace(trailingDrop, '');
    }
  });
}

function roleOfTurn(turn) {
  const author = turn.querySelector('[data-message-author-role]');
  if (author) return author.getAttribute('data-message-author-role');
  if (turn.hasAttribute('data-turn')) return turn.getAttribute('data-turn');
  if (turn.querySelector('[data-message-author-role="user"]')) return 'user';
  return 'assistant';
}

function labelTurns(root) {
  root.querySelectorAll('[data-testid^="conversation-turn-"]').forEach(turn => {
    // Idempotent: skip turns that we've already labelled (e.g. re-running on a
    // previously-exported DOM whose testid we already stripped on a prior pass).
    if (turn.classList.contains('cgpt-turn')) return;
    const role = roleOfTurn(turn) || 'assistant';
    turn.classList.add('cgpt-turn', `cgpt-turn-${role}`);
    turn.removeAttribute('data-testid');
    turn.removeAttribute('data-turn-id');
    turn.removeAttribute('data-turn-id-container');
    turn.removeAttribute('data-is-intersecting');
  });
}

/* ----------- Attachment collection ---------------------------------- */

function extFromUrl(url, fallback = 'jpeg') {
  try {
    const u = new URL(url, window.location.href);
    const path = u.pathname;
    const m = path.match(/\.([a-z0-9]{2,5})$/i);
    if (m) return m[1].toLowerCase();
  } catch {}
  return fallback;
}

function extFromBlob(blob, fallback = 'bin') {
  const map = {
    'image/jpeg': 'jpg', 'image/jpg': 'jpg', 'image/png': 'png',
    'image/gif': 'gif', 'image/webp': 'webp', 'image/svg+xml': 'svg',
    'application/pdf': 'pdf', 'text/csv': 'csv', 'application/json': 'json',
    'text/plain': 'txt', 'application/octet-stream': null,
  };
  if (blob && blob.type && map[blob.type]) return map[blob.type];
  return fallback;
}

async function fetchBlob(url) {
  const res = await fetch(url, { credentials: 'include' });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.blob();
}

function sanitizeFilename(name) {
  return name.replace(/[^a-zA-Z0-9._-]+/g, '_').slice(0, 80) || 'file';
}

/**
 * Walk the cleaned DOM, fetch every binary asset, return:
 *   { attachments: [{blob, localPath, originalRef, kind, refAttr, element}],
 *     rewrites: [{element, attr, localPath}] }
 * Side-effects: nothing is mutated in `root` here; rewriting happens after
 * success so partial-failure leaves the original src/href intact.
 */
async function collectAttachments(root) {
  const attachments = [];
  let imgIdx = 0, fileIdx = 0;

  // Defensive filter: even if a favicon/UI img slips past STRIP_SELECTORS, skip
  // it before fetch. These are cross-origin and CORS-fail, and even if they
  // succeeded they'd pollute the ZIP with decorative 32x32 icons.
  const SKIP_IMG_PATTERNS = [
    /google\.com\/s2\/favicons/i,
    /gravatar\.com\/avatar/i,
    /\/favicon/i,
    /^chrome:/i,
    /^chrome-extension:/i,
  ];

  // Images
  const imgs = Array.from(root.querySelectorAll('img'));
  for (const img of imgs) {
    const src = img.getAttribute('src') || img.getAttribute('data-src');
    if (!src || src.startsWith('data:')) continue;
    if (SKIP_IMG_PATTERNS.some(re => re.test(src))) continue;
    try {
      const blob = await fetchBlob(src);
      const ext = extFromBlob(blob) || extFromUrl(src, 'jpeg');
      imgIdx += 1;
      const filename = `image-${imgIdx}.${ext}`;
      const localPath = `${ATTACHMENT_DIR}/${filename}`;
      attachments.push({
        blob, localPath, originalRef: src,
        kind: 'image', refAttr: 'src', element: img, filename,
      });
    } catch (e) {
      console.warn('[cgpt-export] image fetch failed', src, e.message);
    }
  }

  // Downloadable links: <a download>, or links pointing to backend-api/estuary
  const anchors = Array.from(root.querySelectorAll('a'));
  for (const a of anchors) {
    const href = a.getAttribute('href');
    if (!href || href.startsWith('#') || href.startsWith('data:')) continue;
    const isDownload = a.hasAttribute('download') ||
                       /backend-api\/estuary|files|file_/.test(href);
    if (!isDownload) continue;
    try {
      const blob = await fetchBlob(href);
      const hint = a.getAttribute('download') || sanitizeFilename(a.textContent.trim()) || 'file';
      const ext = extFromBlob(blob) || extFromUrl(href, 'bin');
      fileIdx += 1;
      const filename = `${hint.replace(/\.[a-z0-9]+$/i, '')}.${ext}`;
      const localPath = `${ATTACHMENT_DIR}/${filename}`;
      attachments.push({
        blob, localPath, originalRef: href,
        kind: 'file', refAttr: 'href', element: a, filename,
      });
    } catch (e) {
      console.warn('[cgpt-export] file fetch failed', href, e.message);
    }
  }

  return attachments;
}

function applyRewrites(attachments) {
  for (const a of attachments) {
    a.element.setAttribute(a.refAttr, a.localPath);
  }
}

/* ----------- Header ----------------------------------------------- */

function buildHeaderDom(doc, conversationId, exportedAt, sourceURL) {
  const header = doc.createElement('div');
  header.className = 'cgpt-header';
  header.innerHTML =
    `<h1>ChatGPT Conversation</h1>` +
    `<div class="cgpt-meta">` +
    `<div><strong>Conversation:</strong> <code>${escapeHtml(conversationId)}</code></div>` +
    `<div><strong>Exported:</strong> ${escapeHtml(exportedAt)}</div>` +
    `<div><strong>Source:</strong> <a href="${escapeAttr(sourceURL)}">${escapeHtml(sourceURL)}</a></div>` +
    `</div>`;
  return header;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}
function escapeAttr(s) { return escapeHtml(s); }

/* ----------- HTML builder ------------------------------------------ */

const EXPORT_CSS = `
:root { color-scheme: light; }
* { box-sizing: border-box; }
body {
  background: #f7f7f8; color: #1f2328; margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif;
  font-size: 16px; line-height: 1.6;
}
.cgpt-header {
  background: #fff; border-bottom: 1px solid #e5e5e5; padding: 24px 32px;
}
.cgpt-header h1 { margin: 0 0 8px; font-size: 22px; font-weight: 600; }
.cgpt-meta { font-size: 13px; color: #57606a; display: flex; flex-direction: column; gap: 2px; }
.cgpt-meta a { color: #0969da; word-break: break-all; }
.chat-export { max-width: 820px; margin: 0 auto; padding: 24px 16px 80px; display: flex; flex-direction: column; gap: 24px; }
.cgpt-turn { padding: 0; }
.cgpt-turn-user .cgpt-bubble {
  background: #e9f0ff; border-radius: 14px; padding: 14px 18px; margin-left: 12%;
  /* display:block (not inline-block) so html2canvas paints the bubble's
     background across the element's full scrollHeight. With inline-block and
     a max-width, html2canvas 1.4.1 only fills the background under the
     element's first line box, leaving long user messages (questions attached
     to uploaded images, etc.) visually un-bubbled and making the rendered
     text hard to read in the PDF. We still cap the bubble width via max-width
     so it doesn't span the full container. */
  display: block; max-width: 88%;
}
.cgpt-turn-assistant .cgpt-bubble {
  background: #fff; border: 1px solid #e5e5e5; border-radius: 14px; padding: 16px 20px;
}
.cgpt-role {
  font-size: 12px; font-weight: 600; color: #57606a; margin: 0 0 6px 4px;
  text-transform: uppercase; letter-spacing: 0.04em;
}
.cgpt-turn pre, .cgpt-turn code {
  font-family: "SFMono-Regular", Menlo, Consolas, monospace;
  font-size: 13.5px;
}
.cgpt-turn pre {
  background: #f4f4f4; padding: 12px 14px; border-radius: 8px;
  overflow-x: auto; margin: 10px 0;
}
.cgpt-turn code { background: #f4f4f4; padding: 2px 5px; border-radius: 4px; }
.cgpt-turn pre code { background: none; padding: 0; }
.cgpt-turn img { max-width: 100%; height: auto; border-radius: 8px; margin: 6px 0; }
.cgpt-turn a { color: #0969da; }
.cgpt-turn ul, .cgpt-turn ol { padding-left: 24px; }
.cgpt-turn table { border-collapse: collapse; margin: 10px 0; }
.cgpt-turn th, .cgpt-turn td { border: 1px solid #d0d7de; padding: 6px 12px; }
.cgpt-turn blockquote { border-left: 3px solid #d0d7de; margin: 8px 0; padding: 4px 14px; color: #57606a; }
.cgpt-turn-user .cgpt-bubble figure { margin: 8px 0; }
.cgpt-turn-user .cgpt-bubble figure figcaption { font-size: 12px; color: #57606a; margin-bottom: 4px; }
`;

function wrapBubbles(root) {
  root.querySelectorAll('.cgpt-turn').forEach(turn => {
    // Idempotent: if this turn already has a .cgpt-bubble (e.g. re-running on a
    // previously-exported DOM), leave it alone.
    if (turn.querySelector(':scope > .cgpt-bubble')) return;
    const role = turn.classList.contains('cgpt-turn-user') ? 'user' : 'assistant';
    const roleLabel = document.createElement('div');
    roleLabel.className = 'cgpt-role';
    roleLabel.textContent = role === 'user' ? 'You' : 'ChatGPT';
    const bubble = document.createElement('div');
    bubble.className = 'cgpt-bubble';
    while (turn.firstChild) bubble.appendChild(turn.firstChild);
    turn.innerHTML = '';
    turn.appendChild(roleLabel);
    turn.appendChild(bubble);
  });
}

function buildHtmlString(root, conversationId, exportedAt, sourceURL) {
  const header = buildHeaderDom(document, conversationId, exportedAt, sourceURL);
  const wrap = document.createElement('div');
  wrap.className = 'chat-export';
  wrap.appendChild(header);
  // Clone children so callers can reuse `root` for other builders.
  for (const child of Array.from(root.childNodes)) {
    wrap.appendChild(child.cloneNode(true));
  }

  const doc = document.createElement('html');
  doc.innerHTML =
    `<!DOCTYPE html>` +
    `<html lang="en"><head>` +
    `<meta charset="UTF-8">` +
    `<meta name="viewport" content="width=device-width, initial-scale=1">` +
    `<title>ChatGPT Conversation ${escapeHtml(conversationId)}</title>` +
    `<style>${EXPORT_CSS}</style>` +
    `</head><body>${wrap.outerHTML}</body></html>`;
  return doc.outerHTML;
}

/* ----------- Markdown builder -------------------------------------- */

// Escape only the characters CommonMark truly requires mid-line.
// We deliberately DO NOT escape . - ! | in plain text: those only matter at
// line-start positions (which we handle separately), so escaping them
// everywhere would corrupt "15-45 min" -> "15\-45 min" and would mangle
// literal markdown tables authored as text by ChatGPT ("| a | b |").
function mdEscape(s) {
  return s.replace(/[\\`*_{}\[\]()#+>]/g, c => '\\' + c);
}

// Escape a single markdown line in a way that's safe at line-start position:
// leading whitespace + one of [-+*>] would render as a list/quote, so escape
// the trigger char. We deliberately do NOT escape `#` here: literal markdown
// authored as text by ChatGPT uses `## Heading` and we want those to render
// as actual headings, not be escaped to `\## Heading`.
function mdEscapeLine(line) {
  return line.replace(/^(\s*)([-+*>])/, (m, ws, ch) => `${ws}\\${ch}`);
}

// Detect whether a paragraph's text contains a literal markdown table
// (ChatGPT sometimes writes tables as raw `| a | b |` text inside a <p>).
// If so, return the raw text so the | separators survive untouched.
function maybeLiteralMarkdownTable(text) {
  // Header row + separator + 1+ data rows.
  const re = /^[^\S\r\n]*\|[^\n]+\|[^\S\r\n]*\n[^\S\r\n]*\|[\s:|-]+\|[^\S\r\n]*(\n[^\S\r\n]*\|[^\n]+\|[^\S\r\n]*)+$/m;
  return re.test(text) ? text : null;
}

// Detect "literal markdown body": a multi-line preformatted text block authored
// by ChatGPT (often inside a whitespace-pre-wrap <div>). When this returns true
// we pass the text through UNSCathed so its markdown survives.
function isLiteralMarkdownText(text) {
  if (!text.includes('\n')) return false;
  // any of these patterns across lines means ChatGPT wrote literal markdown:
  return /^#{1,6}\s/m.test(text)               // headings
      || /^[-*+]\s/m.test(text)                // list items
      || /\n\|[^\n]+\|\s*\n\|[\s:|-]+\|/m.test(text)  // literal tables
      || /```/m.test(text)                      // code fences
      || /^>\s/m.test(text);                    // blockquotes
}

function nodeToMarkdown(node) {
  if (node.nodeType === Node.TEXT_NODE) {
    // Collapse horizontal whitespace; preserve newlines (ChatGPT sometimes
    // authors literal markdown inside whitespace-pre-wrap divs).
    let t = node.textContent
      .replace(/[ \t]+/g, ' ')
      .replace(/\n[ \t]*/g, '\n');
    // Trim leading whitespace only when this is the first child of its parent
    // (i.e. at the start of an inline run, the space is meaningless); trailing
    // whitespace only when this is the last child. Internal spaces between
    // adjacent inline elements like <strong>X:</strong> text are preserved so
    // we don't get "**X:**text" where the source was "<strong>X:</strong> text".
    const parent = node.parentElement;
    if (parent) {
      if (node.previousSibling === null) t = t.replace(/^\s+/, '');
      if (node.nextSibling === null) t = t.replace(/\s+$/, '');
    } else {
      t = t.trim();
    }
    // If this text node is a preformatted chunk authored as literal markdown,
    // pass through untouched — escaping would destroy the markdown structure.
    if (isLiteralMarkdownText(t)) return t;
    return mdEscape(t);
  }
  if (node.nodeType !== Node.ELEMENT_NODE) return '';
  const tag = node.tagName.toLowerCase();
  const kids = () => Array.from(node.childNodes).map(nodeToMarkdown).join('');

  switch (tag) {
    case 'br': return '  \n';
    case 'p': {
      // Pass through literal markdown tables authored as text by ChatGPT.
      const raw = node.textContent;
      const table = maybeLiteralMarkdownTable(raw);
      if (table) return table + '\n\n';
      return kids() + '\n\n';
    }
    case 'strong': case 'b': return `**${kids()}**`;
    case 'em': case 'i': return `*${kids()}*`;
    case 'code': {
      if (node.parentElement && node.parentElement.tagName.toLowerCase() === 'pre') return kids();
      return '`' + kids() + '`';
    }
    case 'pre': {
      const code = node.querySelector('code');
      const lang = code?.getAttribute('data-language') ||
                   node.getAttribute('data-language') || '';
      const text = code ? code.textContent : node.textContent;
      return '```' + lang + '\n' + text.replace(/\n$/, '') + '\n```\n\n';
    }
    case 'a': {
      const href = node.getAttribute('href') || '';
      const text = kids();
      return `[${text}](${href})`;
    }
    case 'img': {
      const alt = node.getAttribute('alt') || '';
      const src = node.getAttribute('src') || '';
      return `![${alt}](${src})`;
    }
    case 'ul': return Array.from(node.children)
      .map(li => `- ${nodeToMarkdown(li).trim()}`).join('\n') + '\n\n';
    case 'ol': return Array.from(node.children)
      .map((li, i) => `${i + 1}. ${nodeToMarkdown(li).trim()}`).join('\n') + '\n\n';
    case 'li': return kids();
    case 'h1': return `# ${kids()}\n\n`;
    case 'h2': return `## ${kids()}\n\n`;
    case 'h3': return `### ${kids()}\n\n`;
    case 'h4': return `#### ${kids()}\n\n`;
    case 'h5': return `##### ${kids()}\n\n`;
    case 'h6': return `###### ${kids()}\n\n`;
    case 'blockquote': return '> ' + kids().trim().replace(/\n/g, '\n> ') + '\n\n';
    case 'table': return tableToMarkdown(node) + '\n\n';
    case 'div': case 'section': case 'span': {
      // Some ChatGPT tables are wrapped in a <div> containing raw text. Try the
      // literal-table pass-through before recursing into children.
      const raw = node.textContent;
      const table = maybeLiteralMarkdownTable(raw);
      if (table) return table + '\n\n';
      return kids();
    }
    case 'button': case 'svg': return '';
    default: return kids();
  }
}

function tableToMarkdown(table) {
  const rows = Array.from(table.querySelectorAll('tr'));
  if (!rows.length) return '';
  const cells = rows.map(r => Array.from(r.querySelectorAll('th,td')).map(c => c.textContent.trim()));
  const header = cells[0];
  const sep = header.map(() => '---');
  const lines = [
    `| ${header.join(' | ')} |`,
    `| ${sep.join(' | ')} |`,
    ...cells.slice(1).map(r => `| ${r.join(' | ')} |`),
  ];
  return lines.join('\n');
}

function buildMarkdownString(root, conversationId, exportedAt, sourceURL) {
  const lines = [];
  lines.push(`# ChatGPT Conversation`);
  lines.push('');
  lines.push(`- **Conversation ID:** \`${conversationId}\``);
  lines.push(`- **Exported:** ${exportedAt}`);
  lines.push(`- **Source:** ${sourceURL}`);
  lines.push('');
  lines.push('---');
  lines.push('');

  root.querySelectorAll('.cgpt-turn').forEach(turn => {
    const role = turn.classList.contains('cgpt-turn-user') ? 'You' : 'ChatGPT';
    lines.push(`### ${role}`);
    lines.push('');
    // Use :scope so we get the direct child bubble, not a nested one inside
    // any re-processed DOM.
    const bubble = turn.querySelector(':scope > .cgpt-bubble') || turn;
    lines.push(nodeToMarkdown(bubble));
    lines.push('');
  });

  // Apply line-start escaping to each line in the assembled body (everything
  // after the header block we just built). The header lines above are already
  // safe (they start with # / - / ---). Skipping them keeps "### You" / "### ChatGPT"
  // looking clean instead of "###\ You" etc. Since mdEscape already escaped
  // mid-line special chars via nodeToMarkdown, we only need to escape lines whose
  // very first non-whitespace char is a markdown list/blockquote trigger.
  // We also skip lines starting with `#` (headings) and `- ` (intentional list
  // items in our header block) so we don't clobber meaningful markdown.
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i];
    // Skip our own meaningful header lines:
    // - "# ChatGPT Conversation" (line 0)
    // - "---" separator
    // - "- **Conversation ID:**" etc. metadata bullets
    // - "### You" / "### ChatGPT" turn headers
    if (/^# ChatGPT|^---$|^- \*\*|^### /.test(line)) continue;
    const escaped = mdEscapeLine(line);
    if (escaped !== line) lines[i] = escaped;
  }

  return lines.join('\n')
    // Collapse 3+ consecutive newlines into exactly 2 (one blank line).
    .replace(/\n{3,}/g, '\n\n');
}

/* ----------- JSON builder ------------------------------------------ */

function buildJson(root, conversationId, exportedAt, sourceURL) {
  const messages = [];
  root.querySelectorAll('.cgpt-turn').forEach(turn => {
    const role = turn.classList.contains('cgpt-turn-user') ? 'user' : 'assistant';
    const bubble = turn.querySelector(':scope > .cgpt-bubble') || turn;
    const attachments = [];
    bubble.querySelectorAll('img[src]').forEach(img => {
      const src = img.getAttribute('src');
      if (src && src.startsWith(`${ATTACHMENT_DIR}/`)) attachments.push(src);
    });
    bubble.querySelectorAll(`a[href^="${ATTACHMENT_DIR}/"]`).forEach(a => {
      attachments.push(a.getAttribute('href'));
    });
    const content = bubble.textContent.replace(/\s+\n/g, '\n').trim();
    messages.push({ role, content, attachments });
  });
  return JSON.stringify({
    conversationId, sourceURL, exportedAt,
    format: 'cgpt-exporter-v2', messages,
  }, null, 2);
}

/* ----------- PDF builder ------------------------------------------ */

async function ensurePdfLibs() {
        if (window.html2canvas && window.jspdf) return true;
        // Ask background service worker to inject the vendored libs.
        return new Promise(resolve => {
            const handler = (msg, sender, sendResponse) => {
                if (msg?.action === 'pdfLibsReady') {
                    chrome.runtime.onMessage.removeListener(handler);
                    resolve(!!msg.ok);
                }
            };
            chrome.runtime.onMessage.addListener(handler);
            chrome.runtime.sendMessage({ action: 'injectPdfLibs' });
            // safety timeout
            setTimeout(() => {
                chrome.runtime.onMessage.removeListener(handler);
                resolve(!!(window.html2canvas && window.jspdf));
            }, 15000);
        });
}

async function buildPdfBlob(root, conversationId, exportedAt, sourceURL) {
  const ok = await ensurePdfLibs();
  if (!ok || !window.html2canvas || !window.jspdf) {
    throw new Error('PDF libraries failed to load');
  }
  const { jsPDF } = window.jspdf;

  // Build the same self-contained HTML the HTML exporter produces, and render
  // it inside an isolated <iframe srcdoc> instead of an offscreen <div> in the
  // host page. Why: html2canvas walks the CSS cascade; if we attach to the
  // host ChatGPT document it inherits <style> rules containing modern
  // CSS Color 4 functions (oklch()/lab()/lach()) that html2canvas 1.4.1 cannot
  // parse and aborts with "Attempting to parse an unsupported color function
  // 'lab'". The iframe's document only contains our EXPORT_CSS; host styles
  // never reach it.
  const innerHtml = buildHtmlString(root, conversationId, exportedAt, sourceURL);

  const iframe = document.createElement('iframe');
  // height:auto lets the iframe grow to its body's full content height so
  // html2canvas measures all of it. We previously used height:600px which
  // caused html2canvas to apply non-uniform vertical/horizontal scaling and
  // silently drop content (e.g. the user's question text) from the PDF.
  iframe.style.cssText =
    'position:fixed;left:-99999px;top:0;width:800px;height:auto;border:0;z-index:-1;';
  // We do NOT set the `sandbox` attribute: doing so would strip the iframe of
  // its document context entirely (we wouldn't be able to write into it). The
  // iframe is invisible and removed synchronously after capture.
  document.body.appendChild(iframe);

  try {
    const iframeDoc = iframe.contentDocument || iframe.contentWindow.document;
    iframeDoc.open();
    iframeDoc.write(innerHtml);
    iframeDoc.close();

    // Wait for layout + any local-image loading to settle. Our attachments
    // are still blob: URLs against the host document, so we can't load them
    // inside the iframe; instead we blank the <img src> to avoid spurious 404s.
    // The PDF will render placeholders for images (acceptable trade-off; the
    // HTML export in the same ZIP carries the working images).
    Array.from(iframeDoc.querySelectorAll('img')).forEach(img => {
      if (!/^data:/.test(img.getAttribute('src') || '')) img.removeAttribute('src');
    });

    // After content has loaded, explicitly size the iframe element to its
    // document's body scrollHeight so html2canvas measures the full content
    // (not just the visible viewport). The small padding absorbs sub-pixel
    // rounding so the bottom-most row is never clipped.
 iframe.style.height = (iframeDoc.body.scrollHeight + 32) + 'px';

    // Give the iframe's layout engine a moment to settle after the resize.
    await new Promise(r => setTimeout(r, 400));

    const iframeWin = iframe.contentWindow;
    const target = iframeDoc.body;

    const canvas = await window.html2canvas(target, {
      scale: 2,
      backgroundColor: '#ffffff',
      windowWidth: 800,
      logging: false,
      // Critical: tell html2canvas to operate inside the iframe's window/doc
      // so it never inspects the host page's <style> for oklch()/lab().
      window: iframeWin,
      foreignObjectRendering: false,
    });

    const pdf = new jsPDF({ unit: 'pt', format: 'a4', compress: true });
    const pageW = pdf.internal.pageSize.getWidth();
    const pageH = pdf.internal.pageSize.getHeight();
    const imgW = pageW;

    // Slice the captured canvas into A4-sized pages. We must NOT assume
    // html2canvas applied a uniform horizontal/vertical scale: when the
    // iframe element's height doesn't match body.scrollHeight (the
    // pre-fix bug), the canvas's vertical scale differs from horizontal.
    // Instead of using canvas.width/pageW to derive sliceHpx (which assumes
    // uniform scale), compute the page count from the horizontal scale only,
    // then evenly distribute canvas.height across that many pages. This
    // guarantees no canvas rows are silently dropped.
    const pxPerPtX = canvas.width / imgW;
    const approxSliceHpx = Math.floor(pageH * pxPerPtX);
    const totalPages = Math.max(1, Math.ceil(canvas.height / approxSliceHpx));
    const sliceHpx = Math.ceil(canvas.height / totalPages);
    let rendered = 0;

    while (rendered < canvas.height) {
      const sliceH = Math.min(sliceHpx, canvas.height - rendered);
      if (rendered > 0) pdf.addPage();
      const tmp = document.createElement('canvas');
      tmp.width = canvas.width; tmp.height = sliceH;
      const ctx = tmp.getContext('2d');
      ctx.fillStyle = '#ffffff'; ctx.fillRect(0, 0, tmp.width, tmp.height);
      ctx.drawImage(canvas, 0, rendered, canvas.width, sliceH, 0, 0, canvas.width, sliceH);
      // The PDF image height must scale with the actual slice height in px,
      // converted to pt using the *horizontal* scale (since imgW uses
      // canvas.width -> pageW). Vertical scale is consistent over the whole
      // canvas because sliceHpx is computed from canvas.height / totalPages.
      pdf.addImage(
        tmp.toDataURL('image/jpeg', 0.92), 'JPEG',
        0, 0, imgW, sliceH / pxPerPtX
      );
      rendered += sliceH;
    }
    return pdf.output('blob');
  } finally {
    iframe.remove();
  }
}

/* ----------- ZIP packaging --------------------------------------- */

async function packageZip(conversationId, format, mainFileContent, attachments) {
  const zip = new JSZip();
  const folder = zip.folder(conversationId);
  folder.file(`conversation.${format}`, mainFileContent);
  const attFolder = folder.folder(ATTACHMENT_DIR);
  for (const a of attachments) {
    attFolder.file(a.filename, a.blob);
  }
  const blob = await zip.generateAsync({ type: 'blob', compression: 'DEFLATE' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${conversationId}.zip`;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

/* ----------- Main dispatch --------------------------------------- */

async function exportConversation(format) {
  if (!format) format = 'html';
  const conversationId = getConversationIdFromUrl();
  const exportedAt = new Date().toISOString();
  const sourceURL = window.location.href;

  const container = getChatContainer();
  if (!container) { alert('Conversation content not found!'); return { status: 'fail' }; }

  // Clone the live DOM so we never mutate the page.
  const cloned = container.cloneNode(true);
  stripDeadElements(cloned);
  labelTurns(cloned);
  wrapBubbles(cloned);

  // Collect attachments from the *page* (not the clone) so fetch uses the
  // live document's cookies/origins. We then point the *cloned* nodes to the
  // local paths so the saved HTML is offline-readable.
  const tempRoot = document.createElement('div');
  tempRoot.appendChild(cloned);
  const attachments = await collectAttachments(tempRoot);
  applyRewrites(attachments);

  if (format === 'html') {
    await packageZip(conversationId, format,
      buildHtmlString(tempRoot, conversationId, exportedAt, sourceURL), attachments);
  } else if (format === 'md') {
    await packageZip(conversationId, format,
      buildMarkdownString(tempRoot, conversationId, exportedAt, sourceURL), attachments);
  } else if (format === 'json') {
    await packageZip(conversationId, format,
      buildJson(tempRoot, conversationId, exportedAt, sourceURL), attachments);
  } else if (format === 'pdf') {
    // buildPdfBlob clones tempRoot internally, so the same cleaned + rewired
    // tree feeds the html2canvas snapshot without a second network pass.
    const pdfBlob = await buildPdfBlob(tempRoot, conversationId, exportedAt, sourceURL);
    await packageZip(conversationId, 'pdf', pdfBlob, attachments);
  } else {
    throw new Error('Unknown format: ' + format);
  }

  return { status: `${format.toUpperCase()} export ready` };
}

/* ----------- Message listener ------------------------------------- */

chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
  if (request?.action === 'exportConversation') {
    const fmt = request.format || 'html';
    exportConversation(fmt)
      .then(r => sendResponse({ status: r.status }))
      .catch(e => {
        console.error('[cgpt-export]', e);
        sendResponse({ status: 'Export failed: ' + e.message });
      });
    return true; // async sendResponse
  }
  // 'pdfLibsReady' is handled by the dedicated listener inside ensurePdfLibs().
});