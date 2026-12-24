/* Times of day in the time zone of the device (#1806). The server sends UTC and says so (brickwork/web/formatting.py, local_time: the same forms);
   this writes it anew, also in parts of a page that arrive later. Without scripts the UTC text stays. */
(() => {
  'use strict';
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const two = n => String(n).padStart(2, '0');
  const clock = at => two(at.getHours()) + ':' + two(at.getMinutes());
  const month = (at, now) => ' ' + MONTHS[at.getMonth()] + (at.getFullYear() === now.getFullYear() ? '' : ' ' + at.getFullYear());   // another year is named
  const day = (at, now) => at.getDate() + month(at, now);
  const day2 = (at, now) => two(at.getDate()) + month(at, now);
  const today = (at, now) => at.toDateString() === now.toDateString();
  const FORMS = {
    stamp: (at, now) => day2(at, now) + ' · ' + clock(at),
    comma: (at, now) => day2(at, now) + ', ' + clock(at),
    said: (at, now) => (today(at, now) ? 'today' : day(at, now)) + ', ' + clock(at),
    saved: (at, now) => (today(at, now) ? '' : day(at, now) + ', ') + clock(at),
    day: day2,
    date: day2,
    iso: at => at.getFullYear() + '-' + two(at.getMonth() + 1) + '-' + two(at.getDate()) + ' · ' + clock(at)
  };
  const SELECTOR = 'time[data-bw-time]';

  const show = element => {
    const name = element.getAttribute('data-bw-time'), form = FORMS[name];
    // A plain date has no time zone: read as midnight on the device, it stays the same day everywhere.
    const at = new Date(element.getAttribute('datetime') + (name === 'date' ? 'T00:00:00' : ''));
    if (form && !Number.isNaN(at.getTime())) element.textContent = form(at, new Date());
  };

  const all = () => document.querySelectorAll(SELECTOR).forEach(show);
  all();
  document.addEventListener('visibilitychange', all);   // a page left open over midnight: "today" and the year are right again
  new MutationObserver(changes => changes.forEach(change => change.addedNodes.forEach(node => {
    if (node.nodeType !== 1) return;
    if (node.matches(SELECTOR)) show(node);
    node.querySelectorAll(SELECTOR).forEach(show);
  }))).observe(document.documentElement, {childList: true, subtree: true});
})();
