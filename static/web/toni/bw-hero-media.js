// Set page picture row (#1437 slice 1): owns what the large tile shows (set picture or one photo of the selected copy).
// Plain script, no viewer needed. The server renders the first state; this script only changes it.
(() => {
  'use strict';

  function setup(stage) {
    const root = stage.closest('.bm-hero-right') || stage.parentElement || document;
    const strip = root.querySelector('[data-bm-strip]');
    const entries = strip ? Array.from(strip.querySelectorAll('[data-bm-entry]')) : [];
    const picture = stage.querySelector('.bc-hero-picture');
    const panes = Array.from(stage.querySelectorAll('[data-bm-pane="photo"]'));
    const pictureGroup = root.querySelector('[data-bm-group="picture"]');
    const photoGroup = root.querySelector('[data-bm-group="photo"]');
    const captionText = root.querySelector('[data-bm-caption-text]');
    const captionN = root.querySelector('[data-bm-caption-n]');
    const prev = root.querySelector('[data-bm-row-prev]');
    const next = root.querySelector('[data-bm-row-next]');
    const hasPictureEntry = entries.some((e) => e.dataset.bmEntry === 'picture');

    function paneState(pane, state) {
      pane.dataset.bmState = state;
      const status = pane.querySelector('[data-bm-photo-status]');
      const error = pane.querySelector('[data-bm-photo-error]');
      if (status) status.hidden = state !== 'loading';
      if (error) error.hidden = state !== 'error';
    }

    // Starts the load of a shown photo: a hidden pane has no src yet, so none of its bytes were fetched.
    function begin(pane) {
      const img = pane.querySelector('img');
      if (!img) return;
      const state = pane.dataset.bmState;
      if (state === 'loaded' || state === 'error') return;
      if (!img.getAttribute('src') && img.dataset.src) img.setAttribute('src', img.dataset.src);
      if (img.complete && img.getAttribute('src')) {
        paneState(pane, img.naturalWidth > 0 ? 'loaded' : 'error');
        return;
      }
      paneState(pane, 'loading');
    }

    for (const pane of panes) {
      const img = pane.querySelector('img');
      if (!img) continue;
      img.addEventListener('load', () => paneState(pane, 'loaded'));
      img.addEventListener('error', () => paneState(pane, 'error'));
    }
    for (const pane of panes) if (!pane.hidden) begin(pane);

    let current = entries.findIndex((e) => e.getAttribute('aria-checked') === 'true');
    if (current < 0) current = 0;

    function choose(i, focus) {
      const entry = entries[i];
      if (!entry) return;
      const changed = i !== current;
      current = i;
      entries.forEach((e, k) => {
        e.setAttribute('aria-checked', k === i ? 'true' : 'false');
        e.setAttribute('tabindex', k === i ? '0' : '-1');
      });
      const media = entry.dataset.bmEntry === 'photo' ? 'photo' : 'picture';
      const index = entry.dataset.bmIndex;
      stage.dataset.bmMedia = media;
      if (picture) picture.hidden = media !== 'picture';
      for (const pane of panes) {
        const show = media === 'photo' && pane.dataset.bmIndex === index;
        pane.hidden = !show;
        if (show) begin(pane);
      }
      if (hasPictureEntry && pictureGroup) pictureGroup.hidden = media !== 'picture';
      if (photoGroup) photoGroup.hidden = media !== 'photo';
      if (media === 'photo') {
        if (captionText) captionText.textContent = entry.dataset.bmText || '';
        if (captionN) captionN.textContent = entry.dataset.bmMeta || '';
      }
      if (focus) entry.focus();
      if (changed) stage.dispatchEvent(new CustomEvent('bm-media', { bubbles: true, detail: { media, index: index === undefined ? null : Number(index) } }));
    }

    entries.forEach((entry, i) => {
      entry.addEventListener('click', () => choose(i, false));
      entry.addEventListener('keydown', (ev) => {
        let to = null;
        if (ev.key === 'ArrowRight') to = Math.min(i + 1, entries.length - 1);
        else if (ev.key === 'ArrowLeft') to = Math.max(i - 1, 0);
        else if (ev.key === 'Home') to = 0;
        else if (ev.key === 'End') to = entries.length - 1;
        if (to === null) return;
        ev.preventDefault();
        choose(to, true);
      });
    });

    // Arrow buttons: only when the row does not fit (touch hides them in CSS).
    function update() {
      if (!strip || !prev || !next) return;
      const over = strip.scrollWidth > strip.clientWidth;
      prev.hidden = !over;
      next.hidden = !over;
      prev.disabled = strip.scrollLeft <= 0;
      next.disabled = strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 1;
    }
    if (strip) {
      if (prev) prev.addEventListener('click', () => { strip.scrollLeft = strip.scrollLeft - strip.clientWidth * 0.8; update(); });
      if (next) next.addEventListener('click', () => { strip.scrollLeft = strip.scrollLeft + strip.clientWidth * 0.8; update(); });
      strip.addEventListener('scroll', update);
      window.addEventListener('resize', update);
      update();
    }
  }

  for (const stage of document.querySelectorAll('[data-bm-media]')) setup(stage);
})();
