/* BrickLink preview: the tick beside a lot row follows its action menu and the other way round. Without it the menu alone works. */
(function () {
  const rows = typeof document.querySelectorAll === 'function' ? document.querySelectorAll('[data-bl-tick]') : [];
  rows.forEach((box) => {
    const row = box.closest('[data-sy-row]');
    const pick = row && row.querySelector('select[data-sy-listpick]');
    if (!pick) return;
    const rest = box.dataset.blRest;
    const sync = () => { box.checked = pick.value !== rest; };
    sync();
    pick.addEventListener('change', sync);
    box.addEventListener('change', () => {
      pick.value = box.checked ? box.dataset.blAct : rest;
      pick.dispatchEvent(new Event('change', { bubbles: true }));
    });
  });
})();
