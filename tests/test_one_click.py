import argparse
import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import aria_discovery as a
import driver_bundle as d
import installer as i

def reply(text): return subprocess.CompletedProcess([],0,text,"")

class DiscoveryTests(unittest.TestCase):
    def test_running_discovery(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); conf=root/"aria2.conf";conf.write_text("dir=/data/downloads\n")
            proc=root/"123";proc.mkdir()
            (proc/"cmdline").write_bytes(b"/usr/bin/aria2c\0--conf-path="+os.fsencode(conf)+b"\0--daemon=false\0")
            def ctl(*args,**kw):
                if args[0]=="list-units":
                    return reply("aria2.service loaded active running Aria2\naria2-115-workflow.service loaded active running Worker\n")
                return reply("LoadState=loaded\nUser=root\nDynamicUser=no\nMainPID=123\n")
            self.assertEqual(a.discover(ctl,proc=root),("aria2.service",str(conf),True))
            with self.assertRaises(a.DiscoveryError): a.discover(ctl,config="/etc/passwd",proc=root)
    def test_inactive_discovery(self):
        with tempfile.TemporaryDirectory() as t:
            conf=Path(t)/"aria2.conf"; conf.touch()
            def ctl(*args,**kw):
                return reply("LoadState=loaded\nUser=\nDynamicUser=no\nMainPID=0\nExecStart={ path=/usr/bin/aria2c ; argv[]=/usr/bin/aria2c --conf-path="+str(conf)+" ; ignore_errors=no ; }\n")
            self.assertEqual(a.discover(ctl,"aria2.service"),("aria2.service",str(conf),False))
    def test_ambiguous_services(self):
        with self.assertRaises(a.DiscoveryError):
            a.select_service(lambda *x,**kw:reply("aria2.service loaded active running A\naria2c.service loaded active running B\n"))
    def test_override_no_secret_leak(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); conf=root/"aria2.conf";conf.touch()
            proc=root/"10";proc.mkdir()
            (proc/"cmdline").write_bytes(b"aria2c\0--conf-path="+os.fsencode(conf)+b"\0--rpc-secret=TOPSECRET\0")
            with self.assertRaises(a.DiscoveryError) as err:
                a.discover(lambda *x,**kw:reply("LoadState=loaded\nUser=root\nMainPID=10\n"),"aria2.service",proc=root)
            self.assertNotIn("TOPSECRET",str(err.exception))
    def test_non_root_service(self):
        with self.assertRaises(a.DiscoveryError):
            a.discover(lambda *x,**kw:reply("LoadState=loaded\nUser=aria2\nMainPID=0\n"),"aria2.service")

class BundleTests(unittest.TestCase):
    def test_bundle_arm64_and_amd64(self):
        for machine,code in [("aarch64",183),("x86_64",62)]:
            payload=d.payload(i.SOURCE/"vendor",machine)
            self.assertEqual(int.from_bytes(payload[18:20],"little"),code)
    def test_corruption(self):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/d.ASSETS["aarch64"][0];p.write_bytes(b"bad archive")
            with self.assertRaises(d.BundleError):d.payload(t,"aarch64")
    def test_read_only_rpc(self):
        secret="fake-secret"
        with patch.dict(os.environ,{"ARIA2_RPC_SECRET":"previous"}),patch.object(i.workflow,"rpc") as rpc:
            def verify(c,method):
                self.assertEqual(method,"getGlobalStat")
                self.assertEqual(os.environ["ARIA2_RPC_SECRET"],secret)
                return {"numActive":"0","numWaiting":"1"}
            rpc.side_effect=verify
            self.assertEqual(i.probe_rpc({},secret),(0,1))
            self.assertEqual(os.environ["ARIA2_RPC_SECRET"],"previous")
    def test_rpc_failure_hides_credentials(self):
        c={"rpc_url":"http://127.0.0.1:6800/jsonrpc"}
        opts={"enable-rpc":"true","rpc-secret":"TEST_SECRET"}
        with patch.object(i,"probe_rpc",side_effect=OSError("TEST_SECRET")):
            with self.assertRaises(i.Error) as e: i.rpc_check(c,opts)
            self.assertNotIn("TEST_SECRET",str(e.exception))

class FullInstallTests(unittest.TestCase):
    def simulate(self,activity,fail=False):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t); downloads=root/"downloads";downloads.mkdir()
            conf=root/"etc"/"config.toml";env=root/"etc"/"environment";state=root/"state"
            units=root/"units";units.mkdir();ac=root/"aria2.conf"
            ac.write_text("dir="+str(downloads)+"\nenable-rpc=true\nrpc-secret=test-only\n")
            orig=ac.read_bytes()
            # Using an existing executable tests preserving the installed driver.
            driver=root/"driver";driver.write_bytes(b"existing");driver.chmod(0o755)
            a=argparse.Namespace(dry_run=False,aria2_conf=str(ac),configure_aria2=True,sync_rpc_secret=True,remote_dir="/films",aria2_service="aria2.service",restart_workflow=False,one_click=True,aria2_running=True,no_restart_aria2=False)
            def ctl(*args,**kwargs):
                return reply("LoadState=loaded\nUser=root\nDynamicUser=no\n")
            with patch.multiple(i,CONF=str(conf),ENV=str(env),APP=str(root/"app"),BIN=str(root/"bin"/"workflow"),STATE=str(state),UNIT_DIR=str(units),SYSTEMD_RUN=str(root)),patch.object(i.shutil,"which",return_value=str(driver)),patch.object(i.os,"geteuid",return_value=0),patch.object(i.os,"chown"),patch.object(i,"systemctl",side_effect=ctl) as sc,patch.object(i,"probe_rpc",side_effect=OSError("test-only") if fail else None,return_value=activity),contextlib.redirect_stdout(io.StringIO()):
                if fail:
                    with self.assertRaises(i.Error): i.setup(a)
                    self.assertFalse(conf.exists());self.assertEqual(ac.read_bytes(),orig)
                    return
                i.setup(a)
                self.assertEqual(driver.read_bytes(),b"existing")
                self.assertIn(i.HOOK,ac.read_text())
                self.assertIn('ARIA2_RPC_SECRET="test-only"',env.read_text())
                self.assertEqual(("restart","aria2.service") in [x.args for x in sc.call_args_list],activity==(0,0))
                self.assertTrue(i.workflow.config(conf)["dry_run"])
    def test_auto_restart_idle(self):self.simulate((0,0))
    def test_defer_restart_active(self):self.simulate((1,0))
    def test_auth_failure_preflight(self):self.simulate((0,0),True)

if __name__=="__main__":unittest.main()
