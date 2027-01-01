/* #2039: "Copy all" on the recovery codes page. Back must not bring the codes again. */
(() => {
 'use strict';
 async function copyText(text, clipboard, fallback) {
  try {
   if (clipboard && clipboard.writeText) { await clipboard.writeText(text); return true; }
  } catch { /* fall through to the selection copy */ }
  return fallback ? fallback() : false;
 }
 document.addEventListener('DOMContentLoaded', () => {
  const button = document.querySelector('[data-copy-codes]');
  const list = document.querySelector('[data-codes]');
  if (!button || !list) return;
  window.addEventListener('pageshow', event => {
   if (!event.persisted) return;
   list.textContent = '';
   window.location.replace(button.dataset.leave);
  });
  button.hidden = false;
  button.addEventListener('click', async () => {
   const select = () => { const range = document.createRange(); range.selectNodeContents(list); const s = window.getSelection(); s.removeAllRanges(); s.addRange(range); return document.execCommand && document.execCommand('copy'); };
   const codes = Array.from(list.querySelectorAll('code'), el => el.textContent.trim()).join('\n');
   const ok = await copyText(codes, navigator.clipboard, select);
   button.textContent = ok ? button.dataset.copied : button.dataset.select;
   if (!ok) select();
  });
 });
})();
