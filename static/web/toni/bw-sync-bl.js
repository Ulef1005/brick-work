/* BrickLink sync: choices submit the wanted-list form, and the XML can be copied. Without it the page still works: the update and manual copy remain. */
(function () {
  const forms = typeof document.querySelectorAll === 'function' ? document.querySelectorAll('[data-bl-wanted-form]') : [];
  forms.forEach((form) => {
    form.querySelectorAll('[data-bl-update]').forEach((el) => { el.hidden = true; });
    form.addEventListener('change', (event) => {
      const target = event.target;
      if (!target || !target.matches || !target.matches('input[type="radio"], select')) return;
      if (typeof form.requestSubmit === 'function') form.requestSubmit(); else form.submit();
    });
  });
  const buttons = typeof document.querySelectorAll === 'function' ? document.querySelectorAll('[data-bl-copy]') : [];
  buttons.forEach((button) => {
    button.addEventListener('click', () => {
      const source = typeof document.querySelector === 'function' ? document.querySelector('[data-bl-xml-full]') : null;
      const status = typeof document.querySelector === 'function' ? document.querySelector('[data-bl-copied]') : null;
      const text = source ? source.textContent : '';
      const done = (ok) => { if (status) status.textContent = ok ? 'Copied' : 'Copy failed. Select the text and copy it yourself.'; };
      const fallback = () => {
        const area = document.createElement('textarea');
        try {
          area.value = text;
          area.setAttribute('readonly', '');
          area.style.position = 'fixed';
          area.style.top = '-1000px';
          document.body.appendChild(area);
          area.select();
          const ok = document.execCommand && document.execCommand('copy');
          done(Boolean(ok));
        } catch (error) {
          done(false);
        } finally {
          if (area.parentNode) area.parentNode.removeChild(area);
        }
      };
      if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        navigator.clipboard.writeText(text).then(() => done(true)).catch(() => done(false));
      } else {
        fallback();
      }
    });
  });
})();
