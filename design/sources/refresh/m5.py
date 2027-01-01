"""Milestone 5 frames: mark as bought (#1611), duplicates (#299), try one tonight (#300), price notice (#298). Approved 2026-12-31 (APPROVALS.md).

    python m5.py OUT_DIR [MODELS_DIR]
"""
import sys
from pathlib import Path

import look
import m4

# Wishlist is in Planning, which takes the website's orange here: approved 2026-12-31.
CSS = m4.CSS + """
.field{background:#9CCBF2}
.field.plan{background:#FF9F5A}
.field.manage{background:#C9BDF2}
.field.tool .head{display:flex}
.phone .field.tool .head{display:block}
.stack{padding-top:24px;max-width:880px}
.phone .stack{padding-top:16px}
.item{display:flex;align-items:center;gap:20px;background:#fff;border-radius:8px;padding:16px 20px;margin-bottom:12px}
.item>div:nth-child(1){flex:1}
.phone .item{display:block;padding:16px}
.phone .item .btn{margin-top:12px}
.seg{display:flex;gap:8px;margin-bottom:12px}
.badge{display:inline-block;min-width:22px;border-radius:11px;background:#1A1E1E;color:#fff;font:600 12px/22px PlexMono;text-align:center;margin-left:6px;box-shadow:none}
.tabbar span,.tabbar b{white-space:nowrap}
.tablewrap{background:#fff;border-radius:8px;padding:8px 24px 24px;margin-top:24px}
.phone .tablewrap{padding:4px 14px 16px;margin-top:16px}
.cmp{display:grid;grid-template-columns:200px 1fr 1fr;border-bottom:1px solid #C9CDC8}
.cmp>*{padding:11px 0}
.phone .cmp{grid-template-columns:96px 1fr 1fr;gap:8px;font-size:14px}
.picks{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}
.phone .picks{display:block}
.pick{background:#fff;border-radius:8px;padding:14px 16px}
.phone .pick{margin-bottom:8px}
.pickhead{display:flex;justify-content:space-between;align-items:center;margin:24px 0 10px}
.switch{display:inline-block;width:52px;height:30px;border-radius:15px;background:#1A1E1E;position:relative;flex:none}
.switch:after{content:'';position:absolute;right:3px;top:3px;width:24px;height:24px;border-radius:12px;background:#fff}
"""

NAV = '<b>Collection</b><span>Workbench</span><span>Planning</span><span>Manage</span>'


def page(phone, area, colour, sub, title, lead, body, actions='', count=False):
    badge = '<i class="badge" style="font-style:normal">2</i>' if count else ''
    words = ['Collection', 'Workbench', 'Planning', 'Manage']
    nav = ''.join(f'<{t}>{w}{badge if w == "Planning" else ""}</{t}>' for w in words for t in ['b' if w == area else 'span'])
    top = look.top(phone).replace(NAV, nav)
    bar = f'<div class="tabbar">{nav}</div>' if phone else '<div style="height:48px"></div>'
    subs = '' if not sub else '<div class="sub">' + ''.join(sub) + '</div>'
    head = f'<div class="head"><div><h1>{title}</h1>{f"<p class=lead>{lead}</p>" if lead else ""}</div>{actions}</div>'
    return f'{top}<div class="field tool {colour}">{subs}<div class="wrap">{head}</div></div><main class="wrap">{body}</main>{bar}'


def sets_sub(active):
    return [f'<{"b" if w == active else "span"}>{w}</{"b" if w == active else "span"}>' for w in ['Sets', 'Minifigures', 'Parts', 'Instructions', 'Boxes']]


def plan_sub(count):
    badge = '<i class="badge" style="font-style:normal">2</i>' if count else ''
    return [f'<b>Wishlist{badge}</b>', '<span>Prices</span>', '<span>Complete sets</span>', '<span>Order missing parts</span>']


def btn(text, main=False):
    return f'<span class="btn{" main" if main else ""}">{text}</span>'


def wish(number, name, meta, price):
    return (f'<div class="item"><div><span class="num">{number}</span><div class="name">{name}</div><div class="meta">{meta}</div></div>'
            f'<div class="meta mono">{price}</div>{btn("Mark as bought")}</div>')


WISHES = [('10255-1', 'Assembly Square', 'Wanted 1 · New', 'now €238 · max €250'), ('6074-1', "Black Falcon's Fortress", 'Wanted 2 · Used', 'now €112 · max €120'),
          ('21318-1', 'Tree House', 'Wanted 1 · Any', 'now €196 · max €160')]


def wishlist(phone):
    body = ('<div class="stack"><div class="item" style="box-shadow:inset 4px 0 0 #1A1E1E"><div><b>2 wishes are at or under your price.</b></div>' + btn('Show them') + '</div>' +
            ''.join(wish(*w) for w in WISHES) + '</div>')
    return page(phone, 'Planning', 'plan', plan_sub(True), '3 sets wanted', 'Prices from BrickLink, refreshed 30.12.', body, count=True)


def bought_form(phone):
    body = ('<div class="one"><section class="panel"><p><span class="num">6074-1</span><br><span class="name">Black Falcon\'s Fortress</span></p>'
            '<label>Condition</label><div class="seg">' + btn('New') + btn('Used', True) + '</div>'
            '<label>How many</label><span class="input mono">2</span><p class="meta">2 still wanted.</p>'
            '<div class="row">' + btn('Mark as bought', True) + btn('Cancel') + '</div></section></div>')
    return page(phone, 'Planning', 'plan', plan_sub(True), 'Mark as bought', '', body, count=True)


def bought_receipt(phone):
    body = ('<div class="stack"><div class="item" style="box-shadow:inset 4px 0 0 #1A1E1E" role="status"><div><b>Bought 1 × 6074-1, used.</b>'
            '<div class="meta">1 still wanted. Also on the list “Christmas”.</div></div>' + btn('Undo') + '</div>' +
            wish(*WISHES[0]) + wish('6074-1', "Black Falcon's Fortress", 'Wanted 2 · 1 owned · Used', 'now €112 · max €120') + wish(*WISHES[2]) + '</div>')
    return page(phone, 'Planning', 'plan', plan_sub(True), '3 sets wanted', 'Prices from BrickLink, refreshed 30.12.', body, count=True)


def wished_set(phone):
    body = ('<div class="one"><section class="panel"><h2>On your wishlist</h2><p>Wanted 2 · Used · max €120. You own none yet.</p>'
            '<div class="row">' + btn('Mark as bought', True) + btn('Edit wish') + '</div></section></div>')
    return page(phone, 'Collection', '', sets_sub('Sets'), "Black Falcon's Fortress", '<span class="mono">6074-1</span> · 1986 · Castle', body)


def dup(number, name, meta, kept=True):
    return (f'<div class="item"><div style="width:120px;flex:none">{look.img(number, 80)}</div><div style="flex:1"><span class="num">{number}</span><div class="name">{name}</div>'
            f'<div class="meta">{meta}</div></div><div class="row">{btn("Compare copies")}{btn("Keep both") if kept else ""}</div></div>')


def duplicates(phone):
    body = ('<div class="stack">' + dup('6085-1', "Black Monarch's Castle", '2 copies · Copy 1 checked, Copy 2 not') + dup('924-1', 'Space Transporter', '2 copies · both sealed') + '</div>')
    return page(phone, 'Collection', '', sets_sub('Sets'), '2 sets owned more than once', '', body)


def compare(phone):
    rows = [('Build state', 'Built', 'Disassembled'), ('Parts check', '12 missing', 'Not checked'), ('Storage', 'S-0002 · Shelf A2', 'No storage'), ('Condition', 'Used', 'Used'),
            ('Price paid', '€95.00', '—'), ('Notes', 'Box not kept', '—')]
    link = '<a class="link">Open copy {}</a>'
    body = ('<div class="tablewrap"><div class="cmp"><span></span><b>Copy 1</b><b>Copy 2</b></div>' +
            ''.join(f'<div class="cmp"><span class="meta">{a}</span><span>{b}</span><span>{c}</span></div>' for a, b, c in rows) +
            f'<div class="cmp" style="border:0"><span></span>{link.format(1)}{link.format(2)}</div></div>')
    return page(phone, 'Collection', '', sets_sub('Sets'), "Black Monarch's Castle", '<span class="mono">6085-1</span> · 2 copies', body)


def pick(number, name, why):
    return f'<div class="pick"><span class="num">{number}</span><div class="name">{name}</div><div class="meta">{why}</div></div>'


def tonight(phone):
    picks = ('<div class="pickhead"><h2>Try one tonight</h2>' + btn('Shuffle') + '</div><div class="picks">' +
             pick('6085-1', "Black Monarch's Castle", 'Nearly complete · 686 of 698 pieces') + pick('5770-1', 'Lighthouse Island', 'Not checked yet') +
             pick('6285-1', 'Black Seas Barracuda', 'Not built') + '</div>')
    listing = f'<div style="padding-top:12px">{look.TABS}</div>' + look.groups(phone, 170 if phone else 180)
    if not phone:
        rows = [('Every storage', 7), ('S-0002 Shelf A2 – Castle and pirates', 4), ('S-0001 Shelf A1 – Small sets', 3), ('No storage', 0)]
        index = '<aside class="index"><h3>Storage</h3>' + ''.join(f'<div class="{"on" if i == 0 else ""}"><span>{n}</span><span class="mono">{c}</span></div>' for i, (n, c) in enumerate(rows)) + '</aside>'
        listing = f'<div class="split">{index}<div>{listing}</div></div>'
    return page(phone, 'Collection', '', sets_sub('Sets'), '3 of 7 sets incomplete', '7 sets · 49 parts missing · prices are used averages from BrickLink', picks + listing, '' if phone else look.ACTIONS)


def switch(phone):
    body = ('<div class="one"><section class="panel"><h2>Sets page</h2><div class="line" style="align-items:center"><span><strong>Try one tonight</strong><br>'
            '<span class="meta">Three of your unbuilt sets above the list.</span></span><span class="switch" role="switch" aria-checked="true" aria-label="Try one tonight: on"></span></div></section></div>')
    return m4.manage(phone, 'Sets and parts', 'How parts are grouped and what the Sets page shows.', body, 'Manage').replace('class="field"', 'class="field manage"')


FRAMES = {'274-wishlist-price-notice': wishlist, '275-mark-as-bought': bought_form, '276-bought-receipt': bought_receipt, '277-wished-set-mark-as-bought': wished_set,
          '278-duplicates': duplicates, '279-compare-copies': compare, '280-try-one-tonight': tonight, '281-try-one-tonight-switch': switch}

if __name__ == '__main__':
    out = Path(sys.argv[1])
    look.MODELS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    for folder, fn in FRAMES.items():
        (out / folder).mkdir(parents=True, exist_ok=True)
        for w, h in ((1440, 1000), (390, 844)):
            phone = w == 390
            (out / folder / f'light-{w}.html').write_text(
                f'<!doctype html><meta charset="utf-8"><meta name="frame-size" content="{w} {h}"><style>{look.FONTS}:root{{--w:{w}px}}{look.BASE}{look.LINE}{look.CSS_B}{CSS}</style>'
                f'<body class="{"phone" if phone else ""}">{fn(phone)}</body>')
