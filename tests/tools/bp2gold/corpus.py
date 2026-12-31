"""corpus.py: compile every BP2 source of the httpd repository on the target (BP2 /MACRO) and keep DEC's .MAC and the
log as the gold for tests/test_bp2c.py.

  RSX_ROOT   the build-root (default ~/Source/build-root); sources come from <root>/src/https
  BP2_GOLD   where the gold goes (default <root>/bp2-gold, where test_bp2c.py looks)
"""
import sys, pathlib, json, os, time
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from raw import Raw
import raw as RW, rsxtest as R
root = RW.ROOT / 'src/https'
out = pathlib.Path(os.environ.get('BP2_GOLD', RW.ROOT / 'bp2-gold'))
out.mkdir(parents=True, exist_ok=True)
srcs=sorted({p for d in ('src','tests','b2s','acme','asn1','certmgr','cgidemo','crypto','curl','rest','tls','weblib','x509') for p in (root/d).rglob('*.b2s')})
incs=sorted({p for p in root.rglob('*.inc')})
seen={}
for p in srcs+incs:
    seen.setdefault(p.name.lower(),[]).append(p)
dups={k:v for k,v in seen.items() if len(v)>1}
print('sources',len(srcs),'incs',len(incs),'dups',{k:[str(x.relative_to(root)) for x in v] for k,v in dups.items()}, flush=True)
f=R.open_files(RW.cfg.files, RW.cfg)
# target includes from the mount
tin = RW.ROOT / 'system/current/include/001001'          # harvested by tools/harvest.py
ups=[]
for p in srcs+incs:
    if p.name.lower() in dups and p!=dups[p.name.lower()][0]: continue
    ups.append(p)
ups+= [tin/n for n in ('bqtlib.b2s','inet.b2s') if (tin/n).exists()]
for p in ups:
    nm=p.name.upper()
    if len(nm.split('.')[0])>9: print('LONG',nm)
    # includes referencing LB:[1,1] are on the target; only stage local ones
    if p.parent==tin: continue
    f.put(p,'LB:[TESTME]%s'%nm)
print('uploaded',len(ups),flush=True)
r=Raw(); r.run('set def lb:[testme]')
res={}
for p in srcs:
    if p.name.lower() in dups and p!=dups[p.name.lower()][0]: continue
    n=p.stem
    t=time.time()
    o=r.run('bp2 %s/macro'%n,300)
    ok='Error' not in o and '?' not in o.replace('?','',0)
    try:
        f.get('LB:[TESTME]%s.MAC'%n.upper(), out/(n.lower()+'.mac')); got=True
    except Exception as e: got=False
    (out/(n.lower()+'.log')).write_text(o)
    res[n]=(got,round(time.time()-t))
    print(n,res[n],flush=True)
json.dump(res, open(out / 'result.json', 'w'))
r.close()
