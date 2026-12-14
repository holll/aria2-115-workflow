import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import source_cleanup as s
import workflow as w

class TestSource(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name); self.local=root/'local';self.local.mkdir()
        self.remote=root/'remote';self.remote.mkdir()
        self.c=w.config(Path(__file__).resolve().parents[1]/'config.toml')
        self.c.update(download_root=str(self.local),database=str(root/'q.db'),driver=str(Path(__file__).with_name('fake_driver.py').resolve()),dry_run=False,delete_after_verify=True,remote_dir='/films',source_delete_after_verify=True,source_alist_url='https://example.invalid',source_allowed_roots=['/pikpak/5号位/AV'],source_retry_seconds=1)
        s.configure(self.c)
        self.env=patch.dict(os.environ,FAKE_REMOTE=str(self.remote),FAKE_MODE='',ALIST_TOKEN='fake-token');self.env.start();self.addCleanup(self.env.stop)
        self.d=w.db(self.c);self.addCleanup(self.d.close)
        self.p=self.local/'中文 space.mp4';self.content=b'fake movie';self.p.write_bytes(self.content)
        self.sha=hashlib.sha1(self.content).hexdigest()
        self.url='https://example.invalid/d/pikpak/5%E5%8F%B7%E4%BD%8D/AV/%E4%B8%AD%E6%96%87%20space.mp4?sign=secret-value'
        self.gid='1234567890abcdef'
        self.obj=dict(name=self.p.name,is_dir=False,size=len(self.content),modified='date',created='date',hashinfo=json.dumps({'SHA1':self.sha}))
    def rpc(self,*args):
        return dict(gid=self.gid,status='complete',files=[dict(path=str(self.p),length=str(len(self.content)),completedLength=str(len(self.content)),uris=[dict(uri=self.url,status='used')])])
    def enqueue(self):
        with patch.object(w,'rpc',side_effect=self.rpc): w.enqueue(self.c,self.d,self.gid,1,str(self.p))
    def job(self): return self.d.execute('SELECT * FROM jobs').fetchone()
    def source(self): return self.d.execute('SELECT * FROM sources').fetchone()
    def completed(self): self.enqueue();w.process(self.c,self.d,self.job());self.assertEqual(self.job()['state'],'completed')
    def runsource(self,entries,remove_error=None):
        with patch.object(s,'Client') as cls:
            cli=cls.return_value
            cli.entry.side_effect=entries
            cli.remove.side_effect=remove_error
            s.process(self.c,self.d,self.job(),self.source(),w.notify)
            return cli
    def test_e2e(self):
        self.enqueue()
        self.assertEqual(self.source()['path'],'/pikpak/5号位/AV/中文 space.mp4')
        self.assertNotIn('secret-value',str(tuple(self.source())))
        with patch.object(s,'Client') as cls:
            cli=cls.return_value;cli.entry.side_effect=[self.obj,None]
            w.worker(self.c,self.d,True)
            self.assertEqual(self.source()['state'],'done');cli.remove.assert_called_once()
        self.assertFalse(self.p.exists());self.assertEqual((self.remote/self.p.name).read_bytes(),self.content)
    def test_size_mismatch_no_remove(self):
        self.completed();obj=dict(self.obj,size=len(self.content)+1)
        cli=self.runsource([obj]);cli.remove.assert_not_called();self.assertEqual(self.source()['state'],'retry')
    def test_no_remote_115_recheck(self):
        self.completed()
        with patch.object(w,'verify',side_effect=AssertionError("unexpected 115 query")) as check:
            cli=self.runsource([self.obj,None])
            check.assert_not_called();cli.remove.assert_called_once()
        self.assertEqual(self.source()['state'],'done')
    def test_no_hash_required(self):
        self.completed()
        with self.d: self.d.execute("UPDATE jobs SET sha1=NULL")
        cli=self.runsource([dict(self.obj,hashinfo=None),None])
        cli.remove.assert_called_once();self.assertEqual(self.source()['state'],'done')
        self.assertFalse(hasattr(s.Client,'stream_hash'))
    def test_not_completed_no_remove(self):
        self.enqueue()
        with patch.object(s,'Client') as cls:
            s.process(self.c,self.d,self.job(),self.source(),w.notify)
            cls.assert_not_called()
    def test_old_config_ignored(self):
        self.completed();self.c.update(source_verify="sha1",source_download_prefix="/p",source_redirect_hosts=[],source_stream_timeout=21600)
        s.configure(self.c)
        cli=self.runsource([dict(self.obj,hashinfo=None),None]);cli.remove.assert_called_once()
    def test_different_sha_same_size_allowed(self):
        self.completed()
        cli=self.runsource([dict(self.obj,hashinfo=json.dumps({'SHA1':'0'*40})),None])
        cli.remove.assert_called_once();self.assertEqual(self.source()['state'],'done')
    def test_dryrun(self):
        self.completed(); self.c['dry_run']=True
        with patch.object(s,'Client') as cls: w.worker(self.c,self.d,True);cls.assert_not_called()
        self.assertEqual(self.source()['state'],'pending')
    def test_removed_then_crash(self):
        self.completed()
        self.runsource([self.obj],remove_error=OSError('fake failure'))
        self.assertIsNotNone(self.source()['intent'])
        cli=self.runsource([None]);cli.remove.assert_not_called();self.assertEqual(self.source()['state'],'done')
    def test_changed_after_intent(self):
        self.completed();self.runsource([self.obj],remove_error=OSError())
        cli=self.runsource([dict(self.obj,modified='new date')]);cli.remove.assert_not_called();self.assertEqual(self.source()['state'],'retry')
    def test_legacy_intent_compatible(self):
        self.completed()
        intent=json.loads(s.snapshot(self.obj));intent["sha1"]=self.sha
        s.setrow(self.d,self.job()["id"],"retry",intent=json.dumps(intent))
        cli=self.runsource([self.obj,None]);cli.remove.assert_called_once();self.assertEqual(self.source()["state"],"done")
    def test_missing_initial(self):
        self.completed();cli=self.runsource([None]);cli.remove.assert_not_called();self.assertEqual(self.source()['state'],'missing')
    def test_failure_independent(self):
        self.completed(); self.c['source_max_attempts']=1
        self.runsource([self.obj],remove_error=OSError())
        self.assertEqual(self.source()['state'],'failed');self.assertEqual(self.job()['state'],'completed');self.assertFalse(self.p.exists())
    def test_historical_bind_preview(self):
        self.c['source_delete_after_verify']=False;self.completed();self.assertIsNone(self.source())
        self.c['source_delete_after_verify']=True
        with self.d: self.d.execute("UPDATE jobs SET sha1=NULL")
        s.bind(self.c,self.d,self.job()['id'],self.url,False);self.assertIsNone(self.source())
        s.bind(self.c,self.d,self.job()['id'],self.url,True);self.assertEqual(self.source()['state'],'pending')
        with self.assertRaises(s.SourceError): s.bind(self.c,self.d,self.job()['id'],self.url,True)
    def test_bad_urls(self):
        for url in [self.url.replace('example.invalid','evil.invalid'),self.url.replace('/AV/','/AV2/'),self.url.replace('/AV/','/AV/../AV/'),self.url.replace('/AV/','/AV/%2f'),self.url.replace('/AV/','/AV/%252e%252e/'),self.url.replace('https:','http:'),self.url.replace('/d/','/api/'),self.url.replace('example.invalid','user@example.invalid')]:
            with self.subTest(url=url),self.assertRaises(s.SourceError): s.identity(self.c,url,self.p.name)
    def test_rpc_unavailable_and_recovery(self):
        with patch.object(w,'rpc',side_effect=OSError()): w.enqueue(self.c,self.d,self.gid,1,str(self.p))
        self.assertEqual(self.source()['state'],'unresolved')
        with patch.object(w,'rpc',side_effect=self.rpc): s.capture(self.c,self.d,self.job(),w.rpc)
        self.assertEqual(self.source()['state'],'pending')
    def test_duplicate_mixed_mirror(self):
        data=self.rpc();data['files'][0]['uris'].append({'uri':'https://other.invalid/movie.mp4'})
        with patch.object(w,'rpc',return_value=data): w.enqueue(self.c,self.d,self.gid,1,str(self.p))
        self.assertEqual(self.source()['state'],'unresolved')
    def test_api_and_remove_contract(self):
        cli=s.Client(self.c)
        with patch.object(cli,'api') as api:
            api.side_effect=[dict(total=1,content=[self.obj]),self.obj,None]
            path='/pikpak/5号位/AV/'+self.p.name
            self.assertEqual(cli.entry(path),self.obj)
            cli.remove(path)
            self.assertEqual(api.call_args.args,('remove',{'dir':'/pikpak/5号位/AV','names':[self.p.name]}))
        with patch.object(cli,'api',return_value=dict(total=2,content=[self.obj])):
            with self.assertRaises(s.SourceError): cli.entry(path)
    def test_bad_api_code(self):
        cli=s.Client(self.c)
        resp=MagicMock();resp.__enter__.return_value.read.return_value=b'{"code":500,"message":"secret token","data":null}'
        with patch.object(cli.opener,'open',return_value=resp):
            with self.assertRaisesRegex(s.SourceError,'AList API rejected: remove'): cli.remove('/pikpak/5号位/AV/'+self.p.name)
            req=cli.opener.open.call_args.args[0]
            self.assertEqual(req.get_header('Authorization'),'fake-token')
    def test_config_requires_opt_in(self):
        self.c['delete_after_verify']=False
        with self.assertRaises(s.SourceError):s.configure(self.c)
if __name__=='__main__':unittest.main()
