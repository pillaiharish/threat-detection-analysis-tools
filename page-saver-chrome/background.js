/* Page Saver - MV3 service worker.
 *
 * Single responsibility: on popup request, inject the capture pipeline into
 * the active tab on demand (no declared content scripts - nothing exists on
 * a page until the user clicks Save, which keeps the plugin's detection
 * surface minimal and measurable).
 *
 * Message flow:
 *   popup -> {action:'savePage', format, mode} -> inject capture.js +
 *     markdown.js (if md) + vendor libs (if pdf) -> send {action:'capture',
 *     format, mode} -> content builds the file -> returns dataUrl ->
 *     SW hands it to chrome.downloads.download (the SW cannot create
 *     blob: URLs itself, but chrome.downloads accepts data: URLs).
 */

const CAPTURE_FILES = ['capture.js'];
const MD_FILES = ['vendor/turndown.js', 'vendor/turndown-plugin-gfm.js', 'markdown.js'];
const PDF_FILES = ['vendor/html2canvas.min.js', 'vendor/jspdf.umd.min.js', 'pdf.js'];

chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
  if (request?.action !== 'savePage') return;

  savePage(request).then(sendResponse).catch(err => {
    console.error('[page-saver] SW error', err);
    sendResponse({ ok: false, error: String(err && err.message || err) });
  });
  return true; // async sendResponse
});

async function savePage(request) {
  const tab = await getActiveTab();
  if (!tab || tab.id == null) return { ok: false, error: 'No active tab' };
  const url = tab.url || '';
  if (!/^(https?|file):/.test(url)) {
    return { ok: false, error: 'Only http(s)/file: pages can be saved' };
  }

  const files = [...CAPTURE_FILES];
  if (request.format === 'md') files.push(...MD_FILES);
  if (request.format === 'pdf') files.push(...PDF_FILES);

  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files });
  } catch (e) {
    return { ok: false, error: 'Cannot inject into this page (chrome://, Web Store, or similar): ' + e.message };
  }

  return new Promise(resolve => {
    chrome.tabs.sendMessage(tab.id, { action: 'capture', format: request.format, mode: request.mode },
      resp => {
        if (chrome.runtime.lastError) {
          resolve({ ok: false, error: chrome.runtime.lastError.message });
        } else if (resp && resp.ok) {
          downloadDataUrl(resp, tab).then(resolve).catch(e => resolve({ ok: false, error: e.message }));
        } else {
          resolve({ ok: false, error: (resp && resp.error) || 'Capture returned no data' });
        }
      });
  });
}

async function downloadDataUrl(resp, _tab) {
  const suggested = resp.filename || 'page.html';
  await chrome.downloads.download({
    url: resp.dataUrl,
    filename: suggested,
    saveAs: false,
    conflictAction: 'uniquify',
  });
  return { ok: true, filename: suggested };
}

function getActiveTab() {
  return new Promise(resolve => {
    chrome.tabs.query({ active: true, currentWindow: true }, tabs => {
      resolve(tabs && tabs[0]);
    });
  });
}