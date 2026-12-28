"""Instruction folder (#1995), barcode scan (#2005) and saved views (#545). Light only, round 1.

    python3 x31_frames.py build|check

x31_base_instructions.html, x31_base_add.html, x31_base_set.html, x31_base_sets_1440.html, x31_base_sets_390.html and
x31_base_tiles.html are the shipped pages as the app rendered them on main bdf4b8fe (test worlds `extras`, `edge-instructions` and
`showcase`, taken out as described in x15_frames.py; the hidden part list of the set page is taken out, the storage "Shelf A2 – Town"
is called "Shelf A2"). This script swaps only the parts that change, with the `v-` classes below, and inlines the app's stylesheets
through x15_frames.inline. Light only. Sample content: made up.

For approval, round 1.

Frames: 255 instruction folder after a scan; 256 the other states of the section; 257 the set page's booklets from the folder;
258 scan before the first scan; 259 scanned sets; 260 when a scan finds nothing; 261 the camera; 262 views on the Sets page;
263 saving a view; 264 the new filter and an empty view.
"""
import importlib.util, pathlib, re, sys

HERE = pathlib.Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('x15_frames', HERE / 'x15_frames.py')
C = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(C)
swap, swap_re = C.swap, C.swap_re

DOWN = C.icon('M6 9l6 6 6-6')
CROSS = C.icon('M6 6l12 12M18 6L6 18')
PLUS = C.icon('M12 5v14M5 12h14')
TICK = C.icon('M5 12l5 5 9-10')
CAM = C.icon('M4 8h4l2-3h4l2 3h4v11H4z M12 10a3.5 3.5 0 100 7 3.5 3.5 0 000-7')


def svg(body, size=16):
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{body}</svg>')


WARN = svg('<path d="M12 3L2 20h20z"/><path d="M12 9v5M12 17h.01"/>')
INFO = svg('<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>')
FOLDER = svg('<path d="M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z"/>', 14)
RING = svg('<circle cx="12" cy="12" r="8" opacity=".25"/><path d="M12 4a8 8 0 018 8"/>', 16)
BARCODE = svg('<path d="M4 6v12M7 6v12M10 6v12M12 6v12M15 6v12M17 6v12M20 6v12"/>', 24)
CHECK_C = svg('<circle cx="12" cy="12" r="9"/><path d="M8.5 12.5l2.5 2.5 4.5-5"/>', 14)
LOCK = svg('<rect x="5" y="11" width="14" height="10" rx="2"/><path d="M8 11V8a4 4 0 018 0v3"/>')
KEY = svg('<circle cx="8" cy="15" r="4"/><path d="M11 12l9-9M16 7l3 3"/>')

COVER = (
    '<svg viewBox="0 0 90 120" width="90" height="120" aria-hidden="true">'
    '<rect width="90" height="120" fill="#f1f1ee"/>'
    '<rect x="6" y="6" width="78" height="22" rx="2" fill="#d9dad6"/>'
    '<rect x="12" y="12" width="28" height="5" rx="1" fill="#5b5f5d"/>'
    '<rect x="12" y="20" width="44" height="3" rx="1" fill="#8b8e8c"/>'
    '<rect x="68" y="11" width="10" height="10" rx="1" fill="#9a9d9b"/>'
    '<rect x="6" y="34" width="78" height="72" rx="2" fill="#e5e5e1"/>'
    '<path d="M6 88h78v18H6z" fill="#c7c9c5"/>'
    '<path d="M16 88c8-10 26-10 34 0z" fill="#a8aba7"/>'
    '<path d="M36 86l3-32h12l3 32z" fill="#f8f8f6" stroke="#757977" stroke-width="1.2"/>'
    '<path d="M38.2 66h13.6l.8 8H37.4z" fill="#9a9d9b"/>'
    '<path d="M36 54h18v4H36z" fill="#6b6e6c"/>'
    '<rect x="40" y="45" width="10" height="9" fill="#d0d2ce" stroke="#5b5f5d" stroke-width="1.2"/>'
    '<path d="M38 45l7-8 7 8z" fill="#5b5f5d"/>'
    '<path d="M51 48l24-8v14l-24-2z" fill="#f8f8f6" opacity=".65"/>'
    '<rect x="43" y="76" width="4" height="10" fill="#5b5f5d"/>'
    '<rect x="6" y="111" width="24" height="3" rx="1" fill="#a8aba7"/>'
    '<rect x="74" y="111" width="10" height="3" rx="1" fill="#a8aba7"/>'
    '</svg>'
)

CAM_SVG = (
    '<svg viewBox="0 0 320 240" width="320" height="240" aria-hidden="true">'
    '<rect width="320" height="240" fill="#1e2222"/>'
    '<g transform="rotate(-6 160 120)">'
    '<rect x="42" y="42" width="236" height="156" rx="6" fill="#464b4b"/>'
    '<rect x="42" y="42" width="236" height="28" rx="6" fill="#585e5e"/>'
    '<rect x="96" y="92" width="128" height="62" rx="3" fill="#ffffff"/>'
    '<path d="M108 100h3v34h-3zm6 0h1v34h-1zm4 0h4v34h-4zm7 0h2v34h-2zm5 0h1v34h-1zm4 0h3v34h-3zm6 0h2v34h-2zm5 0h4v34h-4zm7 0h1v34h-1zm4 0h2v34h-2zm5 0h3v34h-3zm6 0h1v34h-1zm4 0h4v34h-4zm7 0h2v34h-2zm5 0h1v34h-1zm4 0h3v34h-3zm6 0h2v34h-2zm5 0h4v34h-4z" fill="#1a1e1e"/>'
    '<text x="160" y="149" text-anchor="middle" font-family="monospace" font-size="12" fill="#1a1e1e">5702017153261</text>'
    '</g>'
    '<path d="M68 90V64h26M252 90V64h-26M68 150v26h26M252 150v26h-26" fill="none" stroke="#ffffff" stroke-width="3.5" stroke-linecap="square"/>'
    '</svg>'
)

CSS = '''
.v-btn{display:inline-flex!important;align-items:center!important;justify-content:center!important;gap:8px!important;min-height:44px!important;padding:0 14px!important;margin:0!important;border:0!important;border-radius:var(--tw-r-1)!important;font:600 15px/1.2 var(--tw-font)!important;letter-spacing:0!important;text-transform:none!important;text-decoration:none!important;background:transparent!important;color:var(--tw-text)!important;box-shadow:inset 0 0 0 1.5px var(--tw-text)!important;box-sizing:border-box!important;cursor:pointer;white-space:nowrap}
.v-btn.v{background:var(--tw-accent)!important;color:var(--tw-on-accent)!important;box-shadow:none!important}
.v-btn[disabled]{opacity:.5!important;cursor:default}
.v-link,.v-quiet{display:inline-flex!important;align-items:center!important;justify-content:center!important;gap:6px!important;min-height:44px!important;padding:0 6px!important;margin:0!important;border:0!important;border-radius:var(--tw-r-1)!important;background:transparent!important;box-shadow:none!important;font:600 15px/1.2 var(--tw-font)!important;letter-spacing:0!important;text-transform:none!important;text-decoration:none!important;cursor:pointer;white-space:nowrap}
.v-link{color:var(--tw-accent-text)!important}
.v-quiet{color:var(--tw-text-2)!important}
.v-in{display:block!important;width:100%!important;min-height:44px!important;height:44px!important;padding:0 12px!important;margin:0!important;border:1px solid var(--tw-text-muted)!important;border-radius:var(--tw-r-1)!important;background:var(--tw-field)!important;color:var(--tw-text)!important;font:400 15px/1.3 var(--tw-font)!important;box-shadow:none!important;box-sizing:border-box!important}
.v-in.v-err{border-color:var(--tw-text)!important;box-shadow:inset 0 0 0 1px var(--tw-text)!important}
.v-note{display:flex;align-items:center;flex-wrap:wrap;gap:4px 12px;margin:0;padding:8px 14px;box-sizing:border-box;border-radius:var(--tw-r-1);background:var(--tw-surface);box-shadow:inset 0 0 0 1.5px var(--tw-text);font:400 15px/1.4 var(--tw-font)!important;color:var(--tw-text)!important}
.v-note .v-link,.v-note button{min-height:44px!important;padding:0 4px!important;border:0!important;background:transparent!important;box-shadow:none!important;font:600 15px/1.2 var(--tw-font)!important;color:var(--tw-accent-text)!important;cursor:pointer}
.v-states{display:grid;gap:32px;min-width:0}
.v-state{display:grid;gap:12px;min-width:0}
.v-tag{margin:0!important;padding:0 0 8px!important;border-bottom:1px solid var(--tw-divider)!important;font:600 14px/20px var(--tw-font)!important;letter-spacing:0!important;text-transform:none!important;color:var(--tw-text)!important}
.v-pad{padding:16px}
@media(min-width:1024px){.v-two{grid-template-columns:repeat(2,minmax(0,1fr));align-items:start}}
.v-stage{position:relative;overflow:hidden;transform:translateZ(0);border:1px solid var(--tw-divider);border-radius:var(--tw-r-2);background:var(--tw-bg);min-width:0;box-sizing:border-box}
.v-stage-phone{max-width:390px;width:100%}
.v-dim{position:fixed;inset:0;z-index:20;background:rgba(26,30,30,.45);display:flex;justify-content:flex-end;align-items:stretch}
.v-dim-b{align-items:flex-end}
.v-sheet{display:flex;flex-direction:column;gap:14px;width:min(420px,100%);height:100%;max-height:100%;box-sizing:border-box;padding:24px;overflow:auto;background:var(--tw-surface);color:var(--tw-text)}
.v-sheet.v-bottom{width:100%;height:auto;max-height:92%;border-radius:16px 16px 0 0;padding:20px 16px 24px}
.v-sheet header{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.v-sheet h2{margin:0!important;padding:0!important;border:0!important;font:600 20px/26px var(--tw-font)!important;letter-spacing:0!important;text-transform:none!important;color:var(--tw-text)!important}
.v-sheet p{margin:0!important;font:400 14px/20px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-sheet .v-sub{margin-top:2px!important}
.v-x{flex:none;width:44px!important;height:44px!important;min-height:44px!important;margin:-8px -8px 0 0!important;padding:0!important;border:0!important;background:transparent!important;box-shadow:none!important;color:var(--tw-text)!important;display:grid!important;place-items:center!important;cursor:pointer}
.v-field{display:grid;gap:6px;font:600 14px/20px var(--tw-font)!important;color:var(--tw-text)!important;margin:0}
.v-errline{display:flex;align-items:center;gap:6px;margin:0!important;font:400 14px/20px var(--tw-font)!important;color:var(--tw-text)!important}
.v-errline svg{flex:none}
.v-foot{display:flex;gap:8px;margin-top:4px}
.v-foot .v-btn{flex:1}
.v-menu{position:absolute;top:calc(100% + 6px);right:0;z-index:30;width:min(240px,calc(100vw - 32px));padding:6px;box-sizing:border-box;background:var(--tw-surface);border:1.5px solid var(--tw-text);border-radius:var(--tw-r-2)}
.v-menu a,.v-menu button{display:flex!important;align-items:center!important;width:100%!important;min-height:44px!important;padding:0 10px!important;margin:0!important;border:0!important;border-radius:var(--tw-r-1)!important;background:transparent!important;box-shadow:none!important;font:600 15px/1.3 var(--tw-font)!important;color:var(--tw-text)!important;text-decoration:none!important;text-align:left!important;box-sizing:border-box!important;cursor:pointer}
.v-menu a+a,.v-menu button+button{border-top:1px solid var(--tw-divider)!important;border-radius:0!important}
.v-folder{display:grid;gap:12px;margin:0 0 24px;padding:18px;border:1px solid var(--tw-divider);border-radius:var(--tw-r-2);background:var(--tw-surface);min-width:0;box-sizing:border-box}
.v-folder h2{margin:0!important;padding:0!important;border:0!important;font:600 20px/26px var(--tw-font)!important;letter-spacing:0!important;text-transform:none!important;color:var(--tw-text)!important}
.v-folder h3{margin:0!important;padding:0!important;border:0!important;font:600 16px/22px var(--tw-font)!important;letter-spacing:0!important;text-transform:none!important;color:var(--tw-text)!important}
.v-folder p{margin:0!important;font:400 15px/21px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-fhead{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px 16px;align-items:start}
.v-fhead h2{grid-column:1;align-self:center}
.v-fhead>.v-btn{grid-column:2;grid-row:1}
.v-flines{grid-column:1/-1;display:grid;gap:4px}
.v-flines .v-warn{display:flex;align-items:flex-start;gap:8px;color:var(--tw-text)!important}
.v-flines .v-warn svg{flex:none;margin-top:3px}
.v-subhead{display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:8px 16px;padding-top:10px;border-top:1px solid var(--tw-divider)}
.v-files{display:grid;min-width:0}
.v-file{display:grid;gap:10px;padding:14px 0;border-top:1px solid var(--tw-divider);min-width:0}
.v-file:last-child{border-bottom:1px solid var(--tw-divider)}
.v-finfo{display:grid;gap:2px;min-width:0}
.v-finfo strong{font:600 16px/22px var(--tw-font)!important;color:var(--tw-text)!important;overflow-wrap:anywhere}
.v-dir{font:400 14px/20px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-why{margin:4px 0 0!important;font:400 15px/21px var(--tw-font)!important;color:var(--tw-text)!important}
.v-acts{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.v-more{display:flex;padding-top:4px}
.v-fold{margin:0!important;border-top:1px solid var(--tw-divider)}
.v-fold summary{min-height:44px!important;display:flex!important;align-items:center!important;font:600 15px/20px var(--tw-font)!important;color:var(--tw-text)!important}
.v-h2{margin:24px 0 12px!important;padding:0!important;border:0!important;font:600 20px/26px var(--tw-font)!important;letter-spacing:0!important;text-transform:none!important;color:var(--tw-text)!important}
.v-prog{height:4px;border-radius:2px;background:var(--tw-divider);overflow:hidden;margin-top:4px}
.v-prog i{display:block;height:100%;border-radius:2px;background:var(--tw-accent)}
.v-behind{padding:16px}
.v-picks{display:grid;border:0;margin:0;padding:0;min-width:0}
.v-pick{display:grid;grid-template-columns:22px 48px minmax(0,1fr);gap:12px;align-items:center;padding:10px 0;min-height:44px;border-top:1px solid var(--tw-divider);cursor:pointer}
.v-pick:last-child{border-bottom:1px solid var(--tw-divider)}
.v-pick input{appearance:none!important;-webkit-appearance:none!important;width:22px!important;height:22px!important;min-height:22px!important;padding:0!important;margin:0!important;border-radius:50%!important;border:1.5px solid var(--tw-text)!important;background:transparent!important;box-shadow:none!important}
.v-pick input:checked{border:7px solid var(--tw-accent)!important}
.v-pick img{width:48px;height:48px;object-fit:contain;border-radius:var(--tw-r-1);background:var(--tw-surface-2);display:block}
.v-pick span{display:grid;gap:1px;min-width:0}
.v-pick .v-mono{font:500 13px/18px var(--tw-mono)!important;color:var(--tw-text-2)!important}
.v-pick b{font:600 15px/20px var(--tw-font)!important;color:var(--tw-text)!important}
.v-pick small{font:400 13px/18px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-from{display:inline-flex;align-items:center;gap:5px;margin:2px 0 4px;font:400 13px/18px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-cover{padding:0!important;overflow:hidden;border:1px solid var(--tw-divider);background:var(--tw-surface-2)}
.v-cover svg{display:block;width:100%;height:100%}
.v-gone{margin:4px 0 10px!important;font:400 14px/20px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-rm{white-space:normal!important;padding:8px 12px!important;text-align:center!important}
.v-scan{display:grid;gap:16px;min-width:0}
.v-scan-segs{display:grid;gap:12px;min-width:0}
.v-scan-segs fieldset{margin:0;padding:0;border:0;min-width:0}
.v-scan-note{margin:-6px 0 0!important;font:400 14px/20px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-scan-field{display:grid;gap:6px;min-width:0}
.v-scan-field label{font:600 15px/20px var(--tw-font)!important;color:var(--tw-text)!important}
.v-barcode-wrap{position:relative}
.v-barcode-in{display:block!important;width:100%!important;min-height:60px!important;height:60px!important;padding:0 16px!important;margin:0!important;border:1px solid var(--tw-text-muted)!important;border-radius:var(--tw-r-1)!important;background:var(--tw-field)!important;color:var(--tw-text)!important;font:500 20px/1.2 var(--tw-mono)!important;outline:2px solid var(--tw-focus-color)!important;outline-offset:2px!important;box-shadow:none!important;box-sizing:border-box!important}
.v-caret{position:absolute;left:16px;top:17px;width:2px;height:26px;background:var(--tw-text);pointer-events:none}
.v-scan-hint{margin:0!important;font:400 14px/20px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-scan-cam{display:flex}
.v-scanned{display:grid;gap:0;min-width:0}
.v-empty{display:grid;place-items:center;text-align:center;min-height:96px;padding:24px 16px;border:1.5px dashed var(--tw-text-muted);border-radius:var(--tw-r-2);font:400 15px/21px var(--tw-font)!important;color:var(--tw-text-2)!important;box-sizing:border-box}
.v-row{display:grid;grid-template-columns:64px minmax(0,1fr);gap:12px 16px;align-items:start;padding:14px 0;border-top:1px solid var(--tw-divider);min-width:0}
.v-row:last-child{border-bottom:1px solid var(--tw-divider)}
.v-row-box{border:1px solid var(--tw-divider);border-radius:var(--tw-r-2);padding:14px;background:var(--tw-surface)}
.v-pic{width:64px!important;height:64px!important;min-height:64px!important;border-radius:var(--tw-r-1);object-fit:contain;background:var(--tw-surface-2);display:grid;place-items:center;color:var(--tw-text-2);flex:none;box-sizing:border-box}
.v-pic-bc{border:1px solid var(--tw-divider);color:var(--tw-text)}
.v-rtext{display:grid;gap:2px;min-width:0}
.v-rtext .v-mono{font:500 13px/18px var(--tw-mono)!important;color:var(--tw-text-2)!important;overflow-wrap:anywhere}
.v-rtext strong{font:600 16px/22px var(--tw-font)!important;color:var(--tw-text)!important;display:inline-flex;align-items:center;gap:6px;flex-wrap:wrap;overflow-wrap:anywhere}
.v-rtext .v-meta{font:400 14px/20px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-rnote{display:inline-flex;align-items:center;gap:6px;margin-top:4px!important;font:400 14px/20px var(--tw-font)!important;color:var(--tw-text)!important}
.v-rnote svg{flex:none;color:var(--tw-text-2)}
.v-rctrl{grid-column:1/-1;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;align-items:end;min-width:0}
.v-ctrl{display:grid;gap:4px;min-width:0}
.v-ctrl>span{font:600 12px/16px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-cands{grid-column:1/-1;display:grid;gap:8px;min-width:0}
.v-cand{display:grid;grid-template-columns:48px minmax(0,1fr) auto;gap:12px;align-items:center;padding:8px 10px;border:1px solid var(--tw-divider);border-radius:var(--tw-r-1);background:var(--tw-bg);min-width:0}
.v-cand img{width:48px;height:48px;border-radius:var(--tw-r-1);object-fit:contain;background:var(--tw-surface-2);display:block}
.v-cand .v-mono{display:block;font:500 13px/18px var(--tw-mono)!important;color:var(--tw-text-2)!important}
.v-cand b{display:block;font:600 15px/20px var(--tw-font)!important;color:var(--tw-text)!important}
.v-notice{display:flex;flex-wrap:wrap;align-items:center;gap:10px 12px;padding:12px 14px;border-radius:var(--tw-r-1);box-shadow:inset 0 0 0 1.5px var(--tw-text);background:var(--tw-surface);font:400 15px/21px var(--tw-font)!important;color:var(--tw-text)!important;min-width:0}
.v-notice>svg{flex:none}
.v-notice>span{flex:1 1 200px;min-width:0}
.v-cam{display:grid;gap:12px;padding:16px;border:1px solid var(--tw-divider);border-radius:var(--tw-r-2);background:var(--tw-surface);min-width:0;box-sizing:border-box}
.v-cam h3{margin:0!important;padding:0!important;border:0!important;font:600 18px/24px var(--tw-font)!important;letter-spacing:0!important;text-transform:none!important;color:var(--tw-text)!important}
.v-cam p{margin:0!important;font:400 15px/21px var(--tw-font)!important;color:var(--tw-text)!important}
.v-cam .v-priv{font:400 13px/18px var(--tw-font)!important;color:var(--tw-text-2)!important;border-top:1px solid var(--tw-divider);padding-top:10px}
.v-viewfinder{aspect-ratio:4/3;border-radius:var(--tw-r-1);overflow:hidden;background:#1e2222}
.v-viewfinder svg{display:block;width:100%;height:100%}
.v-last{display:grid;grid-template-columns:48px minmax(0,1fr) auto;gap:10px;align-items:center;padding:8px 10px;border:1px solid var(--tw-divider);border-radius:var(--tw-r-1);background:var(--tw-bg);min-width:0}
.v-last img{width:48px;height:48px;border-radius:var(--tw-r-1);object-fit:contain;background:var(--tw-surface-2);display:block}
.v-last span{font:400 14px/20px var(--tw-font)!important;color:var(--tw-text)!important;min-width:0}
.v-cam-msg{display:flex;align-items:flex-start;gap:10px;padding:12px;border:1px solid var(--tw-divider);border-radius:var(--tw-r-1);background:var(--tw-bg)}
.v-cam-msg svg{flex:none;margin-top:2px}
.v-cam-act{display:flex}
.v-cam-full{width:100%!important}
.v-views{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:10px 0 12px;min-width:0}
.v-views>.lbl{margin-right:4px;font:600 12px/16px var(--tw-font-label,var(--tw-font))!important;letter-spacing:.04em;text-transform:uppercase;color:var(--tw-text-2)!important}
.v-view{display:inline-flex!important;align-items:center!important;justify-content:center!important;gap:6px!important;min-height:44px!important;padding:0 12px!important;margin:0!important;border:0!important;border-radius:var(--tw-r-1)!important;background:transparent!important;color:var(--tw-text)!important;box-shadow:inset 0 0 0 1.5px var(--tw-text)!important;font:600 14px/1.2 var(--tw-font)!important;letter-spacing:0!important;text-transform:none!important;cursor:pointer;white-space:nowrap}
.v-view.on{background:var(--tw-text)!important;color:var(--tw-surface)!important;box-shadow:none!important}
.v-view .v-n{font:500 13px/1 var(--tw-mono)!important;opacity:.85}
.v-more-wrap{position:relative;margin-left:auto}
.v-views-m{flex-wrap:nowrap}
.v-views-m .v-view-pick{flex:1 1 auto;min-width:0;justify-content:space-between!important;overflow:hidden;text-overflow:ellipsis}
.v-views-m .v-view-pick>span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.v-views-m .v-more-wrap{margin-left:0;flex:none}
.v-wrap{display:block!important;min-height:0!important;margin:0!important;padding:0!important;border:0!important}
.v-chips-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px}
.v-chips-row .bp-chips{margin:0!important;padding:0!important}
.v-changed-row{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px}
.v-changed{font:600 13px/18px var(--tw-font)!important;color:var(--tw-text-2)!important}
.v-vlist{display:grid;border-top:1px solid var(--tw-divider);margin:0 -16px}
.v-vrow{display:flex!important;align-items:center!important;justify-content:space-between!important;gap:12px!important;width:100%!important;min-height:52px!important;padding:0 16px!important;margin:0!important;border:0!important;border-bottom:1px solid var(--tw-divider)!important;border-radius:0!important;background:transparent!important;box-shadow:none!important;font:400 15px/20px var(--tw-font)!important;color:var(--tw-text)!important;text-align:left!important;box-sizing:border-box!important;cursor:pointer}
.v-vrow.on{font-weight:600!important}
.v-vrow>span:first-child{display:inline-flex;align-items:center;gap:8px;min-width:0}
.v-vrow .v-n{font:500 14px/1 var(--tw-mono)!important;color:var(--tw-text-2)!important}
.v-num{display:flex;align-items:center;justify-content:space-between;gap:12px;margin-top:10px;font:400 15px/20px var(--tw-font)!important;color:var(--tw-text)!important}
.v-num input{width:96px!important;flex:none!important;text-align:right!important}
.v-fstage .v-fdim{position:absolute!important;inset:0!important;display:flex!important;justify-content:flex-end!important;align-items:stretch!important;margin:0!important;padding:0!important;border:0!important;max-width:none!important;width:auto!important;background:rgba(26,30,30,.45)!important}
.v-fstage .v-fdim>[data-bc-panel]{position:relative!important;inset:auto!important;display:flex!important;flex-direction:column!important;width:min(380px,100%)!important;max-width:100%!important;height:100%!important;max-height:100%!important;margin:0!important;overflow:auto!important;transform:none!important;box-shadow:none!important;box-sizing:border-box!important}
.v-states .v-state,.v-states .v-folder{margin:0!important}
.v-folder{margin-bottom:0!important}
.v-h2{margin:8px 0 0!important}
.v-folder .v-link{padding:0!important}
.v-folds{display:grid;border-top:1px solid var(--tw-divider)}
.v-folds .v-fold{border-top:0!important;padding:0!important;min-height:0!important}
.v-btn[disabled]{box-shadow:none!important}
.v-prog i{margin-left:30%;width:35%}
.v-cover+*{min-width:0}
.bc-booklet-tile.bc-no-image{text-align:center!important}
.v-pick img,.v-cand img,.v-last img,img.v-pic{background:#fff!important}
.v-scan-field label{margin:0!important;padding:0!important;min-height:0!important}
.v-row:last-child:not(.v-row-box){border-bottom:0}
span.v-pic.bw-no-image{padding:4px!important;font:400 13px/17px var(--tw-font)!important;text-align:center!important;white-space:normal!important}
select.v-in{appearance:none!important;-webkit-appearance:none!important;padding-right:28px!important;background-image:linear-gradient(45deg,transparent 50%,var(--tw-text) 50%),linear-gradient(135deg,var(--tw-text) 50%,transparent 50%)!important;background-position:right 15px center,right 10px center!important;background-size:5px 5px!important;background-repeat:no-repeat!important}
.v-cam .v-camhead{display:flex;align-items:center;justify-content:space-between;gap:12px}
.v-cam .v-x{margin:-6px -10px -6px 0!important}
.v-sheet p.v-errline{color:var(--tw-text)!important}
.bc-filter-group .v-num{display:flex!important;flex-direction:row!important;align-items:center!important;justify-content:space-between!important;text-align:left!important;margin:10px 0 0!important}
.bc-filter-chips button svg{margin:0 -4px 0 -2px}
@media(min-width:900px){
 .v-file{grid-template-columns:minmax(0,1fr) auto;align-items:center;gap:16px}
 .v-acts{flex-wrap:nowrap;flex:none}
}
.bc-booklet-actions .v-link{padding:0!important;text-align:left!important}
@media(max-width:767px){.v-row-box .v-rctrl .v-ctrl{grid-column:1/-1}}
.v-rsum{grid-column:1/-1;display:flex;align-items:center;justify-content:space-between;gap:12px;min-height:44px;padding:0 12px;border:1px solid var(--tw-divider);border-radius:var(--tw-r-1);background:var(--tw-surface);color:var(--tw-text);font:400 15px/20px var(--tw-font);text-align:left}
.v-rsum b{color:var(--tw-accent);font:600 15px/20px var(--tw-font)}
@media(max-width:959px){.v-row-scan:not(.open) .v-rctrl{display:none}}
@media(min-width:960px){.v-rsum{display:none}}
@media(min-width:768px){.v-row-box .v-rctrl{grid-template-columns:repeat(3,auto)!important}.v-row-box .v-rctrl .v-ctrl{width:320px}.v-scan-segs{grid-template-columns:1fr 1fr 1.5fr!important}}
@media(min-width:960px){
 .v-row-scan{grid-template-columns:64px minmax(0,1fr) auto;align-items:center}
 .v-row-scan .v-rctrl{grid-column:auto;grid-template-columns:72px 104px 132px auto;align-items:end}
}
@media(min-width:768px){
 .v-scan-segs{grid-template-columns:1fr 1fr;gap:16px}
 .v-row-box .v-rctrl{grid-template-columns:minmax(0,320px) auto;justify-content:start}
 .v-row-box .v-rctrl>.v-btn:only-child{justify-self:start}
 .v-row-box>.v-rctrl{grid-column:2}
 .v-row-box>.v-cands{grid-column:2}
}
@media(max-width:767px){
 .v-dim{align-items:flex-end}
 .v-sheet{width:100%;height:auto;max-height:92%;border-radius:16px 16px 0 0;padding:20px 16px 24px}
 .v-fstage .v-fdim{align-items:flex-end!important}
 .v-fstage .v-fdim>[data-bc-panel]{width:100%!important;height:auto!important;max-height:96%!important;border-radius:16px 16px 0 0!important}
}
@media(max-width:600px){
 .v-fhead{grid-template-columns:1fr}
 .v-fhead>.v-btn{grid-column:1;grid-row:auto;width:100%!important}
 .v-folder{padding:14px}
 .v-pad{padding:12px}
}
'''


def base(name):
    return swap((HERE / f'x31_base_{name}.html').read_text(), '</head>', f'<style>{CSS}</style></head>')


def btn(label, cls='', dis=False):
    d = ' disabled=""' if dis else ''
    return f'<button type="button" class="v-btn{" " + cls if cls else ""}"{d}>{label}</button>'


def tile_map():
    text = (HERE / 'x31_base_tiles.html').read_text() + (HERE / 'x31_base_sets_1440.html').read_text()
    return {re.search(r'data-item-no="([^"]+)"', m).group(1): m
            for m in re.findall(r'<article class="stile bp-tile".*?</article>', text, re.S)}


def pic(no):
    return re.search(r'<img src="(data:image/[^"]+)"', tile_map()[no]).group(1)


def state(label, body):
    return f'<section class="v-state"><h2 class="v-tag">{label}</h2>{body}</section>'


def sheet(title, body, sub='', bottom=False):
    sub_h = f'<p class="v-sub">{sub}</p>' if sub else ''
    return (f'<div class="v-dim{" v-dim-b" if bottom else ""}"><section class="v-sheet{" v-bottom" if bottom else ""}" role="dialog" aria-modal="true">'
            f'<header><div><h2>{title}</h2>{sub_h}</div><button type="button" class="v-x" aria-label="Close">{CROSS}</button></header>'
            f'{body}</section></div>')


# --- 255 & 256: instruction folder --------------------------------------------------------------------------------------------------

SCAN_LINE = 'Last scan 28.12.2026, 18:40 · 1,206 PDFs found · 1,167 linked to a set · 35 to assign · 4 ignored · 2 missing'
READ_NOTE = 'Brick Work only reads this folder. It never changes, moves or deletes a file.'

FILES = (
    ('6085.pdf', 'Castle', 'Several versions: 6085-1, 6085-2. You own 6085-1.', ('Assign to 6085-1', 'Other set'), True),
    ('1999.pdf', 'Old scans', 'This may be a year.', ('Choose a set',), True),
    ('6090-2a.pdf', 'Castle', 'The version is not clear. You own 6090-1.', ('Assign to 6090-1', 'Other set'), True),
    ('castle-booklet.pdf', 'Old scans', 'No set number in the name.', ('Choose a set',), True),
    ('10305-1.pdf', 'Icons', 'You do not own this set and it is not on your wishlist.', ('Assign anyway',), True),
)


def file_row(item, ro=False):
    name, folder, why, acts, ign = item
    if ro:
        act_h = ''
    else:
        bs = ''.join(btn(a) for a in acts) + ('<button type="button" class="v-quiet">Ignore</button>' if ign else '')
        act_h = f'<div class="v-acts">{bs}</div>'
    return (f'<div class="v-file"><div class="v-finfo"><strong>{name}</strong><span class="v-dir">{folder}</span>'
            f'<p class="v-why">{why}</p></div>{act_h}</div>')


def folder_sec(action='', lines=(), body=''):
    lh = f'<div class="v-flines">{"".join(f"<p>{ln}</p>" if not ln.startswith("<") else ln for ln in lines)}</div>' if lines else ''
    return f'<section class="v-folder"><div class="v-fhead"><h2>Instruction folder</h2>{lh}{action}</div>{body}</section>'


def f255():
    html = swap(base('instructions'), '<h1>0 of 1 booklets have a PDF</h1>', '<h1>1,167 of 1,310 booklets have a PDF</h1>')
    rows = ''.join(file_row(f) for f in FILES)
    body = (f'<div class="v-subhead"><h3>To assign · 35</h3>{btn("Assign all suggested · 12", "v")}</div>'
            f'<div class="v-files">{rows}</div>'
            f'<div class="v-more">{btn("Show 30 more")}</div>'
            f'<div class="v-folds"><details class="kit-disclosure v-fold"><summary>Ignored · 4</summary></details>'
            f'<details class="kit-disclosure v-fold"><summary>Missing · 2</summary></details></div>')
    sec = folder_sec(btn('Scan the folder'), (SCAN_LINE, READ_NOTE), body)
    return swap(html, '<div data-bw-list="" data-noun="files">', sec + '<h2 class="v-h2">Booklets</h2><div data-bw-list="" data-noun="files">')


def f256():
    a = folder_sec(lines=('No instruction folder is connected. Mount a folder with your PDFs into Brick Work, then scan it here.',),
                   body='<div><a class="v-link" href="#">How to connect a folder</a></div>')
    b = folder_sec(btn('Scan the folder'), ('Folder connected. Not scanned yet.',))
    c = folder_sec(btn('Scan the folder', dis=True),
                   ('Scanning the instruction folder · 640 PDFs so far',),
                   '<div class="v-prog" role="progressbar" aria-label="Scanning"><i></i></div>')
    d = folder_sec(btn('Scan again'),
                   (f'<p class="v-warn">{WARN}<span>The instruction folder cannot be opened. Nothing was changed.</span></p>',))
    e = folder_sec(btn('Scan the folder'),
                   ('Last scan 28.12.2026, 18:40 · 1,206 PDFs found · 1,202 linked to a set · 0 to assign · 4 ignored · 2 missing',
                    'Every PDF belongs to a set or is ignored.'))
    picks = ''.join(
        f'<label class="v-pick"><input type="radio" name="pick_set" value="{no}"{" checked" if on else ""}>'
        f'<img src="{pic(no)}" alt="{nm}"><span><span class="v-mono">{no}</span><b>{nm}</b><small>{meta}</small></span></label>'
        for no, nm, meta, on in (
            ('99110-1', 'Dragon Keep Gatehouse', 'Dragon Keep · 2003', True),
            ('99111-1', 'Royal Stable', 'Royal Court · 1991', False),
        )
    )
    f_body = (f'<label class="v-field">Search sets<input class="v-in" type="search" value="castle"></label>'
              f'<fieldset class="v-picks" aria-label="Results">{picks}</fieldset>'
              f'<div class="v-foot">{btn("Assign", "v")}</div>')
    behind = folder_sec(btn('Scan the folder'), body=f'<div class="v-files">{file_row(FILES[1])}{file_row(FILES[3])}</div>')
    f = (f'<div class="v-stage" style="height:470px"><div class="v-behind">{behind}</div>'
         f'{sheet("Choose a set", f_body, "castle-booklet.pdf · Old scans")}</div>')
    g = ('<p class="v-note" role="status"><span>Linked to the set</span><button type="button">Undo</button></p>'
         + folder_sec(btn('Scan the folder'), body=f'<div class="v-subhead"><h3>To assign · 34</h3></div>'
                      f'<div class="v-files">{file_row(FILES[0])}{file_row(FILES[1])}</div>'))
    h = folder_sec(lines=(SCAN_LINE,),
                   body=f'<div class="v-subhead"><h3>To assign · 35</h3></div>'
                        f'<div class="v-files">{"".join(file_row(x, ro=True) for x in FILES)}</div>')
    states = ''.join(state(lbl, body) for lbl, body in (
        ('a · No folder', a),
        ('b · Connected, never scanned', b),
        ('c · Scanning', c),
        ('d · The folder cannot be opened', d),
        ('e · All assigned', e),
        ('f · Choosing a set', f),
        ('g · After an assignment', g),
        ('h · Read-only', h),
    ))
    html = swap(base('instructions'), '<h1>0 of 1 booklets have a PDF</h1>', '<h1>1,167 of 1,310 booklets have a PDF</h1>')
    return swap_re(html, r'<div data-bw-list="".*?(?=</main>)', f'<div class="v-states">{states}</div>')


# --- 257: set page booklets from the folder -----------------------------------------------------------------------------------------

def f257():
    fm = f'<span class="v-from">{FOLDER}From your folder</span>'
    acts = '<div class="bc-booklet-actions"><button type="button" class="v-link">Remove from this set</button></div>'
    c1 = (f'<article class="bc-booklet bc-booklet-card"><div class="bc-booklet-tile v-cover">{COVER}</div>'
          f'<div class="bc-booklet-info"><strong>Booklet 1 of 3</strong>{fm}<p class="mono">14 MB</p>'
          f'<a class="button bc-outline" href="#">Open</a>{acts}</div></article>')
    c2 = (f'<article class="bc-booklet bc-booklet-card"><div class="bc-booklet-tile bc-no-image">No preview · larger than 20 MB</div>'
          f'<div class="bc-booklet-info"><strong>Booklet 2 of 3</strong>{fm}<p class="mono">32 MB</p>'
          f'<a class="button bc-outline" href="#">Open</a>{acts}</div></article>')
    c3 = (f'<article class="bc-booklet bc-booklet-card"><div class="bc-booklet-tile bc-no-image">No preview</div>'
          f'<div class="bc-booklet-info"><strong>Booklet 3 of 3</strong>{fm}'
          f'<p class="v-gone">Not in the folder now · it opens again when the file is back</p>'
          f'<div class="bc-booklet-actions"><button type="button" class="v-link">Remove from this set</button></div></div></article>')
    pat = r'<div class="bc-booklets" data-bc-booklets="">.*?(?=<a href="/manage/instructions/find\?item=1">)'
    return swap_re(base('set'), pat, f'<div class="bc-booklets" data-bc-booklets="">{c1}{c2}{c3}</div>\n')


# --- 258, 259, 260, 261: barcode scan -----------------------------------------------------------------------------------------------

def scan_how(html):
    html = swap(html, 'value="search" checked=""', 'value="search"')
    return swap(html, '<span>Photo</span></label></div></fieldset>',
                '<span>Photo</span></label><label><input type="radio" name="mode" value="scan" checked="" style=""><span>Scan</span></label></div></fieldset>')


def seg_field(legend, name, opts, chosen):
    labels = ''.join(f'<label><input type="radio" name="{name}" value="{v}"{" checked" if v == chosen else ""} style=""><span>{lbl}</span></label>'
                     for v, lbl in opts)
    return f'<fieldset><legend class="label">{legend}</legend><div class="bw-add-segments bw-add-continuous">{labels}</div></fieldset>'


def scan_top():
    cond = seg_field('Condition', 'scan_condition', (('new', 'New'), ('used', 'Used')), 'new')
    comp = seg_field('Completeness', 'scan_completeness', (('sealed', 'Sealed'), ('complete', 'Complete'), ('incomplete', 'Incomplete')), 'sealed')
    where = seg_field('Where', 'scan_where', (('owned', 'Owned'), ('wishlist', 'Wishlist')), 'owned')
    return (f'<section class="v-scan" aria-label="Scan a barcode">'
            f'<div class="v-scan-segs">{where}{cond}{comp}</div>'
            f'<p class="v-scan-note">For every set you scan. You can change it per set.</p>'
            f'<div class="v-scan-field"><label for="v-barcode">Barcode or set number</label>'
            f'<div class="v-barcode-wrap"><input id="v-barcode" class="v-barcode-in" type="text" value="" autocomplete="off">'
            f'<span class="v-caret" aria-hidden="true"></span></div>'
            f'<p class="v-scan-hint">Scan with a USB or Bluetooth scanner, or type the number below the barcode.</p></div>'
            f'<div class="v-scan-cam">{btn(CAM + "Use the camera")}</div></section>')


def scan_page(scanned_html, bar_text, bar_btn, bar_dis=False):
    html = scan_how(base('add'))
    html = swap_re(html, r'<section data-mode="search" aria-label="Catalogue search field">.*?</section>', scan_top())
    html = swap_re(html, r'<a class="bw-add-custom".*?</a>', '')
    html = swap_re(html, r'<div class="bw-add-choices">.*?</div></fieldset>\s*</div>(?=\s*<label data-where-only)', '')
    html = swap_re(html, r'<section data-mode="search" class="stack" aria-label="Catalogue search results">.*?</section>', scanned_html)
    old_bar = '<p data-queued="" class="mono" role="status">Nothing selected yet</p><button data-review="" type="button" class="button primary" disabled="">Review 0 items</button>'
    dis = ' disabled=""' if bar_dis else ''
    new_bar = f'<p data-queued="" class="mono" role="status">{bar_text}</p><button data-review="" type="button" class="button primary"{dis}>{bar_btn}</button>'
    return swap(html, old_bar, new_bar)


def f258():
    scanned = '<section class="v-scanned" aria-label="Scanned sets"><div class="v-empty">Scanned sets appear here.</div></section>'
    return scan_page(scanned, 'Nothing scanned yet', 'Review 0 sets', bar_dis=True)


def sel(opts, chosen):
    return ''.join(f'<option{" selected" if o == chosen else ""}>{o}</option>' for o in opts)


def scan_row(pic_no, no, title, meta, note, note_ic, qty, cond, comp, is_open=False):
    if pic_no:
        media = f'<img class="bw-add-picture v-pic" src="{pic(pic_no)}" alt="{title}">'
    else:
        media = '<span class="bw-no-image v-pic">No image</span>'
    no_h = f'<span class="v-mono">{no}</span>' if no else ''
    t_h = f'<strong>{RING}{title}</strong>' if title.startswith('Looking up') else f'<strong>{title}</strong>'
    meta_h = f'<span class="v-meta">{meta}</span>' if meta else ''
    note_h = f'<p class="v-rnote">{note_ic}{note}</p>' if note else ''
    ctrl = (f'<div class="v-rctrl">'
            f'<label class="v-ctrl"><span>Quantity</span><input class="v-in" type="number" min="1" value="{qty}"></label>'
            f'<label class="v-ctrl"><span>Condition</span><select class="v-in">{sel(("New", "Used"), cond)}</select></label>'
            f'<label class="v-ctrl"><span>Completeness</span><select class="v-in">{sel(("Sealed", "Complete", "Incomplete"), comp)}</select></label>'
            f'{btn("Remove")}</div>')
    return (f'<div class="v-row v-row-scan{" open" if is_open else ""}">{media}<div class="v-rtext">{no_h}{t_h}{meta_h}{note_h}</div>'
            f'<button type="button" class="v-rsum" aria-expanded="{"true" if is_open else "false"}"><span>{qty} × {cond} · {comp}</span>'
            f'<b>{"Close" if is_open else "Change"}</b></button>{ctrl}</div>')


def f259():
    rows = ''.join((
        scan_row('', '', 'Looking up 5702017153261', '', '', '', 1, 'New', 'Sealed'),
        scan_row('99102-1', '99102-1', 'Fishing Cutter', 'Harbour · 2012', 'Scanned again, now 2', CHECK_C, 2, 'New', 'Sealed', True),
        scan_row('99112-1', '99112-1', 'Mountain Outpost', 'Frontier · 2019', '', '', 1, 'New', 'Sealed'),
        scan_row('99101-1', '99101-1', 'Harbour Lighthouse', 'Harbour · 2009', 'You own 1 already', INFO, 1, 'Used', 'Complete'),
        scan_row('', '99190-1', 'Canal House', 'Harbour · 2024', 'Not in your catalogue, can still be added', INFO, 1, 'New', 'Sealed'),
    ))
    return scan_page(f'<section class="v-scanned" aria-label="Scanned sets">{rows}</section>', '5 sets scanned', 'Review 5 sets')


def scan_intake(body, cls=''):
    html = scan_how(base('add'))
    return swap_re(html, r'<a class="bw-add-custom".*?(?=</div>\s*<p data-message="")', f'<div class="v-states{cls}">{body}</div>')


def bc_row(code, text, extra='', ctrl=''):
    c_h = f'<div class="v-rctrl">{ctrl}</div>' if ctrl else ''
    return (f'<div class="v-row v-row-box"><span class="v-pic v-pic-bc">{BARCODE}</span>'
            f'<div class="v-rtext"><span class="v-mono">{code}</span><p class="v-why">{text}</p></div>{c_h}{extra}</div>')


def notice(icon, text, act=''):
    return f'<div class="v-notice" role="status">{icon}<span>{text}</span>{act}</div>'


def f260():
    cands = ''.join(
        f'<div class="v-cand"><img src="{pic(no)}" alt="{nm}"><div><span class="v-mono">{no}</span><b>{nm}</b></div>{btn("Choose")}</div>'
        for no, nm in (('99103-1', 'Coastal Rescue Base'), ('99106-1', 'Fire Brigade Tower'))
    )
    states = ''.join(state(lbl, body) for lbl, body in (
        ('a · Unknown barcode', bc_row('4006381333931', 'No set found for 4006381333931. Type the set number instead.',
                                       ctrl=f'<label class="v-ctrl"><span>Set number</span><input class="v-in" type="text" placeholder="10305-1"></label>{btn("Look up")}{btn("Remove")}')),
        ('b · Two sets', bc_row('5702017153261', 'This barcode belongs to more than one set. Choose yours.', extra=f'<div class="v-cands">{cands}</div>')),
        ('c · Cut-off barcode', notice(WARN, 'This is not a full barcode. Scan it again.')),
        ('d · Brickset is away', bc_row('5702017153261', 'Brickset did not answer. The barcode stays here.', ctrl=btn('Try again') + btn('Remove'))),
        ('e · No key', notice(KEY, 'Scanning needs a Brickset key. Barcodes are looked up there. Set numbers work without a key.', btn('Add a key'))),
        ('f · Daily limit', bc_row('5702017153261', "Brickset's daily limit is used up. Try again tomorrow. The barcode stays here.", ctrl=btn('Try again') + btn('Remove'))),
        ('g · Read-only', notice(LOCK, 'This copy of Brick Work is read-only.')),
        ('h · Demo', notice(INFO, 'Scanning is not part of the demo.')),
    ))
    return scan_intake(states)


def cam_panel(body):
    return (f'<section class="v-cam"><div class="v-camhead"><h3>Scan with the camera</h3>'
            f'<button type="button" class="v-x" aria-label="Close">{CROSS}</button></div>'
            f'{body}<p class="v-priv">The picture stays on your device.</p></section>')


def f261():
    live = (f'<div class="v-viewfinder">{CAM_SVG}</div>'
            f'<p>Hold the barcode inside the frame</p>'
            f'<div class="v-last"><img src="{pic("99110-1")}" alt="Dragon Keep Gatehouse">'
            f'<span>99110-1 Dragon Keep Gatehouse · added to the list</span>'
            f'<button type="button" class="v-link">Undo</button></div>'
            f'{btn("Done · 3 sets", "v v-cam-full")}')
    msg_panel = lambda ic, txt: f'<div class="v-cam-msg">{ic}<p>{txt}</p></div><div class="v-cam-act">{btn("Take a photo")}</div>'  # noqa: E731
    states = ''.join(state(lbl, cam_panel(body)) for lbl, body in (
        ('a · Live view', live),
        ('b · Not allowed', msg_panel(WARN, 'The camera is not allowed for this page. Allow it in your browser, or take a photo.')),
        ('c · Plain http', msg_panel(WARN, 'Your browser allows the live camera only on a secure address (https). Take a photo of the barcode instead.')),
        ('d · No barcode found', msg_panel(INFO, 'No barcode found in the photo. Try again closer and with more light.')),
    ))
    return scan_intake(states, ' v-two')


# --- 262, 263, 264: saved views on Sets ---------------------------------------------------------------------------------------------

EXTRAS = ('99101-1', '99106-1', '99107-1', '99109-1', '99110-1', '99111-1', '99112-1', '99116-1')
MISSING = {
    '99101-1': (288, 297, 9),
    '99106-1': (305, 316, 11),
    '99109-1': (117, 120, 3),
    '99112-1': (306, 315, 9),
    '99116-1': (322, 330, 8),
}
VIEWS = (
    ('All sets', '214', False),
    ('Incomplete in Shelf A2', '12', True),
    ('Castle, used', '18', False),
    ('Missing more than 10 parts', '7', False),
)


def patch_tile(tile):
    no = re.search(r'data-item-no="([^"]+)"', tile).group(1)
    if no not in MISSING:
        return tile
    have, total, miss = MISSING[no]
    fw = round(have * 100 / total, 2)
    mw = round(100 - fw, 2)
    bar = (f'<div class="bar"><i class="f" style="width: {fw}%;"></i><i class="m" style="width: {mw}%;"></i></div>'
           f'<div class="bartxt two"><span>{have}/{total}</span><span class="sep"> · </span><span>{miss} missing</span></div>')
    return swap_re(tile, r'</a>.*?(?=</article>)', '</a>' + bar)


def sets(w):
    html = base(f'sets_{w}')
    html = swap(html, '<h1>9 of 22 sets incomplete</h1>', '<h1>96 of 214 sets incomplete</h1>')
    html = swap(html, '<span data-bp-view-summary="">5 copies · 30 parts missing in view</span>',
                '<span data-bp-view-summary="">13 copies · 109 parts missing in view</span>')
    tabs = iter(('214', '96', '31', '70', '17'))
    html, n = re.subn(r'(<span class="mono bp-count">)\d+(</span>)', lambda m: m.group(1) + next(tabs) + m.group(2), html)
    assert n == 5, n
    idxs = iter(('231', '38', '44', '36', '29', '27', '24', '18', '15', '0'))
    html, n = re.subn(r'(<span class="mono bp-idx-n">)\d+(</span>)', lambda m: m.group(1) + next(idxs) + m.group(2), html)
    assert n == 10, n
    html = swap(html, '<span class="mono">4 sets</span>', '<span class="mono">12 sets</span>')
    tm = tile_map()
    m = re.search(r'<div class="bp-tiles">(.*?)</div></section>', html, re.S)
    assert m
    current = re.findall(r'<article class="stile bp-tile".*?</article>', m.group(1), re.S)
    all_tiles = current + [tm[no] for no in EXTRAS]
    all_tiles = [patch_tile(t) for t in all_tiles]
    all_tiles.sort(key=lambda t: re.search(r'data-item-no="([^"]+)"', t).group(1))
    assert len(all_tiles) == 12, len(all_tiles)
    return html[:m.start(1)] + ''.join(all_tiles) + html[m.end(1):]


def view_btn(name, count, on=False):
    ic = TICK if on else ''
    return (f'<button type="button" class="v-view{" on" if on else ""}" aria-pressed="{"true" if on else "false"}">'
            f'{ic}{name} <span class="v-n">{count}</span></button>')


def views_bar(w):
    if w == 390:
        return (f'<div class="v-views v-views-m">'
                f'<button type="button" class="v-view v-view-pick" aria-expanded="false">'
                f'<span>View: Incomplete in Shelf A2 · 12</span>{DOWN}</button>'
                f'<div class="v-more-wrap"><button type="button" class="v-view" aria-expanded="false">More {DOWN}</button></div></div>')
    btns = ''.join(view_btn(nm, n, on) for nm, n, on in VIEWS)
    menu = ('<div class="v-menu" role="menu"><button type="button" role="menuitem">Rename</button>'
            '<button type="button" role="menuitem">Download as CSV</button>'
            '<button type="button" role="menuitem">Delete</button></div>')
    return (f'<div class="v-views"><span class="lbl">Views</span>{btns}'
            f'<div class="v-more-wrap"><button type="button" class="v-view" aria-expanded="true">More {DOWN}</button>{menu}</div></div>')


def f262(w):
    return swap(sets(w), '<div class="bp-tabrow">', views_bar(w) + '<div class="bp-tabrow">')


def replace_sets(html, inner):
    pat = r'<div class="bp-sets b-prime"[^>]*>.*?(?=<div class="bc-sort-options)'
    return swap_re(html, pat, inner + '\n')


def chips_html(items):
    return '<div class="bp-sets b-prime v-wrap"><div class="bp-chips" data-bc-chips="">' + ''.join(f'<button type="button" aria-label="Remove {c}">{c} ×</button>' for c in items) + '</div></div>'


def f263(w):
    a = (f'<div class="v-chips-row">{chips_html(("Storage: Shelf A2", "Status: Incomplete"))}'
         f'<button type="button" class="v-link">Clear filters</button>{btn("Save as a view")}</div>')
    b_body = (f'<label class="v-field">Name<input class="v-in" type="text" value="Incomplete in Shelf A2"></label>'
              f'<p>Shows sets that match: Incomplete · Storage: Shelf A2 · Sorted by number</p>'
              f'<div class="v-foot">{btn("Save", "v")}</div>')
    b = f'<div class="v-stage" style="height:340px">{sheet("Save as a view", b_body)}</div>'
    c = (f'<div class="v-changed-row">{view_btn("Incomplete in Shelf A2", "12", True)}<span class="v-changed">Changed</span></div>'
         f'{chips_html(("Storage: Shelf A2", "Status: Incomplete", "Condition: Used"))}'
         f'<div class="v-acts">{btn("Save changes", "v")}{btn("Save as a new view")}</div>')
    d_body = (f'<label class="v-field">Name<input class="v-in v-err" type="text" value="Incomplete in Shelf A2" aria-invalid="true"></label>'
              f'<p class="v-errline">{WARN}<span>You already have a view with this name.</span></p>'
              f'<p>Shows sets that match: Incomplete · Storage: Shelf A2 · Sorted by number</p>'
              f'<div class="v-foot">{btn("Save", "v")}</div>')
    d = f'<div class="v-stage" style="height:340px">{sheet("Save as a view", d_body)}</div>'
    e = '<p class="v-note" role="status"><span>View deleted</span><button type="button">Undo</button></p>'
    vrows = ''.join(
        f'<button type="button" class="v-vrow{" on" if on else ""}" aria-pressed="{"true" if on else "false"}">'
        f'<span>{TICK if on else ""}{nm}</span><span class="v-n">{n}</span></button>'
        for nm, n, on in VIEWS
    )
    vlist = f'<div class="v-vlist">{vrows}</div>'
    f = f'<div class="v-stage v-stage-phone" style="height:480px">{sheet("Views", vlist, bottom=True)}</div>'
    states = ''.join(state(lbl, body) for lbl, body in (
        ('a · Filters set, nothing saved', a),
        ('b · The sheet', b),
        ('c · A view with changed filters', c),
        ('d · A name already used', d),
        ('e · After delete', e),
        ("f · The phone's list of views", f),
    ))
    return replace_sets(sets(w), f'<div class="v-states v-two v-pad">{states}</div>')


def f264(w):
    html = sets(w)
    pat = r'<div data-bc-panel="" class="bc-filter-panel bc-collection-sheet".*?Show 4 sets</button>\s*</div>'
    m = re.search(pat, html, re.S)
    assert m, 'filter panel not found'
    panel = m.group(0).replace(' hidden=""', '', 1).replace('Show 4 sets', 'Show 7 sets', 1)
    html = html[:m.start()] + html[m.end():]
    mp_chips = ''.join(f'<button type="button" aria-pressed="{"true" if t == "More than 10" else "false"}">{TICK if t == "More than 10" else ""}{t}</button>'
                       for t in ('All sets', 'More than 10', 'More than 50'))
    extra = (f'<div class="bc-filter-group"><h4 aria-level="3">Missing parts</h4><div class="bc-filter-chips">{mp_chips}</div>'
             f'<label class="v-num"><span>Or a number of your own</span><input class="v-in" type="number" min="0" inputmode="numeric" value=""></label></div>')
    status_end = panel.index('</div></div>', panel.index('Status</h4>')) + len('</div></div>')
    panel = panel[:status_end] + extra + panel[status_end:]
    a = f'<div class="v-stage v-fstage" style="height:{1470 if w == 1440 else 1776}px"><div class="v-dim v-fdim" data-bc-main="">{panel}</div></div>'
    b = (f'<div class="v-changed-row">{view_btn("Missing more than 10 parts", "0", True)}</div>'
         f'<div class="v-empty">No set matches this view now. It fills by itself when one does.</div>')
    states = ''.join(state(lbl, body) for lbl, body in (
        ('a · The filter panel', a),
        ('b · An empty view', b),
    ))
    return replace_sets(html, f'<div class="v-states v-pad">{states}</div>')


def frames():
    both = lambda html: {1440: html, 390: html}                                                           # noqa: E731
    each = lambda f: {1440: f(1440), 390: f(390)}                                                         # noqa: E731
    return {
        '255-instruction-folder': (both(f255()), {1440: 1528, 390: 2121}),
        '256-instruction-folder-states': (both(f256()), {1440: 3051, 390: 3696}),
        '257-set-booklets-from-folder': (both(f257()), {1440: 1567, 390: 2602}),
        '258-scan-before-first': (both(f258()), {1440: 940, 390: 1330}),
        '259-scan-list': (both(f259()), {1440: 1400, 390: 2030}),
        '260-scan-finds-nothing': (both(f260()), {1440: 1900, 390: 2240}),
        '261-scan-camera': (both(f261()), {1440: 1522, 390: 2223}),
        '262-views-on-sets': (each(f262), {1440: 1402, 390: 2660}),
        '263-saving-a-view': (each(f263), {1440: 1544, 390: 2261}),
        '264-view-filters-and-empty': (each(f264), {1440: 1933, 390: 2415}),
    }


def sources():
    out = {}
    for folder, (pages, heights) in frames().items():
        for w, html in pages.items():
            html = C.inline(swap(html, '<head>', f'<head><meta name="frame-size" content="{w} {heights[w]}">'))
            out[f'{folder}/light-{w}.html'] = (html, w, heights[w])
    return out


def main(cmd):
    if cmd not in ('build', 'check'):
        print(__doc__); return 0 if cmd in ('-h', '--help') else 2
    B = C.B; B.OUT = C.ROOT / 'design' / 'screens-b'; B.all_sources = sources
    return B.main(cmd)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'check'))
