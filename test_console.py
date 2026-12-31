import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch
import levctl as cli

class Console(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        root = Path(d.name)
        self.enterContext(patch.multiple(cli, CONFIG=root/'config.json', DB=root/'lev.sqlite', BACKUPS=root/'backups'))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.run_cmd = self.enterContext(patch.object(cli,'run'))
        self.enterContext(patch.object(cli,'state',return_value='active'))
        self.c = dict(host='example.org',port=9443,path='/private/',user='owner',chat=10,token='secret-token')
        cli.CONFIG.write_text(json.dumps(self.c))
        with closing(cli.lev.initdb(cli.DB)) as db, db:
            db.execute('INSERT INTO members(uid,seen,admin) VALUES(10,1,1),(20,1,0),(30,0,0)')

    def config(self):
        return json.loads(cli.CONFIG.read_bytes())

    def test_rotate(self):
        with patch('builtins.input',return_value='y'),patch.object(cli,'healthy',return_value=True):
            cli.dispatch(10,self.c)
        self.assertRegex(self.config()['path'],r'^/[a-zA-Z0-9_-]{32}/$')
        self.assertEqual(self.config()['token'],self.c['token'])
        self.run_cmd.assert_called_once_with('systemctl','restart',cli.SERVICE)

    def test_rollback(self):
        with patch('builtins.input',return_value='y'),patch.object(cli,'healthy',return_value=False):
            self.assertRaises(RuntimeError,cli.dispatch,10,self.c)
        self.assertEqual(self.config(),self.c)
        self.assertEqual(self.run_cmd.call_count,2)

    def test_login(self):
        with patch('builtins.input',side_effect=['testuser','y']),patch.object(cli.getpass,'getpass',return_value='temporary-test-only'),patch.object(cli,'state',return_value='inactive'):
            cli.dispatch(8,self.c)
        self.run_cmd.assert_not_called()
        self.assertEqual(self.config()['user'],'testuser')
        self.assertNotIn('temporary-test-only',cli.CONFIG.read_text())
        self.assertIn('digest',self.config())

    def test_reserved_port(self):
        with patch('builtins.input',return_value='8788'):
            self.assertRaises(ValueError,cli.dispatch,9,self.c)
        self.assertEqual(self.config(),self.c)
        self.run_cmd.assert_not_called()

    def test_cancel(self):
        with patch('builtins.input',return_value=''):
            for i in (4,5,6,10,12,13,16):
                cli.dispatch(i,self.c)
        self.run_cmd.assert_not_called()
        self.assertEqual(self.config(),self.c)

    def test_pause_and_backup(self):
        with patch('builtins.input',return_value='y'):
            cli.dispatch(13,self.c)
        cli.dispatch(15,self.c)
        dest = next(cli.BACKUPS.iterdir())
        self.assertEqual(json.loads((dest/'config.json').read_bytes()),self.c)
        with closing(sqlite3.connect(dest/'lev.sqlite')) as db:
            self.assertTrue(cli.lev.get(db,'paused'))
        self.run_cmd.assert_not_called()

    def test_members(self):
        with patch('builtins.input',side_effect=['1','20','y','3','20','y','0']):
            cli.dispatch(14,self.c)
        with closing(cli.database()) as db:
            self.assertEqual(db.execute('SELECT enabled,admin FROM members WHERE uid=20').fetchone(),(1,1))
        for action,uid in [('4','10'),('1','30')]:
            with patch('builtins.input',side_effect=[action,uid,'y']):
                self.assertRaises(ValueError,cli.dispatch,14,self.c)

    def test_logs(self):
        with patch.object(cli.sp,'check_output',return_value='secret-token /private/'):
            cli.dispatch(7,self.c)
        self.assertNotIn('secret-token',self.output.getvalue())
        self.assertNotIn('/private/',self.output.getvalue())

    def test_menu(self):
        import types
        fake = types.SimpleNamespace(flock=lambda *a:None,LOCK_EX=2,LOCK_NB=4)
        with patch.dict('sys.modules',fcntl=fake),patch('builtins.input',side_effect=['1','','2','','0']):
            cli.main()
        self.assertIn('Members: 3',self.output.getvalue())
        self.assertIn('https://example.org:9443/private/',self.output.getvalue())
        self.assertNotIn('secret-token',self.output.getvalue())
