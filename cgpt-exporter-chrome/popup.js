document.addEventListener('DOMContentLoaded', () => {
  const group = document.getElementById('group');

  group.querySelectorAll('button[data-format]').forEach(btn => {
    btn.addEventListener('click', () => {
      const format = btn.getAttribute('data-format');
      group.classList.add('busy');
      chrome.tabs.query({ active: true, currentWindow: true }, (tabs) => {
        const tab = tabs && tabs[0];
        if (!tab || !/^https:\/\/chatgpt\.com\//.test(tab.url || '')) {
          alert('Open a chatgpt.com chat tab first.');
          group.classList.remove('busy');
          return;
        }
        chrome.tabs.sendMessage(tab.id, { action: 'exportConversation', format }, (resp) => {
          group.classList.remove('busy');
          if (chrome.runtime.lastError) {
            alert('Please reload the ChatGPT tab first (content script not loaded).');
            return;
          }
          const status = resp && resp.status ? resp.status : 'done';
          // brief feedback: flash the button green
          const orig = btn.textContent;
          btn.textContent = '✓ ' + status;
          btn.style.color = '#1a7f37';
          setTimeout(() => { btn.textContent = orig; btn.style.color = ''; }, 2500);
        });
      });
    });
  });
});