#!/usr/bin/python3 -I
"""Interactive maintenance console for LEV Alerts on Ubuntu."""
import getpass
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import ssl
import subprocess as sp
import sys
import tempfile
import time
from contextlib import closing

APP = Path('/opt/lev-alerts')
if __name__ == '__main__':
    if os.geteuid():
        os.execv('/usr/bin/sudo', ['sudo', '--', '/usr/local/bin/lev-alerts'])
    os.umask(0o077)
    os.environ['PATH'] = '/usr/sbin:/usr/bin:/sbin:/bin'
    os.chdir('/')
    sys.path.insert(0, str(APP))

import access
import lev
import panel
import setup_server as setup

SERVICE = 'lev-alerts.service'
DB = Path('/var/lib/lev-alerts/lev.sqlite')
CONFIG = setup.CONFIG
BACKUPS = Path('/var/backups/lev-alerts')
MENU = (
    'Bot status and statistics',
    'Show panel URL and username',
    'Start service',
    'Stop service',
    'Restart service',
    'Manage auto-start on boot',
    'View recent logs',
    'Change username and password',
    'Change HTTPS port',
    'Generate a new panel path',
    'Check HTTPS connection',
    'Check or renew certificate',
    'Pause or resume new signals',
    'Manage Telegram members and admins',
    'Back up settings and database',
    'Run diagnostics and send report',
)

# Translate existing journal entries only for the local console.
LOG_LABELS = {
    '\u067e\u06cc\u06af\u06cc\u0631\u06cc \u062e\u0631\u0648\u062c': 'Monitoring exit',
    '\u062e\u0631\u0648\u062c \u062b\u0628\u062a \u0634\u062f': 'Exit recorded',
    '\u062a\u0642\u0648\u06cc\u0645 \u062e\u0628\u0631\u06cc \u062f\u0631 \u062f\u0633\u062a\u0631\u0633 \u0646\u06cc\u0633\u062a': 'News calendar unavailable',
    '\u062a\u0648\u0642\u0641 \u062e\u0628\u0631\u06cc \u00b1\u06f3\u06f0 \u062f\u0642\u06cc\u0642\u0647': 'News pause (+/- 30 min)',
    '\u0627\u0646\u062a\u0638\u0627\u0631 \u062f\u0627\u062f\u0647 \u0686\u0647\u0627\u0631 \u0633\u0627\u0639\u062a\u0647 \u062f\u0627\u0645\u06cc\u0646\u0646\u0633': 'Waiting for four hours of dominance data',
    '\u062f\u0627\u0645\u06cc\u0646\u0646\u0633 \u062e\u0646\u062b\u06cc': 'Neutral dominance',
    '\u062f\u0627\u062f\u0647 \u0646\u0627\u0642\u0635 \u062f\u0631 \u0622\u062e\u0631\u06cc\u0646 \u0627\u0633\u06a9\u0646': 'Incomplete data in last scan',
    '\u0627\u0646\u062a\u0638\u0627\u0631 \u06a9\u0646\u062f\u0644 \u0628\u0633\u062a\u0647 \u0628\u0639\u062f\u06cc': 'Waiting for the next candle close',
    '\u0632\u0645\u0627\u0646 \u0633\u06cc\u06af\u0646\u0627\u0644 \u06af\u0630\u0634\u062a\u0647': 'Signal expired',
    '\u062a\u0648\u0642\u0641 \u0628\u0647 \u062f\u0631\u062e\u0648\u0627\u0633\u062a \u06a9\u0627\u0631\u0628\u0631': 'Paused by user',
    '\u0628\u062f\u0648\u0646 \u0645\u0648\u0642\u0639\u06cc\u062a \u0645\u0639\u062a\u0628\u0631': 'No valid setup',
    '\u062f\u0627\u062f\u0647 \u062f\u0627\u0645\u06cc\u0646\u0646\u0633 \u062a\u062a\u0631 \u0645\u0648\u062c\u0648\u062f \u0646\u06cc\u0633\u062a': 'USDT dominance unavailable',
    '\u0627\u062e\u062a\u0644\u0627\u0644 \u062f\u0631 \u067e\u06cc\u06af\u06cc\u0631\u06cc \u062e\u0631\u0648\u062c\u060c \u0642\u06cc\u0645\u062a \u0631\u0627 \u0628\u0631\u0631\u0633\u06cc \u06a9\u0646\u06cc\u062f': 'Exit tracking failed. Check price',
    '\u062f\u0627\u062f\u0647 \u0628\u0627\u0632\u0627\u0631 \u0646\u0627\u0642\u0635\u060c \u0627\u0633\u06a9\u0646 \u06a9\u0627\u0645\u0644 \u0646\u0634\u062f': 'Incomplete market data. Scan failed',
    '\u0627\u0646\u062a\u0638\u0627\u0631': 'Waiting',
    '\u26d4': 'ERROR:',
}

def english_logs(lines):
    for message in sorted(LOG_LABELS, key=len, reverse=True):
        lines = lines.replace(message, LOG_LABELS[message])
    return re.sub(r'[\u0600-\u06ff\u200c][\u0600-\u06ff\u200c ]*', '[untranslated log] ', lines)

def yes(prompt):
    return input(prompt + ' [y/N] ').strip().lower() == 'y'

def run(*args):
    sp.run(args, check=True)

def state(verb='is-active', unit=SERVICE):
    return sp.run(['systemctl', verb, unit], capture_output=True, text=True).stdout.strip() or '?'

def url(c):
    return f"https://{c['host']}:{c['port']}{c['path']}"

def show_url(c):
    print('Panel:', url(c), '\nUser:', c['user'])

def healthy(c, attempts=1):
    ctx = ssl.create_default_context()
    for i in range(attempts):
        if i:
            time.sleep(1)
        try:
            with socket.create_connection(('127.0.0.1', c['port']), timeout=2) as raw:
                with ctx.wrap_socket(raw, server_hostname=c['host']) as conn:
                    conn.sendall(f"GET {c['path']} HTTP/1.0\r\nHost: {c['host']}\r\n\r\n".encode())
                    with http.client.HTTPResponse(conn) as response:
                        response.begin()
                        if response.status == 200 and b'autocomplete="current-password"' in response.read(65536):
                            return True
        except (OSError, http.client.HTTPException):
            continue
    return False

def edit(c, choice):
    new = c.copy()
    if choice == 8:
        name = input(f"Username [{c['user']}]: ").strip() or c['user']
        pw = getpass.getpass('New password (12-256): ')
        if pw != getpass.getpass('Repeat password: '):
            raise ValueError('Passwords do not match')
        access.configure(new, name, pw)
    elif choice == 9:
        new['port'] = access.port(input('New HTTPS port: '))
        if new['port'] == c['port']:
            return
        with socket.socket() as s:
            s.bind(('0.0.0.0', new['port']))
        print('Allow TCP', new['port'], 'in your firewall. Firewall rules are unchanged.')
    elif choice == 10:
        new['path'] = '/' + secrets.token_urlsafe(24) + '/'
    else:
        raise ValueError('Invalid choice')
    if not yes('Apply and restart if active?'):
        return
    was_active = state() == 'active'
    old = CONFIG.read_bytes()
    if json.loads(old) != c:
        raise ValueError('Config changed. Try again.')
    setup.save(CONFIG, json.dumps(new, indent=2).encode())
    if was_active:
        try:
            run('systemctl', 'restart', SERVICE)
            if not healthy(new, 12):
                raise RuntimeError('HTTPS check failed')
        except (Exception, KeyboardInterrupt):
            setup.save(CONFIG, old)
            print('Previous configuration restored.')
            run('systemctl', 'restart', SERVICE)
            raise
    else:
        print('Saved. Start the service to verify.')
    show_url(new)

def database():
    return sqlite3.connect(DB.as_uri() + '?mode=rw', uri=True, timeout=5)

def stats(db):
    counts = db.execute('SELECT count(*),sum(enabled),sum(admin) FROM members').fetchone()
    print('Members: %d | Enabled: %d | Admins: %d' % tuple(x or 0 for x in counts))
    print('Signals:', 'paused' if lev.get(db, 'paused') else 'running',
          '| Open position:', bool(lev.get(db,'pos')),
          '| Telegram:', 'webhook' if lev.get(db,'webhook') else 'polling')
    print('Events:', dict(db.execute('SELECT kind,count(*) FROM events GROUP BY kind')))

def members(db,c):
    offset = 0
    while True:
        rows = db.execute('SELECT uid,username,enabled,admin,stopped FROM members ORDER BY admin DESC,uid LIMIT 21 OFFSET ?', (offset,)).fetchall()
        print('ID | username | signals | role')
        for uid,user,enabled,admin,stopped in rows[:20]:
            print(uid, re.sub('[^a-zA-Z0-9_]', '', user or '')[:40],
                  'opt-out' if stopped else 'on' if enabled else 'off',
                  'owner' if uid == c['chat'] else 'admin' if admin else 'member', sep=' | ')
        op = input('1 on / 2 off / 3 add admin / 4 remove admin / n next / p prev / 0 back: ').strip()
        if op in ('0',''):
            return
        if op == 'n' and len(rows)>20:
            offset += 20
        elif op == 'p':
            offset = max(0,offset-20)
        elif op in ('1','2','3','4'):
            act = ('on','off','add','remove')[int(op)-1]
            uid = input('Telegram numeric ID: ').strip()
            if not re.fullmatch('[1-9][0-9]{0,15}',uid):
                raise ValueError('Invalid ID')
            if act != 'add' and not db.execute('SELECT 1 FROM members WHERE uid=?',(int(uid),)).fetchone():
                raise ValueError('Unknown ID')
            if yes(f'{act} {uid}?'):
                panel.change(db,c,dict(action=act,uid=uid))
                print('OK')
                offset = 0

def backup():
    BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = Path(tempfile.mkdtemp(prefix=time.strftime('%Y%m%d-%H%M%S-'),dir=BACKUPS))
    with closing(database()) as src, closing(sqlite3.connect(dest/'lev.sqlite')) as out:
        src.backup(out)
    setup.save(dest/'config.json',CONFIG.read_bytes())
    print('Private backup (contains secrets, excludes TLS keys):',dest)

def dispatch(n,c):
    if n == 1:
        print('Boot:',state('is-enabled'),'| Certificate timer:',state(unit='lev-cert.timer'))
        with closing(database()) as db:
            stats(db)
    elif n == 2:
        show_url(c)
    elif n in (3,4,5):
        verb = ('start','stop','restart')[n-3]
        if n == 3 or yes(verb + ' bot + web panel? Signal tracking will be interrupted.'):
            run('systemctl',verb,SERVICE)
            if n != 4:
                print('Local HTTPS:', 'OK' if healthy(c,12) else 'FAILED - see logs (7)')
    elif n == 6:
        verb = 'disable' if state('is-enabled')=='enabled' else 'enable'
        if yes(verb+' auto-start?'):
            run('systemctl',verb,SERVICE)
    elif n == 7:
        logs = sp.check_output(['journalctl','-u',SERVICE,'-u','lev-cert.service','-n','60','--no-pager','-o','short-iso'],text=True,errors='replace')
        for key in ('token','cg','hook','digest','path','salt'):
            if c.get(key):
                logs = logs.replace(c[key],'[hidden]')
        print(english_logs(logs))
    elif n in (8,9,10):
        edit(c,n)
    elif n == 11:
        print('Local HTTPS:', 'OK' if healthy(c) else 'FAILED - see logs (7)')
    elif n == 12:
        print('Certificate:', 'automatic' if c.get('auto') else 'manual - reload only')
        if yes('Check now? A changed certificate restarts the active service.'):
            run('systemctl','start','lev-cert.service')
            print('Certificate check OK')
    elif n in (13,14):
        with closing(database()) as db:
            if n == 14:
                members(db,c)
            else:
                pause = not lev.get(db,'paused',False)
                if yes('Pause new entries only?' if pause else 'Resume new entries?'):
                    panel.change(db,c,dict(action='pause',value=str(int(pause))))
                    print('Paused' if pause else 'Resumed')
    elif n == 15:
        backup()
    elif n == 16:
        if yes('Test connections and send report to Telegram owner?'):
            run('/usr/bin/python3','-B',str(APP/'bot.py'),'doctor',str(CONFIG))
    else:
        print('Invalid option')

def main():
    import fcntl
    with (CONFIG.parent/'console.lock').open('a') as lock:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit('Another LEV console is open.')
        while True:
            try:
                c = json.loads(CONFIG.read_bytes())
                print('\n'+'-'*42)
                print(' LEV ALERTS   /   Ubuntu    |   '+state())
                print(' HTTPS :',c['port'],'  |   Telegram + Web')
                print('-'*42)
                for i,label in enumerate(MENU,1):
                    print(f' {i:2}  {label}')
                print('  0  Exit')
                option = input('LEV > ').strip()
                if option in ('0','q','exit'):
                    return
                dispatch(int(option),c)
            except (OSError,ValueError,KeyError,RuntimeError,sp.SubprocessError,sqlite3.Error) as e:
                print('Failed:',str(e) if type(e) is ValueError and str(e) else type(e).__name__)
            input('\nPress Enter to continue... ')

if __name__ == '__main__':
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print()
