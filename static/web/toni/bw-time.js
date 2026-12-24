/* Times of day in the time zone of the device (#1806). The server sends UTC and says so (brickwork/web/formatting.py, local_time: the same forms);
   this writes it anew, also in parts of a page that arrive later. Without scripts the UTC text stays. */
(() => {
  'use strict';
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const two = n => String(n).padStart(2, '0');
  const clock = at => two(at.getHours()) + ':' + two(at.getMinutes());
  const day = at => at.getDate() + ' ' + MONTHS[at.getMonth()];
  const day2 = at => two(at.getDate()) + ' ' + MONTHS[at.getMonth()];
  const FORMS = {
    stamp: at => day2(at) + ' · ' + clock(at),
    comma: at => day2(at) + ', ' + clock(at),
    said: (at, today) => (today ? 'today' : day(at)) + ', ' + clock(at),
    saved: (at, today) => (today ? '' : day(at) + ', ') + clock(at),
    day: day2,
    iso: at => at.getFullYear() + '-' + two(at.getMonth() + 1) + '-' + two(at.getDate()) + ' · ' + clock(at)
  };
  const SELECTOR = 'time[data-bw-time]';

  const show = element => {
    const at = new Date(element.getAttribute('datetime'));
    const form = FORMS[element.getAttribute('data-bw-time')];
    if (form && !Number.isNaN(at.getTime())) element.textContent = form(at, at.toDateString() === new Date().toDateString());
  };

  document.querySelectorAll(SELECTOR).forEach(show);
  new MutationObserver(changes => changes.forEach(change => change.addedNodes.forEach(node => {
    if (node.nodeType !== 1) return;
    if (node.matches(SELECTOR)) show(node);
    node.querySelectorAll(SELECTOR).forEach(show);
  }))).observe(document.documentElement, {childList: true, subtree: true});
})();
