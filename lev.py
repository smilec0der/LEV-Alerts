"""LEV 1.0 — alerts only. Python 3.10+, no third-party packages."""
import os, json, time, sqlite3, math, sys, secrets, getpass, re
from datetime import datetime, timezone, timedelta
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from pathlib import Path

TZ = timezone(timedelta(hours=3))
API = 'https://api.toobit.com/quote/v1/klines'
GLOBAL = 'https://api.coingecko.com/api/v3/global'
CAL = 'https://nfs.faireconomy.media/ff_calendar_thisweek.json'
def stamp(t):
    return datetime.fromtimestamp(t,TZ).strftime('%Y-%m-%d %H:%M')+' UTC+3'

def fetch(url, body=None, headers=None):
    req=Request(url, None if body is None else json.dumps(body).encode(),
        {'User-Agent':'LEV-Alerts/1.0','Content-Type':'application/json',**(headers or {})})
    with urlopen(req,timeout=9) as f:
        return json.loads(f.read(4000000))

def tg(cfg,method,**params):
    r=fetch('https://api.telegram.org/bot'+cfg['token']+'/'+method,params)
    if not r.get('ok'): raise ValueError('telegram')
    return r['result']

def send(c,msg):
    tg(c,'sendMessage',chat_id=c['chat'],text=msg,protect_content=True)

def bars(sym,end,count=110):
    last=end//300*300
    start=last-(count-1)*300
    q=urlencode(dict(symbol=sym+'-SWAP-USDT',interval='5m',startTime=start*1000,
                     endTime=end*1000,limit=count))
    raw=fetch(API+'?'+q)
    if not isinstance(raw,list): raise ValueError('market')
    result={}
    for row in raw:
        t=int(row[0])//1000
        o,h,l,c=map(float,row[1:5])
        if not (t%300==0 and math.isfinite(h) and 0<l<=min(o,c)<=max(o,c)<=h):
            raise ValueError('candle')
        if start<=t<=last: result[t]=(t,o,h,l,c)
    a=sorted(result.values())
    if not a or a[-1][0]<last-300 or any(y[0]-x[0]!=300 for x,y in zip(a,a[1:])):
        raise ValueError('gap')
    return a

def hours(rows,t):
    boundary=t//3600*3600
    a=[r for r in rows if boundary-21600<=r[0]<boundary]
    if len(a)!=72 or any(x[0]!=boundary-21600+300*i for i,x in enumerate(a)): return []
    return a

def trend(btc,t):
    x=hours(btc,t)
    if not x:return 0
    closes=[r[4] for r in x[11::12]]
    d=sum(closes[3:])-sum(closes[:3])
    return (d>0)-(d<0)

def signal(rows,btc,dom,end):
    # Each bar is [open time in seconds, open, high, low, close].
    a=[r for r in rows if r[0]+300<=end]
    if any(y[0]-x[0]!=300 for x,y in zip(a,a[1:])):return
    if len(a)<80 or a[-1][0]!=end-300:return
    direction=trend(btc,end)
    if dom not in (-1,1) or direction==0 or direction*dom>=0:return
    long=direction==1
    _,op,hi,lo,entry=a[-1]
    if (entry-op)*direction<=0:return
    for j in range(len(a)-2,len(a)-8,-1):
        t,_,_,_,close=a[j]
        h=hours(a,t)
        if not h:continue
        zones=[(max(x[2] for x in h[k:k+3]),min(x[3] for x in h[k:k+3]))
               for k in range(0,72,3)]
        level=max(z[0] for z in zones) if long else min(z[1] for z in zones)
        if (a[j-1][4]-level)*direction>0 or (close-level)*direction<=0:continue
        pull=a[j+1:]
        if any((b[4]-level)*direction<=0 for b in pull):return
        if not lo<=level<=hi:return
        # Only first valid directional retest.
        if any(l<=level<=hh and (c-o)*direction>0 for _,o,hh,l,c in pull[:-1]):return
        sl=min(b[3] for b in pull)*0.999 if long else max(b[2] for b in pull)*1.001
        tp=entry+1.1*(entry-sl)
        if tp<=0:return
        return dict(side='LONG' if long else 'SHORT',entry=entry,sl=sl,tp=tp,
                    level=level,opened=end,breakout=t,checked=end)

def check_exit(p,rows):
    for t,o,h,l,c in rows:
        if t<p['opened']:continue
        long=p['side']=='LONG'
        stop=l<=p['sl'] if long else h>=p['sl']
        target=h>=p['tp'] if long else l<=p['tp']
        if stop or target:
            return t,('هر دو سطح لمس شد، ترتیب نامعلوم' if stop and target else
                      '🔴 برخورد به استاپ' if stop else '🟢 برخورد به تارگت')

def levels(p):
    return (f"{p['sym']}USDT  |  {p['side']}\nEntry  {p['entry']:.10g}\n"
            f"TP  {p['tp']:.10g}\nSL  {p['sl']:.10g}\n"
            f"فاصله استاپ {abs(p['sl']/p['entry']-1)*100:.3f}٪\n"
            f"زمان سیگنال {stamp(p['opened'])}")

def calendar(now):
    rows=fetch(CAL)
    dates=[(int(datetime.fromisoformat(x['date'].replace('Z','+00:00')).timestamp()),x['impact']) for x in rows]
    if not dates or min(t for t,_ in dates)>now+86400 or max(t for t,_ in dates)<now+1800:
        raise ValueError('calendar coverage')
    if not any(k=='High' for _,k in dates):raise ValueError('news format')
    return [t for t,k in dates if k=='High'],max(t for t,_ in dates)

def dominance(cfg,now):
    key=cfg.get('cg','')
    r=fetch(GLOBAL,headers={'x-cg-demo-api-key':key} if key else {})['data']
    t=int(r['updated_at'])
    val=float(r['market_cap_percentage']['usdt'])
    if not (0<val<100 and -90<=now-t<=1200):raise ValueError('stale dominance')
    return t,val

def initdb(path):
    con=sqlite3.connect(path,timeout=15)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS members(uid INTEGER PRIMARY KEY,name TEXT DEFAULT '',username TEXT DEFAULT '',enabled INTEGER DEFAULT 0,admin INTEGER DEFAULT 0,seen INTEGER DEFAULT 0,stopped INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS delivery(id INTEGER PRIMARY KEY,uid INTEGER,txt TEXT,expires INTEGER,kind TEXT,due INTEGER DEFAULT 0,tries INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS updates(uid INTEGER PRIMARY KEY,ts INTEGER);
    CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY,v TEXT);
    CREATE TABLE IF NOT EXISTS dom(t INTEGER PRIMARY KEY,v REAL);
    CREATE TABLE IF NOT EXISTS outbox(id INTEGER PRIMARY KEY AUTOINCREMENT,txt TEXT,expires INTEGER);
    CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,kind TEXT,t INTEGER,payload TEXT);
    """)
    return con

def put(db,k,v):
    db.execute('REPLACE INTO kv VALUES(?,?)',(k,json.dumps(v)))
def get(db,k,default=None):
    row=db.execute('SELECT v FROM kv WHERE k=?',(k,)).fetchone()
    return json.loads(row[0]) if row else default

def queue(db,msg,expiry=0):
    db.execute('INSERT INTO outbox(txt,expires) VALUES(?,?)',(msg,expiry))

def flush(db,c,now):
    for i,msg,expiry in db.execute('SELECT id,txt,expires FROM outbox ORDER BY id').fetchall():
        if expiry and now>expiry:
            p=get(db,'pos')
            if p and p['opened']+90==expiry:
                send(c,'⚠️ پیام ورود منقضی شده، ورود جدید نکنید. پیگیری فرضی ادامه دارد.\n'+levels(p))
        else:send(c,msg)
        with db:db.execute('DELETE FROM outbox WHERE id=?',(i,))

def bias(db,now):
    last=db.execute('SELECT t,v FROM dom ORDER BY t DESC LIMIT 1').fetchone()
    if not last or not -90<=now-last[0]<=1200:return None
    prev=db.execute('SELECT v FROM dom WHERE t BETWEEN ? AND ? ORDER BY abs(t-?) LIMIT 1',
        (last[0]-15300,last[0]-13500,last[0]-14400)).fetchone()
    if not prev:return None
    return (last[1]>prev[0])-(last[1]<prev[0])

def transition(db,p,now,result=None):
    if result:
        t,reason=result
        msg=f'خروج فرضی | {reason}\nکندل {stamp(t)}\n'+levels(p)
        put(db,'pos',None)
        put(db,'block',max(now//300*300,t+300))
        kind='exit'
        expiry=0
    else:
        msg='📍 سیگنال آزمایشی Toobit | بدون سفارش\n'+levels(p)+'\nسطح شکست '+format(p['level'],'.10g')+'\nقیمت مرجع، بسته‌شدن کندل ۵ دقیقه‌ای'
        put(db,'pos',p)
        kind='entry'
        expiry=p['opened']+90
    db.execute('INSERT INTO events(kind,t,payload) VALUES(?,?,?)',(kind,now,json.dumps([p,result])))
    db.execute("INSERT INTO delivery(uid,txt,expires,kind) SELECT uid,?,?, 'signal' FROM members WHERE enabled=1 AND stopped=0 AND seen>0",(msg,expiry))

def monitor(db,p,now):
    age=(now-p['checked'])//300
    if age>=995:
        # Replay missed candles in order instead of silently skipping a long downtime.
        end=p['checked']+989*300+299
        a=bars(p['sym'],end,990)
    else:
        end=now
        a=bars(p['sym'],end,max(4,age+3))
    if a[0][0]>p['checked'] or a[-1][0]<end//300*300:raise ValueError('exit feed gap')
    hit=check_exit(p,a)
    with db:
        if hit:transition(db,p,now,hit)
        else:
            p['checked']=a[-1][0]
            put(db,'pos',p)
    return 'پیگیری خروج' if not hit else 'خروج ثبت شد'

def cg_error(exc):
    code=getattr(exc,'code',None)
    if isinstance(code,int):
        return {401:'کلید ارسال نشده یا نامعتبر است (401)',403:'دسترسی رد شد (403)',
                429:'محدودیت درخواست (429)'}.get(code,f'خطای HTTP {code}')
    if isinstance(getattr(exc,'reason',exc),TimeoutError):return 'پایان مهلت اتصال'
    if isinstance(exc,OSError):return 'اتصال شبکه برقرار نشد'
    if str(exc)=='stale dominance':return 'زمان یا مقدار داده معتبر نیست'
    return 'پاسخ قابل استفاده نیست'

def cg_status(db,now):
    # Read the last scheduled check. Dashboard polling must never spend API credits.
    check=get(db,'cgCheck',{})
    if not check:return {'state':'pending','text':'CoinGecko | منتظر اولین بررسی خودکار'}
    at=check['at']
    success=check.get('success')
    error=check.get('error')
    if not 0<=now-at<=420:
        state,label='pending','وضعیت به‌روز نیست'
    elif error:
        state,label='error',error
    elif not -90<=now-check['sample']<=1200:
        state,label='error','داده قدیمی است'
    else:
        state,label='ok','اتصال موفق'
    key='Demo' if check['key'] else 'بدون کلید'
    last=stamp(success) if success else 'هنوز دریافت نشده'
    text=f'CoinGecko ({key}) | {label}\nآخرین بررسی {stamp(at)}\nآخرین دریافت موفق {last}'
    if error and state=='pending':text+='\nآخرین خطا '+error
    return {'state':state,'text':text}

def refresh(db,c,now):
    for k,delay,func in [('global',300,lambda:dominance(c,now)),('news',1800,lambda:calendar(now))]:
        if get(db,k+'Next',0)>now:continue
        if k=='global':
            check=dict(at=now,key=bool(c.get('cg')),success=get(db,'cgCheck',{}).get('success'))
        try:
            x=func()
            with db:
                if k=='global':
                    db.execute('REPLACE INTO dom VALUES(?,?)',x)
                    db.execute('DELETE FROM dom WHERE t<?',(now-86400,))
                    put(db,'cgCheck',dict(check,success=now,sample=x[0]))
                else:put(db,'news',[now,x[0],x[1]])
                put(db,k+'Next',now+delay)
        except Exception as e:
            print(k,type(e).__name__,flush=True)
            with db:
                if k=='global':put(db,'cgCheck',dict(check,error=cg_error(e)))
                put(db,k+'Next',now+(600 if k=='news' else 300))

def scan(db,c,now,progress=None):
    end=now//300*300
    if get(db,'block',0)>=end or get(db,'scan',0)==end:return get(db,'status','انتظار')
    news=get(db,'news')
    if not news or now-news[0]>3600 or (len(news)>2 and now+1800>news[2]):return '⛔ تقویم خبری در دسترس نیست'
    if any(abs(t-end)<=1800 or abs(t-now)<=1800 for t in news[1]):return 'توقف خبری ±۳۰ دقیقه'
    d=bias(db,now)
    if d is None:return 'انتظار داده چهار ساعته دامیننس'
    if not d:return 'دامیننس خنثی'
    if now-end>75:
        if get(db,'scan',0)!=end and get(db,'lastFailure',0)==end:return '⛔ داده ناقص در آخرین اسکن'
        return 'انتظار کندل بسته بعدی'
    if now-end<5:return 'انتظار کندل بسته بعدی'
    if progress:progress('بررسی روند بیت‌کوین')
    btc=bars('BTC',now)
    if btc[-1][0]<end-300 or not hours(btc,end):raise ValueError('BTC')
    failures=[]
    for index,sym in enumerate(c['symbols'],1):
        if time.time()>end+85:return 'زمان سیگنال گذشته'
        if progress:progress(f"بررسی {sym}  ·  نماد {index} از {len(c['symbols'])}")
        try:
            if sym!='BTC':time.sleep(.26)
            rows=btc if sym=='BTC' else bars(sym,now)
            if rows[-1][0]<end or len(rows)<90:raise ValueError('missing bar')
        except Exception:
            failures.append(sym)
            continue
        p=signal(rows,btc,d,end)
        if not p:continue
        p['sym']=sym
        if check_exit(p,rows) or time.time()>end+85:continue
        # Recheck controls after network calls, before any alert is queued.
        if get(db,'paused'):return 'توقف به درخواست کاربر'
        if any(abs(t-time.time())<=1800 for t in news[1]):return 'توقف خبری ±۳۰ دقیقه'
        with db:
            transition(db,p,now)
            put(db,'scan',end)
        return 'پیگیری خروج'
    if failures:
        with db:put(db,'lastFailure',end)
        raise ValueError('symbols '+','.join(failures))
    with db:put(db,'scan',end)
    return 'بدون موقعیت معتبر | '+stamp(end)
