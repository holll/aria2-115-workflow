import os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import workflow as w

class Test(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name); self.local=root/'local';self.local.mkdir()
        self.remote=root/'remote';self.remote.mkdir()
        self.c=w.config(Path(__file__).resolve().parents[1]/'config.toml')
        self.c.update(download_root=str(self.local), database=str(root/'q.db'),driver=str(Path(__file__).with_name('fake_driver.py').resolve()),dry_run=False,delete_after_verify=True,remote_dir='/films')
        self.env=patch.dict(os.environ,FAKE_REMOTE=str(self.remote),FAKE_MODE='');self.env.start();self.addCleanup(self.env.stop)
        self.d=w.db(self.c);self.addCleanup(self.d.close)
        self.p=self.local/'中文 space.mp4';self.p.write_bytes(b'fake movie')
    def enq(self): w.enqueue(self.c,self.d,'1234567890abcdef',1,str(self.p))
    def job(self): return self.d.execute('SELECT * FROM jobs').fetchone()
    def runjob(self): w.process(self.c,self.d,self.job())
    def test_upload_delete(self):
        self.enq();self.enq();self.runjob()
        self.assertEqual(self.job()['state'],'completed');self.assertFalse(self.p.exists())
        self.assertEqual((self.remote/self.p.name).read_bytes(),b'fake movie')
        self.assertEqual(self.d.execute('SELECT count(*) FROM jobs').fetchone()[0],1)
    def test_dryrun(self):
        self.enq();self.c['dry_run']=True;self.runjob()
        self.assertTrue(self.p.exists());self.assertEqual(list(self.remote.iterdir()),[]);self.assertEqual(self.job()['state'],'pending')
    def test_keep(self):
        self.enq();self.c['delete_after_verify']=False;self.runjob()
        self.assertTrue(self.p.exists());self.assertEqual(self.job()['state'],'verified')
    def test_conflict(self):
        self.enq();(self.remote/self.p.name).write_bytes(b'wrong');self.runjob()
        self.assertTrue(self.p.exists());self.assertEqual(self.job()['state'],'retry')
    def test_missing_hash(self):
        self.enq();os.environ['FAKE_MODE']='nohash';self.runjob()
        self.assertTrue(self.p.exists());self.assertEqual(self.job()['state'],'retry')
    def test_auth(self):
        self.enq();os.environ['FAKE_MODE']='auth';self.runjob()
        self.assertEqual(w.setting(self.d,'paused'),'1');self.assertTrue(self.p.exists())
    def test_changed(self):
        self.enq();self.p.write_bytes(b'changed');self.runjob()
        self.assertTrue(self.p.exists());self.assertEqual(list(self.remote.iterdir()),[])
    def test_symlink(self):
        self.p.unlink();self.p.symlink_to('/etc/passwd')
        with self.assertRaises(w.Problem): self.enq()
    def test_multi(self):
        with self.assertRaises(w.Problem): w.enqueue(self.c,self.d,'1234567890abcdef',2,str(self.p))
    def test_restart_after_upload(self):
        self.enq();(self.remote/self.p.name).write_bytes(self.p.read_bytes())
        w.update(self.d,self.job(),'uploading',attempts=5);w.worker(self.c,self.d,True)
        self.assertFalse(self.p.exists());self.assertEqual(self.job()['state'],'completed')
    def test_restart_after_unlink(self):
        import hashlib
        self.enq();data=self.p.read_bytes();(self.remote/self.p.name).write_bytes(data)
        w.update(self.d,self.job(),'cleaning',sha1=hashlib.sha1(data).hexdigest())
        self.p.unlink();self.runjob();self.assertEqual(self.job()['state'],'completed')
    def test_bad_json(self):
        self.enq();os.environ['FAKE_MODE']='badjson';self.runjob();self.assertTrue(self.p.exists())
    def test_disk_guard(self):
        self.c['disk_guard']=True
        def rpc(c,method,*args):
            return {'tellActive':[{'gid':'A','status':'active'}],'tellWaiting':[{'gid':'B','status':'paused'}],'forcePause':'A','tellStatus':{'status':'paused'},'unpause':'A'}[method]
        with patch.object(w,'rpc',side_effect=rpc) as mock,patch.object(w.shutil,'disk_usage',return_value=type('D',(),{'free':1})()):
            w.guard(self.c,self.d);self.assertEqual([r[0] for r in self.d.execute('SELECT gid FROM paused')],['A'])
            self.assertNotIn(('forcePause','B'),[x.args[1:] for x in mock.call_args_list])
        with patch.object(w,'rpc',side_effect=rpc) as mock,patch.object(w.shutil,'disk_usage',return_value=type('D',(),{'free':20*2**30})()):
            w.guard(self.c,self.d);self.assertIn(('unpause','A'),[x.args[1:] for x in mock.call_args_list])
            self.assertEqual(list(self.d.execute('SELECT gid FROM paused')),[])
if __name__=='__main__': unittest.main()
