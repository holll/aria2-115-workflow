#!/usr/bin/env python3
"""Safe, idempotent installer. No network uploads, no queue migrations."""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import tomllib
import fcntl
import workflow
import driver_bundle
import aria_discovery

SOURCE = Path(__file__).resolve().parent
HOOK = "/opt/aria2-115-workflow/hook.sh"
WORKER = "aria2-115-workflow.service"
TIMER = "aria2-115-disk.timer"
DISK = "aria2-115-disk.service"
UNITS = (WORKER, DISK, TIMER)
CONF = "/etc/aria2-115-workflow/config.toml"
ENV = "/etc/aria2-115-workflow/environment"
STATE = "/var/lib/aria2-115-workflow"
APP = "/opt/aria2-115-workflow"
BIN = "/usr/local/bin/115-workflow"
UNIT_DIR = "/etc/systemd/system"
SYSTEMD_RUN = "/run/systemd/system"
DEFAULT_DRIVER = "/usr/local/bin/115driver"
class Error(Exception): pass

def regular(p):
    if p.is_symlink() or (p.exists() and not p.is_file()):
        raise Error("Refusing non-regular file: " + str(p))
    if p.exists() and p.stat().st_nlink != 1:
        raise Error("Refusing hard-linked file: " + str(p))
    return p

def read(p):
    with regular(p).open(encoding="utf-8",newline="") as f: return f.read()

def aria_options(text):
    keys = {"dir", "rpc-secret", "rpc-listen-port", "enable-rpc", "on-download-complete"}
    result = {}
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s: continue
        k,v = (x.strip() for x in s.split("=", 1))
        if k not in keys: continue
        if k in result: raise Error("Duplicate aria2 option: " + k)
        result[k] = v
    return result

def hook_text(text):
    opts = aria_options(text)
    if "on-download-complete" in opts:
        if opts["on-download-complete"] == HOOK: return text
        raise Error("Existing different completion hook: chain manually; no replacement")
    return text + ("" if text.endswith("\n") else "\n") + "\n# 115 workflow\non-download-complete=" + HOOK + "\n"

def sync_secret(text, secret, replace=False):
    # Never source an EnvironmentFile as a shell script. Refuse ambiguous multiline files.
    if re.search(r"\\\r?\n", text):
        raise Error("Multiline environment file: configure RPC secret manually")
    for line in text.splitlines():
        clean=line.strip()
        if not clean or clean.startswith(("#",";")): continue
        if "=" not in clean: raise Error("Complex environment file; edit RPC secret manually")
        raw=clean.split("=",1)[1].strip()
        if raw.startswith(('"',"'")) and (len(raw)<2 or not raw.endswith(raw[0])):
            raise Error("Multiline environment value; edit RPC secret manually")
    pattern = re.compile(r"^[ \t]*ARIA2_RPC_SECRET[ \t]*=", re.M)
    matches = list(pattern.finditer(text))
    if len(matches)>1: raise Error("Duplicate ARIA2_RPC_SECRET assignments")
    if matches and not replace: return text
    if not secret: raise Error("aria2 rpc-secret missing or empty; configure manually")
    if any(ord(ch)<32 or ord(ch)==127 for ch in secret): raise Error("Unsupported control character in RPC secret")
    value = 'ARIA2_RPC_SECRET="' + secret.replace("\\","\\\\").replace('"','\\"') + '"'
    if matches:
        # Existing shell-style assignment must be one line; ambiguous quoting is manual.
        lines=text.splitlines(keepends=True)
        for i,line in enumerate(lines):
            if re.match(r"^\s*ARIA2_RPC_SECRET\s*=",line):
                raw=line.split("=",1)[1].strip()
                if raw.startswith(('"',"'")) and (len(raw)<2 or not raw.endswith(raw[0])):
                    raise Error("Multiline secret assignment: edit manually")
                lines[i]=value+"\n"; return "".join(lines)
    return text.rstrip("\n")+"\n"+value+"\n"

def fresh_config(template,opts,driver,remote):
    mapping={}
    if opts.get("dir"): mapping["download_root"]=opts["dir"]
    if opts.get("rpc-listen-port"):
        port=opts["rpc-listen-port"]
        if not port.isdecimal() or not 1<=int(port)<=65535: raise Error("Invalid RPC port")
        mapping["rpc_url"]="http://127.0.0.1:"+port+"/jsonrpc"
    if driver: mapping["driver"]=driver
    if remote: mapping["remote_dir"]=remote
    for key,value in mapping.items():
        template,n=re.subn(r"^"+key+r"\s*=.*$",lambda _:key+" = "+json.dumps(value,ensure_ascii=False),template,flags=re.M)
        if n!=1: raise Error("Invalid configuration template")
    # A customized source template must never silently activate a first install.
    for key,value in (("dry_run","true"),("delete_after_verify","false"),("disk_guard","false"),("source_delete_after_verify","false")):
        template,n=re.subn(r"^"+key+r"\s*=.*$",key+" = "+value,template,flags=re.M)
        if n!=1: raise Error("Invalid configuration template")
    return template

def validate_config(data):
    # Existing runtime validator; temporary file only, no DB access.
    with tempfile.NamedTemporaryFile() as f:
        f.write(data.encode()); f.flush()
        c=workflow.config(f.name)
    root=Path(c["download_root"])
    if not root.is_dir(): raise Error("Download directory does not exist: "+str(root))
    return c

def atomic_write(p,data,mode,owner=None):
    regular(p)
    with tempfile.NamedTemporaryFile(dir=p.parent, prefix=".115-install-",delete=False) as f:
        tmp=Path(f.name)
        try:
            os.fchmod(f.fileno(),mode)
            if owner is not None: os.fchown(f.fileno(),*owner)
            f.write(data); f.flush(); os.fsync(f.fileno())
            os.replace(tmp,p)
        finally:
            if tmp.exists(): tmp.unlink()

def same_file(p,data,mode):
    regular(p)
    return p.exists() and p.read_bytes()==data and stat.S_IMODE(p.stat().st_mode)==mode and p.stat().st_uid==0 and p.stat().st_gid==0

def systemctl(*args,check=True):
    return subprocess.run(["systemctl",*args],check=check,capture_output=True,text=True)

def probe_rpc(c,secret):
    # Credentials are passed in JSON body over loopback, never printed or exported to subprocess.
    old=os.environ.get("ARIA2_RPC_SECRET")
    try:
        os.environ["ARIA2_RPC_SECRET"]=secret
        r=workflow.rpc(c,"getGlobalStat")
        if not isinstance(r,dict): raise Error("Unexpected RPC response")
        a,w=int(r["numActive"]),int(r["numWaiting"])
        if min(a,w)<0: raise Error("Unexpected RPC response")
        return a,w
    finally:
        if old is None: os.environ.pop("ARIA2_RPC_SECRET",None)
        else: os.environ["ARIA2_RPC_SECRET"]=old

def rpc_check(c,opts):
    if opts.get("enable-rpc","false")!="true":
        raise Error("Aria2 RPC is not enabled in its config")
    port=opts.get("rpc-listen-port","6800")
    if c["rpc_url"]!="http://127.0.0.1:"+port+"/jsonrpc":
        raise Error("Workflow RPC URL differs from detected Aria2 port; update "+CONF)
    if not opts.get("rpc-secret"):
        raise Error("Aria2 rpc-secret missing; configure a secret first")
    try:
        return probe_rpc(c,opts["rpc-secret"])
    except (OSError,workflow.Problem,ValueError,KeyError,TypeError):
        raise Error("Read-only Aria2 RPC authentication check failed; check active service and configured secret") from None

def setup(args):
    if not args.dry_run and os.geteuid()!=0: raise Error("Run as root")
    if not args.dry_run and not Path(SYSTEMD_RUN).is_dir(): raise Error("systemd required")
    conf,env=Path(CONF),Path(ENV)
    existing=regular(conf).exists()
    ac=Path(args.aria2_conf)
    orig=read(ac) if regular(ac).exists() else None
    if (args.configure_aria2 or args.sync_rpc_secret) and orig is None: raise Error("Aria2 configuration not found")
    opts=aria_options(orig) if orig is not None else {}
    if existing and args.remote_dir: raise Error("Existing config preserved; edit "+CONF+" instead of --remote-dir")
    driver=shutil.which("115driver") or DEFAULT_DRIVER
    cfg=read(conf) if existing else fresh_config(read(SOURCE/"config.toml"),opts,driver,args.remote_dir)
    c=validate_config(cfg)
    driver_file=Path(c["driver"])
    driver_data=None
    if not driver_file.is_file() or not os.access(driver_file,os.X_OK):
        if driver_file.exists() or driver_file.is_symlink():
            raise Error("Configured driver exists but is not executable; repair manually")
        if str(driver_file)!=DEFAULT_DRIVER:
            raise Error("Configured custom driver is missing; update "+CONF+" or restore binary")
        driver_data=driver_bundle.payload(SOURCE/"vendor")
        print("115driver: install verified bundled upstream build "+driver_bundle.VERSION)
    else:
        print("115driver: preserve existing executable "+str(driver_file))
    if args.configure_aria2:
        if not opts.get("dir") or Path(opts["dir"])!=Path(c["download_root"]):
            raise Error("Aria2 dir differs from workflow download_root, or missing explicit dir")
        new_aria=hook_text(orig)
        if not args.dry_run:
            p=systemctl("show",args.aria2_service,"-p","LoadState","-p","User","-p","DynamicUser",check=False)
            props=dict(line.split("=",1) for line in p.stdout.splitlines() if "=" in line)
            if p.returncode or props.get("LoadState")!="loaded" or props.get("User") not in ("","root","0") or props.get("DynamicUser")=="yes":
                raise Error("Aria2 service is missing or not root-operated; manual integration required")
    else: new_aria=orig
    env_old=read(env) if regular(env).exists() else read(SOURCE/"environment.example")
    env_new=env_old
    if args.sync_rpc_secret or (not getattr(args,"one_click",False) and args.configure_aria2 and opts.get("rpc-secret")):
        env_new=sync_secret(env_old,opts.get("rpc-secret",""),args.sync_rpc_secret)
    if c["disk_guard"] and not re.search(r"^[ \t]*ARIA2_RPC_SECRET[ \t]*=.+",env_new,re.M):
        print("WARNING: disk_guard enabled but RPC secret not configured in environment; check authentication")
    if opts.get("dir") and Path(opts["dir"])!=Path(c["download_root"]):
        print("WARNING: Aria2 dir differs from workflow download_root; check both configurations")
    if opts.get("rpc-listen-port") and c["rpc_url"]!="http://127.0.0.1:"+opts["rpc-listen-port"]+"/jsonrpc":
        print("WARNING: configured RPC URL may differ from Aria2 port; check "+CONF)
    if getattr(args,"one_click",False) and args.sync_rpc_secret:
        if opts.get("enable-rpc","false")!="true" or not opts.get("rpc-secret"):
            raise Error("Aria2 enable-rpc=true and nonempty rpc-secret required")
        if c["rpc_url"]!="http://127.0.0.1:"+opts.get("rpc-listen-port","6800")+"/jsonrpc":
            raise Error("RPC URL mismatch; update "+CONF)
        if not args.dry_run and getattr(args,"aria2_running",False):
            rpc_check(c,opts)
            print("Aria2 RPC authentication: OK (read-only)")
        else: print("Aria2 RPC authentication: pending (preview or inactive service)")
    files={}
    if driver_data is not None: files[driver_file]=(driver_data,0o755)
    for name in ("workflow.py","hook.sh","source_cleanup.py"):
        files[Path(APP)/name]=((SOURCE/name).read_bytes(),0o755)
    files[Path(BIN)]=((SOURCE/"launcher.sh").read_bytes(),0o755)
    for name in UNITS:
        files[Path(UNIT_DIR)/name]=((SOURCE/"systemd"/name).read_bytes(),0o644)
    files[conf]=(conf.read_bytes() if existing else cfg.encode(),0o600)
    files[env]=(env.read_bytes() if env.exists() and env_new==env_old else env_new.encode(),0o600)
    prior_units=(Path(UNIT_DIR)/WORKER).exists()
    changes=[(p,data,mode) for p,(data,mode) in files.items() if not same_file(p,data,mode)]
    aria_change=new_aria!=orig
    print("Mode:", "upgrade (existing config and queue retained)" if existing else "fresh (dry-run defaults)")
    print("Active configuration:",CONF,"\nEnvironment:",ENV,"\nDownload directory:",c["download_root"],"\nRemote directory:",c["remote_dir"])
    print("dry_run:",c["dry_run"],"delete_after_verify:",c["delete_after_verify"],"disk_guard:",c["disk_guard"])
    if env_new!=env_old: print("RPC secret synchronization: planned (value hidden)")
    elif args.sync_rpc_secret: print("RPC secret already synchronized (value hidden)")
    if args.configure_aria2: print("Hook:", "append with backup" if aria_change else "already configured")
    if args.dry_run:
        for p,_,_ in changes: print("WOULD INSTALL:",p)
        print("No system files, services, queues or network modified.")
        return
    backup=None
    for p,mode in ((Path(APP),0o755),(Path(CONF).parent,0o700),(Path(STATE),0o700)):
        if p.is_symlink() or (p.exists() and not p.is_dir()): raise Error("Unsafe directory: "+str(p))
        p.mkdir(parents=True,exist_ok=True); os.chown(p,0,0); p.chmod(mode)
    Path(BIN).parent.mkdir(parents=True,exist_ok=True)
    if driver_data is not None: driver_file.parent.mkdir(parents=True,exist_ok=True)
    if any(p.exists() for p,_,_ in changes) or aria_change:
        base=Path(STATE)/"install-backups"
        if base.is_symlink() or (base.exists() and not base.is_dir()): raise Error("Unsafe backup directory")
        base.mkdir(mode=0o700,exist_ok=True); base.chmod(0o700)
        backup=Path(tempfile.mkdtemp(prefix=datetime.datetime.now().strftime("%Y%m%d-%H%M%S-"),dir=base))
        for p in [p for p,_,_ in changes if p.exists()]+([ac] if aria_change else []):
            dest=backup/p.relative_to("/")
            dest.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(p,dest)
        print("Backup:",backup)
    touched=[]
    aria_written=False
    def restore():
        # Roll back only files changed by this installer; never touch DB/downloads.
        for p in reversed(touched):
            old=backup/p.relative_to("/") if backup else None
            if old and old.exists(): atomic_write(p,old.read_bytes(),stat.S_IMODE(old.stat().st_mode))
            elif p.exists(): p.unlink()
        if aria_written and backup:
            old=backup/ac.relative_to("/")
            s=ac.stat()
            atomic_write(ac,old.read_bytes(),stat.S_IMODE(old.stat().st_mode),(s.st_uid,s.st_gid))
        systemctl("daemon-reload",check=False)
    try:
        for p,data,mode in changes:
            if driver_data is not None and p==driver_file and p.exists(): raise Error("Driver appeared during installation; retry")
            atomic_write(p,data,mode)
            touched.append(p)
        if aria_change:
            st=ac.stat()
            atomic_write(ac,new_aria.encode(),stat.S_IMODE(st.st_mode),(st.st_uid,st.st_gid))
            aria_written=True
        if driver_data is not None:
            result=subprocess.run([str(driver_file),"--version"],capture_output=True,text=True,timeout=15)
            if result.returncode or result.stdout.strip()!="115driver version "+driver_bundle.VERSION:
                raise Error("Installed driver version check failed")
        systemctl("daemon-reload")
    except (OSError,subprocess.SubprocessError,Error):
        restore(); raise
    # Don't restart existing active upload automatically. Unit files reloaded, runtime unchanged.
    if not existing and not prior_units:
        systemctl("enable",WORKER,TIMER)
        systemctl("start",WORKER,TIMER)
    elif args.restart_workflow:
        if not prior_units: systemctl("enable",WORKER,TIMER)
        systemctl("restart",WORKER,TIMER)
    elif not prior_units:
        print("Retained configuration found. Run with --restart-workflow when ready to enable and start services.")
    else:
        print("Existing services not restarted or enabled/disabled; restart when upload is idle.")
    if aria_change:
        if (getattr(args,"one_click",False) and getattr(args,"aria2_running",False)
                and args.sync_rpc_secret and not getattr(args,"no_restart_aria2",False)):
            try: active,waiting=rpc_check(c,opts)
            except Error:
                print("Hook saved; RPC check failed. Restart Aria2 manually when idle.")
            else:
                if active or waiting:
                    print("Hook saved; active/waiting downloads detected. Restart manually when idle.")
                else:
                    systemctl("restart",args.aria2_service)
                    # Service startup may briefly precede RPC availability.
                    import time
                    for _ in range(8):
                        try: rpc_check(c,opts); break
                        except Error: time.sleep(1)
                    else: raise Error("Aria2 restarted but RPC check failed; inspect service")
                    print("Aria2 restarted while queue was idle; RPC verified.")
        else: print("Hook saved. Restart "+args.aria2_service+" manually when downloads are idle.")
    elif not args.configure_aria2: print("Aria2 unchanged. Hook:",HOOK)
    print("Check: 115-workflow status; systemctl status "+WORKER+"; systemctl list-timers "+TIMER)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run",action="store_true",help="preview; no writes or service changes")
    p.add_argument("--aria2-conf",help="explicit path; defaults to discovered effective config")
    p.add_argument("--aria2-service",help="explicit systemd service; auto-discovered by default")
    p.add_argument("--configure-aria2",dest="configure_aria2",action="store_true",default=True,help="safe hook setup (default)")
    p.add_argument("--no-configure-aria2",dest="configure_aria2",action="store_false")
    p.add_argument("--sync-rpc-secret",dest="sync_rpc_secret",action="store_true",default=True,help="sync RPC secret from config (default)")
    p.add_argument("--keep-rpc-secret",dest="sync_rpc_secret",action="store_false",help="preserve existing RPC secret")
    p.add_argument("--no-restart-aria2",action="store_true",help="never restart Aria2; apply hook manually")
    p.add_argument("--remote-dir",help="remote destination on new installation only")
    p.add_argument("--restart-workflow",action="store_true",help="restart existing workflow; use only when idle")
    a=p.parse_args()
    if a.aria2_conf and not Path(a.aria2_conf).is_absolute(): p.error("--aria2-conf must be absolute")
    a.one_click=True
    def execute():
        if a.configure_aria2 or a.sync_rpc_secret:
            a.aria2_service,a.aria2_conf,a.aria2_running=aria_discovery.discover(systemctl,a.aria2_service,a.aria2_conf)
            print("Detected Aria2 service:",a.aria2_service)
            print("Detected Aria2 config:",a.aria2_conf)
        else:
            a.aria2_conf=str(Path(a.aria2_conf or "/etc/aria2/aria2.conf").resolve())
            a.aria2_service=a.aria2_service or "aria2.service"
            a.aria2_running=False
        setup(a)
    try:
        if a.dry_run: execute()
        else:
            if os.geteuid()!=0: raise Error("Run as root")
            with open("/run/aria2-115-workflow-install.lock","a") as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                execute()
    except (Error,driver_bundle.BundleError,aria_discovery.DiscoveryError,workflow.Problem,OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError) as e:
        # Avoid raw parser/subprocess detail which could contain credentials.
        print("Installation failed:",str(e) if isinstance(e,(Error,workflow.Problem,driver_bundle.BundleError,aria_discovery.DiscoveryError)) else type(e).__name__)
        raise SystemExit(1)
if __name__=="__main__": main()
