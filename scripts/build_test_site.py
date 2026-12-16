"""The build test page (/build-test/): a data-driven main page from scripts/site/build-test/ (builds.json, runs/*.json, img/*.webp).

    build_test(out, folder)   writes out/build-test/index.html and copies the pictures

Per-model pages, the gallery and the share picture are later slices. The page needs no JavaScript: the build tabs are links to
sections that `:target` shows. Every value from the data goes through html.escape.
"""
import datetime
import html
import json
import math
import re
import shutil
from pathlib import Path

SCHEMA = 1
LICENCE = 'permission:backoftheboxbuilds'
REPO_URL = 'https://github.com/Ulef1005/build-test'
LDRAW_URL = 'https://www.ldraw.org/'
MONTHS = ('January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December')
DESCRIPTION = '{n} AI models each built the same {b} models from a picture and the instructions. See how many pieces each got exactly right.'
RESERVED_IDS = frozenset({'all', 'results', 'how', 'score', 'cost', 'main'})


def e(value):
    return html.escape(str(value), quote=True)


def slug(name):
    """The folder of a model's page: lowercase, non-alphanumeric runs collapsed to '-' and trimmed."""
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


def mean(values):
    values = list(values)
    return sum(values) / len(values)


# ---------------------------------------------------------------- data

def check_picture_name(name, context):
    if not isinstance(name, str) or not name or '/' in name or '\\' in name or name.startswith('.'):
        raise ValueError(f'{context}: picture name {name!r} must be a plain file name')


def check_https_url(url, field, context):
    if not isinstance(url, str) or not url.startswith('https://'):
        raise ValueError(f'{context}: {field} {url!r} must start with https://')


def check_picture_file(folder, name, context):
    check_picture_name(name, context)
    path = folder / 'img' / name
    if path.is_symlink():
        raise ValueError(f'{context}: the picture img/{name} must not be a symlink')
    if not path.is_file():
        raise ValueError(f'{context}: the picture img/{name} is missing in {folder}')
    if not path.resolve().is_relative_to((folder / 'img').resolve()):
        raise ValueError(f'{context}: the picture img/{name} must lie inside the img folder')


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_number(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def check_positive_int(value, field, context):
    if not is_int(value) or value <= 0:
        raise ValueError(f'{context}: {field} must be a positive integer, got {value!r}')


def build_pictures(build):
    return [build['picture'], *(build.get('pictures') or {}).values(), *(part['picture'] for part in (build.get('parts') or []))]


def check_run(run, file, builds_by_id):
    """The data checks of one run (file is the file name, for messages)."""
    total = run['pieces_total']
    if not is_int(total) or total <= 0:
        raise ValueError(f'{file}: pieces_total must be positive, got {total!r}')
    if total != builds_by_id[run['build_id']]['pieces']:
        raise ValueError(f'{file}: pieces_total {total!r} differs from the build\'s pieces {builds_by_id[run["build_id"]]["pieces"]!r}')
    status = run.get('status')
    if not isinstance(status, str) or status not in ('ok', 'failed'):
        raise ValueError(f'{file}: status must be "ok" or "failed", got {status!r}')
    is_ok = status == 'ok'
    for field in ('fully_right', 'place_any_colour'):
        counts = run.get(field)
        if not isinstance(counts, dict):
            if is_ok or counts is not None:
                raise ValueError(f'{file}: {field} must be an object of counts')
            counts = {}
        if is_ok:
            for key in ('4', '8', '20'):
                if key not in counts:
                    raise ValueError(f'{file}: {field} is missing the key {key!r}')
        for key, value in counts.items():
            if not is_int(value) or not 0 <= value <= total:
                raise ValueError(f'{file}: {field}[{key!r}] must be an integer from 0 to pieces_total ({total}), got {value!r}')
    steps_total = builds_by_id[run['build_id']]['steps']
    steps_ok = run.get('steps_before_first_mistake')
    if is_ok or steps_ok is not None:
        if not is_int(steps_ok) or not 0 <= steps_ok <= steps_total:
            raise ValueError(f'{file}: steps_before_first_mistake must be an integer from 0 to steps_total ({steps_total}), got {steps_ok!r}')
    run_cost = run.get('cost')
    if run_cost is not None and not isinstance(run_cost, dict):
        raise ValueError(f'{file}: cost must be an object or null, got {run_cost!r}')
    if isinstance(run_cost, dict):
        if run_cost.get('kind') not in ('usd', 'subscription', 'free', 'unknown'):
            raise ValueError(f'{file}: cost.kind {run_cost.get("kind")!r} must be usd, subscription, free or unknown')
        usd = run_cost.get('usd')
        if usd is not None and (not is_number(usd) or usd < 0):
            raise ValueError(f'{file}: cost.usd must be a number of at least 0, got {usd!r}')
    date = run.get('run_date')
    try:
        if not isinstance(date, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
            raise ValueError
        datetime.date.fromisoformat(date)
    except ValueError:
        raise ValueError(f'{file}: run_date {date!r} must be an ISO date (YYYY-MM-DD)') from None
    if 'price_basis' in run and run['price_basis'] not in ('batch', 'live'):
        raise ValueError(f'{file}: price_basis {run["price_basis"]!r} must be "batch" or "live"')
    attempt = run.get('attempt', 1)
    if not is_int(attempt) or attempt < 1:
        raise ValueError(f'{file}: attempt must be an integer of at least 1, got {attempt!r}')
    reason = run.get('repeat_reason')
    if attempt > 1 and (not isinstance(reason, str) or not reason.strip()):
        raise ValueError(f'{file}: a run with attempt {attempt} needs a non-empty repeat_reason')
    if run.get('repeat_extra_usd') is not None:
        extra = run['repeat_extra_usd']
        if not is_number(extra) or extra < 0:
            raise ValueError(f'{file}: repeat_extra_usd must be a number of at least 0, got {extra!r}')
        cost = run.get('cost')
        if attempt <= 1 or not isinstance(cost, dict) or cost.get('kind') != 'usd':
            raise ValueError(f'{file}: repeat_extra_usd is allowed only when attempt is above 1 and the cost kind is usd')


def load(folder):
    """(builds, runs) from folder/builds.json and folder/runs/*.json. Validates schema, licence, ids, URLs, picture names/files,
    non-empty data, run data, complete model coverage, and unique run ids and model slugs."""
    folder = Path(folder)
    if folder.is_symlink():
        raise ValueError(f'{folder}: the data folder must not be a symlink')
    for sub in ('runs', 'img'):
        if (folder / sub).is_symlink():
            raise ValueError(f'{folder}: the {sub} folder must not be a symlink')
        if (folder / sub).is_dir():
            for file in (folder / sub).iterdir():
                if file.is_symlink():
                    raise ValueError(f'{sub}/{file.name}: a file must not be a symlink')
    if (folder / 'builds.json').is_symlink():
        raise ValueError(f'{folder}: builds.json must not be a symlink')
    data = json.loads((folder / 'builds.json').read_text())
    if data.get('schema') != SCHEMA:
        raise ValueError(f'builds.json: schema {data.get("schema")!r}, expected {SCHEMA}')
    builds = data['builds']
    if not builds:
        raise ValueError('builds.json: builds list must not be empty')
    known = set()
    for build in builds:
        build_id = build['build_id']
        if not isinstance(build_id, str) or not re.fullmatch(r'[a-z][a-z0-9-]*', build_id):
            raise ValueError(f'build_id {build_id!r} must start with a lowercase letter and contain only lowercase letters, digits and hyphens')
        if build_id in RESERVED_IDS:
            raise ValueError(f'build_id {build_id!r} is reserved')
        if build_id in known:
            raise ValueError(f'duplicate build_id {build_id!r}')
        known.add(build_id)
        if build.get('licence') != LICENCE:
            raise ValueError(f'{build_id}: licence {build.get("licence")!r} is not allowed, only {LICENCE!r}')
        check_positive_int(build['pieces'], 'pieces', build_id)
        check_positive_int(build['steps'], 'steps', build_id)
        for part in build.get('parts') or []:
            check_positive_int(part['count'], 'part count', build_id)
        check_https_url(build.get('moc_url'), 'moc_url', build_id)
        if build.get('designer_url') is not None:
            check_https_url(build['designer_url'], 'designer_url', build_id)
        for name in build_pictures(build):
            check_picture_file(folder, name, build_id)
    builds_by_id = {b['build_id']: b for b in builds}
    runs = []
    seen_runs, model_slugs, model_builds = set(), {}, {}
    for file in sorted((folder / 'runs').glob('*.json')):
        run = json.loads(file.read_text())
        if run.get('schema') != SCHEMA:
            raise ValueError(f'{file.name}: schema {run.get("schema")!r}, expected {SCHEMA}')
        if run.get('build_id') not in known:
            raise ValueError(f'{file.name}: unknown build_id {run.get("build_id")!r}')
        if 'run_id' not in run:
            raise ValueError(f'{file.name}: run_id is missing')
        run_id = run['run_id']
        if run_id in seen_runs:
            raise ValueError(f'{file.name}: duplicate run_id {run_id!r}')
        seen_runs.add(run_id)
        check_run(run, file.name, builds_by_id)
        if run.get('picture') is not None:
            check_picture_file(folder, run['picture'], file.name)
        model_name = run.get('model_name')
        if not isinstance(model_name, str) or not model_name.strip():
            raise ValueError(f'{file.name}: model_name {model_name!r} must be a non-empty string')
        model_slug = slug(model_name)
        if not model_slug:
            raise ValueError(f'{file.name}: model_name {model_name!r} produces an empty slug')
        if model_slug in model_slugs and model_slugs[model_slug] != model_name:
            raise ValueError(f'{file.name}: model_name {model_name!r} and {model_slugs[model_slug]!r} share slug {model_slug!r}')
        model_slugs[model_slug] = model_name
        model_builds.setdefault(model_name, set()).add(run['build_id'])
        runs.append(run)
    if not runs:
        raise ValueError(f'{folder}: no runs found in runs/')
    for model_name, covered in model_builds.items():
        missing = sorted(known - covered)
        if missing:
            raise ValueError(f'{model_name}: missing runs for {", ".join(missing)}')
    return builds, runs


def share(run, field='fully_right', key='4'):
    """The share of the build's pieces in one count. A run whose status is not "ok" is kept for the counts but scores 0 pieces."""
    return 0 if run['status'] != 'ok' else run[field][key] / run['pieces_total']


def steps_before(run):
    return 0 if run['status'] != 'ok' else run['steps_before_first_mistake']   # a failed run scores 0, as above


def standings(builds, runs, build_id=None):
    """One row per AI model (all builds, or one build): the means are taken per build first, so every build counts the same."""
    ids = [b['build_id'] for b in builds if build_id in (None, b['build_id'])]
    if not ids:
        raise ValueError(f'unknown build_id {build_id!r}')
    models = {}
    for run in runs:
        if run['build_id'] in ids:
            models.setdefault(run['model_name'], []).append(run)
    rows = []
    for name, mine in models.items():
        def over_builds(value, mine=mine):
            return mean(mean(value(r) for r in mine if r['build_id'] == i) for i in ids if any(r['build_id'] == i for r in mine))
        costs = [r.get('cost') for r in mine]
        if any(not isinstance(c, dict) or c.get('kind') in (None, 'unknown') or (c['kind'] == 'usd' and c.get('usd') is None) for c in costs):
            cost = 'unknown'
        else:
            kinds = {c['kind'] for c in costs}
            if kinds == {'usd'}:
                cost = mean(r['cost']['usd'] + (r.get('repeat_extra_usd') or 0) for r in mine)
            elif len(kinds) == 1:
                cost = kinds.pop()
            else:
                cost = 'mixed'
        shares = [share(r) for r in mine]
        rows.append({'model': name, 'slug': slug(name), 'provider': mine[0]['provider'],
                     'mean': over_builds(share), 'low': min(shares), 'high': max(shares),
                     'within_one_stud': over_builds(lambda r: share(r, 'fully_right', '20')),
                     'any_colour': over_builds(lambda r: share(r, 'place_any_colour', '4')),
                     'steps_before': over_builds(steps_before),
                     'cost': cost, 'runs': len(mine)})
    return rows


def spread(row):
    return row['high'] - row['low']


def same_mean(a, b):
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)


def rank(rows):
    """Rows by mean, best first, with `rank` (competition ranking), `label` ('3' or '=3'), `tied`, `equal_means` (every mean of the group
    equals the anchor's) and `next_rank`. A group starts at the first model not yet in one (the anchor); each following model joins while
    anchor.mean == model.mean (math.isclose) or anchor.mean - model.mean < min(anchor spread, model spread). No chaining: only the anchor
    is compared."""
    ordered = sorted(rows, key=lambda row: -row['mean'])
    out = []
    start = 0
    while start < len(ordered):
        anchor = ordered[start]
        end = start + 1
        while end < len(ordered) and (same_mean(anchor['mean'], ordered[end]['mean'])
                                      or anchor['mean'] - ordered[end]['mean'] < min(spread(anchor), spread(ordered[end]))):
            end += 1
        position, size = start + 1, end - start
        equal = all(same_mean(anchor['mean'], r['mean']) for r in ordered[start:end])
        for row in ordered[start:end]:
            out.append({**row, 'rank': position, 'tied': size > 1, 'label': f'={position}' if size > 1 else str(position),
                        'equal_means': equal, 'next_rank': position + size})
        start = end
    return out


def random_line(builds, build_id=None):
    """The share of pieces fully right by guessing: the mean of random_baseline / pieces over the builds (or one build)."""
    chosen = [b for b in builds if build_id in (None, b['build_id'])]
    if not chosen:
        raise ValueError(f'unknown build_id {build_id!r}')
    return mean(b['random_baseline'] / b['pieces'] for b in chosen)


# ---------------------------------------------------------------- markup

def pct(value):
    return f'{value * 100:.0f}%'


def img(src, alt):
    return f'<img src="img/{e(src)}" alt="{e(alt)}" loading="lazy" decoding="async">'


def date_text(iso):
    year, month, day = (int(part) for part in iso.split('-'))
    return f'{day} {MONTHS[month - 1]} {year}'


def cost_text(cost):
    return e(cost) if isinstance(cost, str) else f'${cost:.2f}'


def table(builds, runs, build_id, up):
    rows = rank(standings(builds, runs, build_id))
    rnd = random_line(builds, build_id)
    body = ''
    for row in rows:
        bar = (f'<div class="bt-bar" style="--m:{row["mean"] * 100:.2f}%;--lo:{row["low"] * 100:.2f}%;--w:{spread(row) * 100:.2f}%;--r:{rnd * 100:.2f}%">'
               '<span class="bt-fill"></span><span class="bt-range"></span><span class="bt-rand"></span></div>')
        body += (f'<tr><td class="bt-rank mono">{e(row["label"])}</td>'
                 f'<th scope="row"><a href="{up}build-test/{e(row["slug"])}/">{e(row["model"])}</a><span class="bt-prov">{e(row["provider"])}</span></th>'
                 f'<td class="bt-barcell">{bar}</td>'
                 f'<td class="mono bt-main">{pct(row["mean"])}</td><td class="mono">{pct(row["within_one_stud"])}</td>'
                 f'<td class="mono">{pct(row["low"])} to {pct(row["high"])}</td><td class="mono">{pct(row["any_colour"])}</td>'
                 f'<td class="mono">{row["steps_before"]:.1f}</td><td class="mono">{cost_text(row["cost"])}</td></tr>')
    head = ('<tr><th scope="col">Rank</th><th scope="col">AI model</th>'
            f'<th scope="col" class="bt-barhead">Share of the pieces, 0 to 100%<span class="bt-randkey">Random guessing {rnd * 100:.1f}%</span></th>'
            '<th scope="col">Fully right</th><th scope="col">Within one stud</th><th scope="col">Lowest to highest run</th>'
            '<th scope="col">Right place, any colour</th><th scope="col">Steps before first mistake</th><th scope="col">Cost per run</th></tr>')
    return (f'<div class="bt-scroll" tabindex="0" role="region" aria-label="Results table"><table class="bt-table"><thead>{head}</thead>'
            f'<tbody>{body}</tbody></table></div>'), rows


def cost_chart(rows):
    """An inline SVG scatter: x = cost per run (log scale), y = fully right. Only models with a usd cost > 0 are drawn."""
    points = [row for row in rows if not isinstance(row['cost'], str) and row['cost'] > 0]
    if not points:
        return ''
    width, height, left, right, top, bottom = 640, 360, 56, 24, 16, 44
    lo, hi = min(p['cost'] for p in points) / 1.6, max(p['cost'] for p in points) * 1.6
    span = math.log(hi) - math.log(lo)
    x_of = lambda cost: left + (math.log(cost) - math.log(lo)) / span * (width - left - right)
    y_of = lambda value: top + (1 - value) * (height - top - bottom)
    ticks = [m * 10.0 ** k for k in range(math.floor(math.log10(lo)), math.ceil(math.log10(hi)) + 1) for m in (1, 2, 5) if lo <= m * 10.0 ** k <= hi]
    parts = [f'<svg class="bt-chart" viewBox="0 0 {width} {height}" role="img" '
             'aria-label="Cost per run and score: one dot per AI model, cost on a log scale, share of pieces fully right">']
    for step in (0, .25, .5, .75, 1):
        parts.append(f'<line class="grid" x1="{left}" x2="{width - right}" y1="{y_of(step):.1f}" y2="{y_of(step):.1f}"/>'
                     f'<text class="tick" x="{left - 8}" y="{y_of(step) + 4:.1f}" text-anchor="end">{step * 100:.0f}%</text>')
    for tick in ticks:
        label = f'${tick:.2f}' if tick >= 0.01 else f'${tick:g}'
        parts.append(f'<line class="grid" x1="{x_of(tick):.1f}" x2="{x_of(tick):.1f}" y1="{top}" y2="{height - bottom}"/>'
                     f'<text class="tick" x="{x_of(tick):.1f}" y="{height - bottom + 18}" text-anchor="middle">{label}</text>')
    parts.append(f'<text class="axis" x="{(left + width - right) / 2:.0f}" y="{height - 6}" text-anchor="middle">Cost per run (log scale)</text>')
    for p in points:
        x, y = x_of(p['cost']), y_of(p['mean'])
        near_edge = x > width * 0.7
        anchor = 'end' if near_edge else 'start'
        parts.append(f'<g><title>{e(p["model"])}: {cost_text(p["cost"])}, {pct(p["mean"])}</title><circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="6"/>'
                     f'<text class="dotlabel" x="{x + (-10 if near_edge else 10):.1f}" y="{y + 4:.1f}" text-anchor="{anchor}">{e(p["model"])}</text></g>')
    parts.append('</svg>')
    return ''.join(parts)


def join_and(items):
    return ' and '.join(items)


def unique(values):
    return list(dict.fromkeys(values))


def credits(builds):
    names = join_and(e(b['name']) for b in builds)
    sources = join_and(e(re.sub(r',\s*pages?\b.*$', '', s)) for s in unique(b['source'] for b in builds))
    designers = join_and(e(d) for d in unique(b['designer'] for b in builds))
    urls = unique(b['moc_url'] for b in builds)
    if len(urls) == 1:
        links = f'<a class="link" href="{e(urls[0])}">See them there.</a>'
    else:
        links = ' '.join(f'<a class="link" href="{e(b["moc_url"])}">See {e(b["name"])} there.</a>' for b in builds)
    return (f'<p class="small">The builds: {names}, from {sources}. Files by {designers}, with the permission of Back of the Box Builds. {links}</p>'
            f'<p class="small">Part shapes: the LDraw parts library, <a class="link" href="{LDRAW_URL}">LDraw.org</a></p>'
            f'<p class="small">The test code is in a public repository. <a class="link" href="{REPO_URL}">See the code on GitHub</a></p>')


def not_shown_html(rows):
    """The "Not shown" line: the models without a dot in the cost chart, grouped by the reason."""
    reasons = {}
    for r in rows:
        cost = r['cost']
        if cost in ('subscription', 'free'):
            reason = 'subscription or free, no cost per run'
        elif cost == 'unknown':
            reason = 'cost not known'
        elif cost == 'mixed':
            reason = 'cost kinds differ between runs'
        elif not isinstance(cost, str) and cost <= 0:
            reason = 'no cost'
        else:
            continue
        reasons.setdefault(reason, []).append(r['model'])
    if not reasons:
        return ''
    return '<p class="small">' + ' '.join(f'Not shown: {join_and(e(n) for n in names)} ({reason}).' for reason, names in reasons.items()) + '</p>'


def batch_state(runs):
    """'all', 'some' or None: how many runs have price_basis "batch"."""
    batch = sum(1 for r in runs if r.get('price_basis') == 'batch')
    return None if not batch else 'all' if batch == len(runs) else 'some'


def repeat_items(builds, runs):
    """The "How we keep it fair" list items about repeated runs (attempt above 1), one sentence per kind of repeat."""
    names = {b['build_id']: b['name'] for b in builds}
    groups = {}
    for r in runs:
        attempt = r.get('attempt') or 1
        if attempt > 1:
            text_reason = str(r.get('repeat_reason', ''))
            out_of_tokens = re.search(r'ran out of (output )?tokens', text_reason, re.I) or 'max_tokens' in text_reason.lower()
            reason = 'ran out of tokens' if out_of_tokens else 'failed'
            key = (reason, attempt - 1, r.get('repeat_extra_usd') is not None)
            groups.setdefault(key, []).append(f'{e(r["model_name"])}, {e(names.get(r["build_id"], r["build_id"]))}')
    if not groups:
        return '<li>No run was repeated.</li>'
    items = ''
    for (reason, times, extra), entries in groups.items():
        count = 'once' if times == 1 else f'{times} times'
        if len(entries) == 1:
            text = f'One run ({entries[0]}) {reason} and was repeated {count}; the repeat counts'
            text += ', and its cost includes the failed attempt.' if extra else '.'
        else:
            text = f'{len(entries)} runs ({"; ".join(entries)}) {reason} and were repeated {count}; the repeats count'
            text += ', and their cost includes the failed attempts.' if extra else '.'
        items += f'<li>{text}</li>'
    return items


def body_html(builds, runs, sample, up):
    rows_all = standings(builds, runs)
    n_models, n_builds = len(rows_all), len(builds)
    per_pair = {}
    for run in runs:
        key = (run['model_name'], run['build_id'])
        per_pair[key] = per_pair.get(key, 0) + 1
    pair_counts = [per_pair.get((r['model'], b['build_id']), 0) for r in rows_all for b in builds]
    min_runs, max_runs = min(pair_counts), max(pair_counts)
    n_runs = str(min_runs) if min_runs == max_runs else f'{min_runs} to {max_runs}'
    run_date = date_text(max(run['run_date'] for run in runs))
    first = builds[0]

    all_table, ranked = table(builds, runs, None, up)
    shown = list(ranked)
    views = f'<section class="bt-view" id="all" aria-label="All builds">{all_table}</section>'
    for build in builds:
        build_table, build_ranked = table(builds, runs, build['build_id'], up)
        shown += build_ranked
        views += f'<section class="bt-view" id="{e(build["build_id"])}" aria-label="{e(build["name"])}">{build_table}</section>'
    tabs = '<a href="#all">All builds</a>' + ''.join(f'<a href="#{e(b["build_id"])}">{e(b["name"])}</a>' for b in builds)
    rnd = random_line(builds)
    tie_note = ''
    first_tie = next((r for r in shown if r['tied']), None)
    if first_tie:
        two = first_tie['next_rank'] - first_tie['rank'] == 2
        means = 'the two means' if two else 'the means'
        if first_tie['equal_means']:
            tie_text = f'Tied: {means} are the same. The next rank is {first_tie["next_rank"]}.'
        elif not two:
            tie_text = (f'Tied: each AI model\'s mean is closer to the group\'s top mean than the smaller of their two spreads. '
                        f'The next rank is {first_tie["next_rank"]}.')
        else:
            spreads = 'either AI model\'s spread' if two else 'any AI model\'s spread'
            tie_text = (f'Tied: the gap between {means} is smaller than '
                        f'{spreads}. The next rank is {first_tie["next_rank"]}.')
        tie_note = f'<p class="small"><span class="mono">{e(first_tie["label"])}</span> {tie_text}</p>'
    top, bottom = ranked[0], ranked[-1]

    strip = ''.join(f'<figure class="bt-fig">{img(b["picture"], b["name"] + ": reference picture")}'
                    f'<figcaption class="small">{e(b["name"])}, files by {e(b["designer"])}. {e(b["pieces"])} pieces in {e(b["steps"])} steps.</figcaption></figure>'
                    for b in builds)
    badge = '<span class="pill plain">Sample data</span>' if sample else ''
    parts_grid = ''
    for p in first.get('parts') or []:
        part_alt = p['name'] + ', ' + p['colour'] + ': the part'
        parts_grid += (f'<figure class="bt-part">{img(p["picture"], part_alt)}'
                       f'<figcaption class="small">{e(p["count"])} × {e(p["name"])}, {e(p["colour"])}</figcaption></figure>')
    first_pictures = first.get('pictures') or {}
    model_img = img(first_pictures['model'], first['name'] + ': the finished model') if first_pictures.get('model') else ''
    scored_img = img(first_pictures['scored'], first['name'] + ': what gets scored') if first_pictures.get('scored') else ''
    chart = cost_chart(rows_all)
    chart_note = '<p class="small">One dot per AI model. The higher, the better it builds. The further left, the cheaper it is.</p>' if chart else ''
    not_shown_text = not_shown_html(rows_all)
    batch = batch_state(runs)
    batch_note = ''
    batch_fair = ''
    if batch:
        batch_note = (f'<p class="small">Cost per run at batch prices: {batch} runs went through Anthropic\'s batch processing, '
                      'which charges half the list price. A live call costs about twice as much.</p>')
        batch_fair = (f'<li>{batch.capitalize()} runs used batch processing. It lowers the cost, not the score: '
                      'same model, same request, same effort.</li>')
    repeated = repeat_items(builds, runs)
    sizes = join_and(str(n) for n in sorted(b['pieces'] for b in builds))
    demo = f'{up}demo/collection/sets/'

    return f'''<div class="site">
<div class="sec"><div class="inner">
<div class="pagehead"><span class="label"><a href="{up}">Home</a> / Build test</span>
<h1 class="display page">Can AI build from instructions?</h1>
<p class="lede">{n_models} AI models each got a box of bricks, a picture of the finished model and the instructions. Each answered once, with every piece. We counted how many pieces ended up in exactly the right place.</p>
<div class="btns"><a class="btn primary" href="#results">All builds</a><a class="btn" href="#how">How it works</a><a class="btn" href="{REPO_URL}">Code on GitHub</a></div>
<p class="small bt-counts"><span class="mono">{n_models}</span> AI models · <span class="mono">{n_builds}</span> builds · <span class="mono">{n_runs}</span> runs of each build · Run on {e(run_date)} {badge}</p></div>
<div class="bt-strip">{strip}</div>
</div></div>

<div class="sec alt" id="results"><div class="inner">
<div class="head"><span class="label">Results</span>
<h2>The best AI model gets {pct(top["mean"])} of the pieces right, the last one {pct(bottom["mean"])}</h2></div>
<div class="bt-wrap"><nav class="bt-tabs" aria-label="Builds">{tabs}</nav><div class="bt-views">{views}</div></div>
<div class="bt-notes">
<p class="small">Random guessing: {rnd * 100:.1f}% of the pieces fully right when each step's pieces are put at random places. It has no rank.</p>
{tie_note}
<p class="small">Mean of {n_runs} runs of each build, every build counting the same. The thin line runs from the lowest to the highest run. Within one stud: the place may be off by up to one stud; it does not count for the rank.</p>
</div>
</div></div>

<div class="sec"><div class="inner">
<div class="head"><span class="label">Cost</span><h2>Cost per run and score</h2></div>
{chart}
{chart_note}
{batch_note}
{not_shown_text}
</div></div>

<div class="sec alt" id="how"><div class="inner">
<div class="head"><span class="label">How the test works</span><h2>One box, the whole booklet, one answer</h2>
<p class="lede">Every AI model gets the same pieces, the same pictures and the same rules.</p></div>
<div class="grid g2 bt-steps">
<div class="card"><span class="n mono">1</span><h3>It gets the box</h3><p class="small">The AI model sees exactly the pieces the build needs: how many, which colour, which size.</p><div class="bt-parts">{parts_grid}</div></div>
<div class="card"><span class="n mono">2</span><h3>It sees the whole build</h3><p class="small">A picture of the finished model and every step of the instructions, all at once.</p>{model_img}</div>
<div class="card"><span class="n mono">3</span><h3>It answers once</h3><p class="small">The AI model names every piece, its place and its turn, step by step, in one answer. The test program builds it.</p>
<dl class="bt-example"><div><dt>Piece</dt><dd>Brick 2 × 4, white</dd></div><div><dt>Place</dt><dd>On the red layer, 1 stud across, 2 studs back</dd></div><div><dt>Turn</dt><dd>A quarter turn</dd></div></dl></div>
<div class="card"><span class="n mono">4</span><h3>No second try</h3><p class="small">It gets no feedback, no tools and no picture of its own build. What it says is what gets scored.</p>{scored_img}</div>
</div></div></div>

<div class="sec"><div class="inner">
<div class="head"><span class="label">How we score it</span><h2>A piece counts only if shape, colour, place and turn all match</h2></div>
<div class="grid g3">
<div class="card"><h3>Pieces fully right</h3><p class="small">This score ranks the list. The place may be off by a fifth of a stud (4 LDraw units). Two looser counts are shown beside it and never ranked: close (8 units) and within one stud (20 units).</p></div>
<div class="card"><h3>Right place, any colour</h3><p class="small">As above, but the colour may be wrong. Colours are hard to tell apart in print.</p></div>
<div class="card"><h3>Steps before the first mistake</h3><p class="small">The steps from the start in which every piece is fully right.</p></div>
</div>
<p class="small">Before counting, the whole build is moved and turned in quarter turns to its best fit. A build in the wrong corner of the table loses nothing.</p>
</div></div>

<div class="sec alt"><div class="inner">
<div class="grid g2">
<div class="card"><h2>What the test does not show</h2><ul class="bt-list">
<li>Whether an AI model can design something new. It only follows instructions.</li>
<li>How it does on large builds. Ours have {e(sizes)} pieces.</li>
<li>A lasting ranking. The test ran once, on one date, and AI models change.</li></ul></div>
<div class="card"><h2>How we keep it fair</h2><ul class="bt-list">
<li>{n_runs} runs of each build, and the spread is shown beside the mean.</li>
<li>The same pieces, pictures and limits for every AI model.</li>
{batch_fair}{repeated}</ul></div>
</div></div></div>

<div class="sec"><div class="inner">
<div class="head"><span class="label">About</span><h2>The job behind the test</h2></div>
<p>Many sets on a collector's shelf have paper instructions but no 3D model. This test asks whether AI could make one from the pictures.</p>
<h3>Brick Work does not build models.</h3>
<p>It is a free, self-hosted workbench for the bricks you already own: check sets, find missing parts, know where they are stored.</p>
<div class="btns"><a class="btn primary" href="{demo}">Open the Brick Work demo</a><a class="link" href="{up}install/">Install it</a></div>
<div class="bt-credits">{credits(builds)}</div>
</div></div>
</div>'''


def tab_style(builds):
    """Marks the open tab: All builds when no build is targeted or #all is, else the targeted build's tab (build ids are checked in load)."""
    rules = ['.bt-wrap:not(:has(.bt-view:target)) .bt-tabs a[href="#all"]',
             '.bt-wrap:has(#all:target) .bt-tabs a[href="#all"]']
    rules += [f'.bt-wrap:has(#{b["build_id"]}:target) .bt-tabs a[href="#{b["build_id"]}"]' for b in builds]
    return '<style>' + ','.join(rules) + '{background:var(--tw-accent-soft);box-shadow:inset 0 0 0 2px var(--tw-text);font-weight:600}</style>'


def build_test(out, folder):
    """Write out/build-test/index.html and copy folder/img/* to out/build-test/img/."""
    from scripts import build_site
    folder, out = Path(folder), Path(out)
    builds, runs = load(folder)
    sample = bool(json.loads((folder / 'builds.json').read_text()).get('sample'))
    target = out / 'build-test'
    if target.exists():
        shutil.rmtree(target)
    (target / 'img').mkdir(parents=True, exist_ok=True)
    names = {name for build in builds for name in build_pictures(build)}
    names |= {run['picture'] for run in runs if run.get('picture') is not None}
    for name in sorted(names):
        shutil.copy(folder / 'img' / name, target / 'img' / name)
    n_models = len({run['model_name'] for run in runs})
    text = build_site.page('Build test', body_html(builds, runs, sample, '../'), 1, current='Build test', main='marketing',
                           path='build-test/', description=DESCRIPTION.format(n=n_models, b=len(builds)), head=tab_style(builds))
    (target / 'index.html').write_text(text)
    return target / 'index.html'
