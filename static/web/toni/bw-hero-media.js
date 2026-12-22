// Set page picture row (#1437 slice 1): owns what the large tile shows (set picture or one photo of the selected copy).
// Plain script, no viewer needed. The server renders the first state; this script only changes it.
(() => {
  'use strict';

  function setup(stage) {
    const root = stage.closest('.bm-hero-right') || stage.parentElement || document;
    const strip = root.querySelector('[data-bm-strip]');
    let entries = strip ? Array.from(strip.querySelectorAll('[data-bm-entry]')) : [];
    const row = strip ? strip.closest('.bm-row') : root.querySelector('.bm-row');
    const picture = stage.querySelector('.bc-hero-picture');
    const panes = Array.from(stage.querySelectorAll('[data-bm-pane="photo"]'));
    // Two-column set page (#1607): the In the 3D model rows stand in the left column, outside root.
    const modelGroups = Array.from(document.querySelectorAll('[data-bm-group="model"]'));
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
      if (state === 'loaded') return;
      if (state === 'error') {
        const url = img.getAttribute('src') || img.dataset.src;
        if (!url) return;
        img.removeAttribute('src');
        img.setAttribute('src', url);
        paneState(pane, 'loading');
        return;
      }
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
    let modelReady = false;

    function choose(i, focus) {
      const entry = entries[i];
      if (!entry) return;
      const changed = i !== current;
      current = i;
      entries.forEach((e, k) => {
        e.setAttribute('aria-checked', k === i ? 'true' : 'false');
        e.setAttribute('tabindex', k === i ? '0' : '-1');
      });
      const kind = entry.dataset.bmEntry;
      const media = kind === '3d' ? '3d' : kind === 'photo' ? 'photo' : 'picture';
      const index = entry.dataset.bmIndex;
      stage.dataset.bmMedia = media;
      if (picture) picture.hidden = media === 'photo' || (media === '3d' && modelReady);
      for (const pane of panes) {
        const show = media === 'photo' && pane.dataset.bmIndex === index;
        pane.hidden = !show;
        if (show) begin(pane);
      }
      modelGroups.forEach((g) => { g.hidden = media !== '3d'; });
      if (pictureGroup && (hasPictureEntry || media === '3d')) pictureGroup.hidden = media !== 'picture';
      if (photoGroup) photoGroup.hidden = media !== 'photo';
      if (media === 'photo') {
        if (captionText) captionText.textContent = entry.dataset.bmText || '';
        if (captionN) captionN.textContent = entry.dataset.bmMeta || '';
      }
      if (focus) entry.focus();
      if (changed) stage.dispatchEvent(new CustomEvent('bm-media', { bubbles: true, detail: { media, index: index === undefined ? null : Number(index) } }));
    }

    for (const entry of entries) {
      entry.addEventListener('click', () => {
        const i = entries.indexOf(entry);
        if (i >= 0) choose(i, false);
      });
      entry.addEventListener('keydown', (ev) => {
        const i = entries.indexOf(entry);
        if (i < 0) return;
        let to = null;
        if (ev.key === 'ArrowRight') to = Math.min(i + 1, entries.length - 1);
        else if (ev.key === 'ArrowLeft') to = Math.max(i - 1, 0);
        else if (ev.key === 'Home') to = 0;
        else if (ev.key === 'End') to = entries.length - 1;
        if (to === null) return;
        ev.preventDefault();
        choose(to, true);
      });
    }

    stage.addEventListener('bm-media-request', () => {
      const idx = entries.findIndex((e) => e.dataset.bmEntry === '3d');
      if (idx >= 0 && idx !== current) choose(idx, false);
    });

    // The picture shows while the model loads; once the model is ready the chosen entry decides.
    stage.addEventListener('bm-model-ready', () => {
      modelReady = true;
      const entry = entries[current];
      if (picture && entry && entry.dataset.bmEntry === '3d') picture.hidden = true;
    });

    stage.addEventListener('bm-model-failed', () => {
      const failedIdx = entries.findIndex((e) => e.dataset.bmEntry === '3d');
      if (failedIdx < 0) return;
      const wasChosen = failedIdx === current;
      const hadFocus = entries[failedIdx] === document.activeElement;
      entries[failedIdx].remove();
      entries = strip ? Array.from(strip.querySelectorAll('[data-bm-entry]')) : [];
      modelGroups.forEach((g) => { g.hidden = true; });
      if (row && entries.length < 2) row.hidden = true;
      if (wasChosen) {
        current = -1;
        if (entries.length > 0) {
          choose(0, false);
        } else {
          if (picture) picture.hidden = false;
          stage.dataset.bmMedia = 'picture';
        }
      } else {
        current = entries.findIndex((e) => e.getAttribute('aria-checked') === 'true');
        if (current < 0) current = 0;
      }
      if (hadFocus) {
        if (entries[current] && row && !row.hidden) entries[current].focus();
        else picture?.querySelector('button')?.focus();
      }
      update();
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
