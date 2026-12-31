"""gcmp.py GOLD OURS [LINES]: compare two MACRO-11 listings the way test_bp2c does (comments and blanks dropped,
T-labels renumbered); prints IDENTICAL or a unified diff."""
import re,sys,difflib
def norm(t):
    out=[];names={}
    for l in t.replace('\r','').split('\n'):
        l=re.sub(r';.*','',l).rstrip()
        l=re.sub(r'\s+',' ',l.strip())
        if not l: continue
        out.append(l)
    txt='\n'.join(out)
    labs=re.findall(r'\bT\d+\b',txt)
    for x in labs:
        if x not in names: names[x]='Tn%d'%len(names)
    txt=re.sub(r'\bT\d+\b',lambda m:names[m.group(0)],txt)
    return txt.split('\n')
a=norm(open(sys.argv[1]).read()); b=norm(open(sys.argv[2]).read())
d=list(difflib.unified_diff(a,b,'gold','ours',lineterm='',n=2))
print('\n'.join(d[:int(sys.argv[3]) if len(sys.argv)>3 else 60]) if d else 'IDENTICAL')
