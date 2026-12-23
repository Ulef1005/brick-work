/* The rule starts open on desktop and closed on a phone; native details owns interaction. */
(function () {
  'use strict';
  const rule = document.querySelector('[data-bf-rule]');
  if (rule) rule.open = window.matchMedia(window.BrickWidths.figuresOpen).matches;
}());
(function () {
  'use strict';
  document.addEventListener('click', async event => {
    const button = event.target.closest('[data-bf-fetch]');
    if (!button || button.disabled) return;
    const scope = button.closest('[data-bf-fetch-scope]');
    const status = scope.querySelector('[data-bf-fetch-status]');
    const root = button.closest('[data-bf-root]');
    const label = button.textContent;
    button.disabled = true;
    button.textContent = 'Fetching prices';
    scope.setAttribute('aria-busy', 'true');
    status.textContent = 'Loading price refresh';
    try {
      await BrickRequest.send(button.dataset.refreshUrl, {items:JSON.parse(button.dataset.bfFetch)},
        {csrf:root.dataset.csrf, task:'once'});
      status.textContent = 'Price refresh queued · reload in a few minutes';
      button.textContent = label;
    } catch (error) {
      status.textContent = BrickRequest.say(error, 'once');
      button.textContent = 'Retry';
      button.disabled = false;
    } finally {
      scope.setAttribute('aria-busy', 'false');
    }
  });
}());
