import argparse
import contextlib
import io
import os
from pathlib import Path
import sys
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import installer as i

class Installer(unittest.TestCase):
    def test_hook_idempotent(self):
        original="dir=/data/downloads\n# keep\nrpc-secret=x\n"
        new=i.hook_text(original)
        self.assertTrue(new.startswith(original))
        self.assertEqual(i.hook_text(new),new)
    def test_existing_other_hook(self):
        with self.assertRaises(i.Error): i.hook_text("on-download-complete=/old.sh\n")
    def test_duplicate_option(self):
        with self.assertRaises(i.Error): i.aria_options("dir=/a\ndir=/b\n")

    def test_secret_preserve_and_replace(self):
        old='OTHER=abc\nARIA2_RPC_SECRET="old"\n'
        self.assertEqual(i.sync_secret(old,"new"),old)
        self.assertEqual(i.sync_secret(old,'a"b\\c$',True),'OTHER=abc\nARIA2_RPC_SECRET="a\\"b\\\\c$"\n')
    def test_secret_copy_no_other_changes(self):
        old="# keep\nDRIVER115_PROFILE=main\n"
        self.assertEqual(i.sync_secret(old,"secret"),old+'ARIA2_RPC_SECRET="secret"\n')
    def test_secret_missing_or_multiline(self):
        for old,secret in [("", ""),('X="first\nsecond"\n',"secret"),('X=one\\\ntwo\n',"secret")]:
            with self.assertRaises(i.Error): i.sync_secret(old,secret,True)
    def test_fresh_config(self):
        base=(i.SOURCE/"config.toml").read_text().replace("dry_run = true","dry_run = false").replace("delete_after_verify = false","delete_after_verify = true")
        with tempfile.TemporaryDirectory() as t:
            data=i.fresh_config(base,{"dir":t,"rpc-listen-port":"6801"},"/usr/bin/false","/中文")
            c=i.validate_config(data)
            self.assertEqual(c["download_root"],t)
            self.assertEqual(c["remote_dir"],"/中文")
            self.assertEqual(c["rpc_url"],"http://127.0.0.1:6801/jsonrpc")
            self.assertTrue(c["dry_run"]);self.assertFalse(c["delete_after_verify"])
    def test_same_path_atomic_install(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"workflow.py";p.write_bytes(b"test")
            i.atomic_write(p,p.read_bytes(),0o755)
            self.assertEqual(p.read_bytes(),b"test");self.assertEqual(p.stat().st_mode&0o777,0o755)
    def test_refuse_symlink(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/"link";p.symlink_to("/etc/passwd")
            with self.assertRaises(i.Error): i.atomic_write(p,b"bad",0o600)
    def test_dryrun_existing_config_no_writes(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); download=r/"downloads";download.mkdir()
            c=r/"config.toml"
            c.write_text(i.fresh_config((i.SOURCE/"config.toml").read_text(),{"dir":str(download)},"/usr/bin/false","/existing"))
            e=r/"environment"; e.write_text("ARIA2_RPC_SECRET=old\n")
            ac=r/"aria2.conf";ac.write_text("dir="+str(download)+"\nrpc-secret=hidden-secret\n")
            before={x:x.read_bytes() for x in (c,e,ac)}
            a=argparse.Namespace(dry_run=True,aria2_conf=str(ac),configure_aria2=True,sync_rpc_secret=True,remote_dir=None,aria2_service="aria2.service",restart_workflow=False)
            out=io.StringIO()
            with patch.multiple(i,CONF=str(c),ENV=str(e),APP=str(r/"app"),BIN=str(r/"bin"),UNIT_DIR=str(r/"units")),patch.object(i,"systemctl") as ctl,contextlib.redirect_stdout(out):
                i.setup(a);ctl.assert_not_called()
            self.assertEqual(before,{x:x.read_bytes() for x in before})
            self.assertNotIn("hidden-secret",out.getvalue())
            self.assertFalse((r/"app").exists())
    def test_fresh_dryrun_no_writes(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); download=r/"downloads";download.mkdir()
            ac=r/"aria2.conf";ac.write_text("dir="+str(download)+"\n")
            a=argparse.Namespace(dry_run=True,aria2_conf=str(ac),configure_aria2=True,sync_rpc_secret=False,remote_dir="/new",aria2_service="aria2.service",restart_workflow=False)
            with patch.multiple(i,CONF=str(r/"conf"),ENV=str(r/"env"),APP=str(r/"app"),BIN=str(r/"bin"),UNIT_DIR=str(r/"units")),patch.object(i.shutil,"which",return_value="/usr/bin/false"),patch.object(i,"systemctl") as ctl,contextlib.redirect_stdout(io.StringIO()):
                i.setup(a);ctl.assert_not_called()
            self.assertEqual(sorted(x.name for x in r.iterdir()),["aria2.conf","downloads"])
    def test_missing_driver_aborts_before_write_or_services(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); download=r/"downloads";download.mkdir()
            ac=r/"aria2.conf";ac.write_text("dir="+str(download)+"\n")
            for dry_run in (True,False):
                a=argparse.Namespace(dry_run=dry_run,aria2_conf=str(ac),configure_aria2=True,sync_rpc_secret=False,remote_dir=None,aria2_service="aria2.service",restart_workflow=False)
                with patch.multiple(i,CONF=str(r/"conf"),ENV=str(r/"env"),APP=str(r/"app"),BIN=str(r/"bin"/"workflow"),UNIT_DIR=str(r/"units"),STATE=str(r/"state"),SYSTEMD_RUN=str(r),DEFAULT_DRIVER=str(r/"missing")),patch.object(i.shutil,"which",return_value=None),patch.object(i.os,"geteuid",return_value=0),patch.object(i,"systemctl") as ctl:
                    with self.assertRaisesRegex(i.Error,"115driver is missing or not executable"):
                        i.setup(a)
                    ctl.assert_not_called()
                self.assertEqual(sorted(x.name for x in r.iterdir()),["aria2.conf","downloads"])
    def test_nonexecutable_configured_driver_is_preserved(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); download=r/"downloads";download.mkdir()
            bad=r/"driver";bad.write_bytes(b"not executable");bad.chmod(0o600)
            conf=r/"config.toml";conf.write_text(i.fresh_config((i.SOURCE/"config.toml").read_text(),{"dir":str(download)},str(bad),None))
            ac=r/"aria2.conf";ac.write_text("dir="+str(download)+"\n")
            a=argparse.Namespace(dry_run=True,aria2_conf=str(ac),configure_aria2=True,sync_rpc_secret=False,remote_dir=None,aria2_service="aria2.service",restart_workflow=False)
            with patch.multiple(i,CONF=str(conf),ENV=str(r/"env"),APP=str(r/"app"),BIN=str(r/"bin"),UNIT_DIR=str(r/"units")),patch.object(i,"systemctl") as ctl:
                with self.assertRaisesRegex(i.Error,"115driver is missing or not executable"): i.setup(a)
                ctl.assert_not_called()
            self.assertEqual(bad.read_bytes(),b"not executable")
            self.assertEqual(bad.stat().st_mode&0o777,0o600)
    def test_install_upgrade_in_place_preserves_state(self):
        with tempfile.TemporaryDirectory() as t:
            r=Path(t); app=r/"app"; shutil.copytree(i.SOURCE,app,ignore=shutil.ignore_patterns("__pycache__"))
            d=r/"downloads";d.mkdir();units=r/"units";units.mkdir()
            state=r/"state";conf=r/"etc"/"config.toml";env=r/"etc"/"environment"
            ac=r/"aria2.conf"; ac.write_text("dir="+str(d)+"\nrpc-secret=mock-secret\n")
            a=argparse.Namespace(dry_run=False,aria2_conf=str(ac),configure_aria2=True,sync_rpc_secret=False,remote_dir="/remote",aria2_service="aria2.service",restart_workflow=False)
            driver=r/"bin"/"115driver";driver.parent.mkdir();driver.write_bytes(b"existing driver");driver.chmod(0o755)
            def ctl(*args,**kwargs):
                return subprocess.CompletedProcess(args,0,stdout="LoadState=loaded\nUser=root\nDynamicUser=no\n",stderr="")
            with patch.multiple(i,SOURCE=app,APP=str(app),CONF=str(conf),ENV=str(env),STATE=str(state),UNIT_DIR=str(units),BIN=str(r/"bin"/"115-workflow"),SYSTEMD_RUN=str(r),DEFAULT_DRIVER=str(r/"bin"/"115driver")),patch.object(i.shutil,"which",return_value=None),patch.object(i.os,"geteuid",return_value=0),patch.object(i.os,"chown"),patch.object(i,"systemctl",side_effect=ctl) as sy,contextlib.redirect_stdout(io.StringIO()):
                i.setup(a)
                self.assertTrue(conf.exists()); self.assertTrue((units/i.WORKER).exists())
                self.assertEqual(driver.read_bytes(),b"existing driver")
                self.assertIn(i.HOOK,ac.read_text())
                self.assertIn('ARIA2_RPC_SECRET="mock-secret"',env.read_text())
                self.assertIn(("start",i.WORKER,i.TIMER),[x.args for x in sy.call_args_list])
                # Simulate customized configuration and existing DB, then repeat upgrade.
                conf.write_text(conf.read_text().replace("/remote","/custom"))
                env.write_text('ARIA2_RPC_SECRET="custom"\n')
                db=state/"queue.sqlite3";db.write_bytes(b"original queue")
                saved={x:x.read_bytes() for x in (conf,env,db,ac)}
                a.remote_dir=None
                sy.reset_mock();i.setup(a)
                self.assertEqual(saved,{x:x.read_bytes() for x in saved})
                self.assertNotIn(("restart",i.WORKER,i.TIMER),[x.args for x in sy.call_args_list])
                self.assertFalse(any(x.args[0] in ("start","enable","restart") for x in sy.call_args_list))
if __name__=="__main__": unittest.main()
