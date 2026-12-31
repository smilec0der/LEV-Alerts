import unittest as u
from unittest.mock import patch
import lev as L
import bot
T=1800000000//3600*3600+900
def sample():
    a=[(T-300*(100-i),99+i/100,101,98,99+i/100) for i in range(100)]
    a[-2]=(T-600,100,103,99,102)
    a[-1]=(T-300,101,103,100,102)
    return a
class Tests(u.TestCase):
    def setUp(self):
        self.db=L.initdb(':memory:')
        self.a=sample()
        self.p=L.signal(self.a,self.a,-1,T)
        self.p['sym']='BTC'
    def tearDown(self):self.db.close()
    def test_long(self):
        self.assertAlmostEqual(self.p['sl'],99.9)
        self.assertAlmostEqual(self.p['tp'],104.31)
    def test_short(self):
        a=[(t,200-o,200-l,200-h,200-c) for t,o,h,l,c in self.a]
        p=L.signal(a,a,1,T)
        self.assertEqual(p['side'],'SHORT')
        self.assertAlmostEqual(p['tp'],95.69)
        self.assertIn('🟢',L.check_exit(p,[(T,98,99,95,98)])[1])
    def test_filter(self):
        self.assertIsNone(L.signal(self.a,self.a,1,T))
        self.assertIsNone(L.signal(self.a,self.a,0,T))
    def test_unclosed(self):
        self.assertEqual(L.signal(self.a+[(T,1,1,1,1)],self.a,-1,T)['entry'],102)
    def test_invalid_retest(self):
        self.a[-1]=(T-300,102,104,101.1,103)
        self.assertIsNone(L.signal(self.a,self.a,-1,T))
    def test_late(self):
        a=self.a[:-1]+[(T-300+i*300,102,103,101.8,102) for i in range(6)]+[(T+1500,101,103,100,102)]
        self.assertIsNone(L.signal(a,a,-1,T+1800))
    def test_dual(self):
        self.assertIn('هر دو',L.check_exit(self.p,[(T,102,105,98,101)])[1])
    def test_stop(self):
        self.assertIn('🔴',L.check_exit(self.p,[(T,102,103,98,101)])[1])
    def test_dom(self):
        self.db.executemany('INSERT INTO dom VALUES(?,?)',[(T,9),(T-14400,10)])
        self.assertEqual(L.bias(self.db,T),-1)
        self.assertIsNone(L.bias(self.db,T+1500))
    def test_news(self):
        L.put(self.db,'news',[T,[T+1200]])
        self.assertIn('۳۰',L.scan(self.db,{},T+10))
    @patch('lev.bars')
    def test_restart_exit(self,b):
        b.return_value=[(T,102,102,101,102),(T+300,102,105,101,104)]
        L.transition(self.db,self.p,T)
        L.monitor(self.db,L.get(self.db,'pos'),T+305)
        self.assertIsNone(L.get(self.db,'pos'))
        self.assertEqual(self.db.execute('SELECT count(*) FROM events').fetchone()[0],2)
    @patch('lev.tg')
    def test_auth(self,tg):
        tg.return_value=[dict(update_id=2,message={'from':{'id':7},'chat':{'id':7,'type':'private'},'text':'/pause'})]
        bot.commands(self.db,dict(chat=1,offset=0))
        self.assertFalse(L.get(self.db,'paused'))
    @patch('lev.fetch')
    def test_gap(self,f):
        f.return_value=[[T*1000,1,2,1,2],[(T-600)*1000,1,2,1,2]]
        with self.assertRaises(ValueError):L.bars('BTC',T)
    @patch('lev.send')
    def test_retry(self,s):
        L.queue(self.db,'message')
        s.side_effect=TimeoutError
        with self.assertRaises(TimeoutError):L.flush(self.db,{},T)
        s.side_effect=None
        L.flush(self.db,{},T)
        self.assertEqual(s.call_count,2)
    @patch('lev.time.time',return_value=T+10)
    @patch('lev.bars')
    def test_scan(self,b,clock):
        b.return_value=self.a+[(T,102,103,101,102)]
        L.put(self.db,'news',[T,[]])
        self.db.executemany('INSERT INTO dom VALUES(?,?)',[(T,9),(T-14400,10)])
        L.scan(self.db,{'symbols':['BTC','ETH']},T+10)
        self.assertEqual(L.get(self.db,'pos')['sym'],'BTC')
        self.assertEqual(b.call_count,1)
if __name__=='__main__':u.main()
