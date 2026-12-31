import unittest, threading, tempfile, http.client, ssl, time, os
from urllib.parse import urlencode
from unittest.mock import patch
import panel, access, bot, lev, setup_server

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
        self.assertIn(self.root+'manage',self.req(self.root,cookie=key)[1])
        self.assertEqual(self.req(self.root+'manage',{},key)[0],400)
        self.assertEqual(self.req(self.root+'manage',dict(action='pause',value='1'),key)[0],403)
        self.assertEqual(self.req(self.root+'manage',dict(csrf=panel.CSRF,action='pause',value='1'),key)[0],303)
        self.assertEqual(self.req(self.root+'logout',dict(csrf=panel.CSRF),key)[0],303)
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
