#!/usr/bin/env python3
import json,os,sys,hashlib
from pathlib import Path
a=sys.argv[2:]
assert sys.argv[1]=='--json'
root=Path(os.environ['FAKE_REMOTE'])
mode=os.environ.get('FAKE_MODE','')
def out(data): print(json.dumps(dict(success=True,code=0,data=data)))
def info(p):
    return dict(name=p.name,is_dir=False,size=p.stat().st_size,sha1=hashlib.sha1(p.read_bytes()).hexdigest(),file_id=p.name)
if mode=='auth':
    print('{"success":false,"code":2}');sys.exit(2)
if mode=='badjson':
    print('bad');sys.exit(0)
if a[0]=='ls':
    offset=int(a[a.index('--offset')+1])
    files=[info(x) for x in sorted(root.iterdir())][offset:offset+100]
    out(dict(path=a[1],files=files,offset=offset,has_more=len(files)==100,next_offset=offset+len(files)))
elif a[0]=='stat':
    r=info(root/Path(a[1]).name)
    if mode=='nohash': r.pop('sha1')
    out(r)
elif a[0]=='upload':
    p=Path(a[1]);(root/p.name).write_bytes(p.read_bytes())
    out(dict(local_path=str(p),remote_dir=a[2],size=p.stat().st_size))
else: sys.exit(5)
