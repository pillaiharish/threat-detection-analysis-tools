/* =====================================================================
 * Page Saver - pdf.js (injected after capture.js + vendored libs)
 *
 * Registers the 'pdf' handler. Renders the already-inlined HTML inside a
 * hidden iframe (isolated document so html2canvas never parses the host
 * page's modern CSS color functions like oklch()/lab(), which abort it),
 * captures at scale 2, then slices the canvas into A4 pages with jsPDF.
 *
 * The page-count math comes from the cgpt-exporter work: derive scale
 * from the canvas WIDTH only, then evenly distribute canvas.height
 * across that many pages so no rows are silently dropped.
 * ===================================================================== */

(() => {
  if (!window.__pageSaver) return;
  window.__pageSaver.handlers = window.__pageSaver.handlers || {};
  if (window.__pageSaver.handlers.pdf) return; // idempotent injection

  window.__pageSaver.handlers.pdf = async ({ mode }) => {
    if (!window.html2canvas || !window.jspdf) {
      throw new Error('PDF libraries not loaded');
    }
    const { jsPDF } = window.jspdf;

    // 1. Reuse the shared capture: HTML with images inlined as data: URLs.
    const result = await window.__pageSaver.capture({ mode: mode === 'article' ? 'article' : 'full' });

    // 2. Render inside an offscreen iframe.
    const iframe = document.createElement('iframe');
    iframe.style.cssText =
      'position:fixed;left:-99999px;top:0;width:820px;height:auto;border:0;z-index:-1;';
    // No sandbox attribute: we need document access to write into it.
    document.body.appendChild(iframe);

    try {
      const iframeDoc = iframe.contentDocument || iframe.contentWindow.document;
      iframeDoc.open();
      iframeDoc.write(result.html);
      iframeDoc.close();

      // Images are data: URLs here, so unlike the cgpt-exporter case they
      // load fine inside the iframe. Give layout + decode a moment.
      await waitForImages(iframeDoc);
      await new Promise(r => setTimeout(r, 300));

      // Size the iframe to full content height so html2canvas measures all of it.
      iframe.style.height = (iframeDoc.documentElement.scrollHeight + 32) + 'px';
      await new Promise(r => setTimeout(r, 300));

      const canvas = await window.html2canvas(iframeDoc.body, {
        scale: 2,
        backgroundColor: '#ffffff',
        windowWidth: 820,
        logging: false,
        window: iframe.contentWindow,
        foreignObjectRendering: false,
      });

      // 3. Slice into A4 pages (see header comment for the math rationale).
      const pdf = new jsPDF({ unit: 'pt', format: 'a4', compress: true });
      const pageW = pdf.internal.pageSize.getWidth();
      const pageH = pdf.internal.pageSize.getHeight();

      const pxPerPtX = canvas.width / pageW;
      const approxSliceHpx = Math.floor(pageH * pxPerPtX);
      const totalPages = Math.max(1, Math.ceil(canvas.height / approxSliceHpx));
      const sliceHpx = Math.ceil(canvas.height / totalPages);

      let rendered = 0;
      while (rendered < canvas.height) {
        const sliceH = Math.min(sliceHpx, canvas.height - rendered);
        if (rendered > 0) pdf.addPage();
        const tmp = document.createElement('canvas');
        tmp.width = canvas.width;
        tmp.height = sliceH;
        const ctx = tmp.getContext('2d');
        ctx.fillStyle = '#ffffff';
        ctx.fillRect(0, 0, tmp.width, tmp.height);
        ctx.drawImage(canvas, 0, rendered, canvas.width, sliceH, 0, 0, canvas.width, sliceH);
        pdf.addImage(
          tmp.toDataURL('image/jpeg', 0.92), 'JPEG',
          0, 0, pageW, sliceH / pxPerPtX
        );
        rendered += sliceH;
      }

      // 4. Blob -> data URL for chrome.downloads (the SW cannot make blob: URLs).
      const blob = pdf.output('blob');
      const dataUrl = await window.__pageSaver.toDataUrl(blob);
      return {
        dataUrl,
        filename: result.filenameBase + '.pdf',
        bytes: blob.size,
      };
    } finally {
      iframe.remove();
    }
  };

  function waitForImages(doc, timeoutMs = 5000) {
    return new Promise(resolve => {
      const imgs = Array.from(doc.querySelectorAll('img'));
      let pending = imgs.filter(img => !img.complete).length;
      if (!pending) { resolve(); return; }
      const timer = setTimeout(finish, timeoutMs);
      function finish() {
        clearTimeout(timer);
        imgs.forEach(img => {
          img.removeEventListener('load', onLoad);
          img.removeEventListener('error', onLoad);
        });
        resolve();
      }
      function onLoad() {
        pending--;
        if (pending <= 0) finish();
      }
      imgs.forEach(img => {
        img.addEventListener('load', onLoad);
        img.addEventListener('error', onLoad);
      });
    });
  }
})();