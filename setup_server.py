import getpass, json, os, subprocess, secrets, shutil, ssl, sys, socket, time
from pathlib import Path
import access,bot

BASE=Path('/etc/lev-alerts')
APP=Path('/opt/lev-alerts')
CONFIG=BASE/'config.json'
ACME=BASE/'acme'
CERTBOT=APP/'certbot/bin/certbot'
UNIT=Path('/etc/systemd/system')
def run(*args):
    subprocess.run(list(map(str,args)),check=True)

def ask(label,default=''):
    return input(label+(f' [{default}]' if default else '')+': ').strip() or default

def save(path,content,mode=0o600):
    tmp=path.with_suffix(path.suffix+'.pending')
    tmp.write_bytes(content)
    tmp.chmod(mode)
    tmp.replace(path)

def apply_cert(c):
    cert,key=map(Path,c['certfiles'])
    if cert.resolve()==key.resolve():raise ValueError('Invalid certificate')
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(str(cert),str(key))
    # Validate the chain, expiry and hostname locally, before replacing working credentials.
    client=ssl.create_default_context()
    a,b,d,e=(ssl.MemoryBIO() for _ in range(4))
    server=context.wrap_bio(a,b,server_side=True)
    peer=client.wrap_bio(d,e,server_hostname=c['host'])
    for _ in range(20):
        try:
            peer.do_handshake()
            break
        except ssl.SSLWantReadError:pass
        a.write(e.read())
        try:server.do_handshake()
        except ssl.SSLWantReadError:pass
        d.write(b.read())
    else:raise ValueError('Certificate handshake failed')
    changed=False
    for src,file in [(cert,'cert.pem'),(key,'key.pem')]:
        path=BASE/file
        if not path.exists() or src.read_bytes()!=path.read_bytes():
            save(path,src.read_bytes())
            changed=True
    return changed

def dirs():
    return ['--config-dir',ACME,'--work-dir',BASE/'acme-work','--logs-dir',BASE/'acme-logs']

def certificate(c):
    print('1: Automatic Let’s Encrypt (port 80 must be free and reachable)')
    print('2: Existing trusted full chain + unencrypted private key')
    mode=ask('Certificate method','1' if c.get('auto',True) else '2')
    if mode=='2':
        old=c.get('certfiles',[]) if not c.get('auto') else []
        files=[ask(label,old[i] if old else '') for i,label in enumerate(['Fullchain PEM path','Private key PEM path'])]
        if not all(Path(f).is_absolute() and Path(f).is_file() for f in files):raise ValueError('Missing PEM files')
        c.update(auto=False,certfiles=files)
    elif mode=='1':
        if not CERTBOT.exists():
            run('apt-get','update')
            run('apt-get','install','-y','python3-venv','ca-certificates')
            run('python3','-m','venv',APP/'certbot')
            run(APP/'certbot/bin/python','-m','pip','install','certbot>=5.4,<7')
        email=ask('Email for Let’s Encrypt',c.get('email',''))
        name='lev-'+c['host']
        ident=['--ip-address',c['host'],'--preferred-profile','shortlived'] if c['host'][-1].isdigit() else ['-d',c['host']]
        run(CERTBOT,'certonly','--standalone','--email',email,'--cert-name',name,'--keep-until-expiring',*dirs(),*ident)
        c.update(auto=True,email=email,certfiles=[str(ACME/'live'/name/file) for file in ('fullchain.pem','privkey.pem')])
    else:raise ValueError('Select 1 or 2')
    apply_cert(c)

def main():
    os.umask(0o077)
    c=json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
    if sys.argv[1:]==['renew']:
        if c.get('auto'):run(CERTBOT,'renew','--quiet','--cert-name','lev-'+c['host'],*dirs())
        if apply_cert(c):run('systemctl','try-restart','lev-alerts.service')
        return
    for path in [BASE,APP]:path.mkdir(parents=True,exist_ok=True)
    APP.chmod(0o755)
    BASE.chmod(0o700)
    current=c.get('port')
    c['host']=access.host(ask('Public domain or IPv4',c.get('host','')))
    c['port']=access.port(ask('HTTPS panel port',str(current or 9443)))
    if current!=c['port'] and not (not current and CONFIG.exists() and c['port']==8787):
        with socket.socket() as s:s.bind(('0.0.0.0',c['port']))
    name=ask('Admin username',c.get('user',''))
    pw=getpass.getpass('Admin password (12+ chars, blank keeps existing hash): ')
    if pw or not c.get('digest') or name!=c.get('user'):
        if pw!=getpass.getpass('Repeat password: '):raise ValueError('Passwords do not match')
        access.configure(c,name,pw)
    if current and ask('Rotate random path? y/N','n').lower()=='y':
        c['path']='/'+secrets.token_urlsafe(24)+'/'
    if not c.get('token'):
        temp=BASE/'pairing.json'
        try:
            bot.setup(temp)
            c.update(json.loads(temp.read_text()))
        finally:temp.unlink(missing_ok=True)
    c.setdefault('hook',secrets.token_urlsafe(32))
    certificate(c)
    for file in ['access.py','setup_server.py','bot.py','lev.py','panel.py','panel.html']:
        save(APP/file,Path(file).read_bytes(),0o644)
    save(CONFIG,json.dumps(c,indent=2).encode())
    for name in ['lev-alerts.service','lev-cert.service','lev-cert.timer']:
        save(UNIT/name,Path(name).read_bytes(),0o644)
    run('systemctl','daemon-reload')
    run('systemctl','enable','--now','lev-cert.timer')
    run('systemctl','enable','lev-alerts.service')
    run('systemctl','restart','lev-alerts.service')
    import http.client
    for _ in range(20):
        try:
            with socket.create_connection(('127.0.0.1',c['port']),timeout=3) as sock:
                with ssl.create_default_context().wrap_socket(sock,server_hostname=c['host']) as con:
                    con.sendall(f"GET {c['path']} HTTP/1.0\r\nHost: {c['host']}\r\n\r\n".encode())
                    response=http.client.HTTPResponse(con)
                    response.begin()
                    if response.status==200 and b'autocomplete="current-password"' in response.read():break
        except OSError:pass
        time.sleep(1)
    else:raise RuntimeError('Panel check failed. Run sudo journalctl -u lev-alerts -n 50')
    print(f"Panel: https://{c['host']}:{c['port']}{c['path']}\nAllow TCP {c['port']} in your firewall and provider rules.")
if __name__=='__main__':main()
