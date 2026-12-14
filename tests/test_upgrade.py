import unittest, os
from unittest.mock import patch
import test_source_cleanup as base
import workflow as w

class Upgrade(unittest.TestCase):
    setUp=base.TestSource.setUp
    rpc=base.TestSource.rpc
    enqueue=base.TestSource.enqueue
    def test_order(self):
        self.enqueue()
        q=self.local/'second';q.write_bytes(b'fake')
        with patch.object(w,'rpc',side_effect=OSError):
            w.enqueue(self.c,self.d,'1111111111111111',1,str(q))
        events=[]
        def upload(c,d,j):
            events.append(j['id'])
            w.update(d,j,'completed')
        with patch.object(w,'process',upload),patch.object(w.source,'process',lambda c,d,j,*a:events.append(-j['id'])),patch.object(w,'rpc',side_effect=OSError):
            w.worker(self.c,self.d,True)
        self.assertEqual(events[:3],[1,-1,2])
    def test_remove(self):
        self.enqueue()
        for gid,confirm in [('wrong',True),(self.gid,False)]:
            with self.assertRaises(w.Problem):w.remove_job(self.c,self.d,1,gid,confirm)
        with w.lock(self.c,'worker'),self.assertRaises(w.Problem):
            w.remove_job(self.c,self.d,1,self.gid,True)
        w.table(self.d)
        w.remove_job(self.c,self.d,1,self.gid,True)
        self.assertTrue(self.p.exists())
        for table in ('jobs','sources'):self.assertFalse(list(self.d.execute('SELECT * FROM '+table)))
    def test_proxy(self):
        with patch.dict(os.environ,WORKFLOW_DRIVER_PROXY='socks5://localhost:1080',HTTPS_PROXY='old'):
            self.assertEqual(w.driver_env()['HTTPS_PROXY'],'socks5://localhost:1080')
            self.assertEqual(os.environ['HTTPS_PROXY'],'old')
