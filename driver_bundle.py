"""Install only the checksummed, pinned upstream build matching the local architecture."""
import hashlib
import io
import platform
import tarfile
from pathlib import Path

VERSION = "35be3084"
ASSETS = {
    "aarch64": ("115driver_35be3084_linux_aarch64.tar.gz","e43b2cb18d9331f6cde12fe56875964f864ff181e092c789b4033d94730deb78",183),
    "x86_64": ("115driver_35be3084_linux_x86_64.tar.gz","0887ed4e9b928c2bd839c85ea6486d589c9dd45fe2e4d6aa600c43d10f8e8964",62),
}
class BundleError(Exception): pass

def payload(vendor, machine=None):
    machine=machine or platform.machine()
    if platform.system()!="Linux" or machine not in ASSETS:
        raise BundleError("Bundled driver supports Linux ARM64 and x86_64 only")
    name,checksum,elf_machine=ASSETS[machine]
    p=Path(vendor)/name
    if not p.is_file() or p.stat().st_size>32*1024*1024:
        raise BundleError("Bundled driver archive missing or too large")
    raw=p.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=checksum:
        raise BundleError("Bundled driver archive SHA256 verification failed")
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:gz") as t:
        candidates=[m for m in t.getmembers() if m.name=="115driver"]
        if len(candidates)!=1 or not candidates[0].isfile() or not 0<candidates[0].size<=64*1024*1024:
            raise BundleError("Invalid driver archive member")
        with t.extractfile(candidates[0]) as f: binary=f.read()
    if (binary[:6]!=b"\x7fELF\x02\x01" or len(binary)<64
        or int.from_bytes(binary[18:20],"little")!=elf_machine):
        raise BundleError("Driver architecture verification failed")
    return binary
