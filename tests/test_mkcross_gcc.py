"""mkcross: C sources through rsxcc.py when a GCC is given."""
import json
import os
import subprocess
import sys

TOOLS = os.path.join(os.path.dirname(__file__), '..', 'tools')


def _gen(tmp_path, *extra):
    (tmp_path / 'hello.c').write_text('int main(void){return 0;}\n')
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [{
        'name': 'hello', 'output': 'HELLO', 'remoteRoot': 'SY:[GCCT]', 'sources': ['hello.c'],
        'tkb': {'task': 'HELLO', 'units': 8, 'asg': ['TI:1'], 'options': ['STACK=256']}}]}))
    env = dict(os.environ)
    env.pop('RSXCC_GCC', None)
    return subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model',
                           str(tmp_path / 'rsx11m.build.json'), '--stdout', '--link11', 'link11', *extra],
                          capture_output=True, text=True, env=env).stdout


def test_c_is_skipped_without_gcc(tmp_path):
    out = _gen(tmp_path)
    assert 'RSXCC' not in out and 'skipped hello.c' in out


def test_c_target_builds_with_gcc(tmp_path):
    out = _gen(tmp_path, '--gcc', '/opt/xgcc')
    assert 'RSXCC ?= python3' in out and '--gcc /opt/xgcc' in out
    assert '$(RSXCC) -I build/gcc/adapt' in out and 'hello.c' in out
    for part in ('START.OBJ', 'GCC.OLB'):
        assert 'build/gcc/' + part + ':' in out
    # the task links the runtime
    assert 'START.OBJ' in out and 'GCC.OLB/LB' in out and 'GADAPT' not in out and 'RSXLIBC' not in out


def test_rsx_basename_drops_switches_and_module_lists_after_a_file_name():
    sys.path.insert(0, TOOLS)
    import mkcross
    assert mkcross.rsx_basename("X11LIB.OLB/LB") == "X11LIB"
    assert mkcross.rsx_basename("X11LIB.OLB/LB:XRECV:XRDBCB") == "X11LIB"
    assert mkcross.rsx_basename("LB:[1,1]IPLIB/LB") == "IPLIB"
    assert mkcross.rsx_basename("build/X11LIB/X11LIB.OLB") == "X11LIB"
    assert mkcross.rsx_basename("src/x11lib/xwire.mac") == "XWIRE" or mkcross.rsx_basename("src/x11lib/xwire.mac").upper() == "XWIRE"


def _gen_cpp(tmp_path, target_extra=None, *extra):
    (tmp_path / 'main.cpp').write_text('int main(){return 0;}\n')
    target = {'name': 'hellopp', 'output': 'HELLOPP', 'remoteRoot': 'SY:[GCCT]', 'sources': ['main.cpp'],
              'tkb': {'task': 'HELLOPP', 'units': 8, 'asg': ['TI:1'], 'options': ['STACK=512']}}
    target.update(target_extra or {})
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [target]}))
    env = dict(os.environ)
    env.pop('RSXCC_GCC', None)
    return subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model',
                           str(tmp_path / 'rsx11m.build.json'), '--stdout', '--link11', 'link11', *extra],
                          capture_output=True, text=True, env=env).stdout


def test_cpp_is_skipped_without_gcc(tmp_path):
    out = _gen_cpp(tmp_path)
    assert 'RSXCC' not in out and 'skipped main.cpp' in out


def test_cpp_target_builds_with_gcc(tmp_path):
    out = _gen_cpp(tmp_path, None, '--gcc', '/opt/xgcc')
    # the C++ include path, and the C++ run-time (new/delete, streams, Tty, Terminal) in GCC.OLB
    assert '-I $(RSXLIB)/cxx/include' in out and 'main.cpp' in out
    for part in ('cxxrt', 'tty', 'terminal', 'args', 'timer'):
        assert 'lib_%s.obj' % part in out
    assert 'build/gcc/START.OBJ:' in out and 'build/gcc/GCC.OLB:' in out and 'GCC.OLB/LB' in out


def test_cpp_runtime_carries_the_ast_support_tty_stands_on(tmp_path):
    # Tty is TerminalInput -> Reactor -> exec_rsx -> the directive wrappers and AST entries (rsxast.mac), the registry (ast.cpp), rsx_ia
    out = _gen_cpp(tmp_path, None, '--gcc', '/opt/xgcc')
    for part in ('exec_rsx', 'rsxast', 'ast', 'rsxia'):
        assert 'lib_%s.obj' % part in out
    assert '$(RSXLIB)/ast/rsxast.mac' in out and '$(RSXLIB)/ast/ast.cpp' in out and '$(RSXLIB)/eh/rsxia.c' in out
    olb = [l for l in out.splitlines() if 'create-olb' in l and 'GCC' in l.upper()]
    assert olb and all(x in olb[0] for x in ('lib_rsxast.obj', 'lib_ast.obj', 'lib_rsxia.obj', 'lib_exec_rsx.obj'))
    asm = [l for l in out.splitlines() if 'rsxast.mac' in l and '$(MACRO11)' in l]
    assert asm and '-o build/gcc/lib_rsxast.obj' in asm[0]


def test_c_target_does_not_build_the_cxx_runtime(tmp_path):
    out = _gen(tmp_path, '--gcc', '/opt/xgcc')
    assert 'lib_cxxrt.obj' not in out and '-I $(RSXLIB)/cxx/include' not in out


def test_cpp_target_optimization_and_flags(tmp_path):
    # -Os miscompiles some C++: a target can ask for another level and pass switches
    out = _gen_cpp(tmp_path, {'gcc': {'opt': 'O1', 'cflags': ['-fno-defer-pop']}}, '--gcc', '/opt/xgcc')
    assert '-O1' in out and '--cflag=-fno-defer-pop' in out


def _gen_overlay(tmp_path, *extra):
    (tmp_path / 'main.c').write_text('int main(void){return 0;}\n')
    (tmp_path / 'a.c').write_text('int a(void){return 1;}\n')
    (tmp_path / 'ov.odl').write_text('\t.ROOT\trt-lib-*(sa)\nrt:\t.FCTR\tSY:START-SY:MAIN\n'
                                     'sa:\t.FCTR\tSY:A\nlib:\t.FCTR\tGCC/LB-LB:[1,1]SYSLIB/LB\n\t.END\n')
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [{
        'name': 'ov', 'output': 'OV', 'remoteRoot': 'SY:[GCCT]', 'sources': ['main.c', 'a.c'],
        'tkb': {'task': 'OV', 'overlay': 'ov.odl', 'units': 8, 'asg': ['TI:1']}}]}))
    env = dict(os.environ)
    env.pop('RSXCC_GCC', None)
    return subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model',
                           str(tmp_path / 'rsx11m.build.json'), '--stdout', '--link11', 'link11', *extra],
                          capture_output=True, text=True, env=env).stdout


def test_c_overlay_target_links_through_its_odl(tmp_path):
    out = _gen_overlay(tmp_path, '--gcc', '/opt/xgcc')
    # the ODL, not the TKB line, names START, the objects and GCC.OLB; the TKB line is the overlay form
    assert "'OV.TSK,OV.MAP/-SP=OV/MP'" in out
    assert 'cp -p ' in out and 'build/OV/OV.ODL' in out
    # START.OBJ and GCC.OLB are built first and reachable as SY:START and GCC/LB from the task's directory
    assert 'build/gcc/START.OBJ' in out and 'build/gcc/GCC.OLB' in out
    assert 'ln -sf $(CURDIR)/build/gcc/GCC.OLB build/OV/GCC.OLB' in out
    assert "'SY'=$(CURDIR)/build/OV:$(CURDIR)/build/gcc" in out
    assert 'START.OBJ,' not in out and 'GCC.OLB/LB' not in out


def test_c_overlay_target_is_skipped_without_gcc(tmp_path):
    out = _gen_overlay(tmp_path)
    assert 'skipped main.c' in out


def _gen_dec(tmp_path, *extra):
    (tmp_path / 'fio.c').write_text('int main(void){return 0;}\n')
    (tmp_path / 'lib').mkdir()
    for n in ('CEISRSX.OLB', 'SYSLIB.OLB'):
        (tmp_path / 'lib' / n).write_bytes(b'')
    extra = ('--lib-dir', str(tmp_path / 'lib')) + extra
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [{
        'name': 'fio', 'output': 'FIO', 'remoteRoot': 'SY:[GCCT]', 'sources': ['fio.c'], 'gcc': {'dec': True},
        'tkb': {'task': 'FIO', 'units': 8, 'options': ['STACK=512'],
                'libs': ['LB:[1,1]CEISRSX.OLB/LB:$PFCXF', 'LB:[1,1]CEISRSX.OLB/LB', 'LB:[1,1]SYSLIB.OLB/LB']}}]}))
    env = dict(os.environ)
    env.pop('RSXCC_GCC', None)
    return subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model',
                           str(tmp_path / 'rsx11m.build.json'), '--stdout', '--link11', 'link11', *extra],
                          capture_output=True, text=True, env=env).stdout


def test_dec_runtime_target_compiles_with_dec_main_and_headers(tmp_path):
    out = _gen_dec(tmp_path, '--gcc', '/opt/xgcc')
    rule = [l for l in out.splitlines() if l.startswith('\t$(RSXCC)') and 'fio.c' in l][0]
    assert '--dec-main' in rule and '--cflag=-std=gnu99' in rule and '--cflag=-fpermissive' in rule
    # DEC's headers are searched before the freestanding ones
    assert rule.index('$(RSXLIB)/dec/include') < rule.index('$(RSXLIB)/include')


def test_dec_runtime_target_links_decmain_not_start(tmp_path):
    out = _gen_dec(tmp_path, '--gcc', '/opt/xgcc')
    assert 'build/gcc/DECMAIN.OBJ:' in out and '$(RSXLIB)/decmain.mac' in out
    tkb = [l for l in out.splitlines() if l.startswith('\t@printf') and 'FIO.TSK' in l][0]
    assert 'FIO.OBJ,DECMAIN.OBJ,GCC.OLB/LB,' in tkb
    assert 'START.OBJ' not in tkb
    # the order DEC C needs: FCS support first, then the C library, then SYSLIB
    assert tkb.index('CEISRSX.OLB/LB:$$PFCXF') < tkb.index('CEISRSX.OLB/LB,') < tkb.index('SYSLIB')


def test_plain_c_target_is_not_dec(tmp_path):
    out = _gen(tmp_path, '--gcc', '/opt/xgcc')
    assert 'DECMAIN' not in out and 'dec/include' not in out and '--dec-main' not in out


def _gen_id(tmp_path, tkb_extra, target_extra=None, *extra):
    (tmp_path / 'hello.c').write_text('int main(void){return 0;}\n')
    (tmp_path / 'lib').mkdir(exist_ok=True)
    (tmp_path / 'lib' / 'SYSLIB.OLB').write_bytes(b'')
    tkb = {'task': 'HI', 'units': 8, 'asg': ['TI:1'], 'options': ['STACK=256'], 'libs': ['LB:[1,1]SYSLIB.OLB/LB']}
    tkb.update(tkb_extra)
    target = {'name': 'hi', 'output': 'HI', 'remoteRoot': 'SY:[GCCT]', 'sources': ['hello.c'], 'tkb': tkb}
    target.update(target_extra or {})
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [target]}))
    env = dict(os.environ)
    env.pop('RSXCC_GCC', None)
    r = subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model',
                        str(tmp_path / 'rsx11m.build.json'), '--stdout', '--link11', 'link11',
                        '--lib-dir', str(tmp_path / 'lib'), *extra],
                       capture_output=True, text=True, env=env)
    return r.stdout + r.stderr


def test_id_space_task_switch(tmp_path):
    # a separate I and D space task: link11 reads /ID on the task image file
    out = _gen_id(tmp_path, {'idSpace': True}, None, '--gcc', '/opt/xgcc')
    assert "'HI.TSK/ID,HI.MAP/-SP=START.OBJ," in out


def test_id_space_keeps_other_task_switches(tmp_path):
    out = _gen_id(tmp_path, {'idSpace': True, 'taskSwitches': ['FP']}, None, '--gcc', '/opt/xgcc')
    assert 'HI.TSK/FP/ID,' in out


def test_id_space_is_not_repeated(tmp_path):
    out = _gen_id(tmp_path, {'idSpace': True, 'taskSwitches': ['ID']}, None, '--gcc', '/opt/xgcc')
    assert 'HI.TSK/ID,' in out and '/ID/ID' not in out


def test_id_space_refuses_the_dec_runtime(tmp_path):
    # DEC C's run-time library is one flat space
    out = _gen_id(tmp_path, {'idSpace': True}, {'gcc': {'dec': True}}, '--gcc', '/opt/xgcc')
    assert 'skipped task' in out and 'DEC' in out and 'HI.TSK/ID' not in out


def test_dec_runtime_target_builds_the_vprintf_translation(tmp_path):
    out = _gen_dec(tmp_path, '--gcc', '/opt/xgcc')
    assert 'lib_vfmt.obj' in out and '$(RSXLIB)/dec/vfmt.c' in out


def test_plain_c_target_has_no_vprintf_translation(tmp_path):
    assert 'vfmt' not in _gen(tmp_path, '--gcc', '/opt/xgcc')


# The C++ heap backends (doc/RSXTL-user-guide.md): "gcc": {"heap": ...}, bqt by default

def _tkb_line_inputs(out):
    """The link inputs of the generated TKB command file, joined."""
    text = out.replace(',\n', ',').replace("' '", '').replace('$$', '$')     # the recipe's quoting and make's escaping
    for line in text.splitlines():
        if '.TSK' in line and '=' in line and 'START.OBJ' in line:
            return line.split('=', 1)[1]
    return ''


def test_cpp_heap_is_bqt_by_default(tmp_path):
    out = _gen_cpp(tmp_path, None, '--gcc', '/opt/xgcc')
    links = _tkb_line_inputs(out)
    assert 'GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB' in links
    assert 'HEAPDECC' not in out and 'HEAPSTAT' not in out and 'CEISRSX' not in links
    assert 'lib_heapuse.obj' in out and 'lib_heapbqt.obj' in out and 'VMDM.OLB' in out   # the bqt binding is in GCC.OLB; its libraries are built


def test_cpp_heapbqt_named_is_the_default(tmp_path):
    assert _tkb_line_inputs(_gen_cpp(tmp_path, {'gcc': {'heap': 'bqt'}}, '--gcc', '/opt/xgcc')) == \
        _tkb_line_inputs(_gen_cpp(tmp_path, None, '--gcc', '/opt/xgcc'))


def test_cpp_heapdecc_links_dec_malloc_and_not_bqtlib(tmp_path):
    out = _gen_cpp(tmp_path, {'gcc': {'heap': 'decc'}}, '--gcc', '/opt/xgcc')
    links = _tkb_line_inputs(out)
    assert 'HEAPDECC.OBJ' in links and links.index('HEAPDECC.OBJ') < links.index('GCC.OLB/LB')     # before GCC.OLB's heapbqt
    assert 'GCC.OLB/LB,LB:[1,1]CEISRSX.OLB/LB:VEXTA:C$MLLD:C$INIT,LB:[1,1]CEISRSX.OLB/LB' in links
    assert 'BQTLIB' not in links and 'VMDM' not in links
    assert 'build/gcc/HEAPDECC.OBJ:' in out and 'heapuse.cpp' in out and '-DRSX_HEAP_DECC' in out and 'VMDM.OLB:' not in out


def test_cpp_heapstat_needs_no_library(tmp_path):
    out = _gen_cpp(tmp_path, {'gcc': {'heap': 'static'}}, '--gcc', '/opt/xgcc')
    links = _tkb_line_inputs(out)
    assert 'HEAPSTAT.OBJ' in links and links.index('HEAPSTAT.OBJ') < links.index('GCC.OLB/LB')
    assert 'BQTLIB' not in links and 'CEISRSX' not in links and 'VMDM' not in links
    assert 'build/gcc/HEAPSTAT.OBJ:' in out and '-DRSX_HEAP_STATIC' in out


def test_cpp_heapvmm_is_a_placeholder_object(tmp_path):
    out = _gen_cpp(tmp_path, {'gcc': {'heap': 'vmm'}}, '--gcc', '/opt/xgcc')
    assert 'HEAPVMM.OBJ' in _tkb_line_inputs(out) and '-DRSX_HEAP_VMM' in out


def test_cpp_heap_unknown_backend_is_refused(tmp_path):
    (tmp_path / 'main.cpp').write_text('int main(){return 0;}\n')
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [{
        'name': 'x', 'output': 'X', 'remoteRoot': 'SY:[GCCT]', 'sources': ['main.cpp'], 'gcc': {'heap': 'tcmalloc'},
        'tkb': {'task': 'X', 'units': 8, 'asg': ['TI:1'], 'options': ['STACK=512']}}]}))
    r = subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model', str(tmp_path / 'rsx11m.build.json'),
                        '--stdout', '--link11', 'link11', '--gcc', '/opt/xgcc'], capture_output=True, text=True)
    assert r.returncode != 0 and 'tcmalloc' in r.stderr


def test_c_target_has_no_heap_backend(tmp_path):
    out = _gen(tmp_path, '--gcc', '/opt/xgcc')
    assert 'BQTLIB' not in out and 'HEAP' not in out


def test_cpp_heaps_named_at_the_call_add_their_libraries(tmp_path):
    out = _gen_cpp(tmp_path, {'gcc': {'heaps': ['static']}}, '--gcc', '/opt/xgcc')
    links = _tkb_line_inputs(out)
    assert 'GCC.OLB/LB,LB:[1,1]BQTLIB/LB,VMDM.OLB/LB' in links and 'HEAPSTAT' not in links      # bqt stays the default, static needs nothing
    links = _tkb_line_inputs(_gen_cpp(tmp_path, {'gcc': {'heap': 'static', 'heaps': ['bqt']}}, '--gcc', '/opt/xgcc'))
    assert 'HEAPSTAT.OBJ' in links and 'BQTLIB' in links and 'VMDM.OLB/LB' in links           # static by default, new (rsx::bqt) needs BQTLIB


def test_cpp_bqt_and_decc_heaps_cannot_share_a_task(tmp_path):
    (tmp_path / 'main.cpp').write_text('int main(){return 0;}\n')
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [{
        'name': 'x', 'output': 'X', 'remoteRoot': 'SY:[GCCT]', 'sources': ['main.cpp'], 'gcc': {'heap': 'decc', 'heaps': ['bqt']},
        'tkb': {'task': 'X', 'units': 8, 'asg': ['TI:1'], 'options': ['STACK=512']}}]}))
    r = subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model', str(tmp_path / 'rsx11m.build.json'),
                        '--stdout', '--link11', 'link11', '--gcc', '/opt/xgcc'], capture_output=True, text=True)
    assert r.returncode != 0 and 'cannot be used in one task' in r.stderr


def test_cpp_exceptions_compile_link_and_build_the_eh_runtime(tmp_path):
    out = _gen_cpp(tmp_path, {'gcc': {'exceptions': True}}, '--gcc', '/opt/xgcc')
    links = _tkb_line_inputs(out)
    # the throwing new and the exception runtime come before RSXEH.OLB, which comes before GCC.OLB (newthrow's out_of_memory beats newfail's)
    order = ['START.OBJ', 'MAIN.OBJ', 'NEWTHROW.OBJ', 'CXXEH.OBJ', 'UNWIND.OBJ', 'XFRAME.OBJ', 'XLSDA.OBJ', 'RSXEH.OLB/LB', 'GCC.OLB/LB',
             'LB:[1,1]BQTLIB/LB', 'VMDM.OLB/LB']
    assert links.replace('\n', '').startswith(','.join(order))
    assert '-fexceptions' in out and '-fno-rtti' in out and '-I $(RSXLIB)/eh/include' in out
    for n in ('NEWTHROW', 'CXXEH', 'UNWIND', 'XFRAME', 'XLSDA'):
        assert 'build/gcc/%s.OBJ:' % n in out
    assert 'build/gcc/RSXEH.OLB:' in out and 'rsxjmp.mac' in out and 'seh.c' in out


def test_cpp_target_has_exceptions_by_default(tmp_path):
    out = _gen_cpp(tmp_path, None, '--gcc', '/opt/xgcc')
    assert '-fexceptions' in out and 'build/gcc/NEWTHROW.OBJ:' in out and 'build/gcc/RSXEH.OLB:' in out


def test_cpp_exceptions_false_links_no_eh_runtime(tmp_path):
    out = _gen_cpp(tmp_path, {'gcc': {'exceptions': False}}, '--gcc', '/opt/xgcc')
    assert 'RSXEH' not in out and 'NEWTHROW' not in out and '-fexceptions' not in out


def test_exceptions_need_a_cxx_source(tmp_path):
    (tmp_path / 'main.c').write_text('int main(){return 0;}\n')
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [{
        'name': 'x', 'output': 'X', 'remoteRoot': 'SY:[GCCT]', 'sources': ['main.c'], 'gcc': {'exceptions': True},
        'tkb': {'task': 'X', 'units': 8, 'asg': ['TI:1'], 'options': ['STACK=512']}}]}))
    r = subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model', str(tmp_path / 'rsx11m.build.json'),
                        '--stdout', '--link11', 'link11', '--gcc', '/opt/xgcc'], capture_output=True, text=True)
    assert r.returncode != 0 and 'needs a C++ source' in r.stderr


def test_cpp_overlay_target_with_exceptions_stages_the_eh_runtime(tmp_path):
    (tmp_path / 'main.cpp').write_text('int main(){return 0;}\n')
    (tmp_path / 'a.cpp').write_text('int a(){return 1;}\n')
    (tmp_path / 'ov.odl').write_text('\t.ROOT\trt-lib-*(sa)\nrt:\t.FCTR\tSY:START-SY:MAIN-SY:NEWTHROW-SY:CXXEH-SY:UNWIND-SY:XFRAME-SY:XLSDA\n'
                                     'sa:\t.FCTR\tSY:A\nlib:\t.FCTR\tRSXEH/LB-GCC/LB-LB:[1,1]SYSLIB/LB\n\t.END\n')
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [{
        'name': 'ov', 'output': 'OV', 'remoteRoot': 'SY:[GCCT]', 'sources': ['main.cpp', 'a.cpp'], 'gcc': {'exceptions': True},
        'tkb': {'task': 'OV', 'overlay': 'ov.odl', 'units': 8, 'asg': ['TI:1']}}]}))
    out = subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model', str(tmp_path / 'rsx11m.build.json'), '--stdout',
                          '--link11', 'link11', '--gcc', '/opt/xgcc'], capture_output=True, text=True).stdout
    assert '-fexceptions' in out and 'build/gcc/NEWTHROW.OBJ:' in out and 'build/gcc/RSXEH.OLB:' in out
    assert 'ln -sf $(CURDIR)/build/gcc/RSXEH.OLB build/OV/RSXEH.OLB' in out
    assert "'SY'=$(CURDIR)/build/OV:$(CURDIR)/build/gcc" in out


def test_link_step_gives_link11_output_upper_case_names(tmp_path):
    # link11 writes ov.tsk, ov.map and ov.stb in TKB mode; the makefile and the packages name OV.TSK and so on, which a case-sensitive
    # host does not treat as the same file.  The recipe line after the link renames them (checked here on the recipe itself).
    out = _gen_overlay(tmp_path, '--gcc', '/opt/xgcc')
    line = next(l for l in out.splitlines() if l.startswith('\t@cd build/OV && for n in '))
    script = line.strip()[1:].replace('$$', '$')
    work = tmp_path / 'run'
    (work / 'build' / 'OV').mkdir(parents=True)
    for name in ('ov.tsk', 'ov.map', 'ov.stb', 'other.dat'):
        (work / 'build' / 'OV' / name).write_text(name)
    subprocess.run(['sh', '-c', script], cwd=work, check=True)
    assert sorted(os.listdir(work / 'build' / 'OV')) == ['OV.MAP', 'OV.STB', 'OV.TSK', 'other.dat']


def test_packages_look_for_their_files_in_the_mapped_directories(tmp_path):
    """A package that repackages a file from another project (CRPSMB.TSK from the crypto package)
    finds it in the directory its logical name is mapped to."""
    lib = tmp_path / 'cryptolib'
    lib.mkdir()
    (tmp_path / 'p.rpm').write_text('-NAME\nP\nd\n-VERSION\nV1.00\n-DESCR\n;\n-DEP\n-FILES\n'
                                    'LB:[X]LIBX.TSK=SY:[X]LIBX.TSK(LIBX)\n')
    (tmp_path / 'h.mac').write_text('\t.TITLE H\n\t.END\n')
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [
        {'name': 'h', 'remoteRoot': 'SY:[X]', 'sources': ['h.mac'], 'tkb': {'task': 'H', 'units': 2}},
        {'name': 'pkgs', 'type': 'bundle', 'remoteRoot': 'SY:[X]', 'sources': ['p.rpm']}]}))
    lbr = tmp_path / 'lbr.py'
    lbr.write_text('def create_universal(): pass\n')
    out = subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model',
                          str(tmp_path / 'rsx11m.build.json'), '--stdout', '--link11', 'link11',
                          '--map', 'CRYPTO$LIB=%s' % lib, '--lbr', 'python3 %s' % lbr,
                          '--mkpkg', os.path.join(TOOLS, 'mkpkg.py')],
                         capture_output=True, text=True).stdout
    assert '--search %s' % lib in out


def test_cpp_runtime_carries_the_resolver_adapter_without_forcing_iplib(tmp_path):
    # rsx::net::Resolver is netres.cpp + net/rsxres.mac; they are library modules, pulled only by a task that uses them (and then needs IPLIB)
    out = _gen_cpp(tmp_path, None, '--gcc', '/opt/xgcc')
    assert 'lib_netres.obj' in out and 'lib_rsxrs.obj' in out
    assert '$(RSXLIB)/net/rsxres.mac' in out and '$(RSXLIB)/cxx/netres.cpp' in out
    assert 'IPLIB' not in out.upper().replace('RSXRES', '')


def _gen_rust(tmp_path, node=None, *extra):
    crate = tmp_path / 'src' / 'stackrs'
    crate.mkdir(parents=True)
    (crate / 'Cargo.toml').write_text('[package]\nname = "stackrs"\nversion = "0.1.0"\nedition = "2021"\n')
    (crate / 'src').mkdir()
    (crate / 'src' / 'main.rs').write_text('#![no_std]\n')
    entry = ['src/stackrs/Cargo.toml'] + ([{'rust': node}] if node is not None else [])
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [{
        'name': 'stackrs', 'output': 'STACKRS', 'remoteRoot': 'SY:[GCCT]', 'sources': entry,
        'tkb': {'task': 'STACKRS', 'units': 8, 'asg': ['TI:1'], 'options': ['STACK=512']}}]}))
    env = dict(os.environ)
    env.pop('RSXCC_GCC', None)
    return subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model',
                           str(tmp_path / 'rsx11m.build.json'), '--stdout', '--link11', 'link11', *extra],
                          capture_output=True, text=True, env=env).stdout


def test_rust_crate_is_skipped_without_gcc(tmp_path):
    out = _gen_rust(tmp_path)
    assert 'RSXRUSTC' not in out and 'skipped' in out


def test_rust_crate_node_rules(tmp_path):
    out = _gen_rust(tmp_path, {'name': 'SRSTACK', 'rustflags': ['-Cdebuginfo=0']}, '--gcc', '/opt/xgcc')
    # the crate object: named by the node, built by rsxrustc against the core subset
    assert 'build/STACKRS/SRSTACK.OBJ:' in out
    assert '$(RSXRUSTC) ' in out and '--name SRSTACK' in out and '--core-dir build/gcc/rust' in out
    assert '--rustflag=-Cdebuginfo=0' in out and '--gcc /opt/xgcc' in out
    # the core subset and its C object, once
    assert out.count('build/gcc/rust/libcore.rmeta:') == 1 and out.count('build/gcc/RSTCORE.OBJ:') == 1
    assert 'core/build.sh build/gcc/rust' in out and 'core_cs/core_*.c' in out
    # linked once, with START.OBJ and GCC.OLB
    link = [l for l in out.splitlines() if 'build/STACKRS/SRSTACK.OBJ' in l and 'START.OBJ' in l]
    assert link and all(l.count('RSTCORE.OBJ') == 1 for l in link)
    assert 'START.OBJ,SRSTACK.OBJ,RSTCORE.OBJ,GCC.OLB/LB' in out
    assert any('RSTCORE.OBJ' in l and 'GCC.OLB' in l for l in out.splitlines())


def test_rust_object_stem_defaults_to_the_crate_directory(tmp_path):
    out = _gen_rust(tmp_path, None, '--gcc', '/opt/xgcc')
    assert 'build/STACKRS/STACKRS.OBJ:' in out and '--name STACKRS' in out


def test_rust_crate_builds_end_to_end(tmp_path):
    """generate -> make -> the crate's object and a task image (needs the cross GCC and the rustic toolchain)."""
    import shutil
    gcc = os.environ.get('RSXCC_GCC')
    rustup = shutil.which('rustup') or os.path.expanduser('~/.cargo/bin/rustup')
    macro11 = os.environ.get('MACRO11') or shutil.which('macro11')
    link11 = os.environ.get('LINK11') or shutil.which('link11')
    if not (gcc and macro11 and link11 and os.path.exists(rustup) and shutil.which('make')):
        return          # pytest.skip without importing pytest at module level
    if subprocess.run([rustup, 'run', 'rustic', 'rustc', '-vV'], capture_output=True).returncode:
        return
    crate = os.path.join(os.path.dirname(__file__), '..', 'rust', 'hello')
    os.symlink(os.path.abspath(crate), tmp_path / 'hello')
    (tmp_path / 'rsx11m.build.json').write_text(json.dumps({'targets': [{
        'name': 'rshello', 'output': 'RSHELLO', 'remoteRoot': 'SY:[GCCT]', 'sources': ['hello/Cargo.toml', {'rust': {'name': 'RSHLO'}}],
        'tkb': {'task': 'RSHELLO', 'units': 8, 'asg': ['TI:1'], 'options': ['STACK=512']}}]}))
    env = dict(os.environ, PATH=os.path.dirname(rustup) + os.pathsep + os.environ['PATH'])
    gen = subprocess.run([sys.executable, os.path.join(TOOLS, 'mkcross.py'), '--model', str(tmp_path / 'rsx11m.build.json'),
                          '--workspace-root', str(tmp_path), '--macro11', macro11, '--gcc', gcc, '--output', str(tmp_path / 'makefile')],
                         capture_output=True, text=True, env=env)
    assert gen.returncode == 0, gen.stderr
    made = subprocess.run(['make', '-f', 'makefile', 'build/RSHELLO/RSHLO.OBJ', 'build/gcc/RSTCORE.OBJ'], cwd=tmp_path, capture_output=True, text=True, env=env)
    assert made.returncode == 0, made.stdout[-2000:] + made.stderr[-2000:]
    assert (tmp_path / 'build' / 'RSHELLO' / 'RSHLO.OBJ').stat().st_size > 0
    assert (tmp_path / 'build' / 'gcc' / 'RSTCORE.OBJ').exists()


def test_c_and_cpp_objects_depend_on_the_headers_the_compiler_read(tmp_path):
    out = _gen_cpp(tmp_path, None, '--gcc', '/opt/xgcc')
    assert '--deps build/HELLOPP/MAIN.OBJ.d' in out and '-include build/HELLOPP/MAIN.OBJ.d' in out
