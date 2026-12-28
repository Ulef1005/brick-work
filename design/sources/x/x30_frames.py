"""3D parts, a page in Workbench (#1969): find a part by rough words or in a tree, and see it in 3D in every colour.

    python3 x30_frames.py build|check

249 the start with the groups; 250 results; 251 the tree at its last level; 252 one part in 3D; 253 the other states of search and tree;
254 the other states of one part. Names, colours and counts are the catalogue's of December 2026; what is owned is made up.
The part pictures are drawn from LDraw.org's parts library (CC BY 4.0) by ldraw_parts.py and lie in screens-b/parts-1969/. In the app
the small pictures are the catalogue's own.
"""
import importlib.util, pathlib, sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def _load(name):
    s = importlib.util.spec_from_file_location(name, HERE / f'{name}.py')
    m = importlib.util.module_from_spec(s); s.loader.exec_module(m)
    return m


X = _load('x_frames')
B, ic = X.B, X.ic
NAV = B.GROUPS['Workbench']
if '3D parts' not in NAV:
    NAV.insert(NAV.index('Part Spotter') + 1, '3D parts')
X.CSS += '''
.z{padding:26px 32px 0;display:flex;flex-direction:column;gap:20px}
.z-find{display:flex;gap:10px;align-items:stretch}
.z-in{flex:1;min-width:0;height:52px;display:flex;align-items:center;gap:10px;padding:0 14px;border:1.5px solid var(--tw-text);border-radius:var(--tw-r-1);background:var(--tw-field);font:400 17px var(--tw-font);color:var(--tw-text)}
.z-in span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.z-in .ph{color:var(--tw-text-2)}.z-in .x{margin-left:auto;flex:none;display:flex}
.z-find .btn{height:52px}
.z-sub{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px 20px;margin-top:-8px;font:400 14px/20px var(--tw-font);color:var(--tw-text-2)}
.z-a{color:var(--tw-accent-text);font-weight:600;text-decoration:none}
.z-tog{display:inline-flex;align-items:center;gap:10px;min-height:44px;color:var(--tw-text);font:500 14px var(--tw-font)}
.z-h{display:flex;align-items:baseline;gap:12px;border-bottom:1px solid var(--tw-divider);padding-bottom:6px}
.z-h .lbl{color:var(--tw-text)}.z-h .r{margin-left:auto;font:400 13px var(--tw-mono);color:var(--tw-text-2)}
.z-groups{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.z-g{display:flex;align-items:center;gap:14px;padding:10px;background:var(--tw-surface);border:1px solid var(--tw-divider);border-radius:var(--tw-r-2);min-width:0}
.z-t{flex:none;display:grid;place-items:center;background:#fff;border-radius:var(--tw-r-1);color:#1a1e1e}
.z-t img{display:block;width:86%;height:86%;object-fit:contain}
.z-g .z-t{width:84px;height:84px}
.z-n{font:600 15px/20px var(--tw-font);color:var(--tw-text);overflow-wrap:anywhere}
.z-m{font:400 12.5px/18px var(--tw-mono);color:var(--tw-text-2)}
.z-cards{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:14px}
.z-c{display:flex;flex-direction:column;background:var(--tw-surface);border:1px solid var(--tw-divider);border-radius:var(--tw-r-2);padding:9px;min-width:0}
.z-c .z-t{width:100%;aspect-ratio:4/3}
.z-c .z-t img{height:88%;width:88%}
.z-c .num{border-top:1.5px solid var(--tw-rule);margin-top:8px;padding-top:6px;font:600 15px var(--tw-mono)}
.z-c .z-n{font-size:14px;line-height:18px;margin:3px 0 4px;flex:1}
.z-own{font:600 13px/18px var(--tw-font);color:var(--tw-text)}
.z-crumb{display:flex;flex-wrap:wrap;gap:4px 8px;align-items:center;font:500 14px/20px var(--tw-font);color:var(--tw-text)}
.z-crumb i{color:var(--tw-text-muted);font-style:normal}
.z-tree{display:grid;grid-template-columns:260px minmax(0,1fr);gap:28px;align-items:start}
.z-l{display:flex;align-items:center;gap:8px;min-height:44px;padding:0 8px;border-bottom:1px solid var(--tw-divider);font:500 14px/18px var(--tw-font);color:var(--tw-text)}
.z-l .z-m{margin-left:auto}.z-l.in{padding-left:26px}.z-l.on{background:var(--tw-accent-soft);box-shadow:inset 3px 0 0 var(--tw-accent);font-weight:600}
.z-sizes{display:flex;flex-wrap:wrap;gap:8px}
.z-sz{display:inline-flex;align-items:center;gap:7px;height:44px;padding:0 13px;border:1px solid var(--tw-text-muted);border-radius:var(--tw-r-1);background:var(--tw-surface);font:500 14px var(--tw-font);color:var(--tw-text)}
.z-sz.on{border:2px solid var(--tw-accent);background:var(--tw-accent-soft);font-weight:600}
.z-one{display:grid;grid-template-columns:minmax(0,1fr) 440px;height:896px}
.z-left{display:flex;flex-direction:column;min-height:0;border-right:1px solid var(--tw-divider)}
.z-stage{flex:1;min-height:0;background:#fff;display:flex;align-items:center;justify-content:center;border-bottom:1px solid var(--tw-divider);position:relative}
.z-stage img{display:block;max-width:86%;max-height:86%;object-fit:contain}
.z-right{padding:22px 28px;display:flex;flex-direction:column;gap:16px;min-width:0}
.z-right h1{font:600 24px/30px var(--tw-font);letter-spacing:-.01em}
.z-cols{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.z-co{display:flex;align-items:center;gap:9px;min-height:44px;padding:0 10px;border:1px solid var(--tw-text-muted);border-radius:var(--tw-r-1);background:var(--tw-surface);font:500 13.5px/17px var(--tw-font);color:var(--tw-text);min-width:0}
.z-co i{flex:none;width:20px;height:20px;border-radius:3px;box-shadow:inset 0 0 0 1px rgba(26,30,30,.35)}
.z-co b{margin-left:auto;font:600 12px var(--tw-mono);white-space:nowrap}
.z-co.on{border:2px solid var(--tw-accent);background:var(--tw-accent-soft);font-weight:600}
.z-note{font:400 14px/20px var(--tw-font);color:var(--tw-text-2);margin:0}.z-note b{color:var(--tw-text);font-weight:600}
.z-box{display:flex;flex-direction:column;align-items:flex-start;gap:10px;padding:16px;border:1px solid var(--tw-divider);border-radius:var(--tw-r-2);background:var(--tw-surface)}
.z-box .z-n{font-size:16px}
.z-mini{display:flex;gap:14px;align-items:center}.z-mini .z-t{width:132px;height:112px}
@media(max-width:600px){.z{padding:16px 16px 100px;gap:16px}.z-in{font-size:16px;height:48px;padding:0 12px}.z-find .btn{height:48px;padding:0 14px}
 .z-groups{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.z-g{flex-direction:column;align-items:stretch;gap:8px;padding:8px}.z-g .z-t{width:100%;height:92px}.z-g .z-t img{width:78px;height:78px}
 .z-cards{grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}.z-stage{height:300px;flex:none}.z-right{padding:16px 16px 100px}.z-right h1{font-size:20px;line-height:26px}
 .z-right .z-co{font-size:13px;padding:0 8px;gap:7px}.z-mini .z-t{width:104px;height:92px;flex:none}}
'''
PICS = '../parts-1969/'


def tile(name, alt=''):
    return f'<div class="z-t">' + (f'<img src="{PICS}{name}.png" alt="{alt}">' if name else f'<span style="color:#5b6462">{ic("cube", 34)}</span>') + '</div>'


def head(title='3D parts', line='Describe a part in your own words, or click through the groups'):
    return f'<div class="head"><div><div class="lbl">Workbench · 3D parts</div><h1>{title}</h1><p>{line}</p></div></div>'


def find(text='', ph='For example: plate with a clip on top'):
    inner = f'<span>{text}</span><span class="x" role="button" aria-label="Clear"><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg></span>' if text else f'<span class="ph">{ph}</span>'
    return f'<div class="z-find"><div class="z-in" role="searchbox" aria-label="Describe the part">{ic("search", 20)}{inner}</div><span class="btn">Find</span></div>'


def toggle(on=False, left='Shape, size, use or number, in any order. English words.'):
    return f'<div class="z-sub"><span>{left}</span><span class="z-tog"><span class="sw{" on" if on else ""}" role="switch" aria-checked="{"true" if on else "false"}" aria-label="Show prints and stickers"></span>Prints and stickers</span></div>'


GROUPS = [('Bricks', 694, 'g-bricks'), ('Slopes and curves', 377, 'g-slopes'), ('Plates', 466, 'g-plates'), ('Tiles', 107, 'g-tiles'), ('Technic', 864, 'g-technic'),
          ('Hinges, bars and connectors', 761, 'g-hinges'), ('Windows, doors and panels', 658, 'g-windows'), ('Wheels and vehicles', 1237, 'g-wheels'), ('Minifigure parts', 11326, 'g-minifig'),
          ('Nature and creatures', 1501, 'g-nature'), ('Decoration and extras', 1114, 'g-extras'), ('Duplo and other systems', 5267, 'g-duplo'), ('Gear', 5268, None), ('Other', 67, None)]


def start(phone):
    cells = ''.join(f'<a class="z-g">{tile(p)}<div><div class="z-n">{n}</div><div class="z-m">{c:,} parts</div></div></a>' for n, c, p in GROUPS)
    return f'<div class="z">{head()}{find()}{toggle()}<div class="z-h"><span class="lbl">Groups</span><span class="r">Prints not counted</span></div><div class="z-groups">{cells}</div></div>'


NAMES = {'60897': ('Plate Special 1 × 1 with Clip Vertical [Thick Open O Clip]', 24), '4085c': ('Plate Special 1 × 1 with Clip Vertical [Thick U Clip]', 15), '4085b': ('Plate Special 1 × 1 with Clip Vertical [Thin U Clip]', 11),
         '4085a': ('Plate Special 1 × 1 with Clip Vertical [Thin Open O Clip]', 6), '61252': ('Plate Special 1 × 1 with Clip Horizontal [Thick Open O Clip]', 29), '6019': ('Plate Special 1 × 1 with Clip Horizontal [Thick U Clip]', 17),
         '44861': ('Plate Special 1 × 2, Top Clip [Open O]', 16), '92280': ('Plate Special 1 × 2, Top Clip [Split]', 10), '78256': ('Plate Special 1 × 2 with Clip Vertical on End', 12), '63868': ('Plate Special 1 × 2 with Clip Horizontal on End', 22),
         '11476': ('Plate Special 1 × 2 with Clip Horizontal on Side', 30), '60470b': ('Plate Special 1 × 2 with Clips Horizontal [Open O Clips]', 14), '15573': ('Plate Special 1 × 2 with 1 Stud with Groove and Inside Stud Holder (Jumper)', 42),
         '48336': ('Plate Special 1 × 2 [Side Handle Closed Ends]', 22), '2540': ('Plate Special 1 × 2 Side Handle [Free Ends]', 31), '60478': ('Plate Special 1 × 2 with Handle on End [Closed Ends]', 25), '11458': ('Plate Special 1 × 2 with Pin Hole on Top', 26),
         '18649': ('Plate Special 1 × 2 with Handles on Ends', 12), '32028': ('Plate Special 1 × 2 with Door Rail', 34), '88072': ('Plate Special 1 × 2 with Bar Up [Horizontal Arm 5mm]', 13), '44728': ('Bracket 1 × 2 - 2 × 2', 39),
         '99781': ('Bracket 1 × 2 - 1 × 2', 25), '99780': ('Bracket 1 × 2 - 1 × 2 Inverted', 30)}
OWN = {'44861': 6, '60897': 14, '15573': 31, '2540': 8, '99781': 12, '6019': 3}


def cards(ids):
    return '<div class="z-cards">' + ''.join(
        f'<a class="z-c">{tile("p" + i)}<div class="num">{i}</div><div class="z-n">{NAMES[i][0]}</div><div class="z-m">{NAMES[i][1]} colours</div>'
        + (f'<div class="z-own">You have {OWN[i]}</div>' if i in OWN else '') + '</a>' for i in ids) + '</div>'


def results(phone):
    ids = ['44861', '92280', '60897', '4085c', '4085b', '4085a', '61252', '6019', '78256', '63868']
    more = '<div><span class="btn sec">Show more</span></div>'
    return f'<div class="z">{head()}{find("plate with a clip on top")}{toggle()}<div class="z-h"><span class="lbl">Results · 34</span><span class="r">Best match first</span></div>{cards(ids[:6] if phone else ids)}{more}</div>'


SIZES = [('All sizes', 275), ('1 × 2', 54), ('2 × 2', 51), ('1 × 1', 26), ('2 × 4', 18), ('1 × 4', 12), ('2 × 6', 12)]


def tree(phone):
    crumb = '<div class="z-crumb"><a class="z-a">All groups</a><i>/</i><a class="z-a">Plates</a><i>/</i><b>Plates Special</b></div>'
    sizes = '<div class="z-sizes" role="radiogroup" aria-label="Size">' + ''.join(f'<span class="z-sz{" on" if n == "1 × 2" else ""}">{n}<span class="z-m">{c}</span></span>' for n, c in SIZES) + '<span class="z-sz">More sizes</span></div>'
    ids = ['15573', '44728', '32028', '2540', '11476', '99780', '11458', '60478']
    side = ''.join(f'<a class="z-l{" in" if d else ""}{" on" if on else ""}">{n}<span class="z-m">{c}</span></a>' for n, c, d, on in
                   [('Bricks', 694, 0, 0), ('Slopes and curves', 377, 0, 0), ('Plates', 466, 0, 0), ('Plates', 48, 1, 0), ('Plates Special', 275, 1, 1), ('Plates Round Curved and Dishes', 81, 1, 0), ('Plates Wedged', 62, 1, 0),
                    ('Tiles', 107, 0, 0), ('Technic', 864, 0, 0), ('Hinges, bars and connectors', 761, 0, 0), ('Windows, doors and panels', 658, 0, 0), ('Wheels and vehicles', '1,237', 0, 0), ('Minifigure parts', '11,326', 0, 0), ('Nature and creatures', '1,501', 0, 0),
                    ('Decoration and extras', '1,114', 0, 0), ('Duplo and other systems', '5,267', 0, 0), ('Gear', '5,268', 0, 0), ('Other', 67, 0, 0)])
    listing = f'<div style="display:flex;flex-direction:column;gap:16px;min-width:0">{crumb}{sizes}<div class="z-h"><span class="lbl">Plates Special, 1 × 2 · 54</span><span class="r">Most colours first</span></div>{cards(ids[:6] if phone else ids[:8]).replace("z-cards", "z-cards z-four")}<div><span class="btn sec">Show more</span></div></div>'
    top = f'{head()}{find("", "Find in Plates Special")}{toggle(left="Finds in Plates Special only. <a class=z-a>Find in all parts</a>")}'
    return f'<div class="z">{top}{listing}</div>' if phone else f'<div class="z">{top}<div class="z-tree"><nav aria-label="Groups">{side}</nav>{listing}</div></div>'


X.CSS += '@media(min-width:601px){.z-four{grid-template-columns:repeat(4,minmax(0,1fr))}}'
COLOURS = [('Black', '05131D', 4), ('Blue', '0055BF', 0), ('Bright Green', '4B9F4A', 0), ('Bright Light Orange', 'F8BB3D', 0), ('Dark Azure', '078BC9', 0), ('Dark Bluish Gray', '6C6E68', 0), ('Dark Orange', 'A95500', 0), ('Dark Pink', 'C870A0', 0),
           ('Dark Purple', '3F3691', 0), ('Dark Red', '720E0F', 0), ('Dark Turquoise', '008F9B', 0), ('Light Bluish Gray', 'A0A5A9', 8), ('Lime', 'BBE90B', 0), ('Medium Azure', '36AEBF', 2), ('Medium Blue', '5A93DB', 0), ('Medium Lavender', 'AC78BA', 0),
           ('Nougat', 'D09168', 0), ('Orange', 'FE8A18', 0), ('Pearl Gold', 'AA7F2E', 0), ('Red', 'C91A09', 0), ('Reddish Brown', '582A12', 0), ('Tan', 'E4CD9E', 0), ('White', 'FFFFFF', 0), ('Yellow', 'F2CD37', 0)]
CREDIT = '<div class="x-credit">Shape: Owen Burgoyne · <a>CC BY 4.0</a> · <a>LDraw.org</a> · converted</div>'


def swatches(rows, on='Medium Azure'):
    return '<div class="z-cols" role="radiogroup" aria-label="Colour">' + ''.join(
        f'<span class="z-co{" on" if n == on else ""}"><i style="background:#{c}"></i>{n}' + (f'<b>{o}×</b>' if o else '') + '</span>' for n, c, o in rows) + '</div>'


def one(phone):
    back = f'<a class="z-a" style="display:inline-flex;align-items:center;gap:4px;min-height:{44 if phone else 24}px;font-size:14px">{ic("back", 16)}Back to the results</a>'
    ib = lambda i, l: f'<span class="x-ib" role="button" aria-label="{l}">{ic(i, 20)}</span>'                 # noqa: E731
    tools = f'<div class="x-tools">{"" if phone else ib("plus", "Zoom in") + ib("minus", "Zoom out")}{ib("reset", "Reset the view")}<span class="btn sec">{ic("spin", 16)}Spin</span><span class="btn sec">{ic("full", 16)}Full screen</span></div>'
    title = f'<div><h1>{NAMES["60897"][0]}</h1><div class="z-m" style="margin-top:4px">60897 · Plates Special</div></div>'
    stage = f'<div class="z-stage"><img src="{PICS}view.png" alt="3D shape of part 60897 in Medium Azure"></div>'
    colours = (f'<div class="z-h"><span class="lbl">Colours · 24</span><span class="r">4× = you have 4</span></div>{swatches(COLOURS)}')
    acts = '<div class="x-acts"><span class="btn sec">Open the part’s page</span></div>'
    own = '<p class="z-note"><b>Medium Azure.</b> You have 2, loose in S-0003.</p>'
    if phone:
        return f'<div style="padding:4px 16px 0">{back}</div>{stage}<div class="z-right"><div>{tools}<div style="margin-top:10px">{CREDIT}</div></div>{title}{own}{colours}{acts}</div>'
    return f'<div class="z-one"><div class="z-left"><div style="padding:14px 32px">{back}</div>{stage}<div style="padding:12px 32px 0">{tools}</div><div style="padding:10px 32px 14px">{CREDIT}</div></div><div class="z-right">{title}{own}{colours}{acts}</div></div>'


def box(title, text, act=''):
    return f'<div class="z-box"><div class="z-n">{title}</div><p class="z-note">{text}</p>{act}</div>'


btn = lambda t: f'<span class="btn sec sm" style="height:44px">{t}</span>'                                     # noqa: E731


def search_states(phone):
    line = lambda t: f'<p class="z-note">{t}</p>'                                                             # noqa: E731
    cells = [
        ('Nothing found', find('zigzag gizmo') + box('No part fits “zigzag gizmo”', 'Try fewer words, or one that names the shape, such as plate, slope, clip or bar. You can also click through the groups, or take a picture in Part Spotter.', f'<div class="x-acts">{btn("See the groups")}{btn("Open Part Spotter")}</div>'), ''),
        ('No part has every word', find('plate with clip and antenna') + line('<b>No part has every word.</b> These fit all but “antenna”.'), 'The results follow, best match first.'),
        ('A typing mistake', find('chese slope') + line('Showing results for <b>cheese slope</b>. <a class="z-a">Search for “chese slope” instead</a>'), ''),
        ('Only prints fit', find('minifig head with beard') + line('<b>2 results without prints.</b> <a class="z-a">Show prints and stickers too</a>'), 'Shown when the switch is off and prints would fit.'),
        ('The search is being prepared', box('The search is being prepared', 'This happens once after the catalogue is loaded. The groups below work already.'), 'The page looks again by itself.'),
        ('No catalogue yet', box('There is no catalogue yet', 'The names and colours of all parts come from the catalogue. Loading it takes a few minutes.', btn('Load the catalogue')), 'As on the other pages that need the catalogue.'),
        ('Only names, no 3D parts library', line('The search knows names and groups. With the LDraw parts library it also knows other words for a part. <a class="z-a">Download it</a>'), 'One line under the results.'),
        ('A colour in the words', find('red plate with clip') + line('Parts that exist in <b>Red</b>. <a class="z-a">Show every colour</a>'), 'A part then opens in that colour.'),
    ]
    return '<div class="z-pad">' + X.sheet(phone, '3D parts: the other states of the search', 'Under the search field, in place of the results or above them.', cells, cols=2) + '</div>'


def part_states(phone):
    mini = lambda pic, t, act='': f'<div class="z-mini">{tile(pic)}<div style="display:flex;flex-direction:column;gap:8px;align-items:flex-start;min-width:0"><p class="z-note">{t}</p>{act}</div></div>'   # noqa: E731
    flat = 'p60897'
    cells = [
        ('No 3D parts library yet', mini(flat, '<b>The 3D shapes are not on your server yet.</b> They come from the LDraw parts library: about 140 MB to download, about 620 MB on the disk.', btn('Download LDraw parts library')), 'The flat picture shows meanwhile, and the colours change the picture where there is one.'),
        ('No 3D shape for this part', mini('p99781', '<b>LDraw.org has no 3D shape for this part.</b> You see the catalogue’s picture.'), 'The colours stay below.'),
        ('A printed part', mini('view-print', '<b>The plain part, without its print.</b> LDraw.org has no shape with this print.'), ''),
        ('The shape is being made', mini(flat, 'Making the 3D shape. This takes a moment, the first time only.'), 'The flat picture stays until the shape is ready.'),
        ('It did not work', mini(flat, '<b>The 3D shape could not be made.</b> You see the catalogue’s picture.', btn('Try again')), ''),
        ('No colour known', mini('view-grey', '<b>The catalogue knows no colour for this part.</b> It is shown in grey.'), 'Grey is no claim that the part exists in grey.'),
        ('You have a colour the catalogue does not know', swatches([('Light Bluish Gray', 'A0A5A9', 8), ('Sand Green', 'A0BCAC', 1)], 'Sand Green') + '<p class="z-note"><b>Sand Green.</b> You have 1. The catalogue does not know this part in this colour.</p>', ''),
        ('No 3D in this browser', mini(flat, '<b>This browser cannot show 3D.</b> You see the catalogue’s picture in the chosen colour.'), ''),
    ]
    return '<div class="z-pad">' + X.sheet(phone, '3D parts: the other states of one part', 'In place of the 3D view, or beside the colours.', cells, cols=2) + '</div>'


X.CSS += '.z-pad{padding-bottom:40px}@media(max-width:600px){.z-pad{padding-bottom:100px}}'
W = ('Workbench', '3D parts')
X.FRAMES = [('249-3d-parts', *W, start, (910, 1734), 1), ('250-3d-parts-results', *W, results, (1210, 1426), 1), ('251-3d-parts-tree', *W, tree, (1310, 1626), 1), ('252-3d-parts-one', *W, one, (1000, 1490), 1),
            ('253-3d-parts-search-states', *W, search_states, (1074, 1872), 1), ('254-3d-parts-one-states', *W, part_states, (1000, 1696), 1)]


def main(cmd):
    if cmd not in ('build', 'check'):
        print(__doc__); return 0 if cmd in ('-h', '--help') else 2
    B.OUT, B.all_sources = ROOT / 'design' / 'screens-b', X.all_sources
    return B.main(cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
