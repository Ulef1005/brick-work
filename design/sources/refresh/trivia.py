"""Trivia on the set page (#2110): facts worked out from the catalogue, and researched facts with their source.

    python trivia.py OUT_DIR [MODELS_DIR]
"""
import sys
from pathlib import Path

import look

CSS = """
.trivia{margin-top:24px}
.phone .trivia{margin-top:16px}
.facts{display:grid;grid-template-columns:repeat(3,1fr);gap:0 32px;margin-top:12px}
.phone .facts{display:block}
.fact{border-top:1px solid #C9CDC8;padding:14px 0}
.fact b{display:block;font-size:17px;line-height:1.3}
.fact a{color:#1A1E1E;text-decoration:underline;display:inline-flex;min-height:44px;align-items:center;font-size:14px;font-weight:500}
"""
FACTS = [('5 minifigures are in no other set', 'For example Knight with Breastplate, red. According to the catalogue.'),
         ('1 part has a colour no other set has', 'Panel 2 x 5 x 6 with stones print, in Black. According to the catalogue.'),
         ('13 parts were new in 1988', 'For example Wedge Plate 3 x 3 Cut Corner. According to the catalogue.')]
RESEARCHED = '<div class="fact"><b>A researched fact stands here, in one or two short sentences.</b><a>Source: example.org ↗</a></div>'


def page(phone, researched):
    facts = ''.join(f'<div class="fact"><b>{head}</b><span class="meta">{rest}</span></div>' for head, rest in FACTS)
    section = f'<section class="panel trivia"><h2>Trivia</h2><div class="facts">{facts}{RESEARCHED if researched else ""}</div></section>'
    return look.set_b(phone).replace('</main>', section + '</main>')


FRAMES = {'282-set-trivia': False, '283-set-trivia-researched': True}

if __name__ == '__main__':
    out = Path(sys.argv[1])
    look.MODELS = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    for folder, researched in FRAMES.items():
        (out / folder).mkdir(parents=True, exist_ok=True)
        for w, h in ((1440, 1000), (390, 844)):
            phone = w == 390
            body = page(phone, researched) + (look.TABBAR if phone else '<div style="height:48px"></div>')
            (out / folder / f'light-{w}.html').write_text(
                f'<!doctype html><meta charset="utf-8"><meta name="frame-size" content="{w} {h}"><style>{look.FONTS}:root{{--w:{w}px}}{look.BASE}{look.LINE}{look.CSS_B}{CSS}</style>'
                f'<body class="{"phone" if phone else ""}">{body}</body>')
