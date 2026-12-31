import unittest, threading, tempfile, http.client, ssl, time, os
from urllib.parse import urlencode
from unittest.mock import patch
import panel, access, bot, lev, setup_server

class Activity(unittest.TestCase):
    def test_cg_usage(self):
        now=int(time.time())
        lev.put(self.db,'newsNext',now+10000)
        self.assertEqual(lev.cg_status(self.db,now)['state'],'pending')
        with patch.object(lev,'fetch',return_value={'data':{'updated_at':now,'market_cap_percentage':{'usdt':6.2}}}) as call:
            for i in range(300):
                lev.refresh(self.db,{'cg':'demo-example'},now+i)
                info=panel.live(self.db)['cg']
                self.assertEqual(info['state'],'ok')
                self.assertNotIn('demo-example',str(info))
            call.assert_called_once_with(lev.GLOBAL,headers={'x-cg-demo-api-key':'demo-example'})
            self.assertEqual(lev.cg_status(self.db,now+421)['state'],'pending')

    def test_cg_recovery(self):
        from urllib.error import HTTPError
        now=int(time.time())
        lev.put(self.db,'newsNext',now+10000)
        with patch('builtins.print'),patch.object(lev,'dominance',side_effect=[(now,5),HTTPError('url',429,'secret',{},None),(now+600,6)]) as call:
            lev.refresh(self.db,{},now)
            lev.refresh(self.db,{},now+300)
            info=lev.cg_status(self.db,now+301)
            self.assertEqual(info['state'],'error')
            self.assertIn('429',info['text'])
            self.assertNotIn('secret',info['text'])
            self.assertEqual(lev.get(self.db,'cgCheck')['success'],now)
            lev.refresh(self.db,{},now+599)
            self.assertEqual(call.call_count,2)
            lev.refresh(self.db,{},now+600)
            self.assertEqual(lev.cg_status(self.db,now+600)['state'],'ok')

    def test_cg_telegram(self):
        now=int(time.time())
        c={'chat':123,'symbols':['BTC']}
        bot.register(self.db,c)
        with self.db:lev.put(self.db,'cgCheck',dict(at=now,key=True,error='HTTP 401'))
        bot.receive(self.db,c,dict(update_id=1,message={'from':{'id':123},'chat':{'type':'private','id':123},'text':'/status'}))
        text=self.db.execute('SELECT txt FROM delivery').fetchone()[0]
        self.assertIn('CoinGecko',text)
        self.assertIn('401',text)

    def test_cg_stale(self):
        now=int(time.time())
        lev.put(self.db,'cgCheck',dict(at=now,key=True,success=now,sample=now-1190))
        self.assertEqual(lev.cg_status(self.db,now+11)['state'],'error')
        self.assertNotIn('secret',lev.cg_error(TimeoutError('secret')))

    def setUp(self):
        self.db=lev.initdb(':memory:')
        self.addCleanup(self.db.close)
        self.enterContext(patch.object(panel,'activity',(0,False,'')))
    def test_stale(self):
        self.assertEqual(panel.live(self.db)['mode'],'wait')
        with patch('time.time',return_value=10):
            panel.scanning('SOL')
        self.assertEqual(panel.live(self.db)['mode'],'error')
    def test_states(self):
        for status,expected in [('بدون موقعیت معتبر | 12:00','ready'),('توقف خبری ±۳۰ دقیقه','wait'),('انتظار داده چهار ساعته دامیننس','wait'),('⛔ خطا','error')]:
            panel.completed(status)
            self.assertEqual(panel.live(self.db)['mode'],expected)
    def test_open_when_paused(self):
        panel.completed('پیگیری خروج')
        lev.put(self.db,'paused',True)
        lev.put(self.db,'pos',{'sym':'BTC'})
        with patch.object(lev,'levels',return_value='BTC'):
            self.assertEqual(panel.live(self.db)['mode'],'open')
    def test_progress(self):
        now=int(time.time())//300*300+10
        lev.put(self.db,'news',[now,[]])
        rows=[[now-10]]*90
        reports=[]
        with patch('time.time',return_value=now),patch.object(lev,'bias',return_value=1),patch.object(lev,'bars',return_value=rows),patch.object(lev,'hours',return_value=True),patch.object(lev,'signal',return_value=None):
            lev.scan(self.db,{'symbols':['BTC']},now,reports.append)
        self.assertIn('BTC',reports[-1])


class SignIn(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c={'chat':123,'hook':'sample'}
        access.configure(cls.c,'owner','test-only-pass-42')
        cls.root=cls.c['path']
        cls.tmp=tempfile.TemporaryDirectory()
        cls.old=panel.DB
        panel.DB=cls.tmp.name+'/test.db'
        db=lev.initdb(panel.DB)
        bot.register(db,cls.c)
        db.close()
        folder=os.environ.get('LEV_TEST_TLS')
        cls.context=ssl.create_default_context(cafile=folder+'/cert.pem') if folder else None
        s=access.Server(('127.0.0.1',0),panel.Handler,access.tls(folder) if folder else None)
        s.cfg,s.hook=cls.c,False
        cls.server=s
        threading.Thread(target=s.serve_forever,daemon=True).start()
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        panel.DB=cls.old
        cls.tmp.cleanup()
    def req(self,path,body=None,cookie=''):
        addr=('localhost',self.server.server_port)
        h=http.client.HTTPSConnection(*addr,context=self.context,timeout=4) if self.context else http.client.HTTPConnection(*addr,timeout=4)
        try:
            h.request('POST' if body is not None else 'GET',path,urlencode(body) if body is not None else None,{'Cookie':cookie})
            r=h.getresponse()
            return r.status,r.read().decode(),dict(r.getheaders())
        finally:h.close()
    def test_hidden(self):
        for path in ['/','/manage','/login','/fake/','/telegram']:
            self.assertEqual(self.req(path)[0],404)
        self.assertEqual(self.req('/manage',{})[0],404)
    def test_login(self):
        self.assertNotIn('password',self.c)
        self.assertIn('current-password',self.req(self.root)[1])
        self.assertEqual(self.req(self.root+'login',dict(user='owner',pw='x',csrf=panel.CSRF))[0],401)
        n,_,h=self.req(self.root+'login',dict(user='owner',pw='test-only-pass-42',csrf=panel.CSRF))
        self.assertEqual(n,303)
        self.assertEqual(h['Location'],self.root)
        self.assertIn('Secure; HttpOnly; SameSite=Strict',h['Set-Cookie'])
        key=h['Set-Cookie'].split(';')[0]
        html=self.req(self.root,cookie=key)[1]
        self.assertIn(self.root+'manage',html)
        self.assertIn(self.root+'activity.js',html)
        self.assertEqual(self.req(self.root+'activity')[0],401)
        self.assertIn('fetch(',self.req(self.root+'activity.js',cookie=key)[1])
        import json
        with patch.object(panel,'activity',(time.time(),True,'BTC')):
            n,data,h=self.req(self.root+'activity',cookie=key)
            self.assertEqual(n,200)
            self.assertEqual(json.loads(data)['mode'],'search')
            self.assertIn('application/json',h['Content-Type'])
        self.assertEqual(self.req(self.root+'manage',{},key)[0],400)
        self.assertEqual(self.req(self.root+'manage',dict(action='pause',value='1'),key)[0],403)
        self.assertEqual(self.req(self.root+'manage',dict(csrf=panel.CSRF,action='pause',value='1'),key)[0],303)
        with patch.object(panel,'activity',(time.time(),True,'BTC')):
            self.assertEqual(json.loads(self.req(self.root+'activity',cookie=key)[1])['mode'],'wait')
        self.assertEqual(self.req(self.root+'logout',dict(csrf=panel.CSRF),key)[0],303)
        self.assertEqual(self.req(self.root+'activity',cookie=key)[0],401)
        self.assertIn('current-password',self.req(self.root,cookie=key)[1])
    def test_throttle(self):
        with patch('access.digest',return_value='invalid'):
            for _ in range(6):self.assertEqual(self.server.login('test','abc','123')[0],401)
            self.assertEqual(self.server.login('test','abc','123')[0],429)
    def test_expired(self):
        self.server.sessions['old']=time.monotonic()-1
        self.assertFalse(self.server.session('__Host-lev=old'))
    def test_port_host(self):
        self.assertEqual(access.port('8443'),8443)
        self.assertEqual(access.host('Bot.Example.com'),'bot.example.com')
        for v in ('0','8788','65536','80','123;'):self.assertRaises(ValueError,access.port,v)
        for v in ('localhost','10.0.0.1','../abc','invalid/host','127.0.0.1'):self.assertRaises(ValueError,access.host,v)
    def test_paths(self):
        c={'password':'old'}
        access.configure(c,'abc','some-password')
        self.assertNotIn('password',c)
        self.assertNotEqual(c['path'],self.root)
        self.assertRegex(c['path'],r'^/[A-Za-z0-9_-]{32}/$')
        self.assertRaises(ValueError,access.configure,c,'abc','weak')
