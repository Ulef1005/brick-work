(function () {
  'use strict';
  var form = document.querySelector('[data-si-upload]');
  if (!form) return;
  var select = form.querySelector('[data-si-format]');
  var hint = form.querySelector('[data-si-hint]');
  var file = form.querySelector('[data-si-file]');
  var paste = form.querySelector('[data-si-paste]');
  if (!select) return;
  function apply() {
    var option = select.options[select.selectedIndex];
    if (hint && option) hint.textContent = option.getAttribute('data-hint') || '';
    if (file && option) file.setAttribute('accept', option.getAttribute('data-accept') || '');
    if (paste) paste.hidden = select.value !== 'bricklink_orders';
  }
  select.addEventListener('change', apply);
  apply();
}());
