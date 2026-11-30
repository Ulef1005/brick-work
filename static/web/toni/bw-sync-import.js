(function () {
  'use strict';
  var run = document.querySelector('[data-import-run]');
  if (run) {
    run.addEventListener('submit', function () {
      var button = run.querySelector('button');
      if (button) {                                  // one submit only, however often it is clicked
        button.disabled = true;
        button.setAttribute('aria-busy', 'true');
      }
    });
  }
  document.querySelectorAll('[data-import-locked]').forEach(function (box) {
    box.addEventListener('click', function (event) { event.preventDefault(); });   // always imported: shown ticked, never toggled
  });
  var copy = document.querySelector('[data-export-copy]');              // Export's result: copy the ready XML
  if (copy) {
    copy.addEventListener('click', function () {
      var hidden = document.querySelector('[data-export-text]');
      if (!hidden) return;
      var text = hidden.value;
      function done() {
        copy.textContent = 'Copied';
        setTimeout(function () { copy.textContent = 'Copy the XML'; }, 1500);
      }
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () {});
      } else {                                                          // older browsers: select the hidden textarea
        hidden.hidden = false;
        hidden.select();
        try { if (document.execCommand('copy')) done(); } catch (error) {}
        hidden.hidden = true;
      }
    });
  }
  var form = document.querySelector('[data-si-upload]');
  if (!form) return;
  var select = form.querySelector('[data-si-format]');
  var hint = form.querySelector('[data-si-hint]');
  var file = form.querySelector('[data-si-file]');
  var paste = form.querySelector('[data-si-paste]');
  var area = paste ? paste.querySelector('textarea') : null;
  if (!select) return;
  function apply() {
    var option = select.options[select.selectedIndex];
    if (hint && option) hint.textContent = option.getAttribute('data-hint') || '';
    if (file && option) file.setAttribute('accept', option.getAttribute('data-accept') || '');
    if (paste) {
      var hidden = select.value !== 'bricklink_orders';
      paste.hidden = hidden;
      if (area) area.disabled = hidden;              // a hidden textarea must not be submitted with the file
    }
  }
  select.addEventListener('change', apply);
  apply();
}());
