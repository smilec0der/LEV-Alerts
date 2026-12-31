import base64, html, json, re, secrets, threading, time
from urllib.parse import parse_qs, urlsplit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import closing
from pathlib import Path
import lev as L

esc=html.escape
DB='lev.sqlite'
CSRF=secrets.token_urlsafe(32)

def change(db,c,p):
    action=p['action']
    if action=='webhook':
        url=p['url'].strip()
        if url:
            if not re.fullmatch(r'https://[a-zA-Z0-9.-]+(?::(?:443|8443))?/telegram',url):raise ValueError()
            L.tg(c,'setWebhook',url=url,secret_token=c['hook'],allowed_updates=['message'],max_connections=1)
        else:L.tg(c,'deleteWebhook',drop_pending_updates=False)
        with db:
            L.put(db,'webhook',url)
            if not url:L.put(db,'offset',0)
        return
    if action=='pause':
        with db:L.put(db,'paused',p['value']=='1')
        return
    if not re.fullmatch('[1-9][0-9]{0,15}',p['uid']):raise ValueError()
    uid=int(p['uid'])
    with db:
        if action=='add':
            db.execute('INSERT OR IGNORE INTO members(uid) VALUES(?)',(uid,))
            db.execute('UPDATE members SET admin=1 WHERE uid=?',(uid,))
        elif action=='remove' and uid!=c['chat']:
            db.execute('UPDATE members SET admin=0 WHERE uid=?',(uid,))
            db.execute("DELETE FROM delivery WHERE uid=? AND kind='admin'",(uid,))
        elif action in ('on','off'):
            if action=='on':
                if not db.execute('UPDATE members SET enabled=1 WHERE uid=? AND seen>0 AND stopped=0',(uid,)).rowcount:raise ValueError()
            else:
                db.execute('UPDATE members SET enabled=0 WHERE uid=?',(uid,))
                db.execute("DELETE FROM delivery WHERE uid=? AND kind='signal'",(uid,))
        else:raise ValueError()

def render(db,c,q='',ok=False):
    def form(action,label,uid=0,fields='',style=''):
        return f"""<form method="post" action="/manage"><input type="hidden" name="csrf" value="{CSRF}">
        <input type="hidden" name="action" value="{action}"><input type="hidden" name="uid" value="{uid}">
        {fields}<button class="{style}">{label}</button></form>"""
    users=db.execute('SELECT uid,name,username,enabled,admin,seen,stopped FROM members ORDER BY admin DESC,seen DESC').fetchall()
    items=[]
    for uid,name,user,active,admin,seen,stopped in users:
        if q.casefold() not in f'{uid} {name} @{user}'.casefold():continue
        role='مالک' if uid==c['chat'] else ('مدیر' if admin else 'عضو')
        access='متوقف توسط عضو' if stopped else ('منتظر /start' if not seen else
            (form('off','قطع ارسال',uid,style='red') if active else form('on','فعال‌سازی',uid)))
        rm=form('remove','حذف نقش',uid,style='plain') if admin and uid!=c['chat'] else ''
        items.append(f"""<tr><td><strong>{esc(name or 'بدون نام')}</strong><br><bdi>{esc('@'+user if user else '—')}</bdi></td>
        <td>{uid}</td><td>{role} {rm}</td><td>{'🟢 فعال' if active else 'غیرفعال'}</td><td>{access}</td></tr>""")
    pos=L.get(db,'pos')
    paused=L.get(db,'paused',False)
    url=L.get(db,'webhook','')
    n=sum(bool(row[5]) for row in users)
    toggle=form('pause','ادامه اسکن' if paused else 'توقف ورود',fields=f'<input type="hidden" name="value" value="{int(not paused)}">',style='plain')
    page=Path(__file__).with_name('panel.html').read_text(encoding='utf8')
    return page.replace('%%BODY%%',f"""
    <header><div><small dir=ltr>LEV / ALERTS &nbsp; • &nbsp; 2.0</small><h1>مدیریت ربات</h1></div>{toggle}</header>
    {'<aside>تغییرات ذخیره شد.</aside>' if ok else ''}
    <section class="metrics"><article>اعضا<b>{n}</b></article><article>دریافت‌کننده فعال<b>{sum(x[3] for x in users)}</b></article><article>مدیرها<b>{sum(x[4] for x in users)}</b></article></section>
    <aside>وضعیت اسکن &nbsp; {esc('متوقف' if paused else L.get(db,'status','شروع'))}
    <br>{'معامله فرضی باز نیست' if not pos else '<pre dir=ltr>'+esc(L.levels(pos))+'</pre>'}</aside>
    <section><h2>اعضا و دسترسی‌ها</h2>
    <form action="/"><input name="q" value="{esc(q)}" placeholder="نام، نام کاربری یا شناسه"><button>جستجو</button><a href="/">همه</a></form>
    <p>عضو جدید پس از /start به تایید نیاز دارد. قطع ارسال، هشدار خروج را هم قطع می‌کند.</p>
    <div class="scroll"><table><thead><tr><th>عضو</th><th>شناسه تلگرام</th><th>نقش</th><th>سیگنال</th><th>دسترسی</th></tr></thead>
    <tbody>{''.join(items) or '<tr><td colspan="5">عضوی پیدا نشد</td></tr>'}</tbody></table></div></section>
    <section><h2>افزودن مدیر تلگرام</h2><p>مدیر می‌تواند اسکن را متوقف کند یا از سر بگیرد. دریافت سیگنال را جداگانه فعال کنید.</p>
    {form('add','افزودن مدیر',fields='<input name="uidNew" dir="ltr" inputmode="numeric" required placeholder="Telegram ID">')}</section>
    <section><h2>وبهوک تلگرام</h2><p>حالت فعلی &nbsp; {'Webhook' if url else 'Polling'} • فقط نشانی HTTPS سرور خودتان. برای بازگشت به Polling کادر را خالی و ذخیره کنید.</p>
    {form('webhook','ذخیره اتصال',fields='<input type="url" name="url" dir="ltr" placeholder="https://bot.example.com/telegram" value="'+esc(url)+'">')}
    </section><footer dir="ltr">LEV Alerts · Paper only · {L.stamp(int(time.time()))}</footer>""")

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def setup(self):
        super().setup()
        self.connection.settimeout(8)
    def reply(self,n,txt='',headers=None):
        data=txt.encode()
        self.send_response(n)
        self.send_header('Content-Type','text/html; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        for k,v in (headers or {}).items():self.send_header(k,v)
        self.end_headers()
        self.wfile.write(data)
    def body(self,limit):
        size=int(self.headers.get('Content-Length',0))
        if not 0<size<=limit:raise ValueError()
        return self.rfile.read(size).decode()
    def auth(self):
        expected='Basic '+base64.b64encode(('admin:'+self.server.cfg['password']).encode()).decode()
        if not secrets.compare_digest(self.headers.get('Authorization','').encode(),expected.encode()):
            self.reply(401,'Login required',{'WWW-Authenticate':'Basic realm="LEV"'})
            return False
        return True
    def do_GET(self):
        if self.server.hook or urlsplit(self.path).path!='/':return self.reply(404)
        if self.auth():
            p=parse_qs(urlsplit(self.path).query)
            with closing(L.initdb(DB)) as db:self.reply(200,render(db,self.server.cfg,p.get('q',[''])[0],'saved' in p))
    def do_POST(self):
        c=self.server.cfg
        if self.server.hook:
            if self.path!='/telegram':return self.reply(404)
            if not secrets.compare_digest(self.headers.get('X-Telegram-Bot-Api-Secret-Token','').encode(),c['hook'].encode()):return self.reply(403)
            try:
                with closing(L.initdb(DB)) as db:self.server.receive(db,c,json.loads(self.body(1048576)))
            except Exception:return self.reply(503)
            return self.reply(200,'ok')
        if self.path!='/manage':return self.reply(404)
        if not self.auth():return
        try:
            p={k:v[0] for k,v in parse_qs(self.body(4096),keep_blank_values=True).items()}
            if not secrets.compare_digest(p.get('csrf',''),CSRF):return self.reply(403)
            if p['action']=='add':p['uid']=p['uidNew'].strip()
            with closing(L.initdb(DB)) as db:change(db,c,p)
        except Exception:return self.reply(400,'درخواست انجام نشد. شناسه، آدرس وبهوک و اتصال تلگرام را بررسی کنید. <a href="/">بازگشت</a>')
        self.reply(303,headers={'Location':'/?saved=1'})

def start(db,c,receive):
    for hook,port in [(False,8787),(True,8788)]:
        s=ThreadingHTTPServer(('127.0.0.1',port),Handler)
        s.hook,s.cfg,s.receive=hook,c,receive
        threading.Thread(target=s.serve_forever,daemon=True).start()
