"""Milestone 4 frames in the refresh look: sign-in (#1997) and move or restore (#1998). Approved 2026-12-31 (APPROVALS.md).

    python m4.py OUT_DIR
"""
import sys
from pathlib import Path

import look

# Manage takes the website's lilac, the sign-in pages (no area yet) its yellow header only. Both approved 2026-12-31.
CSS = """
.top{background:#FFC629;height:52px}
.top img{height:24px}
.field{background:#C9BDF2}
.sub{height:44px}
.sub b{line-height:36px}
.head{display:block;padding-top:12px;padding-bottom:16px}
h1{font-size:40px}
.phone h1{font-size:28px}
.phone .head{padding-top:14px;padding-bottom:12px}
.lead{font-size:15px;margin-top:4px}
.two{display:grid;grid-template-columns:1fr 1fr;gap:24px;padding-top:24px;align-items:start;max-width:1100px}
.one{padding-top:24px;max-width:640px}
.phone .two{display:block;padding-top:16px}
.phone .one{padding-top:16px}
.panel{background:#fff;border-radius:8px;padding:24px}
.phone .panel{padding:20px;margin-bottom:16px}
.one .panel{margin-bottom:16px}
.panel h2{font-size:22px;margin-bottom:8px}
.panel p{margin-bottom:12px}
.panel .row{margin-top:4px}
label{display:block;font-weight:600;font-size:15px;margin:12px 0 4px}
.input{display:block;height:48px;border-radius:6px;box-shadow:inset 0 0 0 1.5px #59615F;background:#fff;padding:11px 14px;margin-bottom:12px;color:#434A4A;white-space:nowrap;overflow:hidden}
.note{background:#EDEEEB;border-radius:6px;padding:12px 16px;font-size:14px;margin:12px 0}
.warn{box-shadow:inset 4px 0 0 #1A1E1E}
.link{font-weight:600;text-decoration:underline;text-underline-offset:4px;display:inline-flex;align-items:center;min-height:44px}
.alone{max-width:440px;margin:56px auto 0}
.phone .alone{margin:20px 20px 0}
.alone .btn{width:100%}
.qr{width:184px;height:184px;background:#EDEEEB;border:1px solid #1A1E1E;display:flex;align-items:center;justify-content:center;font-size:14px;margin:8px 0 12px}
.codes{display:grid;grid-template-columns:1fr 1fr;gap:6px 24px;font:600 18px PlexMono;margin:8px 0 16px}
.phone .codes{font-size:16px}
.line{display:flex;justify-content:space-between;gap:16px;padding:12px 0;border-top:1px solid #C9CDC8}
.line b{text-align:right}
.choices{display:grid;grid-template-columns:repeat(3,1fr);gap:16px;padding-top:24px}
.phone .choices{display:block}
.choices .panel{display:flex;flex-direction:column;align-items:flex-start;height:100%}
.choices .panel .btn{margin-top:auto}
.phone .choices .panel{display:block;height:auto}
.on{box-shadow:inset 0 0 0 3px #1A1E1E}
body.phone{min-height:844px;display:flex;flex-direction:column}
.phone .tabbar{margin-top:auto;flex:none}
.phone main{margin-bottom:8px}
"""


def manage(phone, title, lead, body, back):
    top = look.top(phone).replace('<b>Collection</b><span>Workbench</span><span>Planning</span><span>Manage</span>',
                                  '<span>Collection</span><span>Workbench</span><span>Planning</span><b>Manage</b>')
    return (f'{top}<div class="field"><div class="wrap"><div class="head"><a class="link">‹ {back}</a><h1>{title}</h1><p class="lead">{lead}</p></div></div></div>'
            f'<main class="wrap">{body}</main>' + (look.TABBAR.replace('<b>Collection</b>', '<span>Collection</span>').replace('<span>Manage</span>', '<b>Manage</b>') if phone else ''))


def alone(phone, body):
    logo = f'<header class="top"><img src="{look.LOGO}" alt="brick work"></header>'
    return f'{logo}<main class="alone"><section class="panel">{body}</section></main>'


def btn(text, main=False):
    return f'<span class="btn{" main" if main else ""}">{text}</span>'


def field(label, value=''):
    return f'<label>{label}</label><span class="input">{value}</span>'


def panel(title, body, cls=''):
    return f'<section class="panel {cls}"><h2>{title}</h2>{body}</section>'


def sign_in_code(phone):
    return alone(phone, '<h1>Enter your code</h1><p class="lead">From your authenticator app.</p>' + field('6-digit code', '') +
                 btn('Sign in', True) + '<p style="margin:12px 0 0"><a class="link">Use a recovery code</a></p>')


def devices_off(phone):
    body = ('<div class="two">' + panel('Second factor', '<p>Off. Signing in needs only the password.</p><p class="meta">With it on, a code from an authenticator app is asked too. API tokens keep working without it.</p>' + btn('Set up second factor', True)) +
            panel('Sign out everywhere', '<p>Ends every sign-in, this browser too.</p><p class="meta">A sign-in ends by itself after 30 days.</p>' + btn('Sign out everywhere')) + '</div>')
    return manage(phone, 'Sign-in and devices', 'One password protects this install.', body, 'Manage')


def set_up(phone):
    body = ('<div class="one">' + panel('1 · Scan with your authenticator app', '<div class="qr">QR code</div><p class="meta">Or type this key:</p><p class="mono"><b>JBSW Y3DP EHPK 3PXP</b></p>') +
            panel('2 · Confirm', field('Password') + field('6-digit code from the app') + '<p class="note">Turning it on ends all other sign-ins.</p><div class="row">' + btn('Turn on second factor', True) + btn('Cancel') + '</div>') + '</div>')
    return manage(phone, 'Set up second factor', 'You need an authenticator app on your phone.', body, 'Sign-in and devices')


def codes(phone):
    values = ['7KQ2-M9XD', 'P4RT-6HWC', 'B8NV-2JQY', 'Z3LF-9SKM', 'H6DA-4TPX', 'W2GC-7VRN', 'M5YE-8BQJ', 'T9JK-3FHA', 'C4XS-6MZD', 'R7PN-5WLB']
    body = ('<div class="one">' + panel('Recovery codes', '<p>Each code works once, if you lose your phone.</p><div class="codes">' + ''.join(f'<span>{c}</span>' for c in values) +
            '</div><p class="note warn"><b>Shown only now.</b> Write them down or keep them in your password manager.</p><div class="row">' + btn('I have saved them', True) + btn('Copy all') + '</div>') + '</div>')
    return manage(phone, 'Second factor is on', 'One step left: keep these codes.', body, 'Sign-in and devices')


def devices_on(phone):
    body = ('<div class="two">' + panel('Second factor', '<p><b>On.</b> 10 of 10 recovery codes left.</p>' + field('Password') + field('6-digit code') +
                                       '<div class="row">' + btn('New recovery codes') + btn('Turn off') + '</div><p class="meta" style="margin:12px 0 0">The password slows down wrong tries per address only.</p>') +
            panel('Sign out everywhere', '<p>Ends every sign-in, this browser too.</p><p class="meta">A sign-in ends by itself after 30 days.</p>' + btn('Sign out everywhere')) + '</div>')
    return manage(phone, 'Sign-in and devices', 'Password and a code protect this install.', body, 'Manage')


def confirm(phone):
    return alone(phone, '<h1>Confirm it is you</h1><p class="lead">Creating an API token needs your password and a code.</p>' + field('Password') + field('6-digit code') +
                 btn('Confirm', True) + '<p class="meta" style="margin:12px 0 0">Stays confirmed for 10 minutes.</p><a class="link">Cancel</a>')


def move(phone):
    body = ('<div class="two">' + panel('Take this collection with you', '<p>One move file with your database and its catalogue.</p><p class="meta">Not in it: API tokens, stored keys, your photos, instruction PDFs and your own 3D models. Copy those folders yourself.</p>' + btn('Download move file', True)) +
            panel('Bring a collection in', '<p>A move file or a <span class="mono">brickwork.db</span> from another Brick Work.</p><p class="note warn"><b>It replaces this collection, its API tokens and stored keys.</b> The old database is kept, not deleted.</p>' +
                  field('File', 'No file chosen') + btn('Check the file') + '<p class="meta" style="margin:12px 0 0">Larger than the upload limit? Put it into the <span class="mono">restore/</span> folder and restart.</p>') + '</div>')
    return manage(phone, 'Move or restore', 'Move to another install, or restore a backup.', body, 'Manage')


def checked(phone):
    rows = [('File', 'brick-work-move.zip · 41 MB'), ('Sets and copies', '8'), ('Loose stock', '1,830 parts'), ('Wishes', '12'), ('Replaces', '3 copies · 0 loose parts here')]
    body = ('<div class="one">' + panel('The file is fine', ''.join(f'<div class="line"><span>{k}</span><b>{v}</b></div>' for k, v in rows) +
            '<p class="note warn"><b>Restart Brick Work to finish.</b> Until then nothing changes. After it, create your API tokens and enter your keys again.</p>' + btn('Do not take this file')) + '</div>')
    return manage(phone, 'Ready at the next restart', 'The file is checked and waiting in restore/.', body, 'Move or restore')


def first_start(phone):
    choices = [('From another Brick Work', 'A move file or brickwork.db from your other install.', 'Move a collection', ' on'),
               ('Rebrickable', 'Your sets and wishlist from your account, with a preview.', 'Open Sync', ''),
               ('Brickset', 'From your account or its CSV files, with a preview.', 'Open Sync', ''),
               ('BrickLink', 'A wanted list or store inventory as an XML file.', 'Choose an XML file', ''),
               ('BrickTracker', 'Its app.db, any version, with a preview first.', 'Import app.db', ''),
               ('Another app\'s file', 'A BrickLink XML or Rebrickable CSV export.', 'Choose a file', ''),
               ('Start by hand', 'Add sets by number, by photo, or from an order.', 'Add a set', '')]
    body = '<div class="choices">' + ''.join(f'<section class="panel{on}"><h2>{t}</h2><p>{p}</p>{btn(b)}</section>' for t, p, b, on in choices) + '</div>'
    return manage(phone, 'Bring your collection in', 'Where does it live today? Every way in shows a check or preview first.', body, 'Get started')


FRAMES = {'265-sign-in-code': sign_in_code, '266-sign-in-devices-off': devices_off, '267-second-factor-set-up': set_up, '268-recovery-codes': codes,
          '269-sign-in-devices-on': devices_on, '270-confirm-it-is-you': confirm, '271-move-or-restore': move, '272-move-file-checked': checked,
          '273-first-start-from-brick-work': first_start}

if __name__ == '__main__':
    out = Path(sys.argv[1])
    for folder, fn in FRAMES.items():
        (out / folder).mkdir(parents=True, exist_ok=True)
        for w, h in ((1440, 1000), (390, 844)):
            phone = w == 390
            (out / folder / f'light-{w}.html').write_text(
                f'<!doctype html><meta charset="utf-8"><meta name="frame-size" content="{w} {h}"><style>{look.FONTS}:root{{--w:{w}px}}{look.BASE}{CSS}</style>'
                f'<body class="{"phone" if phone else ""}">{fn(phone)}</body>')
