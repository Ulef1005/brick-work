"""#1890: create-token dialog fields and manage toolbar controls stay readable on narrow screens."""
import json

from scripts import screen_gate
from tests import rendered
from tests.test_next_steps_1782 import capture

FILTER_PAGES = ('/manage/catalogues', '/manage/values', '/manage/history')

TOKENS_SCRIPT = """
const dialog = document.querySelector('dialog.bw-tk-dialog[data-token-create][open]') || document.querySelector('.bw-tk-dialog[open]');
const form = dialog && dialog.querySelector('form');
if (!form) throw new Error('create token form is missing');
await document.fonts.ready;
await Promise.all(dialog.getAnimations().map(a => a.finished.catch(() => {})));
const kids = [...form.children].filter(el => {
  const s = getComputedStyle(el);
  if (s.display === 'none' || s.visibility === 'hidden') return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0;
});
if (!kids.length) throw new Error('form has no visible children');
for (let i = 1; i < kids.length; i++) {
  const prev = kids[i - 1].getBoundingClientRect(), cur = kids[i].getBoundingClientRect();
  if (cur.top < prev.bottom - 1) {
    throw new Error(`${kids[i].tagName}.${kids[i].className} starts at ${cur.top.toFixed(1)} above ${kids[i - 1].tagName}.${kids[i - 1].className} end ${prev.bottom.toFixed(1)}`);
  }
}
for (const el of kids) {
  if (el.matches('input,select,textarea,button') || el.clientHeight === 0) continue;
  if (el.scrollHeight > el.clientHeight + 1) {
    throw new Error(`${el.tagName}.${el.className} clips: scrollHeight ${el.scrollHeight} > clientHeight ${el.clientHeight}`);
  }
}
const buttons = [...form.querySelectorAll('button')].filter(b => b.getBoundingClientRect().width > 0 && b.getBoundingClientRect().height > 0);
const last = buttons[buttons.length - 1];
if (!last) throw new Error('form has no visible button');
last.scrollIntoView({block: 'nearest'});
const r = last.getBoundingClientRect();
if (r.top < -1 || r.left < -1 || r.bottom > window.innerHeight + 1 || r.right > window.innerWidth + 1) {
  throw new Error(`last button outside window: (${r.left.toFixed(1)},${r.top.toFixed(1)})-(${r.right.toFixed(1)},${r.bottom.toFixed(1)}) in ${window.innerWidth}x${window.innerHeight}`);
}
"""

TOOLBAR_SCRIPT = """
await document.fonts.ready;
const filter = document.querySelector('[data-bw-filter]'), sort = document.querySelector('[data-bw-sort]');
if (!filter || !sort) throw new Error(`${location.pathname}: missing filter or sort`);
const D = document.documentElement;
if (D.scrollWidth > D.clientWidth) throw new Error(`${location.pathname}: sideways scroll ${D.scrollWidth} > ${D.clientWidth}`);
const fTop = Math.round(filter.getBoundingClientRect().top), sTop = Math.round(sort.getBoundingClientRect().top);
if (Math.abs(fTop - sTop) > 1) throw new Error(`${location.pathname}: filter top ${fTop} != sort top ${sTop}`);
const ctx = document.createElement('canvas').getContext('2d');
const options = [...filter.options];
if (!options.length) throw new Error(`${location.pathname}: filter has no options`);
for (const opt of options) {
  filter.value = opt.value;
  filter.dispatchEvent(new Event('change', {bubbles: true}));
  await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
  const cs = getComputedStyle(filter);
  ctx.font = cs.font;
  const label = opt.text.trim();
  const textW = ctx.measureText(label).width;
  const avail = filter.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
  if (textW > avail) {
    throw new Error(`${location.pathname}: option "${label}" width ${textW.toFixed(2)} > available ${avail.toFixed(2)}`);
  }
}
"""

DESKTOP_ROW_SCRIPT = """
const search = document.querySelector('[data-bw-search]'), filter = document.querySelector('[data-bw-filter]'), sort = document.querySelector('[data-bw-sort]');
if (!search || !filter || !sort) throw new Error(`${location.pathname}: missing toolbar control`);
const tops = [['search', search], ['filter', filter], ['sort', sort]].map(([name, el]) => [name, Math.round(el.getBoundingClientRect().top)]);
const first = tops[0][1];
for (const [name, top] of tops) {
  if (Math.abs(top - first) > 1) throw new Error(`${location.pathname}: ${name} top ${top} != search top ${first}`);
}
"""


@rendered.group
def test_narrow_fields(tmp_path):
    chrome = rendered.chrome()
    with screen_gate.world('demo') as base:
        jobs = [
            dict(url=base + '/manage/tokens?create=1', width=844, height=390, theme='light',
                 wait='.bw-tk-dialog[open]', out=str(tmp_path / 'tokens-844x390.png'), script=TOKENS_SCRIPT),
            dict(url=base + '/manage/tokens?create=1', width=390, height=844, theme='light',
                 wait='.bw-tk-dialog[open]', out=str(tmp_path / 'tokens-390x844.png'), script=TOKENS_SCRIPT),
            *[dict(url=base + path, width=width, theme='light', wait='[data-bw-filter]',
                   out=str(tmp_path / f"{path.rsplit('/', 1)[1]}-{width}.png"), script=TOOLBAR_SCRIPT)
              for path in FILTER_PAGES for width in (390, 320)],
            dict(url=base + '/manage/history', width=1440, theme='light',
                 wait='[data-bw-filter]', out=str(tmp_path / 'history-1440.png'), script=DESKTOP_ROW_SCRIPT),
        ]
        jobs_file = tmp_path / 'jobs.json'
        jobs_file.write_text(json.dumps({'jobs': jobs}))
        code, output = capture(chrome, jobs_file, 120)
    assert code == 0, f'{code}: {output}'
