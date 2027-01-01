#!/bin/sh
# Build hello.tsk: GCC -> macro11 -> link11, with the SYSLIB adapters.
# Needs RSXCC_GCC (dir with xgcc), and build-root's tools/bin on PATH or RSX_ROOT.
set -e
on() { printf '%s' "$1" | cut -c1-9; }      # an RSX-11M file name: nine characters at most
here=$(cd "$(dirname "$0")" && pwd)
tools=$here/../../tools
root=${RSX_ROOT:-$HOME/Source/build-root}
bin=$root/tools/bin
sysdir=${RSX_SYSTEM:-$(python3 "$tools/systemlibs.py" --print 2>/dev/null || echo "$root/system/current")}     # the target libraries: olb/, mlb/, include/ (RSX_SYSTEM, tools/system, the root's harvest: tools/systemlibs.py)
export MACRO11=$bin/macro11
out=${1:-$here/build}
# FLAT=1: one directory, no sub-directories (RSX-11M has none); the default keeps adapt/ and tree/gcct/ for the test model
if [ -n "$FLAT" ]; then ad=.; gc=.; ed=.; else ad=adapt; gc=tree/gcct; ed=ema; fi
put() { d="$gc/${2:-$(basename "$1")}"; [ "$1" -ef "$d" ] && return 0; cp "$1" "$d"; }
mkdir -p "$out/$gc"
cd "$out"
python3 "$tools/mkadapt.py" --out $ad >/dev/null
for f in $ad/G*.mac; do "$bin/macro11" -yus -o "${f%.mac}.obj" "$f"; done

# the freestanding C library (stdio, string, libgcc division helpers)
lib=$tools/rsxlib
for f in stdio string libgcc; do
    python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" "$lib/$f.c" -o "$(on l$f).obj"
done
# the va_list translation under DEC C's vsprintf/vfprintf/vprintf (gcc.dec tasks)
python3 "$tools/rsxcc.py" -I $ad "$lib/dec/vfmt.c" -o lvfmt.obj
cxxobjs=
for f in cxxrt newfail heapuse heapbqt heapdecc heapstat heapvmm tagbqt tagdecc tagstat tagvmm fail tty terminal args exec_rsx netres app ttyevents; do
    python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$lib/cxx/$f.cpp" -o "$(on l$f).obj"
    cxxobjs="$cxxobjs $(on l$f).obj"
done
# the AST support Tty now stands on (TerminalInput -> Reactor -> exec_rsx): directive wrappers and entries, registry, rsx_ia
"$bin/macro11" -yus -m "$sysdir/mlb/RSXMAC.MLB" -o lrsxast.obj "$lib/ast/rsxast.mac"
"$bin/macro11" -yus -m "$sysdir/mlb/RSXMAC.MLB" -o lrsxbq.obj "$lib/dm/rsxbq.mac"
# the name resolver (IPLIB H2IPP/IP2H) adapter: only a task that uses rsx::net::Resolver pulls it (and then links IPLIB)
"$bin/macro11" -yus -m "$sysdir/mlb/RSXMAC.MLB" -o lrsxrs.obj "$lib/net/rsxres.mac"
# operator new is BQTLIB's ALLOC, which calls the VMLIB modules INIDM and EXTSK; link11 finds them in a library of their own, not in VMLIB.OLB
python3 "$bin/lbr.py" extract "$sysdir/olb/vmlib.olb" INIDM EXTSK > /dev/null
python3 "$bin/lbr.py" create-olb vmdm.olb INIDM.OBJ EXTSK.OBJ > /dev/null
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$lib/ast/ast.cpp" -o last.obj
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/eh/include" "$lib/eh/rsxia.c" -o lrsxia.obj
# GCC.OLB: the SYSLIB adapters, the C library and the C++ run-time in one library
"$bin/macro11" -yus -o decmain.obj "$lib/decmain.mac"
python3 "$bin/lbr.py" create-olb gcc.olb $ad/G*.obj lstdio.obj lstring.obj llibgcc.obj lvfmt.obj $cxxobjs lrsxast.obj last.obj lrsxia.obj lrsxbq.obj lrsxrs.obj
python3 "$tools/rsxcc.py" -I $ad -O0 "$here/hello.c" -o hello.obj
"$bin/macro11" -yus -o start.obj "$tools/rsxlib/start.mac"
cp "$here/hello.tkb" .
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb hello.tkb
put hello.tsk

pt=${POWERTOYS:-$root/src/powertoys}

# C++ bring-up and samples (tests/gcc/cxx): -fno-exceptions, no run-time type information, no library but ours
for f in "$here"/cxx/*.cpp; do
    n=$(basename "$f" .cpp); N=$(echo $n | tr a-z A-Z)
    python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$f" -o "$(on x$n).obj"
    cat > $(on x$n).tkb <<TKB
$N.TSK,$N.MAP=START.OBJ,$(on x$N | tr a-z A-Z).OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=$N
UNITS=8
ASG=TI:1
STACK=512
//
TKB
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb $(on x$n).tkb
    put $N.tsk $n.tsk
done

# overlays: two backends of one abstract class in sibling overlay segments (tests/gcc/ovl).  The TKB file of an overlaid
# task has no "/" line: the options follow the first line.
for f in ovmain ova ovb; do
    python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" -I "$here/ovl" "$here/ovl/$f.cpp" -o "$f.obj"
done
cp "$here/ovl/ovl1.odl" OVL1.ODL
cat > ovl1.tkb <<TKB
OVL1.TSK,OVL1.MAP=OVL1/MP
TASK=OVL1
UNITS=8
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb ovl1.tkb
put ovl1.tsk

# C0 probes (tests/gcc/c0): the executive's AST and SST frames and the AST-disable codes, as plain MACRO-11 (facts for doc/RSXTL-design.md)
for f in "$here"/c0/*.mac; do
    n=$(basename "$f" .mac); N=$(echo $n | tr a-z A-Z)
    "$bin/macro11" -yus -m "$sysdir/mlb/RSXMAC.MLB" -o "$n.obj" "$f"
    cat > $n.tkb <<TKB
$N.TSK,$N.MAP=$N.OBJ,LB:[1,1]SYSLIB.OLB/LB
/
TASK=...$(echo $N | cut -c1-3)
UNITS=8
ASG=TI:1
STACK=64
//
TKB
    LB=$sysdir/olb "$bin/link11" --tkb $n.tkb
    put $N.tsk $n.tsk
done

# S0/S1: the SEH library (tools/rsxlib/eh) as RSXEH.OLB, and its target probe sehprb1 (tests/gcc/c0/sehprb1.c)
eh=$lib/eh
for f in rsxjmp rsxsst rsxinit rsxfatal; do "$bin/macro11" -yus -m "$sysdir/mlb/RSXMAC.MLB" -o $f.obj "$eh/$f.mac"; done
for f in frame seh sehx lsda rsxia; do python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$eh/include" "$eh/$f.c" -o "e$f.obj"; done
python3 "$bin/lbr.py" create-olb rsxeh.olb rsxjmp.obj rsxsst.obj rsxinit.obj rsxfatal.obj eframe.obj eseh.obj esehx.obj elsda.obj ersxia.obj
"$bin/macro11" -yus -o sehflt.obj "$here/../seh/faults.mac"
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$eh/include" "$here/c0/sehprb1.c" -o sehprb1.obj
cat > sehprb1.tkb <<TKB
SEHPRB1.TSK,SEHPRB1.MAP=START.OBJ,SEHPRB1.OBJ,SEHFLT.OBJ,RSXEH.OLB/LB,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=SEHPR1
UNITS=8
ASG=TI:1
STACK=1024
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb sehprb1.tkb
put sehprb1.tsk

# C3: the AST layer (tools/rsxlib/ast) is in GCC.OLB now (Tty stands on it); the probes link it from there

# C2: the resource classes on the real executive (tests/gcc/c0/qioprb.cpp)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$here/c0/qioprb.cpp" -o qioprb.obj
cat > qioprb.tkb <<TKB
QIOPRB.TSK,QIOPRB.MAP=START.OBJ,QIOPRB.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=QIOPRB
UNITS=12
ASG=TI:1
STACK=256
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb qioprb.tkb
put qioprb.tsk

# C3: the AST probe (tests/gcc/c0/astprb1.cpp)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$here/c0/astprb1.cpp" -o astprb1.obj
cat > astprb1.tkb <<TKB
ASTPRB1.TSK,ASTPRB1.MAP=START.OBJ,ASTPRB1.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=ASTPR1
UNITS=12
ASG=TI:1
STACK=256
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb astprb1.tkb
put astprb1.tsk

# C4: the TC: probe (tests/gcc/c0/netprb1.cpp).  NETPRB_ADDR=a.b.c.d: the address the target reaches itself at (default 127.0.0.1).
netflags=""
if [ -n "${NETPRB_ADDR:-}" ]; then
    netflags=""
    for i in 1 2 3 4; do netflags="$netflags --cflag=-DNET_A$((i-1))=$(echo "$NETPRB_ADDR" | cut -d. -f$i)"; done
fi
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" $netflags "$here/c0/netprb1.cpp" -o netprb1.obj
cat > netprb1.tkb <<TKB
NETPRB1.TSK,NETPRB1.MAP=START.OBJ,NETPRB1.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=NETPR1
UNITS=12
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb netprb1.tkb
put netprb1.tsk

# C4: the resolver probe (tests/gcc/c0/resprb1.cpp).  RESPRB_NAME: a host name the target's resolver knows (default localhost).  IPLIB behind GCC.OLB.
mkdir -p resprb && echo "#define RESPRB_NAME \"${RESPRB_NAME:-localhost}\"" > resprb/resprb_name.h
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" -I resprb "$here/c0/resprb1.cpp" -o resprb1.obj
cat > resprb1.tkb <<TKB
RESPRB1.TSK,RESPRB1.MAP=START.OBJ,RESPRB1.OBJ,GCC.OLB/LB,LB:[1,1]IPLIB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=RESPR1
UNITS=12
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb resprb1.tkb
put resprb1.tsk

# C4: the UD: probe (tests/gcc/c0/udpprb1.cpp), same address rule as netprb1
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" $netflags "$here/c0/udpprb1.cpp" -o udpprb1.obj
cat > udpprb1.tkb <<TKB
UDPPRB1.TSK,UDPPRB1.MAP=START.OBJ,UDPPRB1.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=UDPPR1
UNITS=12
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb udpprb1.tkb
put udpprb1.tsk

# C4: the UdpRequest probe (tests/gcc/c0/udpprb2.cpp)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" $netflags "$here/c0/udpprb2.cpp" -o udpprb2.obj
cat > udpprb2.tkb <<TKB
UDPPRB2.TSK,UDPPRB2.MAP=START.OBJ,UDPPRB2.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=UDPPR2
UNITS=12
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb udpprb2.tkb
put udpprb2.tsk

# C4: the IO.RAS probe (tests/gcc/c0/rasprb1.cpp, with its AST routine in rasprb1.mac)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" $netflags "$here/c0/rasprb1.cpp" -o rasprb1.obj
"$bin/macro11" -yus -m "$sysdir/mlb/RSXMAC.MLB" -o rasprbm.obj "$here/c0/rasprb1.mac"
cat > rasprb1.tkb <<TKB
RASPRB1.TSK,RASPRB1.MAP=START.OBJ,RASPRB1.OBJ,RASPRBM.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=RASPR1
UNITS=12
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb rasprb1.tkb
put rasprb1.tsk

# C4: the DataNotice probe (tests/gcc/c0/rasprb2.cpp)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" $netflags "$here/c0/rasprb2.cpp" -o rasprb2.obj
cat > rasprb2.tkb <<TKB
RASPRB2.TSK,RASPRB2.MAP=START.OBJ,RASPRB2.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=RASPR2
UNITS=12
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb rasprb2.tkb
put rasprb2.tsk

# C3: the AST cost probe (tests/gcc/c0/astlat1.cpp)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$here/c0/astlat1.cpp" -o astlat1.obj
cat > astlat1.tkb <<TKB
ASTLAT1.TSK,ASTLAT1.MAP=START.OBJ,ASTLAT1.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=ASTLT1
UNITS=12
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb astlat1.tkb
put astlat1.tsk

# C3/C4: the inline AST routine probe (tests/gcc/c0/lamprb1.cpp)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" $netflags "$here/c0/lamprb1.cpp" -o lamprb1.obj
cat > lamprb1.tkb <<TKB
LAMPRB1.TSK,LAMPRB1.MAP=START.OBJ,LAMPRB1.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=LAMPR1
UNITS=12
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb lamprb1.tkb
put lamprb1.tsk

# C4: the bounded server probe (tests/gcc/c0/srvprb1.cpp)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" $netflags "$here/c0/srvprb1.cpp" -o srvprb1.obj
cat > srvprb1.tkb <<TKB
SRVPRB1.TSK,SRVPRB1.MAP=START.OBJ,SRVPRB1.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=SRVPR1
UNITS=12
ASG=TI:1
STACK=768
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb srvprb1.tkb
put srvprb1.tsk

# The heap backends (tools/rsxlib/cxx/heap_*.cpp, tag_*.cpp, heapuse.cpp, new_*.cpp: all in GCC.OLB).  The default heap is the binding module heapuse:
# bqt in GCC.OLB; another backend is a binding object compiled with its define and linked before GCC.OLB, so the library one is not taken.
# hprbb/hprbd/hprbs: the same probe (c0/heapprb.cpp) with the default on bqt, decc and static.
for f in DECC STATIC; do
    python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" --cflag=-DRSX_HEAP_$f "$lib/cxx/heapuse.cpp" -o "heap$(echo $f | tr A-Z a-z).obj"
done
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$here/c0/heapprb.cpp" -o heapprb.obj
heaptkb() {     # name backend-object libs
    T=$(echo $1 | tr a-z A-Z)
    cat > $1.tkb <<TKB
$T.TSK,$T.MAP=START.OBJ,HEAPPRB.OBJ$2,GCC.OLB/LB,$3LB:[1,1]SYSLIB.OLB/LB
/
TASK=$T
UNITS=12
ASG=TI:1
STACK=256
//
TKB
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb $1.tkb
    put $1.tsk
}
heaptkb hprbb "" "LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,"
heaptkb hprbd ",HEAPDECC.OBJ" "LB:[1,1]CEISRSX.OLB/LB:VEXTA:C\$MLLD:C\$INIT,LB:[1,1]CEISRSX.OLB/LB,"
heaptkb hprbs ",HEAPSTATIC.OBJ" ""

# new (rsx::bqt) and new (rsx::static_heap) in one task (bqt default; the arena and BQTLIB side by side)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$here/c0/tagprb.cpp" -o tagprb.obj
cat > tagprb.tkb <<TKB
TAGPRB.TSK,TAGPRB.MAP=START.OBJ,TAGPRB.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=TAGPRB
UNITS=12
ASG=TI:1
STACK=256
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb tagprb.tkb
put tagprb.tsk

# Throwing new (newthrow.cpp) needs the exception compiler (SJLJ): the production compiler is one since 2026-12-27; RSXCC_GCC_SJLJ names another
sjljgcc=${RSXCC_GCC_SJLJ:-${RSXCC_GCC:-$root/tools/gcc-pdp11/obj/gcc}}
if [ -x "$sjljgcc/xg++" ]; then
    ehcc() { python3 "$tools/rsxcc.py" --gcc "$sjljgcc" -I $ad -I "$lib/include" -I "$lib/cxx/include" -I "$eh/include" --cflag=-fexceptions --cflag=-fno-rtti "$@"; }
    ehcc "$lib/cxx/newthrow.cpp" -o newthrow.obj
    ehcc "$eh/cxxeh.cpp" -o cxxeh.obj
    ehcc "$eh/unwind.c" -o unwind.obj
    ehcc "$eh/frame.c" -o xframe.obj
    ehcc "$eh/lsda.c" -o xlsda.obj
    ehcc "$here/c0/newprb.cpp" -o newprb.obj
    cat > newprb.tkb <<TKB
NEWPRB.TSK,NEWPRB.MAP=START.OBJ,NEWPRB.OBJ,NEWTHROW.OBJ,CXXEH.OBJ,UNWIND.OBJ,XFRAME.OBJ,XLSDA.OBJ,RSXEH.OLB/LB,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=NEWPRB
UNITS=12
ASG=TI:1
STACK=1024
//
TKB
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb newprb.tkb
    put newprb.tsk

    # E3: hardware faults as C++ exceptions through the real SST table (tests/gcc/c0/sstprb1.cpp, tools/rsxlib/eh/include/rsx/sst_throw.h)
    ehcc "$here/c0/sstprb1.cpp" -o sstprb1.obj
    cat > sstprb1.tkb <<TKB
SSTPRB1.TSK,SSTPRB1.MAP=START.OBJ,SSTPRB1.OBJ,SEHFLT.OBJ,CXXEH.OBJ,UNWIND.OBJ,XFRAME.OBJ,XLSDA.OBJ,RSXEH.OLB/LB,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=SSTPR1
UNITS=12
ASG=TI:1
STACK=1024
//
TKB
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb sstprb1.tkb
    put sstprb1.tsk

    # overlays with exceptions: a throw out of an overlay segment, caught in the root (tests/gcc/ovl/ovx*.cpp; the ODL names the EH runtime)
    for f in ovxmain ovc; do ehcc -I "$here/ovl" "$here/ovl/$f.cpp" -o "$f.obj"; done
    cp "$here/ovl/ovx.odl" OVX.ODL
    cat > ovx.tkb <<TKB
OVX.TSK,OVX.MAP=OVX/MP
TASK=OVX
UNITS=12
ASG=TI:1
STACK=1024
//
TKB
    LB=$sysdir/olb GCC=gcc.olb RSXEH=rsxeh.olb "$bin/link11" --tkb ovx.tkb
    put ovx.tsk

    # E4: exceptions across translation units and an object library (tests/gcc/e4): the classes and their type_info live in E4LIB.OLB,
    # main has its own types; the same objects linked flat (E4PRB1) and with split I/D (E4PRB1I); E4PAD puts constant data ahead of the metadata
    for f in e4a e4b; do ehcc -I "$here/e4" "$here/e4/$f.cpp" -o "$f.obj"; done
    python3 "$bin/lbr.py" create-olb e4lib.olb e4a.obj e4b.obj > /dev/null
    ehcc -I "$here/e4" "$here/e4/e4main.cpp" -o e4main.obj
    ehcc -I "$here/e4" --cflag=-DPADSIZE=24000 "$here/e4/e4pad.cpp" -o e4pad.obj
    ehcc "$lib/cxx/timer.cpp" -o e4timer.obj
    e4link() {      # name, upper-case name, task switches, task name
        cat > $1.tkb <<TKB
$2.TSK$3,$2.MAP=START.OBJ,E4MAIN.OBJ,E4PAD.OBJ,E4TIMER.OBJ,E4LIB.OLB/LB,CXXEH.OBJ,UNWIND.OBJ,XFRAME.OBJ,XLSDA.OBJ,RSXEH.OLB/LB,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=$4
UNITS=12
ASG=TI:1
STACK=1024
//
TKB
        LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb $1.tkb
        put $1.tsk
    }
    e4link e4prb1 E4PRB1 "" E4PRB1
    e4link e4prb1i E4PRB1I "/ID" E4PRBI
fi

# C4: the dynamic memory probe (tests/gcc/c0/dmprb2.cpp: BQTLIB MEMINI/ALLOC/FREE/MEMUSE through tools/rsxlib/dm/rsxbq.mac, which is in GCC.OLB)
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$here/c0/dmprb2.cpp" -o dmprb2.obj
cat > dmprb2.tkb <<TKB
DMPRB2.TSK,DMPRB2.MAP=START.OBJ,DMPRB2.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=DMPRB2
UNITS=12
ASG=TI:1
STACK=256
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb dmprb2.tkb
put dmprb2.tsk

# 32-bit arithmetic check
python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" "$here/long1.c" -o long1.obj
cat > long1.tkb <<TKB
LONG1.TSK,LONG1.MAP=START.OBJ,LONG1.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=LONG1
UNITS=8
ASG=TI:1
STACK=512
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb long1.tkb
put long1.tsk

# the powertoys probes
if [ -f "$pt/tests/tetris/cprobe.c" ]; then
    python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" "$pt/tests/tetris/cprobe.c" -o cprobe.obj
    cat > cprobe.tkb <<TKB
CPROBE.TSK,CPROBE.MAP=START.OBJ,CPROBE.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=CPROBE
UNITS=8
ASG=TI:1
STACK=256
//
TKB
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb cprobe.tkb
    put cprobe.tsk
fi

# ttprb: the terminal probe, REGIS and RSXTTY from the same sources the DEC C build uses
if [ -f "$pt/tests/tetris/ttprb.c" ]; then
    src=$pt/src/tetris
    for f in "$pt/tests/tetris/ttprb.c" "$src/regis.c" "$src/rsxtty.c"; do
        python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$src" "$f" -o "$(basename "${f%.c}").obj"
    done
    cat > ttprb.tkb <<TKB
TTPRB.TSK,TTPRB.MAP=START.OBJ,TTPRB.OBJ,REGIS.OBJ,RSXTTY.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=TTPRB
UNITS=8
ASG=TI:1
STACK=512
//
TKB
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb ttprb.tkb
    put ttprb.tsk
    # ttprb needs a ReGIS terminal (ttopen returns -2 without one, as under DEC C), so the automated test
    # is ttio: the same RSXTTY code with that one check removed, exercising ASNLUN, attach, QIO, MARK and WFLORS.
    python3 - "$src/rsxtty.c" <<'PY'
import sys
s = open(sys.argv[1]).read()
s = s.replace("    if (!mode[1]) {\n        ttclos();\n        return -2;\n    }\n", "")
open("rsxtio.c", "w").write(s)
PY
    python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$src" rsxtio.c -o rsxtio.obj
    python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$src" "$here/ttio.c" -o ttio.obj
    cat > ttio.tkb <<TKB
TTIO.TSK,TTIO.MAP=START.OBJ,TTIO.OBJ,RSXTIO.OBJ,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=TTIO
UNITS=8
ASG=TI:1
STACK=512
//
TKB
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb ttio.tkb
    put ttio.tsk
fi

# stack: the game, built from the same sources as the DEC C task
if [ -f "$pt/src/tetris/stack.c" ]; then
    src=$pt/src/tetris
    objs=""
    for f in stack game keys regis draw rsxtty; do
        python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$src" "$src/$f.c" -o "$(on s$f).obj"
        objs="$objs,$(on s$f | tr a-z A-Z).OBJ"
    done
    cat > stack.tkb <<TKB
STACK.TSK,STACK.MAP=START.OBJ$objs,GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=STACK
UNITS=8
ASG=TI:1
STACK=512
//
TKB
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb stack.tkb
    put stack.tsk
fi

# BQT IPC samples (Johnny Billquist's ipc directory from the RSX11M system files), unchanged.  They run on DEC C's runtime
# (CEISRSX, started by C$MAIN) and reach the BQTCP IPC library through the G$ adapters of tools/rsxdec.json.
# rsxcc.py --dec-main renames main to G$MAIN (DECMAIN.OBJ, the MAIN shim, calls it) and references C$MAIN.
decc() { python3 "$tools/rsxcc.py" --dec-main --cflag=-std=gnu99 --cflag=-fpermissive --cflag=-w -I "$lib/dec/include" -I $ad -I "$lib/include" "$@"; }
dectkb() {     # name objs libs
    T=$(echo $1 | tr a-z A-Z)
    cat > $1.tkb <<TKB
$T.TSK,$T.MAP=$2,DECMAIN.OBJ,GCC.OLB/LB,$3
/
UNITS=8
STACK=512
//
TKB
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb $1.tkb
    put $1.tsk
}
bqt=${BQT_SRC:-${EXTERNAL_TEST_FIXTURES:-/nonexistent}/ipc}
if [ -d "$bqt" ]; then
    for t in test7 test8 testif testc; do
        f=$(ls "$bqt"/$t.c\;* 2>/dev/null | sort -t';' -k2 -n | tail -1)
        [ -n "$f" ] || continue
        cp "$f" "$t.c"
        decc "$t.c" -o "$t.obj"
        dectkb $t "$(echo $t | tr a-z A-Z).OBJ" "LB:[1,1]IPC.OLB/LB,LB:[1,1]IPLIB.OLB/LB,LB:[1,1]CEISRSX.OLB/LB"
    done
else
    echo "WARNING: BQT IPC fixtures missing ($bqt): test7, test8, testif, testc are not built (set EXTERNAL_TEST_FIXTURES or BQT_SRC); tests bqt_* will fail" >&2
fi

# C4: DEC C's malloc/free (CEISRSX C$MLLC/C$FREE) as the heap: under DEC's start-up (decmal1), and under the GCC start-up (decmal2), where the
# task must link VEXTA (the end-of-image table of language contexts, $$C among them), C$MLLD and C$INIT, and call C$INIT once before the first malloc
decc "$here/c0/decmal1.c" -o decmal1.obj
dectkb decmal1 DECMAL1.OBJ "LB:[1,1]CEISRSX.OLB/LB:\$PFCXF,LB:[1,1]CEISRSX.OLB/LB,LB:[1,1]SYSLIB.OLB/LB"
python3 "$tools/rsxcc.py" --cflag=-std=gnu99 --cflag=-DGCCSTART -I $ad -I "$lib/include" "$here/c0/decmal1.c" -o decmal2.obj
cat > decmal2.tkb <<TKB
DECMAL2.TSK,DECMAL2.MAP=START.OBJ,DECMAL2.OBJ,GCC.OLB/LB,LB:[1,1]CEISRSX.OLB/LB:VEXTA:C\$MLLD:C\$INIT,LB:[1,1]CEISRSX.OLB/LB,LB:[1,1]SYSLIB.OLB/LB
/
TASK=DECMAL2
UNITS=12
ASG=TI:1
STACK=256
//
TKB
LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --tkb decmal2.tkb
put decmal2.tsk

# File I/O through DEC C's run-time library (CEISRSX stdio), from GCC code
decc "$here/fileio.c" -o fileio.obj
# $PFCXF is the module that links FCS file support into the C library (CEISRSX is built for either FCS or RMS)
dectkb fileio FILEIO.OBJ "LB:[1,1]CEISRSX.OLB/LB:\$PFCXF,LB:[1,1]CEISRSX.OLB/LB,LB:[1,1]SYSLIB.OLB/LB"

# feof/fseek/rewind/ungetc around end-of-file; the expected output is what native DEC C (CCC) prints
decc "$here/eofq.c" -o eofq.obj
dectkb eofq EOFQ.OBJ "LB:[1,1]CEISRSX.OLB/LB:\$PFCXF,LB:[1,1]CEISRSX.OLB/LB,LB:[1,1]SYSLIB.OLB/LB"

# EMACS skeleton (Johnny Billquist's ema directory, from the same catalog)
ema=${EMA_SRC:-${EXTERNAL_TEST_FIXTURES:-/nonexistent}.mim/ema}
if [ -f "$ema/EMACS.C" ]; then
    mkdir -p $ed
    for f in EMACS FILE BUF MEM; do cp "$ema/$f.C" "$ed/$(echo $f | tr A-Z a-z).c"; done
    for f in BUF FILE MEM; do cp "$ema/$f.H" "$ed/$(echo $f | tr A-Z a-z).h"; done
    for f in emacs file buf mem; do decc -I $ed "$ed/$f.c" -o "ema_$f.obj"; done
    dectkb emacs "EMA_EMACS.OBJ,EMA_FILE.OBJ,EMA_BUF.OBJ,EMA_MEM.OBJ" "LB:[1,1]CEISRSX.OLB/LB"
else
    echo "WARNING: EMACS fixtures missing ($ema/EMACS.C): emacs is not built (set EXTERNAL_TEST_FIXTURES or EMA_SRC); test ema_args will fail" >&2
fi

# X11 window (stackpp /X11): the MACRO-11 shim on X11LIB/XWLIB and its probe.  Needs the X11 libraries built (X11_BUILD)
# (X11.MLB, XWLIB.OLB, X11LIB.OLB, X11RES.STB) and the system macro libraries.
x11b=${X11_BUILD:-$root/src/x11/.vscode/rsx11m/targets/local/build}
mlb=$sysdir/mlb
if [ -f "$x11b/X11.MLB" ] && [ -f "$x11b/XWLIB/XWLIB.OLB" ] && [ -f "$pt/src/stackpp/x11display.cpp" ]; then
    "$bin/macro11" "$tools/rsxlib/x11/x11c.mac" -o x11c.obj -l x11c.lst -m "$mlb/BQTMAC.MLB" -m "$x11b/X11.MLB" -s "$mlb/RSXMAC.MLB"
    python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" "$lib/cxx/timer.cpp" -o ltimer.obj
    python3 "$bin/lbr.py" create-olb gccx.olb $ad/G*.obj lstdio.obj lstring.obj llibgcc.obj $cxxobjs lrsxast.obj last.obj lrsxia.obj lrsxbq.obj lrsxrs.obj ltimer.obj
    spp=$pt/src/stackpp; src=$pt/src/tetris
    for f in scene options play regisdisplay vt100display x11display xwport termsession x11session stackpp; do
        python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" -I "$spp" -I "$src" "$spp/$f.cpp" -o "$(on p$f).obj"
    done
    for f in game keys regis; do
        python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$src" "$src/$f.c" -o "$(on p$f).obj"
    done
    cp "$x11b/XWLIB/XWLIB.OLB" "$x11b/X11LIB/X11LIB.OLB" "$x11b/X11RES/X11RES.STB" "$x11b/X11RES/X11RES.TSK" .
    # xprobe predates the EventSource input (XwInput::wait, Input::Key); the stackx_x11 test of the powertoys replaces it.  XPROBE=1 builds it anyway.
    if [ -n "${XPROBE:-}" ]; then
        python3 "$tools/rsxcc.py" -I $ad -I "$lib/include" -I "$lib/cxx/include" -I "$spp" -I "$src" "$here/x11/xprobe.cpp" -o xprobe.obj
        cat > xprobe.tkb <<TKB
XPROBE.TSK/ID,XPROBE.MAP=START.OBJ,XPROBE.OBJ,PXWPORT.OBJ,PX11DISPL.OBJ,PSCENE.OBJ,PGAME.OBJ,X11C.OBJ,GCCX.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,XWLIB.OLB/LB,
X11LIB.OLB/LB:XRECV:XRDBCB:XKMPCB:XKEYCB:XGCCB:XCOLCB,LB:[1,1]IPLIB/LB,LB:[1,1]SYSLIB.OLB/LB,LB:[1,1]BQTLIB.OLB/LB
/
TASK=XPROBE
UNITS=8
ASG=TI:1
STACK=512
RESSUP=LB:[X11]X11RES/SV
//
TKB
        LB=$sysdir/olb GCCX=gccx.olb "$bin/link11" --tkb xprobe.tkb
        put xprobe.tsk
    fi
    # STACKPP: the terminal backends and the X11 window in one split I/D task (the supervisor library X11RES is a dependency of every run)
    cat > stackpp.tkb <<TKB
STACKPP.TSK/ID,STACKPP.MAP=START.OBJ,PGAME.OBJ,PKEYS.OBJ,PREGIS.OBJ,PSCENE.OBJ,POPTIONS.OBJ,PPLAY.OBJ,PREGISDIS.OBJ,PVT100DIS.OBJ,PX11DISPL.OBJ,PXWPORT.OBJ,
PTERMSESS.OBJ,PX11SESSI.OBJ,PSTACKPP.OBJ,X11C.OBJ,GCCX.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB,XWLIB.OLB/LB,
X11LIB.OLB/LB:XRECV:XRDBCB:XKMPCB:XKEYCB:XGCCB:XCOLCB,LB:[1,1]IPLIB/LB,LB:[1,1]SYSLIB.OLB/LB,LB:[1,1]BQTLIB.OLB/LB
/
TASK=STACKPP
UNITS=8
ASG=TI:1
STACK=512
RESSUP=LB:[X11]X11RES/SV
//
TKB
    LB=$sysdir/olb GCCX=gccx.olb "$bin/link11" --tkb stackpp.tkb
    put stackpp.tsk
fi

# Separate I and D space: every GCC-path task again as an ID task, NAME + "I" (the DEC C tasks use the DEC runtime and stay flat)
for t in hello xcxx1 xcxx2 xcprobepp long1 stack cprobe ttio ttprb ovl1 dmprb2; do
    [ -f "$t.tkb" ] || continue
    python3 - "$t" <<'PY'
import re, sys
t = sys.argv[1]
s = open(t + ".tkb").read()
m = re.match(r"(\w+)\.TSK,(\w+)\.MAP=", s)
n = m.group(1)
s = s.replace(n + ".TSK," + n + ".MAP=", n + "I.TSK," + n + "I.MAP=", 1)
s = re.sub(r"^TASK=(\w+)", lambda x: "TASK=" + x.group(1)[:5] + "I", s, flags=re.M)
open(t + ".tki", "w").write(s)
PY
    LB=$sysdir/olb GCC=gcc.olb "$bin/link11" --id --tkb "${t}.tki"
    put "$(sed -n '1s/\.TSK.*//p' "${t}.tki")I.tsk" 2>/dev/null || put "$(sed -n '1s/,.*//p' "${t}.tki" | tr A-Z a-z)"
done

# What GCC.OLB, SYSLIB and the program's own code add to each task, in bytes of I and D space (tools/mapsize.py; the ledger is
# doc/RSXTL-design.md section 8).  Printed and kept as sizes.txt.
python3 "$tools/mapsize.py" $(ls *.map 2>/dev/null | grep -v '^X11') > sizes.txt 2>/dev/null || true
echo "sizes: $(pwd)/sizes.txt"
