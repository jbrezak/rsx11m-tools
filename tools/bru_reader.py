#!/usr/bin/env python3
"""DEC BRU file-oriented backup reader.

Supports SIMH, classic TPC, and fixed-512-byte forensic captures.  Record-
preserving containers are partitioned into independent BRU backup sets so FID
namespaces never leak across savesets.  Files-11 parsing is delegated to
ods1_reader.py.
"""
from __future__ import annotations
import argparse, fnmatch, gzip, hashlib, os, re, sqlite3, struct, sys
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ods1_reader

BLOCK=ods1_reader.BLOCK
DATA_TABLE_BYTES=48
DATA_SLOTS=8
DATA_DESC_BYTES=6
MAX_BRU_RECORD=5000
CONTROL_TAGS={b'UFD',b'HEA',b'DAT',b'EOF'}
ANSI_TAGS=(b'VOL1',b'HDR1',b'HDR2',b'EOF1',b'EOF2',b'EOV1',b'EOV2')

@dataclass
class TapeRecord:
    kind:str
    data:bytes
    offset:int
    @property
    def length(self): return len(self.data)

@dataclass
class DataDescriptor:
    fid:int; lbn:int; count:int

@dataclass
class BruBackupSet:
    name:str
    records:List[TapeRecord]=field(default_factory=list)
    date:str=''
    ordinal:int=1
    header_candidates:int=0
    data_records:int=0
    data_descriptors:int=0
    duplicate_writes:int=0
    conflicting_writes:int=0

@dataclass
class BruImage:
    path:str
    container:str
    raw:bytes
    records:List[TapeRecord]=field(default_factory=list)
    volume_id:str=''
    file_id:str=''
    backup_sets:List[BruBackupSet]=field(default_factory=list)
    @property
    def backup_set(self):
        return self.backup_sets[0].name if self.backup_sets else ''

# ---------- container ----------
def _read_input(path):
    opener=gzip.open if path.lower().endswith('.gz') else open
    with opener(path,'rb') as f: return f.read()

def _simh_consistent(buf,minimum=4):
    p=0; ok=0; n=len(buf)
    while ok<minimum and p+4<=n:
        size=struct.unpack_from('<I',buf,p)[0]
        if size==0: p+=4; ok+=1; continue
        if size==0xffffffff: ok+=1; break
        if size>(1<<20): return False
        trailer=p+4+size+(size&1)
        if trailer+4>n or struct.unpack_from('<I',buf,trailer)[0]!=size: return False
        p=trailer+4; ok+=1
    return ok>=minimum

def _read_simh_records(buf):
    out=[]; p=0; n=len(buf)
    while p+4<=n:
        start=p; size=struct.unpack_from('<I',buf,p)[0]; p+=4
        if size==0: out.append(TapeRecord('mark',b'',start)); continue
        if size==0xffffffff: out.append(TapeRecord('eom',b'',start)); break
        if p+size>n: raise ValueError(f'truncated SIMH record at offset {start}')
        data=buf[p:p+size]; p+=size+(size&1)
        if p+4>n: raise ValueError(f'missing SIMH trailer at offset {start}')
        trailer=struct.unpack_from('<I',buf,p)[0]; p+=4
        if trailer!=size: raise ValueError(f'SIMH length mismatch at offset {start}: {size} != {trailer}')
        out.append(TapeRecord('data',data,start))
    return out

def _tpc_consistent(buf,minimum=4):
    p=0; ok=0; n=len(buf); saw=False
    while ok<minimum and p+2<=n:
        size=struct.unpack_from('<H',buf,p)[0]; p+=2
        if size==0: ok+=1; continue
        if size==0xffff: ok+=1; break
        if size>MAX_BRU_RECORD and size not in (80,BLOCK): return False
        if p+size>n: return False
        saw=True; p += size+(size&1); ok+=1
    return saw and ok>=minimum

def _read_tpc_records(buf):
    out=[]; p=0; n=len(buf)
    while p+2<=n:
        start=p; size=struct.unpack_from('<H',buf,p)[0]; p+=2
        if size==0: out.append(TapeRecord('mark',b'',start)); continue
        if size==0xffff: out.append(TapeRecord('eom',b'',start)); break
        if p+size>n: raise ValueError(f'truncated TPC record at offset {start}')
        data=buf[p:p+size]; p+=size
        if size&1:
            if p>=n: raise ValueError(f'missing TPC pad byte at offset {start}')
            p+=1
        out.append(TapeRecord('data',data,start))
    return out

def _backup_date(raw):
    # BRUREAD2 searches columns 71..80 for "DECN", then reads the date/time
    # beginning fourteen characters before that marker.
    if len(raw)<80: return ''
    j=raw[70:80].find(b'DECN')
    if j<0: return ''
    p=56+j
    if p+13>len(raw): return ''
    s=raw[p:p+13].decode('ascii','replace')
    if not re.match(r'^\d{2}[A-Za-z]{3}\d{8}$',s): return ''
    return f'{s[0:2]}-{s[2:5]}-{s[5:7]} {s[7:9]}:{s[9:11]}:{s[11:13]}'

def _split_tape_files(records):
    files=[]; cur=[]
    for r in records:
        if r.kind=='data': cur.append(r)
        elif r.kind in ('mark','eom'):
            if cur: files.append(cur); cur=[]
            if r.kind=='eom': break
    if cur: files.append(cur)
    return files

def _looks_like_bru_payload(seg):
    if len(seg)<4: return False
    first=seg[0].data
    if first.startswith(ANSI_TAGS): return False
    tags=[]
    for r in seg[3:]:
        if len(r.data)==80 and r.data[:3] in CONTROL_TAGS: tags.append(r.data[:3])
    return b'UFD' in tags and b'HEA' in tags and b'DAT' in tags

def _read_labels_and_sets(image):
    if image.container in ('simh','tpc'):
        for r in image.records:
            if r.kind!='data': continue
            if len(r.data)>=10 and r.data[:4]==b'VOL1': image.volume_id=r.data[4:10].decode('ascii','replace').strip('\0 ')
            elif len(r.data)>=21 and r.data[:4]==b'HDR1': image.file_id=r.data[4:21].decode('ascii','replace').strip('\0 ')
        sets=[]
        for seg in _split_tape_files(image.records):
            if not _looks_like_bru_payload(seg): continue
            raw=seg[0].data
            name=raw[:12].decode('ascii','replace').strip('\0 ')
            sets.append(BruBackupSet(name=name or f'SET{len(sets)+1}',date=_backup_date(raw),records=seg,ordinal=len(sets)+1))
        if not sets:
            # Recovery fallback for unusual record organization: retain the old
            # one-namespace behavior rather than refusing the image.
            sets=[BruBackupSet(name='',records=[r for r in image.records if r.kind=='data'],ordinal=1)]
        image.backup_sets=sets
    else:
        p=image.raw.find(b'VOL1')
        if p>=0 and p+10<=len(image.raw): image.volume_id=image.raw[p+4:p+10].decode('ascii','replace').strip('\0 ')
        h=image.raw.find(b'HDR1',max(0,p))
        if h>=0 and h+21<=len(image.raw): image.file_id=image.raw[h+4:h+21].decode('ascii','replace').strip('\0 ')
        image.backup_sets=[BruBackupSet(name='',ordinal=1)]

def open_bru(path):
    raw=_read_input(path)
    if _simh_consistent(raw): image=BruImage(path,'simh',raw,_read_simh_records(raw))
    elif _tpc_consistent(raw): image=BruImage(path,'tpc',raw,_read_tpc_records(raw))
    else:
        if len(raw)%BLOCK: raise ValueError('input is neither a consistent SIMH/TPC tape nor a 512-byte fixed-block capture')
        image=BruImage(path,'fixed_block',raw)
    _read_labels_and_sets(image)
    return image

# ---------- headers ----------
def _header_checksum_ok(raw):
    if len(raw)!=BLOCK: return False
    calc=sum(struct.unpack_from('<H',raw,i)[0] for i in range(0,BLOCK-2,2))&0xffff
    return calc==struct.unpack_from('<H',raw,BLOCK-2)[0]
def _parse_header(raw,position):
    if not _header_checksum_ok(raw): return None
    try: h=ods1_reader._parse_one_header(raw,position)
    except Exception: return None
    if h is None: return None
    h.ods_version=1
    return h

def _headers_from_records(bset):
    found={}; seen=set()
    for recno,r in enumerate(bset.records):
        if len(r.data)<BLOCK or len(r.data)%BLOCK: continue
        for off in range(0,len(r.data),BLOCK):
            raw=r.data[off:off+BLOCK]; h=_parse_header(raw,(recno<<16)|(off//BLOCK))
            if h is None: continue
            sig=(h.fid,h.fid_seq,raw)
            if sig in seen: continue
            seen.add(sig); found[(h.fid,h.fid_seq)]=h
    bset.header_candidates=len(found)
    return list(found.values())

def _headers_from_fixed(image,bset):
    found={}; start=image.raw.find(b'VOL1'); start=max(0,start-(start%BLOCK)) if start>=0 else 0
    for pos in range(start,len(image.raw)-BLOCK+1,BLOCK):
        h=_parse_header(image.raw[pos:pos+BLOCK],pos//BLOCK)
        if h is not None: found[(h.fid,h.fid_seq)]=h
    bset.header_candidates=len(found); return list(found.values())

def recover_headers(image,bset):
    allh=_headers_from_records(bset) if image.container in ('simh','tpc') else _headers_from_fixed(image,bset)
    by={}
    for h in allh:
        old=by.get(h.fid)
        if old is None or h.esegn<old.esegn: by[h.fid]=h
    prim=[h for h in by.values() if h.esegn==0]
    for primary in prim:
        visited={primary.fid}; current=primary; next_vbn=1+sum(r.count for r in primary.retrieval); ext_count=0
        while current.efid and current.efid not in visited:
            visited.add(current.efid); ext=by.get(current.efid)
            if ext is None: break
            m=ext.raw[1]*2
            ptrs,alloc=ods1_reader._parse_retrieval(ext.raw,m+10,ext.map_words_used,primary.ctsz,primary.lbsz,next_vbn)
            primary.retrieval.extend(ptrs); primary.alloc_blocks+=alloc; next_vbn+=sum(r.count for r in ptrs); ext_count+=1; current=ext
        primary.num_ext_hdrs=ext_count
        primary.file_size=ods1_reader._compute_file_size(primary.eof_vbn,primary.eof_byte,primary.retrieval)
    semantic=dict(by)
    for primary in prim:
        visited=set(); current=primary
        while current.efid and current.efid not in visited:
            visited.add(current.efid); semantic[current.efid]=primary; current=by.get(current.efid)
            if current is None: break
    return sorted(prim,key=lambda h:h.fid),semantic

# ---------- DATA ----------
def _map_lbn(h,lbn):
    for rp in h.retrieval:
        if rp.lbn and rp.lbn<=lbn<rp.lbn+rp.count: return rp.vbn+(lbn-rp.lbn)
    return None

def _parse_descriptors(buf,headers):
    if len(buf)<DATA_TABLE_BYTES: return None
    out=[]; total=0; term=False
    for slot in range(DATA_SLOTS):
        p=slot*DATA_DESC_BYTES; fid=struct.unpack_from('<H',buf,p)[0]
        if fid==0: term=True; break
        h=headers.get(fid)
        if h is None: return None
        lbn=(buf[p+2]<<16)|struct.unpack_from('<H',buf,p+4)[0]; count=buf[p+3]+1
        vbns=[_map_lbn(h,lbn+i) for i in range(count)]
        if any(v is None for v in vbns): return None
        if any(vbns[i]!=vbns[0]+i for i in range(len(vbns))): return None
        total+=count
        if DATA_TABLE_BYTES+total*BLOCK>MAX_BRU_RECORD: return None
        out.append(DataDescriptor(fid,lbn,count))
    if not out or (not term and len(out)!=DATA_SLOTS): return None
    return out

def _data_records_records(bset,headers):
    for r in bset.records:
        if len(r.data)<DATA_TABLE_BYTES+BLOCK or (len(r.data)-DATA_TABLE_BYTES)%BLOCK: continue
        d=_parse_descriptors(r.data[:DATA_TABLE_BYTES],headers)
        if d is None: continue
        if DATA_TABLE_BYTES+sum(x.count for x in d)*BLOCK!=len(r.data): continue
        yield r.offset,r.data,d

def _data_records_fixed(image,headers):
    start=image.raw.find(b'VOL1'); start=max(0,start-(start%BLOCK)) if start>=0 else 0; p=start
    while p+DATA_TABLE_BYTES+BLOCK<=len(image.raw):
        d=_parse_descriptors(image.raw[p:p+DATA_TABLE_BYTES],headers)
        if d is None: p+=BLOCK; continue
        native=DATA_TABLE_BYTES+sum(x.count for x in d)*BLOCK
        if p+native>len(image.raw): p+=BLOCK; continue
        yield p,image.raw[p:p+native],d
        p+=((native+BLOCK-1)//BLOCK)*BLOCK

class BruFiles:
    def __init__(self,image,bset,headers,header_by_fid):
        self.image=image; self.bset=bset; self.headers=headers; self.header_by_fid=header_by_fid
        self._blocks={h.fid:{} for h in headers}; self._reconstruct()
    def _reconstruct(self):
        it=_data_records_records(self.bset,self.header_by_fid) if self.image.container in ('simh','tpc') else _data_records_fixed(self.image,self.header_by_fid)
        rc=dc=dup=conf=0
        for _,record,descs in it:
            rc+=1; dc+=len(descs); payload=DATA_TABLE_BYTES
            for d in descs:
                h=self.header_by_fid[d.fid]
                for i in range(d.count):
                    block=record[payload:payload+BLOCK]; payload+=BLOCK; vbn=_map_lbn(h,d.lbn+i)
                    if vbn is None: continue
                    slots=self._blocks.setdefault(h.fid,{}); old=slots.get(vbn)
                    if old is not None:
                        dup+=1
                        if old!=block: conf+=1
                    else: slots[vbn]=block
        self.bset.data_records=rc; self.bset.data_descriptors=dc; self.bset.duplicate_writes=dup; self.bset.conflicting_writes=conf
    def raw_file(self,h):
        blocks=self._blocks.get(h.fid,{}); vb=max([rp.vbn+rp.count-1 for rp in h.retrieval]+[0]); out=bytearray(vb*BLOCK)
        for vbn,data in blocks.items():
            if vbn>0: out[(vbn-1)*BLOCK:vbn*BLOCK]=data
        raw=bytes(out); return raw[:h.file_size] if h.file_size>0 else raw
    def output_file(self,h): return ods1_reader._convert_var_fdcr_to_stream(h,self.raw_file(h))
    def coverage(self,h): return len(self._blocks.get(h.fid,{})),sum(rp.count for rp in h.retrieval if rp.lbn!=0)

# ---------- selection/presentation ----------
def _match_set(name,pat): return fnmatch.fnmatchcase(name.upper(),pat.replace('%','?').upper())
def select_sets(image,pattern):
    if not pattern:
        if len(image.backup_sets)==1: return image.backup_sets
        return []
    out=[s for s in image.backup_sets if _match_set(s.name,pattern)]
    if not out: raise SystemExit(f"[!] Backup set {pattern!r} not found")
    return out

def build_set(image,bset):
    h,m=recover_headers(image,bset)
    if not h: raise SystemExit(f"[!] No checksum-valid Files-11 headers found in backup set {bset.name or bset.ordinal}")
    return h,BruFiles(image,bset,h,m)
def _uic_dir(h): return f"{h.uic['group']:03o}{h.uic['member']:03o}"
def _flags(h):
    f=[]
    if h.chars.get('directory'): f.append('D')
    if h.f_rtyp_name=='R.VAR': f.append('V')
    if h.f_ratt.get('fd_cr'): f.append('C')
    if h.num_ext_hdrs: f.append(f'E{h.num_ext_hdrs}')
    return ','.join(f)
def _set_stats(headers,files):
    tp=te=comp=0
    for h in headers:
        p,e=files.coverage(h); tp+=p; te+=e; comp+=int(p==e)
    return tp,te,comp

def cmd_info(image,sets):
    print(f'Container:          {image.container}')
    print(f'Image:              {image.path}')
    print(f'Bytes:              {len(image.raw):,}')
    if image.container in ('simh','tpc'):
        print(f'Physical records:   {len(image.records):,}')
        print(f"Tape marks:         {sum(r.kind=='mark' for r in image.records):,}")
    print(f'ANSI volume:        {image.volume_id or "-"}')
    print(f'ANSI file:          {image.file_id or "-"}')
    if len(image.backup_sets)>1: print(f'Backup sets:        {len(image.backup_sets):,}')
    for idx,b in enumerate(sets):
        headers,files=build_set(image,b); p,e,c=_set_stats(headers,files)
        if len(sets)>1: print(f'\nBackup set #{b.ordinal}:')
        print(f'Backup set:         {b.name or "-"}')
        if b.date: print(f'Backup date:        {b.date}')
        print(f'Files:              {len(headers):,}')
        print(f'BRU DATA records:   {b.data_records:,}')
        print(f'DATA descriptors:   {b.data_descriptors:,}')
        print(f'Recovered blocks:   {p:,}/{e:,}')
        print(f'Complete files:     {c:,}/{len(headers):,}')
        print(f'Duplicate writes:   {b.duplicate_writes:,}')
        print(f'Conflicting writes: {b.conflicting_writes:,}')

def cmd_catalog(b,headers,files,heading=False):
    if heading: print(f'\n=== Backup set {b.name or b.ordinal} ===')
    line=f"  {'FID':>5}  {'File':<28} {'Bytes':>10}  {'UIC':<10} {'Protection':<32} {'Created':<8}  Fl  Coverage"
    print(line); print('  '+'─'*(len(line)-2))
    for h in headers:
        p,e=files.coverage(h); print(f"  {h.fid:5d}  {h.full_name:<28} {h.file_size:>10,}  {h.uic['str']:<10} {h.protection['str']:<32} {h.created_date:<8}  {_flags(h):<4} {p}/{e}")
    print(f'\n  {len(headers)} file(s) from BRU backup\n')
def _is_text(data):
    if not data: return True
    s=data[:65536]; return sum(b in (9,10,12,13) or 32<=b<127 for b in s)/len(s)>=.85

def _db_volume(conn,image,b):
    conn.execute('DELETE FROM volume')
    conn.execute('''INSERT INTO volume (image_path,ods_version,volume_name,ibmaplbn,ibmapsiz,hdr_base,maxfil,cluster,total_blocks,vol_owner_uic,vol_protection,homeblock_ok) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)''',(image.path,1,b.name or image.volume_id,0,0,0,0,1,len(image.raw)//BLOCK,'','',1)); conn.commit()
def _db_file(conn,h,data,path=''):
    sha=hashlib.sha256(data).hexdigest(); ok=_is_text(data); text=data.decode('ascii','replace') if ok else ''
    ods1_reader.upsert_file(conn,ods1_reader._file_row(h,sha,int(ok),text,path))
def cmd_extract(image,b,headers,files,dest,conn=None):
    os.makedirs(dest,exist_ok=True); n=0
    for h in headers:
        if h.chars.get('directory'): continue
        uic=_uic_dir(h); outdir=os.path.join(dest,uic); os.makedirs(outdir,exist_ok=True); safe=h.full_name.replace('/','_'); out=os.path.join(outdir,safe); data=files.output_file(h)
        with open(out,'wb') as f:f.write(data)
        n+=1; p,e=files.coverage(h); print(f'    FID {h.fid:5d}  {h.full_name:<28} {len(data):>9,} B  {p:>4}/{e:<4} blk -> {uic}/{safe}')
        if conn is not None:_db_file(conn,h,data,os.path.abspath(out))
    if conn is not None: ods1_reader.rebuild_fts(conn); conn.commit()
    print(f'[*] Done. {n} file(s) extracted.')
def cmd_get(headers,files,fid_text):
    try: fid=int(fid_text,0)
    except ValueError: raise SystemExit('[!] FID must be an integer')
    h=next((x for x in headers if x.fid==fid),None)
    if h is None: raise SystemExit(f'[!] FID {fid} not found')
    data=files.output_file(h); p,e=files.coverage(h); print(f'─── {h.full_name} ({len(data):,} B | FID {h.fid} | {p}/{e} blocks) ───'); print(f"    Owner: {h.uic['str']}  Prot: {h.protection['str']}"); print(f'    Created: {h.created_date} {h.created_time}  Revised: {h.revised_date} {h.revised_time}'); print(f'    Record: {h.f_rtyp_name} {ods1_reader.f_ratt_mnemonics(h.f_ratt)}'); print()
    try: sys.stdout.write(data.decode('ascii'))
    except UnicodeDecodeError: sys.stdout.buffer.write(data)
def cmd_grep(headers,files,pattern):
    rx=re.compile(pattern,re.I); total=0
    for h in headers:
        data=files.output_file(h)
        if not _is_text(data): continue
        for ln,line in enumerate(data.decode('ascii','replace').splitlines(),1):
            if rx.search(line): print(f'{h.full_name}:{ln}: {line}'); total+=1
    print(f'\n[*] {total} match(es) for /{pattern}/i')
def cmd_sqlcatalog(image,b,headers,files,dbpath):
    conn=ods1_reader.open_db(dbpath); _db_volume(conn,image,b); print(f'[*] Building catalog -> {dbpath} ({len(headers)} file(s))')
    for h in headers:_db_file(conn,h,files.output_file(h))
    ods1_reader.rebuild_fts(conn); conn.commit(); conn.close(); print('[*] Done.')

def main():
    ap=argparse.ArgumentParser(description='DEC BRU / Files-11 backup reader')
    ap.add_argument('image',help='BRU tape image (.tap, .tpc, .gz, or fixed-block)')
    ap.add_argument('command',choices=['info','catalog','extract','get','grep','sqlcatalog'])
    ap.add_argument('args',nargs='*',metavar='ARG')
    ap.add_argument('--backup-set',dest='backup_set',metavar='PATTERN',help='select backup set; * and %% wildcards supported')
    a=ap.parse_args(); image=open_bru(a.image); print(f'[*] Loaded {len(image.raw):,} bytes ({image.container} container)')
    sets=select_sets(image,a.backup_set)
    if not sets:
        if a.command=='info':
            print(f'Container:          {image.container}'); print(f'Image:              {image.path}'); print(f'Bytes:              {len(image.raw):,}'); print(f'Backup sets:        {len(image.backup_sets):,}')
            for b in image.backup_sets: print(f'  {b.ordinal:2d}  {b.name or "-":<12} {b.date or ""}')
            return
        raise SystemExit('[!] Multiple backup sets found; specify --backup-set NAME (or --backup-set "*")')
    if a.command=='info': cmd_info(image,sets); return
    if a.command=='get' and len(sets)!=1: raise SystemExit('[!] get requires exactly one selected backup set')
    multi=len(sets)>1
    for b in sets:
        headers,files=build_set(image,b)
        if a.command=='catalog': cmd_catalog(b,headers,files,multi)
        elif a.command=='extract':
            base=a.args[0] if a.args else 'extracted'; dest=os.path.join(base,b.name or f'set{b.ordinal}') if multi else base; dbpath=(a.args[1] if len(a.args)>1 and not multi else os.path.join(dest,'catalog.db')); os.makedirs(dest,exist_ok=True); conn=ods1_reader.open_db(dbpath); _db_volume(conn,image,b); cmd_extract(image,b,headers,files,dest,conn); conn.close(); print(f'[*] DB with extraction paths: {dbpath}')
        elif a.command=='get':
            if not a.args: ap.error('get requires a FID number')
            cmd_get(headers,files,a.args[0])
        elif a.command=='grep':
            if not a.args: ap.error('grep requires a pattern')
            if multi: print(f'\n=== Backup set {b.name or b.ordinal} ===')
            cmd_grep(headers,files,a.args[0])
        elif a.command=='sqlcatalog':
            base=a.args[0] if a.args else 'catalog.db'; dbpath=(os.path.join(os.path.dirname(base),f'{os.path.splitext(os.path.basename(base))[0]}-{b.name or b.ordinal}.db') if multi else base); cmd_sqlcatalog(image,b,headers,files,dbpath)
if __name__=='__main__': main()
