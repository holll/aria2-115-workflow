#!/usr/bin/env python3
"""Single-file HTTP(S) completion queue; Python 3.11+, standard library only."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import logging
import os
from pathlib import Path
import posixpath
import re
import shutil
import sqlite3
import stat
import subprocess
import time
import tomllib
import urllib.request
import source_cleanup as source

LOG = logging.getLogger("workflow")
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
 id INTEGER PRIMARY KEY, gid TEXT NOT NULL, path TEXT NOT NULL,
 dev INTEGER NOT NULL, ino INTEGER NOT NULL, size INTEGER NOT NULL,
 mtime INTEGER NOT NULL, ctime INTEGER NOT NULL, target TEXT NOT NULL,
 state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
 next_at REAL NOT NULL DEFAULT 0, sha1 TEXT, error TEXT, updated REAL NOT NULL,
 UNIQUE(gid,path,dev,ino,size,mtime,ctime));
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY,value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS paused (gid TEXT PRIMARY KEY);
"""
class Problem(Exception): pass
class Auth(Problem): pass

def config(path):
    with open(path, "rb") as f:
        c = tomllib.load(f)
    root = Path(c["download_root"])
    if not root.is_absolute() or root == Path("/") or root.resolve() != root:
        raise Problem("download_root must be absolute, canonical, non-root")
    remote = c["remote_dir"]
    if not remote.startswith("/") or posixpath.normpath(remote) != remote:
        raise Problem("remote_dir must be canonical absolute path")
    if not (0 < c["min_free_gib"] < c["resume_free_gib"]):
        raise Problem("invalid disk thresholds")
    for k in ("max_attempts","retry_seconds","poll_seconds","upload_timeout","query_timeout"):
        if type(c[k]) is not int or c[k] <= 0:
            raise Problem("invalid " + k)
    for k in ("dry_run","delete_after_verify","disk_guard"):
        if type(c[k]) is not bool: raise Problem("invalid " + k)
    if not Path(c["driver"]).is_absolute() or not Path(c["database"]).is_absolute():
        raise Problem("driver/database must be absolute")
    if not isinstance(c["notify_command"],list) or not all(isinstance(x,str) for x in c["notify_command"]):
        raise Problem("invalid notify_command")
    try: return source.configure(c)
    except source.SourceError as e: raise Problem(str(e)) from None

def db(c):
    d = sqlite3.connect(c["database"], timeout=30)
    d.row_factory=sqlite3.Row
    d.execute("PRAGMA journal_mode=WAL")
    d.execute("PRAGMA synchronous=FULL")
    d.executescript(SCHEMA+source.SCHEMA)
    return d

def setting(d,k,default="0"):
    r=d.execute("SELECT value FROM settings WHERE key=?",(k,)).fetchone()
    return r[0] if r else default

def put(d,k,v):
    with d: d.execute("INSERT OR REPLACE INTO settings VALUES (?,?)",(k,str(v)))

@contextlib.contextmanager
def lock(c, name):
    with open(c["database"]+"."+name+".lock","a") as f:
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def fingerprint(s):
    return (s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)

def expected(j):
    return tuple(j[k] for k in ("dev","ino","size","mtime","ctime"))

@contextlib.contextmanager
def parent_fd(c,path):
    root=Path(c["download_root"])
    p=Path(path)
    if str(p)!=path or not p.is_absolute() or ".." in p.parts or p==root or not p.is_relative_to(root):
        raise Problem("path outside root")
    flags=os.O_DIRECTORY|os.O_RDONLY|os.O_NOFOLLOW
    fd=os.open("/",flags)
    try:
        for part in p.parent.parts[1:]:
            nxt=os.open(part,flags,dir_fd=fd)
            os.close(fd); fd=nxt
        yield fd,p.name
    finally: os.close(fd)

def checked(fd,name,j=None):
    s=os.stat(name,dir_fd=fd,follow_symlinks=False)
    if not stat.S_ISREG(s.st_mode) or s.st_nlink!=1 or s.st_size<=0 or name.endswith(".aria2"):
        raise Problem("not a nonempty single-link regular download")
    try: os.stat(name+".aria2",dir_fd=fd,follow_symlinks=False)
    except FileNotFoundError: pass
    else: raise Problem("aria2 control file present")
    if j is not None and fingerprint(s)!=expected(j):
        raise Problem("local file identity changed")
    return s

def enqueue(c,d,gid,count,path):
    if count!=1 or not re.fullmatch(r"[0-9a-fA-F]{16}",gid):
        raise Problem("only single-file downloads with valid GID supported")
    with parent_fd(c,path) as (fd,name):
        s=checked(fd,name)
        with d:
            cur=d.execute("INSERT OR IGNORE INTO jobs(gid,path,dev,ino,size,mtime,ctime,target,updated) VALUES(?,?,?,?,?,?,?,?,?)",
                (gid,path,*fingerprint(s),c["remote_dir"],time.time()))
            if cur.rowcount and c.get("source_delete_after_verify",False):
                d.execute("INSERT INTO sources(job_id,state,updated) VALUES(?,'capture',?)",(cur.lastrowid,time.time()))
                new_id=cur.lastrowid
            else: new_id=None
    if new_id is not None:
        source.capture(c,d,d.execute("SELECT * FROM jobs WHERE id=?",(new_id,)).fetchone(),rpc)

def driver_env():
    env=os.environ.copy()
    proxy=env.pop("WORKFLOW_DRIVER_PROXY","")
    if proxy:
        for k in ("HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy"):
            env[k]=proxy
        env["NO_PROXY"]=env["no_proxy"]="localhost,127.0.0.1,::1"
    return env

def call(c,*args,timeout=None):
    try:
        p=subprocess.run([c["driver"],"--json",*args],env=driver_env(),capture_output=True,
                         timeout=timeout or c["query_timeout"],check=False)
    except (OSError,subprocess.TimeoutExpired): raise Problem("115driver execution failed or timed out") from None
    if p.returncode==2: raise Auth("115driver authentication failed")
    try: r=json.loads(p.stdout)
    except (ValueError,UnicodeError): raise Problem("invalid 115driver JSON") from None
    if not isinstance(r,dict) or r.get("success") is not True or r.get("code")!=0 or p.returncode!=0:
        raise Problem("115driver command failed: "+args[0])
    if not isinstance(r.get("data"),dict): raise Problem("invalid 115driver data")
    return r["data"]

def lookup(c,target,name):
    offset=0; hits=[]
    for _ in range(10000):
        r=call(c,"ls",target,"--limit","100","--offset",str(offset))
        files=r.get("files")
        if r.get("path")!=target or r.get("offset")!=offset or not isinstance(files,list) or type(r.get("has_more")) is not bool:
            raise Problem("invalid listing JSON")
        for f in files:
            if not isinstance(f,dict) or not isinstance(f.get("name"),str): raise Problem("invalid listing entry")
            if f["name"]==name: hits.append(f)
        if not r["has_more"]: break
        nxt=r.get("next_offset")
        if type(nxt) is not int or nxt<=offset: raise Problem("invalid pagination")
        offset=nxt
    else: raise Problem("listing page limit exceeded")
    if len(hits)>1: raise Problem("duplicate remote names")
    return hits[0] if hits else None

def verify(c,j,sha):
    name=Path(j["path"]).name
    entry=lookup(c,j["target"],name)
    if entry is None: return False
    r=call(c,"stat",posixpath.join(j["target"],name))
    if (r.get("name")!=name or r.get("is_dir") is not False
        or type(r.get("size")) is not int or r["size"]!=j["size"]
        or not isinstance(r.get("sha1"),str) or r["sha1"].lower()!=sha
        or not r.get("file_id") or r["file_id"]!=entry.get("file_id")):
        raise Problem("remote conflict or incomplete SHA1/size verification")
    return True

def update(d,j,state,**kw):
    kw.update(state=state,updated=time.time())
    with d: d.execute("UPDATE jobs SET "+",".join(k+"=?" for k in kw)+" WHERE id=?",(*kw.values(),j["id"]))

def notify(c,message):
    if c["dry_run"] or not c["notify_command"]: return
    try: subprocess.run([*c["notify_command"],message],timeout=20,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    except (OSError,subprocess.SubprocessError): LOG.warning("notification failed")

def hash_file(fd,name,j):
    with os.fdopen(os.open(name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=fd),"rb") as f:
        if fingerprint(os.fstat(f.fileno()))!=expected(j): raise Problem("local identity changed")
        h=hashlib.sha1()
        for chunk in iter(lambda:f.read(1024*1024),b""): h.update(chunk)
        if fingerprint(os.fstat(f.fileno()))!=expected(j): raise Problem("local file changed during hash")
    return h.hexdigest()

def process(c,d,j):
    if c["dry_run"]:
        with parent_fd(c,j["path"]) as (fd,name): checked(fd,name,j)
        LOG.info("dry-run job %d: would upload, verify, conditionally delete",j["id"])
        return
    attempt=j["attempts"]+1
    # A durable cleaning state allows recovery after unlink but before commit.
    cleaning=j["state"]=="cleaning"
    if not cleaning: update(d,j,"uploading",attempts=attempt,error=None)
    try:
        with parent_fd(c,j["path"]) as (fd,name):
            try: checked(fd,name,j)
            except FileNotFoundError:
                if cleaning and j["sha1"] and verify(c,j,j["sha1"]):
                    update(d,j,"completed",error=None); return
                raise
            sha=hash_file(fd,name,j)
            if not verify(c,j,sha):
                if cleaning: raise Problem("verified remote file disappeared")
                checked(fd,name,j)
                if fingerprint(os.stat(j["path"],follow_symlinks=False))!=expected(j): raise Problem("local path changed")
                call(c,"upload",j["path"],j["target"],timeout=c["upload_timeout"])
                if not verify(c,j,sha): raise Problem("remote file not visible yet")
            checked(fd,name,j)
            if not c["delete_after_verify"]:
                update(d,j,"verified",sha1=sha,error=None)
                notify(c,"115 上传并校验成功（保留本地）: "+name)
                return
            update(d,j,"cleaning",sha1=sha,attempts=attempt,error=None)
            cleaning=True
            # Recheck immediately before unlink using the pinned directory fd.
            checked(fd,name,j)
            if fingerprint(os.stat(j["path"],follow_symlinks=False))!=expected(j): raise Problem("local path changed")
            os.unlink(name,dir_fd=fd)
            os.fsync(fd)
            update(d,j,"completed",error=None)
            notify(c,"115 上传校验并清理完成: "+name)
    except (Problem,OSError,ValueError) as e:
        err=str(e) if isinstance(e,Problem) else type(e).__name__
        wait=min(3600,c["retry_seconds"]*2**min(attempt-1,10))
        state="cleaning" if cleaning else ("failed" if attempt>=c["max_attempts"] else "retry")
        update(d,j,state,attempts=attempt,next_at=time.time()+wait,error=err)
        LOG.warning("job %d: %s",j["id"],err)
        if isinstance(e,Auth): put(d,"paused","1")
        if attempt>=c["max_attempts"] or isinstance(e,Auth): notify(c,"115 工作流异常，任务 "+str(j["id"])+": "+err)

def cleanup_due(c,d,job_id=None):
    if c["dry_run"] or not c.get("source_delete_after_verify"): return
    rows=d.execute("""SELECT s.* FROM sources s JOIN jobs j ON j.id=s.job_id
        WHERE j.state='completed' AND s.state IN ('pending','retry','removing')
        AND s.next_at<=? AND (s.attempts<? OR s.state='removing')
        AND (? IS NULL OR s.job_id=?) ORDER BY s.job_id LIMIT 100""",
        (time.time(),c["source_max_attempts"],job_id,job_id)).fetchall()
    for item in rows:
        if setting(d,"paused")=="1": break
        job=d.execute("SELECT * FROM jobs WHERE id=?",(item["job_id"],)).fetchone()
        source.process(c,d,job,item,notify)

def remove_job(c,d,id,gid,confirm):
    if not confirm: raise Problem("require --confirm")
    try:
        with lock(c,"worker"), d:
            d.execute("BEGIN IMMEDIATE")
            job=d.execute("SELECT state FROM jobs WHERE id=? AND gid=?",(id,gid)).fetchone()
            if not job or job[0] not in ("pending","retry","failed","completed","verified"):
                raise Problem("wrong id/gid or unsafe state")
            src=d.execute("SELECT state FROM sources WHERE job_id=?",(id,)).fetchone()
            if src and (src[0]=="removing" or (job[0]=="completed" and src[0]!="done")):
                raise Problem("unfinished source cleanup")
            d.execute("DELETE FROM sources WHERE job_id=?",(id,))
            d.execute("DELETE FROM jobs WHERE id=?",(id,))
    except BlockingIOError:
        raise Problem("worker running; stop service when idle first") from None
    print("Removed queue record only:",id)

def table(d):
    print("  ID  UPLOAD     SOURCE      TRY     GiB  FILE")
    for i,state,src,n,size,path in d.execute("""SELECT j.id,j.state,coalesce(s.state,'-'),
        j.attempts,j.size,j.path FROM jobs j LEFT JOIN sources s ON s.job_id=j.id ORDER BY j.id"""):
        name="".join(ch if ch.isprintable() else "?" for ch in Path(path).name)
        print(f"{i:4}  {state:10} {src:11} {n:3} {size/2**30:7.2f}  {name}")

def worker(c,d,once):
    with lock(c,"worker"):
        if not c["dry_run"]:
            with d: d.execute("UPDATE jobs SET state='retry',next_at=0,attempts=MAX(0,attempts-1) WHERE state='uploading'")
        while True:
            if setting(d,"paused")!="1":
                cleanup_due(c,d)
                rows=d.execute("SELECT * FROM jobs WHERE state IN ('pending','retry','cleaning') AND next_at<=? AND attempts<? ORDER BY id LIMIT 100",(time.time(),c["max_attempts"])).fetchall()
                for j in rows:
                    if setting(d,"paused")=="1": break
                    try:
                        source.capture(c,d,j,rpc)
                        process(c,d,j)
                    except (Problem,OSError) as e: LOG.warning("dry-run job %d: %s",j["id"],type(e).__name__)
                    cleanup_due(c,d,j["id"])
            if once: return
            time.sleep(c["poll_seconds"])

def rpc(c,method,*args):
    url=c["rpc_url"]
    if not re.fullmatch(r"http://(?:127\.0\.0\.1|localhost|\[::1\]):\d+/jsonrpc",url):
        raise Problem("RPC must be loopback HTTP")
    token=source.secret("ARIA2_RPC_SECRET")
    params=(["token:"+token] if token else [])+list(args)
    req=urllib.request.Request(url,json.dumps(dict(jsonrpc="2.0",id=1,method="aria2."+method,params=params)).encode(),{"Content-Type":"application/json"})
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self,*args,**kwargs): return None
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    with opener.open(req,timeout=10) as resp: r=json.load(resp)
    if "error" in r or "result" not in r: raise Problem("aria2 RPC failed")
    return r["result"]

def guard(c,d):
    if not c["disk_guard"]: return
    free=shutil.disk_usage(c["download_root"]).free/2**30
    if c["dry_run"]:
        LOG.info("dry-run disk free %.2f GiB",free); return
    with lock(c,"disk"):
        low=free<c["min_free_gib"] or (setting(d,"disk_low")=="1" and free<c["resume_free_gib"])
        put(d,"disk_low",int(low))
        if low:
            # Only pause tasks that are active or waiting; never resume unrelated tasks.
            active=rpc(c,"tellActive",["gid","status"])
            offset=0
            while True:
                page=rpc(c,"tellWaiting",offset,100,["gid","status"])
                active.extend(page)
                if len(page)<100: break
                offset+=len(page)
            for item in active:
                if item["status"] not in ("active","waiting"): continue
                gid=item["gid"]
                # Record successful pauses only; crash between RPC and commit leaves manual recovery.
                rpc(c,"forcePause",gid)
                with d: d.execute("INSERT OR IGNORE INTO paused VALUES (?)",(gid,))
        elif free>=c["resume_free_gib"]:
            for row in d.execute("SELECT gid FROM paused").fetchall():
                gid=row[0]
                try:
                    status=rpc(c,"tellStatus",gid,["status"])["status"]
                    if status=="paused": rpc(c,"unpause",gid)
                except (Problem,OSError): continue
                with d: d.execute("DELETE FROM paused WHERE gid=?",(gid,))

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--config",default=os.environ.get("WORKFLOW_CONFIG","/etc/aria2-115-workflow/config.toml"))
    sub=parser.add_subparsers(dest="cmd",required=True)
    p=sub.add_parser("enqueue"); p.add_argument("gid");p.add_argument("count",type=int);p.add_argument("path")
    p=sub.add_parser("run");p.add_argument("--once",action="store_true")
    sub.add_parser("list").add_argument("--table",action="store_true")
    p=sub.add_parser("remove"); p.add_argument("id",type=int); p.add_argument("--gid",required=True); p.add_argument("--confirm",action="store_true")
    for x in ("status","pause","resume","guard","check","disk-paused","logs"): sub.add_parser(x)
    p=sub.add_parser("retry");p.add_argument("id",type=int,nargs="?")
    p=sub.add_parser("source-bind");p.add_argument("id",type=int);p.add_argument("url");p.add_argument("--confirm",action="store_true")
    p=sub.add_parser("source-retry");p.add_argument("id",type=int)
    sub.add_parser("source-list")
    a=parser.parse_args(); c=config(a.config)
    with contextlib.closing(db(c)) as d:
        if a.cmd=="enqueue": enqueue(c,d,a.gid,a.count,a.path)
        elif a.cmd=="run": worker(c,d,a.once)
        elif a.cmd=="guard": guard(c,d)
        elif a.cmd=="check":
            print("configuration OK; dry_run =",c["dry_run"],"; driver executable =",os.access(c["driver"],os.X_OK))
        elif a.cmd=="status":
            print(json.dumps({"dry_run":c["dry_run"],"paused":setting(d,"paused"),"disk_low":setting(d,"disk_low"),"jobs":dict(d.execute("SELECT state,count(*) FROM jobs GROUP BY state")),"source_enabled":c["source_delete_after_verify"],"sources":dict(d.execute("SELECT state,count(*) FROM sources GROUP BY state"))},ensure_ascii=False))
        elif a.cmd=="logs":
            subprocess.run(["journalctl","-u","aria2-115-workflow.service","-u","aria2-115-disk.service","-f"],check=False)
        elif a.cmd=="disk-paused":
            for row in d.execute("SELECT gid FROM paused"): print(row[0])
        elif a.cmd=="remove": remove_job(c,d,a.id,a.gid,a.confirm)
        elif a.cmd=="list" and a.table: table(d)
        elif a.cmd=="list":
            for row in d.execute("SELECT j.id,j.gid,j.path,j.target,j.state,j.size,j.attempts,j.error,s.origin AS source_origin,s.path AS source_path,COALESCE(s.state,'unbound') AS source_state,s.attempts AS source_attempts,s.error AS source_error FROM jobs j LEFT JOIN sources s ON s.job_id=j.id ORDER BY j.id"): print(json.dumps(dict(row),ensure_ascii=False))
        elif a.cmd=="source-list":
            for row in d.execute("SELECT job_id AS id,origin AS source_origin,path AS source_path,state AS source_state,attempts,error FROM sources ORDER BY job_id"): print(json.dumps(dict(row),ensure_ascii=False))
        elif a.cmd=="source-bind": source.bind(c,d,a.id,a.url,a.confirm)
        elif a.cmd=="source-retry":
            with d:
                cur=d.execute("UPDATE sources SET state='retry',attempts=0,next_at=0,error=NULL WHERE job_id=? AND state IN ('failed','retry')",(a.id,))
                if not cur.rowcount: raise Problem("source-retry requires a failed/retry source job")
        elif a.cmd in ("pause","resume"): put(d,"paused","1" if a.cmd=="pause" else "0")
        elif a.cmd=="retry":
            with d:
                sql="UPDATE jobs SET state=CASE WHEN state='cleaning' THEN 'cleaning' ELSE 'retry' END, attempts=0,next_at=0,error=NULL WHERE (state IN ('failed','retry') OR (state='cleaning' AND attempts>=?))"
                d.execute(sql+(" AND id=?" if a.id is not None else ""),((c["max_attempts"],) if a.id is None else (c["max_attempts"],a.id)))
if __name__=="__main__":
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    try: main()
    except (Problem,source.SourceError,OSError,sqlite3.Error,ValueError,KeyError) as e:
        LOG.error("%s",str(e) if isinstance(e,(Problem,source.SourceError)) else type(e).__name__)
        raise SystemExit(1)
