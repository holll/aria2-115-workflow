"""Opt-in AList source cleanup. No source URL secrets are stored."""
import json
import os
import re
import stat
import time
import urllib.parse as u
import urllib.request as r
from pathlib import Path

class SourceError(Exception): pass

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
 job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
 origin TEXT, path TEXT, state TEXT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0, next_at REAL NOT NULL DEFAULT 0,
 error TEXT, intent TEXT, updated REAL NOT NULL
);
"""
DEFAULTS = dict(source_delete_after_verify=False, source_alist_url="",
    source_allowed_roots=[],
    source_max_attempts=5, source_retry_seconds=60)

def origin(url):
    try:
        p=u.urlsplit(url)
        if p.scheme!="https" or not p.hostname or p.username is not None or p.password is not None:
            raise ValueError()
        host=p.hostname
        if not re.fullmatch(r"[a-z0-9.-]+",host): raise ValueError()
        return "https://"+host+((":"+str(p.port)) if p.port not in (None,443) else "")
    except (ValueError,TypeError,AttributeError):
        raise SourceError("source requires a valid HTTPS origin") from None

def canonical(path):
    if not isinstance(path,str) or not path.startswith("/") or path=="/":
        raise SourceError("invalid source path")
    if any(x in ("",".","..") for x in path[1:].split("/")) or "\\" in path or any(ord(x)<32 or ord(x)==127 for x in path) or re.search(r"%[0-9a-fA-F]{2}",path):
        raise SourceError("unsafe source path")
    return path

def configure(c):
    for k,v in DEFAULTS.items(): c.setdefault(k,v)
    if type(c["source_delete_after_verify"]) is not bool: raise SourceError("invalid source_delete_after_verify")
    configured=c["source_alist_url"]
    if configured and configured!=origin(configured): raise SourceError("source_alist_url must be an HTTPS origin without a trailing slash")
    roots=c["source_allowed_roots"]
    if not isinstance(roots,list): raise SourceError("invalid source_allowed_roots")
    for root in roots: canonical(root)
    for k in ("source_max_attempts","source_retry_seconds"):
        if type(c[k]) is not int or c[k]<=0: raise SourceError("invalid "+k)
    if c["source_delete_after_verify"] and (not configured or not roots or not c["delete_after_verify"]):
        raise SourceError("source cleanup requires origin, allowed roots and delete_after_verify=true")
    return c

def identity(c,url,name):
    if not isinstance(url,str) or any(ord(x)<32 or ord(x)==127 for x in url):
        raise SourceError("invalid source URL")
    o=origin(url)
    p=u.urlsplit(url)
    if o!=c["source_alist_url"] or not p.path.startswith("/d/") or p.fragment:
        raise SourceError("URL is not an allowed AList /d/ source")
    raw=p.path[2:]
    if re.search(r"%(?:2f|5c)",raw,re.I) or re.search(r"%(?![0-9a-fA-F]{2})",raw):
        raise SourceError("ambiguous URL encoding")
    try: path=canonical(u.unquote(raw,errors="strict"))
    except UnicodeError: raise SourceError("invalid UTF-8 URL") from None
    if not any(path.startswith(x+"/") for x in c["source_allowed_roots"]):
        raise SourceError("source outside allowed roots")
    if path.rsplit("/",1)[1]!=name:
        raise SourceError("source filename differs from local file")
    return o,path

def secret(name):
    if name in os.environ: return os.environ[name]
    # Hook/CLI may not inherit systemd's environment. Never source shell code.
    p=Path("/etc/aria2-115-workflow/environment")
    try:
        s=p.stat(follow_symlinks=False)
        if not stat.S_ISREG(s.st_mode) or s.st_uid!=0 or s.st_mode&0o077: return ""
        lines=p.read_text().splitlines()
    except OSError: return ""
    value=""
    for line in lines:
        m=re.fullmatch(r"\s*"+name+r"\s*=\s*(.*?)\s*",line)
        if not m: continue
        v=m[1]
        if v.startswith('"') and v.endswith('"'):
            value=re.sub(r'\\([\\"$\x60])',r'\1',v[1:-1])
        elif v.startswith("'") and v.endswith("'"): value=v[1:-1]
        elif not v.startswith(('"',"'")): value=v
        else: return ""
    return value

def setrow(d,id,state,**kw):
    kw.update(state=state,updated=time.time())
    with d: d.execute("UPDATE sources SET "+",".join(k+"=?" for k in kw)+" WHERE job_id=?",(*kw.values(),id))

def capture(c,d,j,rpc):
    row=d.execute("SELECT state FROM sources WHERE job_id=?",(j["id"],)).fetchone()
    if not row or row[0] not in ("capture","unresolved") or c["dry_run"] or not c["source_delete_after_verify"]: return
    try:
        s=rpc(c,"tellStatus",j["gid"],["gid","status","files"])
        if s.get("gid")!=j["gid"] or s.get("status")!="complete": raise SourceError("aria2 completion result unavailable")
        files=s.get("files")
        if not isinstance(files,list) or len(files)!=1: raise SourceError("source requires a single-file task")
        f=files[0]
        if f.get("path")!=j["path"] or int(f.get("length",-1))!=j["size"] or int(f.get("completedLength",-1))!=j["size"]:
            raise SourceError("aria2 file identity mismatch")
        uris=f.get("uris")
        if not isinstance(uris,list) or not uris: raise SourceError("aria2 source URI unavailable")
        # Every listed URI must resolve to the same permitted path; mixed mirrors are ambiguous.
        ids={identity(c,item.get("uri"),Path(j["path"]).name) for item in uris}
        if len(ids)!=1: raise SourceError("ambiguous source URLs")
        o,p=ids.pop()
        with d: d.execute("UPDATE sources SET origin=?,path=?,state='pending',error=NULL,updated=? WHERE job_id=? AND state IN ('capture','unresolved')",(o,p,time.time(),j["id"]))
    except Exception as e:
        err=str(e) if isinstance(e,SourceError) else "aria2 source lookup failed"
        with d: d.execute("UPDATE sources SET state='unresolved',error=?,updated=? WHERE job_id=? AND state IN ('capture','unresolved')",(err,time.time(),j["id"]))

class NoRedirect(r.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

class Client:
    def __init__(self,c):
        self.c=c
        self.token=secret("ALIST_TOKEN")
        if not self.token or any(ord(x)<32 or ord(x)==127 for x in self.token):
            raise SourceError("ALIST_TOKEN missing or invalid")
        self.opener=r.build_opener(r.ProxyHandler({}),NoRedirect())
    def api(self,endpoint,body):
        req=r.Request(self.c["source_alist_url"]+"/api/fs/"+endpoint,json.dumps(body).encode(),
                      {"Content-Type":"application/json","Authorization":self.token})
        try:
            with self.opener.open(req,timeout=self.c["query_timeout"]) as f:
                raw=f.read(16*1024*1024+1)
            if len(raw)>16*1024*1024: raise SourceError("AList API response too large")
            result=json.loads(raw)
        except (OSError,ValueError): raise SourceError("AList API transport/JSON failure: "+endpoint) from None
        if not isinstance(result,dict) or type(result.get("code")) is not int or result["code"]!=200:
            raise SourceError("AList API rejected: "+endpoint)
        return result.get("data")
    def entry(self,path):
        parent,name=path.rsplit("/",1)
        data=self.api("list",dict(path=parent,password="",page=1,per_page=0,refresh=True))
        if not isinstance(data,dict): raise SourceError("invalid source list")
        files=data.get("content")
        if files is None and data.get("total")==0: files=[]
        if not isinstance(files,list) or type(data.get("total")) is not int or data["total"]!=len(files):
            raise SourceError("incomplete source listing")
        if any(not isinstance(x,dict) or not isinstance(x.get("name"),str) for x in files):
            raise SourceError("invalid source listing entry")
        hits=[x for x in files if x["name"]==name]
        if len(hits)>1: raise SourceError("duplicate source names")
        if not hits: return None
        obj=self.api("get",dict(path=path,password="",page=1,per_page=0,refresh=True))
        if not isinstance(obj,dict) or obj.get("name")!=name or obj.get("is_dir") is not False or type(obj.get("size")) is not int:
            raise SourceError("invalid source metadata or source is a directory")
        if hits[0].get("is_dir") is not False or hits[0].get("size")!=obj["size"]:
            raise SourceError("source listing and metadata disagree")
        return obj
    def remove(self,path):
        parent,name=path.rsplit("/",1)
        self.api("remove",dict(dir=parent,names=[name]))

def snapshot(obj):
    # No content hash or credential required; retain metadata for interrupted deletes.
    return json.dumps({k:obj.get(k) for k in ("name","size","is_dir","modified","created","id","provider")},sort_keys=True,ensure_ascii=False)

def same_intent(old,snap):
    # V1.1.0 persisted an additional sha1 field. Compare the remaining metadata.
    value=json.loads(old)
    if not isinstance(value,dict): return False
    value.pop("sha1",None)
    return value==json.loads(snap)

def completed(j):
    return j["state"]=="completed" and type(j["size"]) is int and j["size"]>0

def process(c,d,j,s,notify):
    if c["dry_run"] or not c["source_delete_after_verify"] or not c["delete_after_verify"]: return
    attempt=s["attempts"]+1
    try:
        if not completed(j):
            raise SourceError("job must be completed with a positive recorded local size")
        o,p=identity(c,s["origin"]+"/d"+u.quote(s["path"],safe="/"),Path(j["path"]).name)
        if o!=s["origin"] or p!=s["path"]: raise SourceError("source identity mismatch")
        cli=Client(c)
        obj=cli.entry(p)
        if obj is None:
            # Missing after a durable delete intent can be reconciled; otherwise not our deletion.
            setrow(d,j["id"],"done" if s["intent"] else "missing",attempts=attempt,error=None)
            return
        snap=snapshot(obj)
        if s["intent"] and not same_intent(s["intent"],snap): raise SourceError("source changed after removal intent; manual review required")
        if obj["size"]!=j["size"]: raise SourceError("source size differs from recorded local size")
        # Commit before issuing the non-conditional delete; recovery can distinguish ambiguity.
        setrow(d,j["id"],"removing",attempts=attempt,intent=snap,error=None)
        cli.remove(p)
        if cli.entry(p) is not None: raise SourceError("source removal not yet confirmed")
        setrow(d,j["id"],"done",attempts=attempt,error=None)
        notify(c,"文件搬运完成且 AList 源文件已清理: "+Path(j["path"]).name)
    except Exception as e:
        err=str(e) if isinstance(e,SourceError) else "source cleanup failed ("+type(e).__name__+")"
        wait=min(3600,c["source_retry_seconds"]*2**min(attempt-1,10))
        setrow(d,j["id"],"failed" if attempt>=c["source_max_attempts"] else "retry",attempts=attempt,next_at=time.time()+wait,error=err)
        if attempt>=c["source_max_attempts"]: notify(c,"AList 源文件清理失败: 任务 "+str(j["id"]))

def bind(c,d,id,url,confirm):
    if not c["source_delete_after_verify"]: raise SourceError("source cleanup is disabled")
    j=d.execute("SELECT * FROM jobs WHERE id=?",(id,)).fetchone()
    if not j or not completed(j):
        raise SourceError("historical job must be completed with a positive recorded local size")
    o,p=identity(c,url,Path(j["path"]).name)
    old=d.execute("SELECT * FROM sources WHERE job_id=?",(id,)).fetchone()
    if old and old["state"] not in ("capture","unresolved"): raise SourceError("source already bound; use source-retry for failures")
    if confirm:
        with d:
            d.execute("INSERT INTO sources(job_id,origin,path,state,updated) VALUES(?,?,?,'pending',?) ON CONFLICT(job_id) DO UPDATE SET origin=excluded.origin,path=excluded.path,state='pending',error=NULL,updated=excluded.updated WHERE sources.state IN ('capture','unresolved')",(id,o,p,time.time()))
    print(json.dumps(dict(id=id,source_origin=o,source_path=p,scheduled=bool(confirm),dry_run=c["dry_run"]),ensure_ascii=False))
