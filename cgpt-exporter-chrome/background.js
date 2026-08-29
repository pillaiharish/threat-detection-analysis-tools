/* ChatGPT Exporter - MV3 service worker.
 * Single responsibility: lazy-inject vendored html2canvas + jsPDF into the
 * active ChatGPT tab when the content script asks, so we don't bloat every
 * ChatGPT page with ~560KB of PDF libs that are only needed for PDF exports.
 */

chrome.runtime.onMessage.addListener((request, sender, sendResponse) => {
  if (request?.action !== 'injectPdfLibs') return;

  const tabId = sender.tab?.id;
  if (!tabId) {
    // Fallback: query the active ChatGPT tab. May happen for messages that
    // arrive before registration. Either way, report failure so caller bails.
    chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
      const t = tabs && tabs[0];
      if (!t || !t.id) {
        sendResponse({ action: 'pdfLibsReady', ok: false });
        return;
      }
      injectInto(t.id).then(ok => {
        try { chrome.tabs.sendMessage(t.id, { action: 'pdfLibsReady', ok }); }
        catch (e) { console.warn('[cgpt-export] SW notify failed', e); }
        sendResponse({ action: 'pdfLibsReady', ok });
      });
    });
    return true;
  }

  injectInto(tabId).then(ok => {
    // notify the content script directly
    try { chrome.tabs.sendMessage(tabId, { action: 'pdfLibsReady', ok }); }
    catch (e) { console.warn('[cgpt-export] SW notify failed', e); }
    sendResponse({ action: 'pdfLibsReady', ok });
  });
  return true; // async sendResponse
});

async function injectInto(tabId) {
  try {
    await chrome.scripting.executeScript({
      target: { tabId },
      files: ['html2canvas.min.js', 'jspdf.umd.min.js'],
    });
    return true;
  } catch (e) {
    console.error('[cgpt-export] inject failed', e);
    return false;
  }
}