"""The share pictures of the build test pages (#1603, slice 3).

    python scripts/build_test_share.py DATA_FOLDER OUT_FOLDER [--chrome PATH]

Writes OUT/share-<slug>.html for every AI model and OUT/share-build-test.html for the main page: self-contained 1200x630 pages, light only.
With --chrome each page is also rendered to DATA_FOLDER/img/<name>.png with headless Chrome.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import build_test_site as bt   # noqa: E402

FONTS = ROOT / 'design' / 'fonts'
LOCKUP = ROOT / 'scripts' / 'site' / 'lockup-horizontal-light.png'
LOCKUP_FALLBACK = ROOT / 'static' / 'brickwork' / 'lockup-horizontal-light.png'
LOCKUP_NAME = 'lockup-horizontal-light.png'
FONT_FILES = ('IBMPlexSans-Regular.woff2', 'IBMPlexSans-SemiBold.woff2', 'IBMPlexMono-Regular.woff2')
# The site tokens (light): text, page surface, soft surface, border, muted text.
TEXT, SURFACE, SOFT, BORDER, MUTED = '#1F2322', '#F8F8F6', '#EDEDE9', '#C9CBC6', '#5B605E'

CSS = f'''
@font-face{{font-family:"IBM Plex Sans";font-weight:400;src:url("IBMPlexSans-Regular.woff2") format("woff2")}}
@font-face{{font-family:"IBM Plex Sans";font-weight:600;src:url("IBMPlexSans-SemiBold.woff2") format("woff2")}}
@font-face{{font-family:"IBM Plex Mono";font-weight:400;src:url("IBMPlexMono-Regular.woff2") format("woff2")}}
*{{box-sizing:border-box;margin:0}}
html,body{{width:1200px;height:630px;overflow:hidden}}
body{{background:{SURFACE};color:{TEXT};font:400 22px/1.4 "IBM Plex Sans",sans-serif;display:flex;padding:48px;gap:40px}}
.left{{width:420px;display:flex;flex-direction:column;gap:22px}}
h1{{font-weight:600;font-size:46px;line-height:1.12}}
.bar{{height:22px;border:1px solid {TEXT};background:{SOFT}}}
.bar i{{display:block;height:100%;background:{TEXT}}}
.sub{{color:{MUTED}}}
.pill{{align-self:flex-start;border:1px solid {BORDER};padding:2px 12px;font-size:18px;font-family:"IBM Plex Mono",monospace}}
.foot{{margin-top:auto;display:flex;align-items:center;justify-content:space-between;font-size:18px;color:{MUTED}}}
.foot img{{height:34px}}
.right{{flex:1;display:flex;gap:20px}}
.card{{flex:1;display:flex;flex-direction:column;border:1px solid {BORDER};background:#fff;min-width:0;align-self:center}}
.card img,.card .none{{display:block;width:100%;aspect-ratio:1;object-fit:cover;background:#fff}}
.card .cap{{border-top:1px solid {BORDER};background:{SURFACE};padding:14px 16px;height:122px}}
.card b{{display:block;font-weight:600;font-size:21px}}
.card span{{font-size:19px;color:{MUTED}}}
'''


def card(title, picture, caption, folder):
    if picture:
        shown = f'<img src="{bt.e((folder / "img" / picture).resolve().as_uri())}" alt="">'
    else:
        shown = '<div class="none"></div>'
    return f'<div class="card">{shown}<div class="cap"><b>{bt.e(title)}</b><span>{bt.e(caption)}</span></div></div>'


def page_html(title, bar, text, sample, cards):
    meter = f'<div class="bar"><i style="width:{bar * 100:.2f}%"></i></div>' if bar is not None else ''
    pill = '<span class="pill">Sample data</span>' if sample else ''
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{bt.e(title)}</title><style>{CSS}</style></head><body>'
            f'<div class="left"><h1>{bt.e(title)}</h1>{meter}<p class="sub">{bt.e(text)}</p>{pill}'
            f'<div class="foot"><img src="{LOCKUP_NAME}" alt="Brick Work"><span>Parts: LDraw.org</span></div></div>'
            f'<div class="right">{cards}</div></body></html>')


def cards_for(builds, runs, model, folder, name_model=False):
    first = builds[0]
    best = bt.best_run(runs, model, first['build_id'])
    count = f'Best run: {bt.run_count(best)} of {first["pieces"]}' if best else 'No run'
    if name_model and best:
        count = f'{model}, best run: {bt.run_count(best)} of {first["pieces"]}'
    return (card('The instructions', first['picture'], f'{first["name"]}, files by {first["designer"]}, Back of the Box Builds', folder)
            + card('Its build', best.get('picture') if best else None, count, folder))


def write_pages(folder, out):
    """Write the HTML pages; returns the list of (html path, png name)."""
    folder, out = Path(folder), Path(out)
    builds, runs = bt.load(folder)
    out.mkdir(parents=True, exist_ok=True)
    for font in FONT_FILES:
        shutil.copyfile(FONTS / font, out / font)
    shutil.copyfile(LOCKUP if LOCKUP.is_file() else LOCKUP_FALLBACK, out / LOCKUP_NAME)
    sample = bool(json.loads((folder / 'builds.json').read_text()).get('sample'))
    main, single = bt.grouped_rank(builds, runs)
    ranked = main + single
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for row in ranked:
        mine = [r for r in runs if r['model_name'] == row['model']]
        position = ('Joint ' if row['tied'] else '') + bt.ordinal(row['rank'])
        group_size = len(single) if row in single else len(main)
        of_text = f'{group_size}{bt.SINGLE_SUFFIX}' if row in single else f'{group_size} AI models'
        text = f'{position} of {of_text}. Best of {len(mine)} runs, {bt.date_text(max(r["run_date"] for r in mine)).replace(" ", "\u00a0", 1)}.'
        html_text = page_html(f'{row["model"]} put {bt.pct(row["best"])} of the pieces fully right{bt.average_text(builds)}', row['best'], text, sample,
                              cards_for(builds, runs, row['model'], folder))
        path = out / f'share-{row["slug"]}.html'
        path.write_text(html_text)
        written.append((path, f'share-{row["slug"]}.png'))
    per_build = [len(bt.runs_of(runs, r['model'], b['build_id'])) for r in ranked for b in builds]
    n_runs = bt.range_text(per_build)
    label, names, pcts = bt.best_parts(bt.rank(ranked))
    text = f'{len(ranked)} AI models, {len(builds)} builds, {n_runs} runs of each build. {label}: {names} with {pcts} fully right{bt.average_text(builds)}.'
    top = bt.rank(ranked)[0]['model']
    html_text = page_html('Can AI build from instructions?', None, text, sample, cards_for(builds, runs, top, folder, name_model=True))
    path = out / 'share-build-test.html'
    path.write_text(html_text)
    written.append((path, 'share-build-test.png'))
    return written


def render(chrome, written, data):
    """Render every (html path, png name) of `written` in a temporary folder; only when all succeed, copy the pictures to
    data/img/ and write data/img/share.json (the data's digest and the picture names). Raises RuntimeError with Chrome's stderr."""
    data = Path(data)
    digest = bt.data_digest(data)   # before rendering: an edit during the run leaves share.json stale, so the pictures go unused
    with tempfile.TemporaryDirectory(prefix='share-render-') as scratch:
        done = []
        for html_path, png in written:
            target = Path(scratch) / png
            profile = Path(scratch) / f'profile-{len(done)}'
            try:
                result = subprocess.run([chrome, '--headless=new', '--disable-gpu', '--hide-scrollbars', '--force-device-scale-factor=1',
                                         '--virtual-time-budget=8000', '--window-size=1200,630', f'--screenshot={target}',
                                         f'--user-data-dir={profile}', Path(html_path).resolve().as_uri()],
                                        capture_output=True, text=True, errors='replace', timeout=120)
            except (OSError, subprocess.TimeoutExpired) as error:
                raise RuntimeError(f'Chrome did not render {png}: {error}') from error
            if result.returncode or not target.is_file() or target.read_bytes()[:8] != bt.PNG_SIGNATURE:
                raise RuntimeError(f'Chrome did not render {png} (exit code {result.returncode}): {result.stderr[-2000:]}')
            done.append((target, png))
        img = data / 'img'
        img.mkdir(parents=True, exist_ok=True)
        (img / 'share.json').unlink(missing_ok=True)   # an interrupted copy then leaves no share.json, so no picture is used
        for target, png in done:
            shutil.copyfile(target, img / png)
        (img / 'share.json').write_text(json.dumps({'data': digest, 'pictures': [png for _, png in done]}))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('data')
    parser.add_argument('out')
    parser.add_argument('--chrome')
    args = parser.parse_args(argv)
    written = write_pages(args.data, args.out)
    if args.chrome:
        render(args.chrome, written, args.data)
    print(f'Wrote {len(written)} share pages in {args.out}' + (' and their pictures' if args.chrome else ''))


if __name__ == '__main__':
    main()
