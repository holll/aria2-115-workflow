import hashlib
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

BOOTSTRAP=Path(__file__).resolve().parents[1]/"bootstrap.sh"
ASSET="aria2-115-workflow.tar.gz"

class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        bin=self.root/"bin"; bin.mkdir()
        id_cmd=bin/"id"; id_cmd.write_text("#!/bin/sh\nprintf '0\\n'\n");id_cmd.chmod(0o755)
        curl=bin/"curl"
        curl.write_text("""#!/bin/bash
set -e
while (($#)); do
 if [[ $1 == --output ]]; then dest=$2; shift 2; continue; fi
 if [[ $1 == https://* ]]; then url=$1; fi
 shift
done
printf '%s\\n' "$url" >> "$MOCK_ROOT/urls"
cp -- "$MOCK_ROOT/${url##*/}" "$dest"
""")
        curl.chmod(0o755)
        self.env=dict(os.environ,PATH=str(bin)+":"+os.environ["PATH"],MOCK_ROOT=str(self.root))
    def package(self,member="aria2-115-workflow/install.sh"):
        with tarfile.open(self.root/ASSET,"w:gz") as archive:
            payload=b'#!/bin/bash\nprintf "args:%s\\n" "$*"\n'
            info=tarfile.TarInfo(member);info.size=len(payload);info.mode=0o755
            archive.addfile(info,io.BytesIO(payload))
        digest=hashlib.sha256((self.root/ASSET).read_bytes()).hexdigest()
        (self.root/(ASSET+".sha256")).write_text(f"{digest}  {ASSET}\n")
    def run_bootstrap(self,*args):
        return subprocess.run(["bash",str(BOOTSTRAP),*args],env=self.env,text=True,capture_output=True)
    def test_latest_and_forward_options(self):
        self.package()
        p=self.run_bootstrap("--dry-run")
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn("args:--dry-run",p.stdout)
        self.assertIn("/releases/latest/download/",(self.root/"urls").read_text())
    def test_pinned_release(self):
        self.package()
        p=self.run_bootstrap("--version","v1.1.1","--restart-workflow")
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertIn("args:--restart-workflow",p.stdout)
        self.assertIn("/releases/download/v1.1.1/",(self.root/"urls").read_text())
    def test_invalid_checksum_stops(self):
        self.package()
        (self.root/(ASSET+".sha256")).write_text("0"*64+"  "+ASSET+"\n")
        p=self.run_bootstrap()
        self.assertNotEqual(p.returncode,0);self.assertNotIn("args:",p.stdout)
    def test_unsafe_archive_stops(self):
        self.package("aria2-115-workflow/../../outside")
        p=self.run_bootstrap()
        self.assertNotEqual(p.returncode,0);self.assertNotIn("args:",p.stdout)
    def test_invalid_version_stops(self):
        p=self.run_bootstrap("--version","../../main")
        self.assertNotEqual(p.returncode,0);self.assertFalse((self.root/"urls").exists())
if __name__=="__main__": unittest.main()
