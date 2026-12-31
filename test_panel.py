import unittest as u
from unittest.mock import patch
from urllib.error import HTTPError
import bot, panel, lev as L
from test_lev import T,sample

class Access(u.TestCase):
    def setUp(self):
        self.db=L.initdb(':memory:')
        self.c={'chat':1,'offset':0,'hook':'test','path':'/test/'}
        bot.register(self.db,self.c)
        self.i=0
    def tearDown(self):self.db.close()
    def post(self,uid,cmd):
        self.i+=1
        update=dict(update_id=self.i,message={'from':{'id':uid,'first_name':'<script>'},'chat':{'id':uid,'type':'private'},'text':cmd})
        bot.receive(self.db,self.c,update)
        return update
    def change(self,a,i):panel.change(self.db,self.c,dict(action=a,uid=str(i)))
    def event(self):
        p=L.signal(sample(),sample(),-1,T)
        p['sym']='BTC'
        with self.db:L.transition(self.db,p,T)
    def targets(self):return self.db.execute("SELECT uid FROM delivery WHERE kind='signal' ORDER BY uid").fetchall()
    def test_pending(self):
        self.post(2,'/start')
        self.post(2,'/pause')
        self.event()
        self.post(2,'/position')
        self.assertFalse(L.get(self.db,'paused'))
        self.assertEqual(self.targets(),[(1,)])
    def test_access(self):
        self.post(2,'/start')
        self.change('on',2)
        self.event()
        self.assertEqual(self.targets(),[(1,),(2,)])
        self.change('off',2)
        self.post(2,'/start')
        self.assertEqual(self.targets(),[(1,)])
        self.assertEqual(self.db.execute('select enabled from members where uid=2').fetchone(),(0,))
    def test_role(self):
        self.change('add',2)
        self.post(2,'/start')
        self.post(2,'/pause')
        self.assertTrue(L.get(self.db,'paused'))
        self.change('remove',2)
        self.post(2,'/resume')
        self.assertTrue(L.get(self.db,'paused'))
        with self.assertRaises(ValueError):self.change('remove',1)
    def test_stop(self):
        self.post(2,'/start')
        self.change('on',2)
        self.event()
        self.post(2,'/stop')
        with self.assertRaises(ValueError):self.change('on',2)
        self.assertEqual(self.targets(),[(1,)])
    def test_duplicate(self):
        bot.receive(self.db,self.c,self.post(2,'/start'))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM delivery').fetchone()[0],1)
    def test_escape(self):
        self.post(2,'/start')
        h=panel.render(self.db,self.c,'<script>')
        self.assertNotIn('<script>',h)
        self.assertIn('&lt;script&gt;',h)
        self.assertNotIn('%%BODY%%',h)
    @patch('lev.tg')
    def test_hook(self,tg):
        panel.change(self.db,self.c,dict(action='webhook',url='https://example.org/telegram'))
        bot.commands(self.db,self.c)
        self.assertEqual(tg.call_count,1)
        self.assertEqual(tg.call_args.kwargs['secret_token'],'test')
        panel.change(self.db,self.c,dict(action='webhook',url=''))
        self.assertFalse(L.get(self.db,'webhook'))
        with self.assertRaises(ValueError):panel.change(self.db,self.c,dict(action='webhook',url='http://example.org/telegram'))
    @patch('lev.send')
    def test_delivery(self,send):
        self.post(2,'/start')
        self.post(3,'/start')
        send.side_effect=[HTTPError('',403,'blocked',{},None),None]
        bot.deliver(self.db,self.c)
        self.assertEqual(send.call_count,2)
        self.assertEqual(self.db.execute('SELECT stopped FROM members WHERE uid=2').fetchone()[0],1)
    def test_bad_history(self):
        a=sample()
        self.assertFalse(L.signal(a,a,None,T))
        self.assertFalse(L.signal(a,a[:50]+a[51:],-1,T))
        self.assertFalse(L.signal(a[:45]+a[46:],a,-1,T))
    def test_no_future(self):
        a=sample()
        self.assertEqual(L.signal(a,a,-1,T),L.signal(a+[(T,10,1000,1,10)],a+[(T,1,2,1,2)],-1,T))
    def test_reentry(self):
        a=sample()+[(T,101,103,100,102)]
        self.assertIsNone(L.signal(a,a,-1,T+300))
    def test_expired_news(self):
        L.put(self.db,'news',[T,[],T+60])
        self.assertIn('⛔',L.scan(self.db,self.c,T+10))
