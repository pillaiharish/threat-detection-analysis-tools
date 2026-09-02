/* Page Saver popup: picks format + capture mode, then asks the service
 * worker to run the capture in the active tab. The heavy lifting never
 * happens here - popups die on blur, so we only fire the message and
 * display progress. */

const statusEl = document.getElementById('status');
const modeButtons = {
  full: document.getElementById('mode-full'),
  article: document.getElementById('mode-article'),
};

let mode = 'full';

document.addEventListener('DOMContentLoaded', () => {
  chrome.storage.sync.get({ mode: 'full' }, stored => {
    if (!chrome.runtime.lastError && stored.mode) setMode(stored.mode);
  });
});

for (const [name, btn] of Object.entries(modeButtons)) {
  btn.addEventListener('click', () => {
    setMode(name);
    chrome.storage.sync.set({ mode });
  });
}

function setMode(name) {
  mode = name;
  for (const [n, b] of Object.entries(modeButtons)) {
    b.classList.toggle('active', n === mode);
  }
}

document.querySelectorAll('button[data-format]').forEach(btn => {
  btn.addEventListener('click', () => {
    const format = btn.getAttribute('data-format');
    setBusy(true, '');
    chrome.runtime.sendMessage({ action: 'savePage', format, mode }, resp => {
      setBusy(false);
      if (chrome.runtime.lastError) {
        show(chrome.runtime.lastError.message, 'err');
        return;
      }
      if (!resp || !resp.ok) {
        show((resp && resp.error) || 'Unknown error', 'err');
        return;
      }
      show('Saved: ' + (resp.filename || format), 'ok');
    });
  });
});

function setBusy(busy, msg) {
  document.querySelectorAll('button[data-format]').forEach(b => { b.disabled = busy; });
  show(msg || (busy ? 'Capturing…' : ''), '');
}

function show(msg, cls) {
  statusEl.textContent = msg;
  statusEl.className = cls || '';
}