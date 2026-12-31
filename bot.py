import lev as L
from pathlib import Path
import json, os, time, secrets, sys, re, getpass

def pair():
    token=getpass.getpass('BotFather token (hidden): ').strip()
    if not re.fullmatch(r'[0-9]+:[a-zA-Z0-9_-]{20,}',token):raise ValueError('token')
    cfg={'token':token}
    name=L.tg(cfg,'getMe')['username']
    if L.tg(cfg,'getWebhookInfo').get('url'):
        raise RuntimeError('Use a dedicated bot without a webhook')
    code='/start '+secrets.token_hex(8)
    print(f'Open https://t.me/{name} and send this exact message privately:\n{code}',flush=True)
    until=time.time()+240
    offset=-1
    while time.time()<until:
        for u in L.tg(cfg,'getUpdates',offset=offset,timeout=4,allowed_updates=['message']):
            offset=u['update_id']+1
            m=u.get('message',{})
            if m.get('text')==code and m['chat']['type']=='private' and m['chat']['id']==m['from']['id']:
                cfg.update(chat=m['chat']['id'],offset=offset)
                return cfg
    raise TimeoutError('pairing')

def setup(dest):
    c=pair()
    c['symbols']='BTC ETH SOL INJ LINK UNI FIL AVAX XRP DOGE ARB'.split()
    c['cg']=getpass.getpass('CoinGecko Demo API key (hidden, Enter to try keyless): ').strip()
    L.send(c,'✅ اتصال خصوصی برقرار شد. فقط هشدار آزمایشی، بدون معامله خودکار.\n/status  /position  /pause  /resume  /stats')
    dest=Path(dest)
    tmp=dest.with_suffix('.new')
    tmp.write_text(json.dumps(c,indent=2),encoding='utf8')
    tmp.replace(dest)
    print('Telegram paired.')
    doctor(c)

def doctor(c):
    print('Checking market data, Telegram and calendar...')
    status=[]
    for label,fn in [('Telegram',lambda:L.tg(c,'getMe')),
                     ('CoinGecko',lambda:L.dominance(c,int(time.time()))),
                     ('Calendar',lambda:L.calendar(int(time.time())))]+[
                     ('Toobit '+s,lambda s=s:L.bars(s,int(time.time()))) for s in c['symbols']]:
        try:
            result=fn()
            if label.startswith('Toobit') and len(result)<90:raise ValueError('incomplete')
            line=label+' OK'
        except Exception as e:line=f"{label} FAILED {type(e).__name__} {getattr(e,'code','')}"
        print(line,flush=True)
        status.append(line)
        time.sleep(.35)
    L.send(c,'گزارش اتصال | آزمایشی\n'+'\n'.join(status))


def register(db,c):
    with db:
        db.execute("INSERT OR IGNORE INTO members(uid,name,admin,enabled,seen) VALUES(?, 'Owner',1,1,?)",(c['chat'],int(time.time())))
        db.execute("UPDATE members SET admin=1 WHERE uid=?",(c['chat'],))

def receive(db,c,u,poll=False):
    with db:
        db.execute('BEGIN IMMEDIATE')
        now=int(time.time())
        if poll:L.put(db,'offset',u['update_id']+1)
        db.execute('DELETE FROM updates WHERE ts<?',(now-172800,))
        if not db.execute('INSERT OR IGNORE INTO updates VALUES(?,?)',(u['update_id'],now)).rowcount:return
        m=u.get('message',{})
        user=m.get('from',{})
        uid=user.get('id')
        if not uid or user.get('is_bot') or m.get('chat',{}).get('type')!='private' or m['chat']['id']!=uid:return
        cmd=(m.get('text','').strip().lower().split() or [''])[0].split('@')[0]
        if not cmd.startswith('/'):return
        name=' '.join(user.get(k,'') for k in ('first_name','last_name')).strip()
        if cmd=='/start':
            db.execute('INSERT OR IGNORE INTO members(uid) VALUES(?)',(uid,))
            db.execute('UPDATE members SET stopped=0 WHERE uid=?',(uid,))
        db.execute('UPDATE members SET name=?,username=?,seen=? WHERE uid=?',(name,user.get('username',''),now,uid))
        row=db.execute('SELECT enabled,admin,stopped FROM members WHERE uid=?',(uid,)).fetchone()
        if not row:return
        enabled,admin,stopped=row
        pos=L.get(db,'pos')
        kind='reply'
        if cmd=='/stop':
            db.execute('UPDATE members SET enabled=0,stopped=1 WHERE uid=?',(uid,))
            db.execute('DELETE FROM delivery WHERE uid=?',(uid,))
            msg='ارسال سیگنال متوقف شد. برای درخواست دوباره /start بزنید.'
        elif stopped:return
        elif cmd=='/position' and enabled:
            msg=L.levels(pos) if pos else 'معامله فرضی باز نیست.'
            kind='signal'
        elif cmd=='/stats' and (enabled or admin):
            vals=[json.loads(x[0])[1][1] for x in db.execute("SELECT payload FROM events WHERE kind='exit'")]
            msg=f"خروج فرضی {len(vals)}\nتارگت {sum('🟢' in x for x in vals)}\nاستاپ {sum('🔴' in x for x in vals)}\nنامعلوم {sum('هر دو' in x for x in vals)}"
        elif admin and cmd in ('/pause','/resume'):
            L.put(db,'paused',cmd=='/pause')
            msg='توقف ورود، خروج همچنان پیگیری می‌شود.' if cmd=='/pause' else 'ادامه اسکن'
        elif admin and cmd=='/status':
            v=db.execute('SELECT max(t) FROM dom').fetchone()[0]
            msg=L.get(db,'status','شروع')+'\n'+L.stamp(now)+'\nآخرین نمونه تتر '+(L.stamp(v) if v else 'ندارد')
            msg+='\n'+L.cg_status(db,now)['text']+'\n'+' '.join(c['symbols'])
        else:
            msg=f'شناسه شما {uid}\n'+('هشدار آزمایشی فعال است.\n/position /stats /stop' if enabled else 'دریافت سیگنال غیرفعال است. فعال‌سازی با مدیر است.')
            if admin:msg+='\n/status /pause /resume'
        db.execute('INSERT INTO delivery(uid,txt,expires,kind) VALUES(?,?,?,?)',(uid,msg,now+180,kind))

def commands(db,c):
    if L.get(db,'webhook'):return
    for u in L.tg(c,'getUpdates',offset=L.get(db,'offset',c['offset']),timeout=2,allowed_updates=['message']):
        receive(db,c,u,True)

def deliver(db,c):
    now=int(time.time())
    with db:
        for i,msg,expiry in db.execute('SELECT * FROM outbox').fetchall():
            db.execute("INSERT INTO delivery(uid,txt,expires,kind) SELECT uid,?,?, 'admin' FROM members WHERE admin=1 AND stopped=0 AND seen>0",(msg,expiry))
            db.execute('DELETE FROM outbox WHERE id=?',(i,))
        db.execute("DELETE FROM delivery WHERE expires>0 AND expires<?",(now,))
    batch=db.execute("""SELECT d.id,d.uid,d.txt,d.tries FROM delivery d
        WHERE d.due<=? AND NOT EXISTS (SELECT 1 FROM delivery b WHERE b.uid=d.uid AND b.id<d.id)
        ORDER BY d.id LIMIT 40""",(now,)).fetchall()
    for i,uid,msg,n in batch:
        allowed=db.execute("""SELECT 1 FROM delivery d JOIN members m ON d.uid=m.uid WHERE d.id=?
        AND (d.expires=0 OR d.expires>=?) AND (d.kind='reply' OR
        (m.stopped=0 AND ((d.kind='signal' AND m.enabled=1) OR (d.kind='admin' AND m.admin=1))))""",(i,int(time.time()))).fetchone()
        if allowed:
            try:L.send(dict(c,chat=uid),msg)
            except Exception as e:
                code=getattr(e,'code',0)
                with db:
                    if code==403:
                        db.execute('UPDATE members SET enabled=0,stopped=1 WHERE uid=?',(uid,))
                        db.execute('DELETE FROM delivery WHERE uid=?',(uid,))
                    elif code==400:db.execute('DELETE FROM delivery WHERE id=?',(i,))
                    else:
                        delay=min(300,2**min(8,n+2))
                        if code==429:
                            try:delay=int(json.loads(e.read())['parameters']['retry_after'])+1
                            except Exception:delay=40
                        db.execute('UPDATE delivery SET due=?,tries=tries+1 WHERE id=?',(int(time.time())+delay,i))
                if code==429:
                    time.sleep(delay)
                    return
                continue
            time.sleep(.055)
        with db:db.execute('DELETE FROM delivery WHERE id=?',(i,))

def worker(c,fn,delay):
    db=L.initdb('lev.sqlite')
    while True:
        try:fn(db,c)
        except Exception as e:
            print(fn.__name__,type(e).__name__,getattr(e,'code',''),flush=True)
            time.sleep(4)
        time.sleep(delay)

def loop(db,c):
    import panel
    with db:L.queue(db,'🟢 سرویس LEV شروع شد. وضعیت داده را با /status ببینید.')
    while True:
        start=time.time()
        p=L.get(db,'pos')
        try:
            if p:status=L.monitor(db,p,int(time.time()))
            L.refresh(db,c,int(time.time()))
            if not p:
                status='توقف به درخواست کاربر' if L.get(db,'paused') else L.scan(db,c,int(time.time()),progress=panel.scanning)
            if not L.get(db,'pos') and not L.get(db,'paused'):
                if not L.get(db,'news') or time.time()-L.get(db,'news')[0]>3600:status='⛔ تقویم خبری در دسترس نیست'
                if not db.execute('SELECT 1 FROM dom WHERE t>?',(time.time()-1200,)).fetchone():status='⛔ داده دامیننس تتر موجود نیست'
        except Exception as e:
            print('feed',type(e).__name__,getattr(e,'code',''),flush=True)
            status='⛔ اختلال در پیگیری خروج، قیمت را بررسی کنید' if p else '⛔ داده بازار ناقص، اسکن کامل نشد'
        with db:
            old=L.get(db,'status','')
            if status!=old:
                print(status,flush=True)
                L.put(db,'status',status)
                if status.startswith('⛔') and time.time()>L.get(db,'warn',0):
                    L.queue(db,status)
                    L.put(db,'warn',time.time()+900)
                elif old.startswith('⛔') and not status.startswith('⛔'):L.queue(db,'وضعیت جدید | '+status)
        panel.completed(status)
        time.sleep(max(2,12-(time.time()-start)))

if __name__=='__main__':
    os.umask(0o077)
    try:
        if sys.argv[1]=='setup':setup(sys.argv[2])
        elif sys.argv[1]=='doctor':
            doctor(json.loads(Path(sys.argv[2]).read_text()))
        else:
            import fcntl
            lock=open('lev.lock','a')
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            import panel,threading
            c=json.loads(Path(sys.argv[2]).read_text())
            db=L.initdb('lev.sqlite')
            register(db,c)
            panel.start(db,c,receive)
            for fn,delay in [(commands,1),(deliver,.45)]:
                threading.Thread(target=worker,args=(c,fn,delay),daemon=True).start()
            loop(db,c)
    except Exception as e:
        print('Startup failed:',type(e).__name__,getattr(e,'code',''),flush=True)
        sys.exit(1)
