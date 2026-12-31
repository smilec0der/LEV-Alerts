import access, os, html, json, re, secrets, threading, time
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

# The worker and HTTPS server share one process. A restart clears old activity.
activity = (0, False, '')

def scanning(detail):
    global activity
    activity = (time.time(), True, detail)

def completed(status):
    global activity
    activity = (time.time(), False, status)

def live(db):
    tick, busy, detail = activity
    now = time.time()
    pos = L.get(db,'pos')
    paused = L.get(db,'paused',False)
    def result(mode,title,note):
        return dict(mode=mode,title=title,note=note,paused=paused,cg=L.cg_status(db,now),
                    position=L.levels(pos) if pos else '',
                    clock=L.datetime.fromtimestamp(tick,L.TZ).strftime('%H:%M:%S UTC+3') if tick else '—')
    if not tick:
        return result('wait','در حال راه‌اندازی اسکنر','منتظر اولین گزارش ربات')
    if not 0 <= now-tick <= 60:
        return result('error','وضعیت اسکنر به‌روز نیست','بیش از یک دقیقه از آخرین گزارش گذشته است. سرویس را بررسی کنید.')
    if detail.startswith('⛔'):
        return result('error','اختلال در پیگیری خروج' if pos else 'اسکن بازار کامل نشد',detail)
    if pos:
        return result('open','در حال پیگیری خروج از موقعیت فرضی','ورودهای جدید متوقف‌اند' if paused else 'تا بسته شدن این موقعیت، ورود جدید بررسی نمی‌شود.')
    if paused:
        return result('wait','جستجوی موقعیت متوقف شده','برای شروع دوباره، ادامه اسکن را بزنید.')
    if busy:
        return result('search','در حال جستجوی موقعیت مناسب',detail)
    if detail.startswith('توقف خبری'):
        return result('wait','توقف موقت به دلیل خبر مهم',detail)
    if detail.startswith('انتظار داده'):
        return result('wait','در حال جمع‌آوری داده‌های بازار',detail)
    if detail=='دامیننس خنثی':
        return result('wait','منتظر تغییر دامیننس تتر','فعلا جهت مناسب برای ورود مشخص نیست.')
    if detail.startswith('بدون موقعیت معتبر') or detail=='انتظار کندل بسته بعدی':
        note = 'در بررسی قبلی موقعیتی پیدا نشد. ' if detail.startswith('بدون') else ''
        return result('ready','اسکنر فعال است · منتظر کندل بعدی',note+'بررسی بعدی پس از بسته شدن کندل پنج‌دقیقه‌ای')
    if detail in ('خروج ثبت شد','زمان سیگنال گذشته','پیگیری خروج'):
        return result('wait','منتظر فرصت بعدی',detail if detail!='پیگیری خروج' else 'موقعیت بسته شد')
    return result('wait','در انتظار بررسی بازار',detail)

LIVE_JS = """
const card=document.getElementById('live');
const label=document.getElementById('scanTitle');
const note=document.getElementById('scanNote');
const clock=document.getElementById('scanTime');
const cg=document.getElementById('cgHealth');
const levels=document.getElementById('scanLevels');
const toggle=document.querySelector('header form input[name=value]');
async function refresh(){
  const abort=new AbortController();
  const timer=setTimeout(()=>abort.abort(),6000);
  try {
    const res=await fetch('activity',{cache:'no-store',signal:abort.signal});
    if(res.status===401){location.replace('./');return;}
    if(!res.ok)throw Error();
    const data=await res.json();
    card.dataset.mode=data.mode;
    label.textContent=data.title;
    note.textContent=data.note;
    clock.textContent=data.clock;
    cg.dataset.state=data.cg.state;
    cg.textContent=data.cg.text;
    levels.textContent=data.position;
    levels.hidden=!data.position;
    if(toggle){
      toggle.value=data.paused?'0':'1';
      toggle.form.querySelector('button').textContent=data.paused?'ادامه اسکن':'توقف ورود';
    }
  }catch(e){
    card.dataset.mode='error';
    label.textContent='ارتباط با پنل قطع شده';
    note.textContent='آخرین وضعیت قابل تایید نیست. اتصال دوباره بررسی می‌شود.';
    levels.hidden=true;
    cg.dataset.state='pending';
    cg.textContent='CoinGecko | وضعیت اتصال نامشخص است';
  }finally{
    clearTimeout(timer);
    setTimeout(refresh,3000);
  }
}
refresh();
"""


def render(db,c,q='',ok=False):
    def form(action,label,uid=0,fields='',style=''):
        return f"""<form method="post" action="{c['path']}manage"><input type="hidden" name="csrf" value="{CSRF}">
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
    info=live(db)
    paused=L.get(db,'paused',False)
    url=L.get(db,'webhook','')
    n=sum(bool(row[5]) for row in users)
    toggle=form('pause','ادامه اسکن' if paused else 'توقف ورود',fields=f'<input type="hidden" name="value" value="{int(not paused)}">',style='plain')
    page=Path(__file__).with_name('panel.html').read_text(encoding='utf8')
    root=c.get("path","/")
    return page.replace('%%BODY%%',f"""
    <header><div><small dir=ltr>LEV / ALERTS &nbsp; • &nbsp; 3.0</small><h1>مدیریت ربات</h1></div>{toggle}<form action="{root}logout" method="post"><input type="hidden" name="csrf" value="{CSRF}"><button class="red">خروج</button></form></header>
    {'<aside>تغییرات ذخیره شد.</aside>' if ok else ''}
    <aside id="live" data-mode="{info['mode']}">
      <div class="pulseRow"><span class="dot" aria-hidden="true"></span><strong id="scanTitle" role="status">{esc(info['title'])}</strong></div>
      <div id="scanNote">{esc(info['note'])}</div>
      <pre dir="ltr" id="scanLevels" {'' if info['position'] else 'hidden'}>{esc(info['position'])}</pre>
      <div class="scanClock">آخرین گزارش ربات &nbsp; <time id="scanTime" dir="ltr">{info['clock']}</time></div>
      <div id="cgHealth" data-state="{info['cg']['state']}">{esc(info['cg']['text'])}</div>
      <noscript>برای نمایش زنده، جاوااسکریپت را فعال کنید.</noscript>
    </aside><script defer src="{root}activity.js"></script>
    <section class="metrics"><article>اعضا<b>{n}</b></article><article>دریافت‌کننده فعال<b>{sum(x[3] for x in users)}</b></article><article>مدیرها<b>{sum(x[4] for x in users)}</b></article></section>
    <section><h2>اعضا و دسترسی‌ها</h2>
    <form action="{root}"><input name="q" value="{esc(q)}" placeholder="نام، نام کاربری یا شناسه"><button>جستجو</button><a href="{root}">همه</a></form>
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
    def reply(self,n,txt='',headers=None,mime='text/html'):
        data=txt.encode()
        self.send_response(n)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Content-Length',str(len(data)))
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'self'; connect-src 'self'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'")
        for k,v in (headers or {}).items():self.send_header(k,v)
        self.end_headers()
        self.wfile.write(data)
    def body(self,limit):
        size=int(self.headers.get('Content-Length',0))
        if not 0<size<=limit:raise ValueError()
        return self.rfile.read(size).decode()
    def signin(self,n=200):
        root=self.server.cfg['path']
        error={401:'نام کاربری یا رمز اشتباه است.',429:'تلاش زیاد. پنج دقیقه صبر کنید.'}.get(n,'')
        form=f"""<section style="max-width:420px;margin:10vh auto;padding:30px">
        <small dir="ltr">LEV / ALERTS</small><h1>ورود به پنل مدیریت</h1>
        <form method="post" action="{root}login" style="display:grid">
        <input name="csrf" type="hidden" value="{CSRF}">
        <label for="user">نام کاربری</label><input dir="ltr" id="user" name="user" autocomplete="username" required>
        <label for="pw">رمز عبور</label><input dir="ltr" type="password" id="pw" name="pw" autocomplete="current-password" required>
        <button>ورود</button></form><p>{error}</p></section>"""
        self.reply(n,Path(__file__).with_name('panel.html').read_text(encoding='utf8').replace('%%BODY%%',form))
    def do_GET(self):
        c=self.server.cfg
        if self.server.hook:return self.reply(404)
        route=self.path.partition('?')[0]
        if route==c['path'].rstrip('/'):return self.reply(303,headers={'Location':c['path']})
        if route in (c['path']+'activity',c['path']+'activity.js'):
            if not self.server.session(self.headers.get('Cookie','')):return self.reply(401)
            if route.endswith('.js'):return self.reply(200,LIVE_JS,mime='text/javascript')
            with closing(L.initdb(DB)) as db:
                db.execute('BEGIN')
                return self.reply(200,json.dumps(live(db)),mime='application/json')
        if route!=c['path']:return self.reply(404)
        if not self.server.session(self.headers.get('Cookie','')):return self.signin()
        p=parse_qs(urlsplit(self.path).query)
        with closing(L.initdb(DB)) as db:self.reply(200,render(db,c,p.get('q',[''])[0],'saved' in p))
    def do_POST(self):
        c=self.server.cfg
        if self.server.hook:
            if self.path!='/telegram':return self.reply(404)
            if not secrets.compare_digest(self.headers.get('X-Telegram-Bot-Api-Secret-Token','').encode(),c['hook'].encode()):return self.reply(403)
            try:
                with closing(L.initdb(DB)) as db:self.server.receive(db,c,json.loads(self.body(1048576)))
            except Exception:return self.reply(503)
            return self.reply(200,'ok')
        root=c['path']
        if self.path not in (root+'login',root+'logout',root+'manage'):return self.reply(404)
        try:
            p={k:v[0] for k,v in parse_qs(self.body(8192),keep_blank_values=True).items()}
            if not secrets.compare_digest(p.get('csrf',''),CSRF):return self.reply(403)
            cookie='; Secure; HttpOnly; SameSite=Strict; Path=/; Max-Age='
            if self.path==root+'login':
                status,token=self.server.login(self.client_address[0],p['user'],p['pw'])
                if not token:return self.signin(status)
                return self.reply(303,headers={'Location':root,'Set-Cookie':'__Host-lev='+token+cookie+'3600'})
            logout=self.path==root+'logout'
            if not self.server.session(self.headers.get('Cookie',''),logout):return self.reply(403)
            if logout:return self.reply(303,headers={'Location':root,'Set-Cookie':'__Host-lev='+cookie+'0'})
            if p['action']=='add':p['uid']=p['uidNew'].strip()
            with closing(L.initdb(DB)) as db:change(db,c,p)
        except Exception:return self.reply(400,'درخواست انجام نشد. به صفحه قبل برگردید و تنظیمات را بررسی کنید.')
        self.reply(303,headers={'Location':root+'?saved=1'})

def start(db,c,receive):
    ctx=access.tls(os.environ['CREDENTIALS_DIRECTORY'])
    for hook,host,port in [(False,'0.0.0.0',c['port']),(True,'127.0.0.1',8788)]:
        s=access.Server((host,port),Handler,None if hook else ctx)
        s.hook,s.cfg,s.receive=hook,c,receive
        threading.Thread(target=s.serve_forever,daemon=True).start()
