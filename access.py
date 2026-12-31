"""HTTPS listener and panel access. Telegram webhook stays on a separate socket."""
import hashlib, secrets, ssl, time, threading, os, re, ipaddress
from pathlib import Path
from http.server import ThreadingHTTPServer
from http.cookies import SimpleCookie
from collections import OrderedDict

def host(value):
    v=value.strip().lower()
    try:
        ip=ipaddress.ip_address(v)
    except ValueError:
        if len(v)>253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',v):
            raise ValueError('Enter a DNS name without scheme or path')
        return v
    if ip.version!=4 or not ip.is_global or ip.is_multicast:
        raise ValueError('Use a public IPv4 address')
    return str(ip)

def port(value):
    p=int(value)
    if not 1<=p<=65535 or p in (80,8788):raise ValueError('Invalid or reserved port')
    return p

def digest(password,salt):
    return hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=32768,r=8,p=1,maxmem=67108864).hex()

def configure(c,name,password,rotate=False):
    if not re.fullmatch('[a-zA-Z0-9_.-]{3,48}',name):raise ValueError('Username: 3-48 letters, digits, dot, dash or underscore')
    if not 12<=len(password)<=256:raise ValueError('Password: 12-256 characters')
    salt=secrets.token_hex(16)
    c.update(user=name,salt=salt,digest=digest(password,salt))
    c.pop('password',None)
    if rotate or not c.get('path'):c['path']='/'+secrets.token_urlsafe(24)+'/'

def tls(folder):
    ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version=ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(Path(folder)/'cert.pem'),str(Path(folder)/'key.pem'))
    return ctx

class Server(ThreadingHTTPServer):
    def __init__(self,addr,handler,context=None):
        self.context=context
        self.slots=threading.BoundedSemaphore(24)
        self.guard=threading.Lock()
        self.sessions=OrderedDict()
        self.failures=OrderedDict()
        super().__init__(addr,handler)

    def process_request(self,request,addr):
        if not self.slots.acquire(False):
            self.shutdown_request(request)
            return
        try:super().process_request(request,addr)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self,request,addr):
        try:
            request.settimeout(8)
            if self.context:
                with self.context.wrap_socket(request,server_side=True) as wrapped:
                    self.finish_request(wrapped,addr)
            else:super().process_request_thread(request,addr)
        except (OSError,ValueError):pass
        finally:self.slots.release()

    def login(self,ip,user,password):
        now=time.monotonic()
        with self.guard:
            attempts=[t for t in self.failures.get(ip,[]) if now-t<300]
            if len(attempts)>=6:return 429,None
            self.failures[ip]=attempts+[now]
            if len(self.failures)>4096:self.failures.popitem(last=False)
        c=self.cfg
        ok=secrets.compare_digest(digest(password,c['salt']),c['digest'])
        if not ok or not secrets.compare_digest(user.encode(),c['user'].encode()):return 401,None
        token=secrets.token_urlsafe(32)
        with self.guard:
            self.failures.pop(ip,None)
            if len(self.sessions)>=64:self.sessions.popitem(last=False)
            self.sessions[token]=now+3600
        return 303,token

    def session(self,header,remove=False):
        try:token=SimpleCookie(header)['__Host-lev'].value
        except Exception:return False
        with self.guard:
            if self.sessions.get(token,0)<=time.monotonic():return False
            if remove:self.sessions.pop(token,None)
            return True
