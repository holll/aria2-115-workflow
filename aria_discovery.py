"""Resolve an aria2 systemd service and its effective config without exposing argv secrets."""
import os
from pathlib import Path
import re
import shlex

class DiscoveryError(Exception): pass
def properties(result):
    return dict(line.split("=",1) for line in result.stdout.splitlines() if "=" in line)

def parse_argv(argv):
    if not argv or Path(argv[0]).name!="aria2c":
        raise DiscoveryError("Aria2 ExecStart is not a direct aria2c command; specify service/config manually")
    keys={"conf-path","dir","rpc-secret","rpc-listen-port","enable-rpc","on-download-complete","no-conf"}
    result={}
    for n,a in enumerate(argv[1:],1):
        if a=="-d" or (a.startswith("-d") and not a.startswith("--")):
            raise DiscoveryError("Aria2 short download-directory override requires manual removal")
        if not a.startswith("--"): continue
        key,sep,val=a[2:].partition("=")
        if key not in keys: continue
        if key in result: raise DiscoveryError("Repeated Aria2 command-line option: "+key)
        if not sep:
            val=argv[n+1] if n+1<len(argv) and not argv[n+1].startswith("--") else "true"
        result[key]=val
    if result.get("no-conf") not in (None,"false"):
        raise DiscoveryError("Aria2 uses --no-conf; configure manually")
    return result

def select_service(ctl, explicit=None):
    if explicit:
        if not re.fullmatch(r"[A-Za-z0-9_.@:-]+\.service",explicit):
            raise DiscoveryError("Invalid service name")
        return explicit
    rows=ctl("list-units","--type=service","--all","--plain","--no-legend",check=False)
    if rows.returncode: raise DiscoveryError("Cannot list systemd services")
    matches=[]
    for line in rows.stdout.splitlines():
        parts=line.split()
        if len(parts)>=4 and "aria2" in parts[0].lower() and not parts[0].startswith("aria2-115-") and parts[1]=="loaded":
            matches.append((parts[0],parts[2]=="active"))
    active=[x[0] for x in matches if x[1]]
    if len(active)==1: return active[0]
    if not active and len(matches)==1: return matches[0][0]
    raise DiscoveryError("Cannot uniquely identify Aria2 service; use --aria2-service NAME.service")

def discover(ctl, service=None, config=None, proc=Path("/proc")):
    service=select_service(ctl,service)
    p=ctl("show",service,"-p","LoadState","-p","User","-p","DynamicUser","-p","MainPID","-p","ExecStart","-p","ActiveState",check=False)
    props=properties(p)
    if p.returncode or props.get("LoadState")!="loaded" or props.get("User") not in ("","root","0") or props.get("DynamicUser")=="yes":
        raise DiscoveryError("Aria2 service is missing or not root-operated")
    pid=int(props.get("MainPID","0"))
    running=pid>0
    if running:
        argv=[os.fsdecode(x) for x in (proc/str(pid)/"cmdline").read_bytes().split(b"\0") if x]
    else:
        raw=props.get("ExecStart","")
        matches=re.findall(r"argv\[\]=(.*?)\s+;\s+ignore_errors=",raw)
        if len(matches)!=1:
            raise DiscoveryError("Cannot parse inactive Aria2 ExecStart; start service or fix unit")
        # systemd's serialized ExecStart is not shell syntax; accept only simple common forms.
        if any(x in matches[0] for x in ("\\","$","%",";","{","}")):
            raise DiscoveryError("Complex inactive Aria2 ExecStart; start service then rerun")
        argv=shlex.split(matches[0])
    cli=parse_argv(argv)
    found=cli.get("conf-path")
    if not found:
        # The actual default for root, not /etc/aria2/aria2.conf.
        found="/root/.aria2/aria2.conf"
    path=Path(found)
    if not path.is_absolute(): raise DiscoveryError("Non-absolute Aria2 conf path; configure service explicitly")
    path=path.resolve(strict=True)
    if config is not None and Path(config).resolve(strict=True)!=path:
        raise DiscoveryError("Specified config differs from Aria2's effective config")
    if not path.is_file(): raise DiscoveryError("Aria2 configuration is not a regular file")
    # CLI overrides can invalidate persistent config or change hook/authentication.
    overrides=set(cli)-{"conf-path","no-conf"}
    if overrides:
        raise DiscoveryError("Aria2 command-line overrides require manual removal: "+", ".join(sorted(overrides)))
    return service,str(path),running
