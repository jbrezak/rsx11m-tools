"""oracle.py NAME... : upload NAME.B2S files from bp2probe/, compile each with BP2 /MACRO on The target, fetch NAME.MAC."""
import os, sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from raw import Raw
import raw as RW
import rsxtest as R
P = pathlib.Path(os.environ.get("BP2_PROBE", "bp2probe"))      # NAME.b2s in, NAME.mac out
names=sys.argv[1:]
f = R.open_files(RW.cfg.files, RW.cfg)
for n in names: f.put(P/(n+'.b2s'), 'LB:[TESTME]%s.B2S'%n.upper())
r=Raw()
r.run('set def lb:[testme]')
for n in names:
    out=r.run('bp2 %s/macro'%n,240)
    if out.strip().strip('>').strip(): print(n, out.strip()[:600])
    f.get('LB:[TESTME]%s.MAC'%n.upper(), P/(n+'.mac'))
r.close()
