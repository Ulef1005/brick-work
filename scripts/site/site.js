/* Progressive enhancement: all prose and walkthrough steps remain in the HTML. */
(() => {
  const root = document.documentElement;
  if (!root.hasAttribute?.('data-theme-fixed')) {
    const preference = window.matchMedia('(prefers-color-scheme: dark)');
    const toggle = document.querySelector('[data-theme-toggle]');
    let choice = null;
    try {
      const stored = localStorage.getItem('bw-site-theme');
      if (stored === 'light' || stored === 'dark') choice = stored;
    } catch (_) { /* Storage may be unavailable. */ }
    function theme() {
      const dark = choice ? choice === 'dark' : preference.matches;
      root.classList.toggle('tw-dark', dark);
      root.classList.toggle('tw-light', !dark);
      // Keep picture sources in sync with an explicit override as well as the OS.
      document.querySelectorAll('picture source').forEach(source => {
        source.media = choice ? (dark ? 'all' : 'not all') : '(prefers-color-scheme: dark)';
      });
      toggle.textContent = dark ? 'Dark' : 'Light';
      toggle.setAttribute('aria-label', `Switch to ${dark ? 'light' : 'dark'} theme`);
    }
    theme();
    preference.addEventListener('change', theme);
    toggle.addEventListener('click', () => {
      choice = root.classList.contains('tw-dark') ? 'light' : 'dark';
      try { localStorage.setItem('bw-site-theme', choice); } catch (_) { /* Optional. */ }
      theme();
    });
  }
  document.querySelectorAll('[data-walkthrough]').forEach(flow => {
    const steps = [...flow.querySelectorAll('.steps li')];
    const frames = [...flow.querySelectorAll('[data-frame]')];
    let current = 0;
    const buttons = steps.map((step, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.append(step.querySelector('.step-copy'));
      button.addEventListener('click', () => show(index));
      step.append(button);
      return button;
    });
    function show(index) {
      current = (index + steps.length) % steps.length;
      buttons.forEach((button, i) => {
        if (i === current) button.setAttribute('aria-current', 'step');
        else button.removeAttribute('aria-current');
      });
      frames.forEach((frame, i) => { frame.hidden = i !== current; });
      flow.querySelector('[data-step-status]').textContent =
        `Step ${current + 1} of ${steps.length} · ${steps[current].querySelector('h3').textContent}`;
    }
    flow.querySelector('[data-back]').addEventListener('click', () => show(current - 1));
    flow.querySelector('[data-next]').addEventListener('click', () => show(current + 1));
    show(0);
  });
  // A match video plays in its scoreboard. YouTube loads only now, on the press; a click with a modifier key still opens the link.
  document.querySelectorAll('[data-yt]').forEach(link => {
    link.addEventListener('click', event => {
      if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const still = document.querySelector(`.a-vid[data-yt="${link.dataset.yt}"]`);
      const box = still || document.querySelector('.a-player');
      if (!box) return;
      event.preventDefault();
      if (still) {
        const player = document.createElement('div');
        player.className = 'a-vid a-player';
        const frame = document.createElement('iframe');
        frame.src = `https://www.youtube-nocookie.com/embed/${link.dataset.yt}?autoplay=1&playsinline=1&rel=0`;
        frame.title = still.getAttribute('aria-label');
        frame.allow = 'autoplay; encrypted-media; fullscreen; picture-in-picture';
        frame.allowFullscreen = true;
        frame.referrerPolicy = 'strict-origin-when-cross-origin';
        player.append(frame);
        still.replaceWith(player);
        frame.focus();
      }
      if (link !== still) (still ? document.querySelector('.a-player') : box).scrollIntoView({ block: 'center' });
    });
  });
  // Copy the text of the element a button names; where the clipboard is refused, select the text so it can be copied by hand.
  // A link with data-copy copies instead of opening; where it cannot copy, it is followed (its text is hidden, so there is nothing to select).
  document.querySelectorAll('[data-copy]').forEach(button => {
    const label = button.textContent;
    let timer;
    button.addEventListener('click', async event => {
      const source = document.getElementById(button.dataset.copy);
      if (!source) return;
      const link = button.tagName === 'A';
      if (link) {
        if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || !navigator.clipboard?.writeText) return;
        event.preventDefault();
      }
      try {
        await navigator.clipboard.writeText(source.textContent);
        button.textContent = 'Copied';
        clearTimeout(timer);
        timer = setTimeout(() => { button.textContent = label; }, 2000);
      } catch (_) {
        if (link) window.location.assign(button.href);
        else window.getSelection().selectAllChildren(source);
      }
    });
  });
  // The header's phone menu closes on a tap on one of its links and on Escape, which gives the focus back to its button.
  const menu = document.querySelector('.hm-menu');
  const summary = menu?.querySelector?.('summary');
  if (summary) {
    menu.addEventListener('click', event => {
      if (event.target.closest('a')) menu.open = false;
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && menu.open) {
        const inside = menu.contains(document.activeElement);
        menu.open = false;
        if (inside) summary.focus();
      }
    });
  }
  root.classList.add('js');
})();
