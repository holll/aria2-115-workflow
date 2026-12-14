#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
exec /usr/bin/python3 - "$@" <<'PY'
import argparse, os, subprocess
from pathlib import Path
from installer import atomic_write, Error, DEFAULT_DRIVER, SOURCE
from driver_bundle import payload, VERSION, BundleError

p=argparse.ArgumentParser(description="Install bundled 115driver without Go or network")
p.add_argument("--dry-run",action="store_true")
a=p.parse_args()
target=Path(DEFAULT_DRIVER)
if target.is_file() and os.access(target,os.X_OK):
    print("Existing driver preserved:",target)
    raise SystemExit(0)
if target.exists() or target.is_symlink():
    raise SystemExit("Existing non-executable driver: repair manually")
try:
    data=payload(SOURCE/"vendor")
    if a.dry_run:
        print("Would install verified 115driver",VERSION,"to",target)
        raise SystemExit(0)
    if os.geteuid()!=0: raise Error("Run as root")
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists() or target.is_symlink(): raise Error("Driver appeared concurrently; retry")
    atomic_write(target,data,0o755)
    try:
        result=subprocess.run([str(target),"--version"],capture_output=True,text=True,timeout=15)
        if result.returncode or result.stdout.strip()!="115driver version "+VERSION:
            raise Error("Installed driver version check failed")
    except (Error,OSError,subprocess.SubprocessError):
        target.unlink()
        raise
    print("Installed 115driver",VERSION)
except (OSError,Error,BundleError,subprocess.SubprocessError) as e:
    raise SystemExit("Driver installation failed: "+(str(e) if isinstance(e,(Error,BundleError)) else type(e).__name__))
PY
