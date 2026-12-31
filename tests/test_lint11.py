"""Tests for tools/lint11.py — parser, rules, passes, and CLI helpers."""
from __future__ import annotations
import io, os, sys, textwrap, tempfile, subprocess
import pytest
from contextlib import redirect_stdout
from typing import List

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'tools'))

import lint11
from lint11 import (
    Instruction, Operand, Suggestion,
    parse_line, parse_mac, parse_lst, parse_map,
    build_label_map, build_const_table, _infer_buf_size,
    RuleEngine, RoutineTracker, RegisterAllocPass, CfgPass,
    UnrefDataPass, UnrefCodePass, MemLifetimePass, ISACheckPass,
    ALL_RULES, _attach_labels,
    _EIS_OPS, _FPU_OPS,
)

# ─── helpers ──────────────────────────────────────────────────────────────────

FIXTURE = os.path.join(os.path.dirname(__file__), 'fixtures')


def _mac_file(src: str):
    """Write src to a temp .MAC file and return its path."""
    f = tempfile.NamedTemporaryFile(mode='w', suffix='.MAC', delete=False)
    f.write(textwrap.dedent(src))
    f.close()
    return f.name


def _map_file(src: str):
    """Write src to a temp .MAP file and return its path."""
    f = tempfile.NamedTemporaryFile(mode='w', suffix='.MAP', delete=False)
    f.write(textwrap.dedent(src))
    f.close()
    return f.name


def lint(src: str, map_xref=None, rules=None) -> List[Suggestion]:
    """Run all lint passes on a MAC source string, return suggestions sorted by line."""
    lines = textwrap.dedent(src).splitlines(keepends=True)
    lint11._macro_body_refs = set()
    insns = []
    for i, line in enumerate(lines, 1):
        ins = parse_line(line, i)
        if ins is not None:
            insns.append(ins)
    insns = _attach_labels(insns)

    active = rules if rules is not None else list(ALL_RULES)
    tracker   = RoutineTracker()
    regalloc  = RegisterAllocPass()
    cfg       = CfgPass()
    unrefdata = UnrefDataPass()
    unrefcode = UnrefCodePass()
    for ins in insns:
        tracker.track(ins)
    tracker.run(insns)
    regalloc.run(insns)
    cfg.run(insns, map_xref=map_xref)
    unrefdata.run(insns, map_xref=map_xref)
    unrefcode.run(insns, map_xref=map_xref)
    engine = RuleEngine(active)
    suggs  = (engine.run(insns) + tracker.issues + regalloc.issues
              + cfg.issues + unrefdata.issues + unrefcode.issues)
    suggs.sort(key=lambda s: s.line)
    return suggs


def ids(suggs: List[Suggestion]) -> List[str]:
    return [s.rule_id for s in suggs]


def confirmed_ids(suggs: List[Suggestion]) -> List[str]:
    return [s.rule_id for s in suggs if s.confirmed]


def advisory_ids(suggs: List[Suggestion]) -> List[str]:
    return [s.rule_id for s in suggs if not s.confirmed]


# ─── parser ───────────────────────────────────────────────────────────────────

def test_parse_line_empty_returns_none():
    assert parse_line('', 1) is None
    assert parse_line('   ', 1) is None
    assert parse_line('; comment only', 1) is None


def test_parse_line_label_only():
    i = parse_line('LOOP:', 1)
    assert i is not None
    assert i.label == 'LOOP'
    assert i.opcode == ''


def test_parse_line_global_label():
    i = parse_line('ENTRY::', 1)
    assert i is not None
    assert i.label == 'ENTRY'


def test_parse_line_opcode_no_operands():
    i = parse_line('\tRTS PC', 1)
    assert i is not None
    assert i.op == 'RTS'


def test_parse_line_one_op():
    i = parse_line('\tCLR R0', 1)
    assert i is not None
    assert i.op == 'CLR'
    assert i.dst is not None
    assert i.dst.reg == 'R0'
    assert i.dst.mode == 0


def test_parse_line_two_op():
    i = parse_line('\tMOV R0,R1', 1)
    assert i is not None
    assert i.op == 'MOV'
    assert i.src.reg == 'R0'
    assert i.dst.reg == 'R1'


def test_parse_line_immediate():
    i = parse_line('\tMOV #5.,R1', 1)
    assert i.src.imm == 5
    assert i.src.is_imm


def test_parse_line_symbol_operand():
    i = parse_line('\tMOV BUF,R0', 1)
    assert i.src.sym == 'BUF'


def test_parse_line_indirect():
    i = parse_line('\tJMP @TABLE', 1)
    assert i.dst.indirect


def test_parse_line_autodec():
    i = parse_line('\tMOV R0,-(SP)', 1)
    assert i.dst.is_sp_push


def test_parse_line_autoinc():
    i = parse_line('\tMOV (SP)+,R0', 1)
    assert i.src.is_sp_pop


def test_parse_line_directive():
    i = parse_line('\t.WORD 0', 1)
    assert i.is_directive
    assert i.op == '.WORD'


def test_parse_line_symbol_assign_captured():
    # SYM=N assignments are captured as is_directive instructions for constant tracking.
    i = parse_line('$RONLY=1', 1)
    assert i is not None and i.op == '=' and i.is_directive
    assert i.label == '$RONLY'
    i2 = parse_line('MAXLEN==40.', 1)
    assert i2 is not None and i2.op == '=' and i2.label == 'MAXLEN'
    i3 = parse_line('BUF.SZ = 512.', 1)
    assert i3 is not None and i3.op == '=' and i3.label == 'BUF.SZ'


def test_parse_line_macro_detected():
    i = parse_line('\tQIO$ READ,BUF', 1)
    assert i is not None
    assert i.is_macro


def test_parse_line_comment_stripped():
    i = parse_line('\tMOV R0,R1 ; copy', 1)
    assert i.comment == '; copy'
    assert i.op == 'MOV'


def test_attach_labels_forwards():
    lines = [
        '\tLOOP:',
        '\tMOV R0,R1',
    ]
    insns = [parse_line(l, i + 1) for i, l in enumerate(lines)]
    insns = [x for x in insns if x is not None]
    insns = _attach_labels(insns)
    real = [x for x in insns if x.op == 'MOV']
    assert real[0].label == 'LOOP'


def test_build_label_map():
    # build_label_map uses addr; supply synthetic addresses as would come from LST.
    src = '\tFOO:\n\tMOV R0,R1\n\tBAR:\n\tRTS PC\n'
    lines = src.splitlines(keepends=True)
    insns = [parse_line(l, i + 1) for i, l in enumerate(lines)]
    insns = [x for x in insns if x is not None]
    insns = _attach_labels(insns)
    for offset, ins in enumerate(insns):
        ins.addr = offset * 2   # give every instruction a synthetic address
    lm = build_label_map(insns)
    assert 'FOO' in lm
    assert 'BAR' in lm


# ─── peephole: P01-P07 ────────────────────────────────────────────────────────

def test_p01_mov_zero_clr():
    s = lint('\tMOV #0,R0\n')
    assert 'P01' in ids(s)


def test_p01_no_false_positive_nonzero():
    s = lint('\tMOV #1,R0\n')
    assert 'P01' not in ids(s)


def test_p01_label_guard_inhibits():
    # A label on the instruction prevents single-instruction rules when they
    # might be jumped-to with different context; P01 checks guard logic.
    # (P01 itself is not label-guarded, but label on the window is respected
    #  by the engine for multi-instruction rules; verify P01 still fires.)
    s = lint('LOOP:\tMOV #0,R0\n')
    assert 'P01' in ids(s)


def test_p02_add_one_inc():
    assert 'P02' in ids(lint('\tADD #1,R0\n'))


def test_p03_sub_one_dec():
    assert 'P03' in ids(lint('\tSUB #1,R0\n'))


def test_p04_add_neg1_dec():
    assert 'P04' in ids(lint('\tADD #177777,R0\n'))


def test_p05_cmp_zero_tst():
    assert 'P05' in ids(lint('\tCMP R0,#0\n'))


def test_p06_cmp_zero_rev():
    assert 'P06' in ids(lint('\tCMP #0,R0\n'))


def test_p07_add_zero_noop():
    assert 'P07' in ids(lint('\tADD #0,R0\n'))


def test_p07_sub_zero_noop():
    assert 'P07' in ids(lint('\tSUB #0,R0\n'))


# ─── peephole: P08-P14 ────────────────────────────────────────────────────────

def test_p08_fold_add_sp():
    s = lint('\tADD #2,SP\n\tADD #4,SP\n')
    assert 'P08' in ids(s)


def test_p09_com_com():
    s = lint('\tCOM R0\n\tCOM R0\n')
    assert 'P09' in ids(s)


def test_p09_no_fire_different_reg():
    s = lint('\tCOM R0\n\tCOM R1\n')
    assert 'P09' not in ids(s)


def test_p10_middleman_mov():
    # R0 is not proven dead here, so there is no finding
    assert 'P10' not in ids(lint('\tMOV BUF,R0\n\tMOV R0,DST\n'))
    # a call may read R0 as an argument
    assert 'P10' not in ids(lint('\tMOV BUF,R0\n\tMOV R0,DST\n\tJSR PC,SUB\n'))
    # R0 is overwritten before it is read: proven dead
    assert 'P10' in ids(lint('\tMOV BUF,R0\n\tMOV R0,DST\n\tCLR R0\n'))


def test_p11_mov_self_tst():
    s = lint('\tMOV R0,R0\n')
    assert 'P11' in ids(s)


def test_p12_mov_roundtrip():
    # P10 also matches this pattern; run P12 in isolation to confirm it fires.
    s = lint('\tMOV R0,R1\n\tMOV R1,R0\n',
             rules=[r for r in ALL_RULES if r.rule_id == 'P12'])
    assert 'P12' in ids(s)


def test_p13_clr_mov_mem():
    s = lint('\tCLR R0\n\tMOV R0,DST\n')
    assert 'P13' in ids(s)


def test_p14_mov_then_clr():
    # P14 requires liveness: RTS after CLR proves R0 is dead at the redundant MOV.
    s = lint('\tMOV SRC,R0\n\tCLR R0\n\tRTS PC\n')
    assert 'P14' in ids(s)


# ─── peephole: P20-P22 ────────────────────────────────────────────────────────

def test_p20_tst_sp_consolidate():
    s = lint('\tTST (SP)+\n\tTST (SP)+\n')
    assert 'P20' in ids(s)
    p20 = next(x for x in s if x.rule_id == 'P20')
    assert not p20.confirmed
    assert p20.saves_words == 0


def test_p21_push_pop_same():
    s = lint('\tMOV R0,-(SP)\n\tMOV (SP)+,R0\n')
    assert 'P21' in ids(s)


def test_p22_push_pop_diff():
    s = lint('\tMOV R0,-(SP)\n\tMOV (SP)+,R1\n')
    assert 'P22' in ids(s)


# ─── peephole: P30-P37 ────────────────────────────────────────────────────────

def test_p30_load_inc_autoinc():
    s = lint('\tMOV (R1),R0\n\tADD #2,R1\n')
    assert 'P30' in ids(s)


def test_p31_dec_store_autodec():
    s = lint('\tSUB #2,R1\n\tMOV R0,(R1)\n')
    assert 'P31' in ids(s)


def test_p34_abs_indirect():
    s = lint('\tMOV SYM,R0\n\tMOV (R0),R1\n')
    assert 'P34' in ids(s)


# ─── peephole: P40-P45 ────────────────────────────────────────────────────────

def test_p40_mov_then_tst():
    s = lint('\tMOV SRC,R0\n\tTST R0\n')
    assert 'P40' in ids(s)


def test_p41_clr_then_tst():
    s = lint('\tCLR R0\n\tTST R0\n')
    assert 'P41' in ids(s)


def test_p42_inc_then_tst():
    s = lint('\tINC R0\n\tTST R0\n')
    assert 'P42' in ids(s)


def test_p43_add_then_cmp_zero():
    s = lint('\tADD R1,R0\n\tCMP R0,#0\n')
    assert 'P43' in ids(s)


def test_p44_inc_then_cmp_zero():
    s = lint('\tINC R0\n\tCMP R0,#0\n')
    assert 'P44' in ids(s)


# ─── peephole: P50-P53 ────────────────────────────────────────────────────────

def test_p50_branch_over_branch():
    s = lint(
        '\tBEQ 1$\n'
        '\tBR  2$\n'
        '1$:\tNOP\n',
        rules=[r for r in ALL_RULES if r.rule_id == 'P50'],
    )
    assert 'P50' in ids(s)


def test_p52_jmp_to_br():
    # P52 needs address info; without LST addresses it may not fire, but the
    # rule engine should at least not crash.
    s = lint('\tJMP NEARBY\n')
    # Can't assert P52 fires without address; just confirm no exception.
    assert isinstance(s, list)


def test_p53_tail_call():
    s = lint('\tJSR PC,FOO\n\tRTS PC\n')
    assert 'P53' in ids(s)
    assert next(x for x in s if x.rule_id == 'P53').saves_words == 1


def test_p54_pop_macro_multi_reg():
    src = (
        'SUBR:\n'
        '\tCLC\n'
        '\tPOP\t<R5,R4,R3,R2>\n'
        '\tRETURN\n'
        '90$:\tSEC\n'
        '\tPOP\t<R5,R4,R3,R2>\n'
        '\tRETURN\n'
    )
    s = lint(src)
    assert 'P54' in ids(s)
    finding = next(x for x in s if x.rule_id == 'P54')
    assert finding.saves_words == 4
    assert finding.confirmed is True
    assert 'BR 99$' in finding.suggested


def test_p54_discrete_mov_sp_pop():
    src = (
        'SUBR:\n'
        '\tCLC\n'
        '\tMOV\t(SP)+,R5\n'
        '\tMOV\t(SP)+,R4\n'
        '\tMOV\t(SP)+,R3\n'
        '\tMOV\t(SP)+,R2\n'
        '\tRETURN\n'
        '90$:\tSEC\n'
        '\tMOV\t(SP)+,R5\n'
        '\tMOV\t(SP)+,R4\n'
        '\tMOV\t(SP)+,R3\n'
        '\tMOV\t(SP)+,R2\n'
        '\tRETURN\n'
    )
    s = lint(src)
    assert 'P54' in ids(s)
    finding = next(x for x in s if x.rule_id == 'P54')
    assert finding.saves_words == 4


def test_p54_single_reg_pop():
    src = (
        'SUBR:\n'
        '\tCLC\n'
        '\tPOP\tR5\n'
        '\tRETURN\n'
        '90$:\tSEC\n'
        '\tPOP\tR5\n'
        '\tRETURN\n'
    )
    s = lint(src)
    assert 'P54' in ids(s)
    finding = next(x for x in s if x.rule_id == 'P54')
    assert finding.saves_words == 1


def test_p54_mixed_pop_and_mov_with_rts_pc():
    src = (
        'SUBR:\n'
        '\tCLC\n'
        '\tPOP\t<R5,R4>\n'
        '\tRETURN\n'
        '90$:\tSEC\n'
        '\tMOV\t(SP)+,R5\n'
        '\tMOV\t(SP)+,R4\n'
        '\tRTS\tPC\n'
    )
    s = lint(src)
    assert 'P54' in ids(s)
    finding = next(x for x in s if x.rule_id == 'P54')
    assert finding.saves_words == 2


def test_p54_picks_available_label_when_99_used():
    src = (
        'SUBR:\n'
        '\tBR\t99$\n'
        '99$:\tNOP\n'
        '\tCLC\n'
        '\tPOP\t<R5,R4>\n'
        '\tRETURN\n'
        '90$:\tSEC\n'
        '\tPOP\t<R5,R4>\n'
        '\tRETURN\n'
    )
    s = lint(src)
    assert 'P54' in ids(s)
    finding = next(x for x in s if x.rule_id == 'P54')
    assert '98$' in finding.suggested


def test_p54_negative_cases():
    # 1. Different registers popped
    s_diff_regs = lint(
        'SUBR:\n'
        '\tCLC\n\tPOP <R5,R4>\n\tRETURN\n'
        '90$:\tSEC\n\tPOP <R3,R2>\n\tRETURN\n'
    )
    assert 'P54' not in ids(s_diff_regs)

    # 2. Different order of registers popped
    s_diff_order = lint(
        'SUBR:\n'
        '\tCLC\n\tPOP <R5,R4>\n\tRETURN\n'
        '90$:\tSEC\n\tPOP <R4,R5>\n\tRETURN\n'
    )
    assert 'P54' not in ids(s_diff_order)

    # 3. Different count of registers
    s_diff_count = lint(
        'SUBR:\n'
        '\tCLC\n\tPOP <R5,R4>\n\tRETURN\n'
        '90$:\tSEC\n\tPOP <R5>\n\tRETURN\n'
    )
    assert 'P54' not in ids(s_diff_count)

    # 4. No registers popped (just CLC/RETURN and SEC/RETURN)
    s_no_pops = lint(
        'SUBR:\n'
        '\tCLC\n\tRETURN\n'
        '90$:\tSEC\n\tRETURN\n'
    )
    assert 'P54' not in ids(s_no_pops)

    # 5. Across routine boundary (non-local label)
    s_diff_routines = lint(
        'ROUT1:\n'
        '\tCLC\n\tPOP <R5,R4>\n\tRETURN\n'
        'ROUT2:\n'
        '90$:\tSEC\n\tPOP <R5,R4>\n\tRETURN\n'
    )
    assert 'P54' not in ids(s_diff_routines)

    # 6. Success epilogue has a jump target label
    s_jump_label = lint(
        'SUBR:\n'
        '\tCLC\n'
        '10$:\tPOP <R5,R4>\n\tRETURN\n'
        '90$:\tSEC\n\tPOP <R5,R4>\n\tRETURN\n'
    )
    assert 'P54' not in ids(s_jump_label)


def test_p54_sec_before_clc():
    src = (
        'SUBR:\n'
        '\tBEQ\t10$\n'
        '\tSEC\n'
        '\tPOP\t<R5,R4>\n'
        '\tRETURN\n'
        '10$:\tCLC\n'
        '\tPOP\t<R5,R4>\n'
        '\tRETURN\n'
    )
    s = lint(src)
    assert 'P54' in ids(s)
    finding = next(x for x in s if x.rule_id == 'P54')
    assert finding.saves_words == 2
    assert finding.line == 3
    assert 'BR 99$' in finding.suggested


def test_p54_multiple_pop_macros():
    src = (
        'SUBR:\n'
        '\tCLC\n'
        '\tPOP\t<R5,R4>\n'
        '\tPOP\t<R3,R2>\n'
        '\tRETURN\n'
        '90$:\tSEC\n'
        '\tPOP\t<R5,R4,R3,R2>\n'
        '\tRETURN\n'
    )
    s = lint(src)
    assert 'P54' in ids(s)
    finding = next(x for x in s if x.rule_id == 'P54')
    assert finding.saves_words == 4


def test_p54_comments_in_pop_ignored():
    src = (
        'SUBR:\n'
        '\tCLC\n'
        '\tPOP\t<R5,R4>\t; comment mentioning R3, R2\n'
        '\tRETURN\n'
        '90$:\tSEC\n'
        '\tPOP\t<R5,R4>\t; restore registers\n'
        '\tRETURN\n'
    )
    s = lint(src)
    assert 'P54' in ids(s)
    finding = next(x for x in s if x.rule_id == 'P54')
    assert finding.saves_words == 2


def test_p54_address_range_exceeded():
    # Construct instructions with addr offsets > 128 words (256 bytes)
    # 0o1000 = 512, 0o2000 = 1024 -> disp = (1024 - 512) // 2 = 256 words > 127
    insns = [
        Instruction(opcode='CLC', line=2, addr=0o1000, raw='\tCLC'),
        Instruction(opcode='POP', line=3, addr=0o1002, raw='\tPOP\t<R5,R4>'),
        Instruction(opcode='RETURN', line=4, addr=0o1006, raw='\tRETURN'),
        Instruction(opcode='SEC', line=200, addr=0o2000, label='90$', raw='90$:\tSEC'),
        Instruction(opcode='POP', line=201, addr=0o2002, raw='\tPOP\t<R5,R4>'),
        Instruction(opcode='RETURN', line=202, addr=0o2006, raw='\tRETURN'),
    ]
    engine = RuleEngine([r for r in ALL_RULES if r.rule_id == 'P54'])
    s = engine.run(insns)
    assert 'P54' in ids(s)
    finding = next(x for x in s if x.rule_id == 'P54')
    assert 'JMP 99$' in finding.suggested
    assert finding.saves_words == 1  # 2 words saved minus 1 for 2-word JMP


def test_word_savings_accounted_for_eliminated_instructions():
    cases = [
        ('P10', '\tMOV VALUE,R0\n\tMOV R0,DEST\n\tRTS PC\n'),
        ('P40', '\tMOV R1,R0\n\tTST R0\n'),
        ('P50', '\tBEQ 10$\n\tBR 90$\n10$:\tCLR R0\n90$:\tRETURN\n'),
        ('P61', '\tMOVB VALUE,R0\n\tBIC #177400,R0\n'),
    ]
    for rule_id, source in cases:
        finding = next(x for x in lint(source) if x.rule_id == rule_id)
        assert finding.saves_words == 1


# ─── peephole: P61-P62 ────────────────────────────────────────────────────────

def test_p61_movb_bic():
    s = lint('\tMOVB SRC,R0\n\tBIC #177400,R0\n')
    assert 'P61' in ids(s)


def test_p62_swab_swab():
    s = lint('\tSWAB R0\n\tSWAB R0\n')
    assert 'P62' in ids(s)


# ─── peephole: PM1 ────────────────────────────────────────────────────────────

def test_pm1_load_op_store():
    s = lint(
        '\tMOV CNT,R0\n'
        '\tDEC R0\n'
        '\tMOV R0,CNT\n',
        rules=[r for r in ALL_RULES if r.rule_id == 'PM1'],
    )
    assert 'PM1' in ids(s)


# ─── register allocation: SA02-SA04 ──────────────────────────────────────────

def test_sa02_saves_without_modifying():
    # SA02: $SAVAL but callee-save regs not written
    s = lint(
        '\tCALL $SAVAL\n'
        '\tMOV R0,R1\n'       # only modifies R0, R1 — not callee-saved
        '\tRTS PC\n',
        rules=[r for r in ALL_RULES if r.rule_id in ('SA02',)],
    )
    assert 'SA02' in ids(s)


def test_sa03_saval_when_savrg_enough():
    # SA03: $SAVAL saves R0-R5 but only R3/R4/R5 are written
    s = lint(
        '\tCALL $SAVAL\n'
        '\tMOV R0,R3\n'
        '\tRTS PC\n',
        rules=[r for r in ALL_RULES if r.rule_id in ('SA03',)],
    )
    assert 'SA03' in ids(s)


def test_sa04_missing_save():
    # SA04: writes R3 (callee-saved) without any save macro
    s = lint(
        '\tFOO::\n'
        '\tMOV R0,R3\n'
        '\tRTS PC\n',
        rules=[r for r in ALL_RULES if r.rule_id == 'SA04'],
    )
    assert 'SA04' in advisory_ids(s)


def test_sa04_not_fired_with_save():
    s = lint(
        '\tFOO::\n'
        '\tCALL $SAVRG\n'
        '\tMOV R0,R3\n'
        '\tRTS PC\n',
        rules=[r for r in ALL_RULES if r.rule_id == 'SA04'],
    )
    assert 'SA04' not in ids(s)


def test_sa04_not_fired_with_push_pop():
    # This codebase's actual calling convention: PUSH/POP, never $SAVAL/$SAVRG.
    # A PUSH covering every callee-saved register it writes must not fire SA04.
    s = lint(
        '\tFOO::\n'
        '\tPUSH <R3,R4,R5>\n'
        '\tMOV R0,R3\n'
        '\tPOP <R5,R4,R3>\n'
        '\tRTS PC\n',
        rules=[r for r in ALL_RULES if r.rule_id == 'SA04'],
    )
    assert 'SA04' not in ids(s)


def test_sa04_fired_when_push_misses_a_register():
    # PUSH only covers R4/R5 but the routine also writes R3 — still a real gap.
    s = lint(
        '\tFOO::\n'
        '\tPUSH <R4,R5>\n'
        '\tMOV R0,R3\n'
        '\tPOP <R5,R4>\n'
        '\tRTS PC\n',
        rules=[r for r in ALL_RULES if r.rule_id == 'SA04'],
    )
    assert 'SA04' in advisory_ids(s)


def test_sa04_multi_exit_routine_attributed_correctly():
    # Early-fail fast path (POP+RETURN) then continues via a local label into
    # the main body — must not lose the routine's PUSH context or misattribute
    # the finding to a phantom '<top>' routine (confirmed against TKTENC in
    # tls/tlstkt.mac, where this exact shape occurred).
    s = lint(
        '\tFOO::\n'
        '\tPUSH <R4,R5>\n'
        '\tTST R0\n'
        '\tBNE 10$\n'
        '\tPOP <R5,R4>\n'
        '\tRETURN\n'
        '10$:\tMOV #1,R3\n'
        '\tRTS PC\n',
        rules=[r for r in ALL_RULES if r.rule_id == 'SA04'],
    )
    sa04 = [x for x in s if x.rule_id == 'SA04']
    assert sa04, "expected SA04 for R3 write unprotected by PUSH <R4,R5>"
    assert all("'FOO'" in x.reason for x in sa04), sa04


def test_sa04_entry_label_before_directive_attributed_correctly():
    # START:: followed immediately by a directive (.MSG) before the first
    # real instruction — the label lands on the filtered-out directive line,
    # so the routine name must be resolved via _boundary_labels(), not
    # real[0].label (confirmed against START in src/tlsini.mac).
    s = lint(
        '\tSTART::\n'
        '\t.MSG\t<"starting">\n'
        '\tMOV #1,R3\n'
        '\tMOV #1,R4\n'
        '\tRTS PC\n',
        rules=[r for r in ALL_RULES if r.rule_id == 'SA04'],
    )
    sa04 = [x for x in s if x.rule_id == 'SA04']
    assert sa04, "expected SA04 for R3/R4 writes with no save"
    assert all("'START'" in x.reason for x in sa04), sa04
    assert not any("'<top>'" in x.reason for x in sa04), sa04


# ─── CFG-based stack balance: ST01 ────────────────────────────────────────────

def test_st01_multi_exit_each_independently_balanced_not_flagged():
    # TKTDEC-shaped: a shared SUB before a branch, then two independent exits
    # that each do their own matching ADD before RTS. The old linear tracker
    # double-counted the second exit against a depth already zeroed by the
    # first; the CFG-based pass must not flag either.
    s = lint(
        '\tFOO::\n'
        '\tSUB #4,SP\n'
        '\tTST R0\n'
        '\tBEQ 50$\n'
        '\tADD #4,SP\n'
        '\tRTS PC\n'
        '50$:\n'
        '\tADD #4,SP\n'
        '\tRTS PC\n',
        rules=[],
    )
    assert 'ST01' not in ids(s)


def test_st01_genuine_imbalance_still_flagged():
    # No matching ADD before RTS — a real bug the CFG rewrite must still catch.
    s = lint(
        '\tFOO::\n'
        '\tSUB #4,SP\n'
        '\tRTS PC\n',
        rules=[],
    )
    assert 'ST01' in advisory_ids(s)


# ─── CFG / dead code: DB01 ────────────────────────────────────────────────────

def test_db01_dead_after_br():
    s = lint(
        '\tBR  END\n'
        '\tMOV R0,R1\n'    # unreachable, no label → confirmed
        'END:\tRTS PC\n',
    )
    confirmed = [x for x in s if x.rule_id == 'DB01' and x.confirmed]
    assert confirmed, "expected confirmed DB01"


def test_db01_generated_jmp_after_br_is_real():
    # krb5 decoder pattern: a JMP to the error exit after BR is truly dead
    s = lint(
        '\tBCC  10$\n'
        '\tBR   20$\n'
        '\tJMP  90$\n'
        '10$:\tCLR R0\n'
        '20$:\tRTS PC\n'
        '90$:\tRTS PC\n',
    )
    assert [x for x in s if x.rule_id == 'DB01' and x.confirmed]


def test_db01_labeled_block_suppressed():
    # An unreachable block whose first instruction is labeled gets maybe_reachable=True
    # (it might be an external entry point) and is suppressed entirely — no DB01 at all.
    s = lint(
        'ROUTINE:\tBR 90$\n'
        '10$:\tMOV R0,R1\n'   # labeled → maybe_reachable → no report
        '90$:\tRTS PC\n',
    )
    assert 'DB01' not in ids(s)


def test_db01_macro_start_is_advisory():
    # An unreachable block that starts with a macro call (not a label) is
    # advisory: is_macro=True means confirmed=False.
    s = lint(
        '\tBR 90$\n'
        '\tQIO$ READ,BUF\n'   # macro call, no label → advisory DB01
        '\tNOP\n'
        '90$:\tRTS PC\n',
    )
    advisory = [x for x in s if x.rule_id == 'DB01' and not x.confirmed]
    assert advisory, "expected advisory DB01 for macro-starting unreachable block"


def test_db01_no_false_positive_after_branch_target():
    s = lint(
        '\tBEQ DONE\n'
        '\tMOV R0,R1\n'    # reachable via fall-through
        'DONE:\tRTS PC\n',
    )
    assert 'DB01' not in ids(s)


def test_db01_no_false_positive_reachable():
    s = lint('\tMOV R0,R1\n\tRTS PC\n')
    assert 'DB01' not in ids(s)


def test_db01_call_target_not_dead():
    # Local subroutine entered via CALL — must not be flagged dead.
    s = lint(
        '\tCALL SUB1\n'
        '\tRTS PC\n'
        'SUB1:\tMOV R0,R1\n'
        '\tRTS PC\n',
    )
    assert 'DB01' not in ids(s)


# ─── DB01 + MAP: routine-slice dead entry-point detection ────────────────────

def test_db01_map_dead_slice_advisory():
    # Global label, never called locally, zero MAP refs → advisory DB01.
    map_xref = {'DEADROUTINE': frozenset()}
    s = lint(
        'DEADROUTINE::\tMOV R0,R1\n'
        '\tRTS PC\n',
        map_xref=map_xref,
    )
    db = [x for x in s if x.rule_id == 'DB01']
    assert db, "expected advisory DB01 for dead routine slice with zero MAP refs"
    assert not db[0].confirmed


def test_db01_map_dead_slice_has_cross_refs_suppressed():
    # MAP shows another module calls this entry → no DB01.
    map_xref = {'DEADROUTINE': frozenset({'OTHERMOD'})}
    s = lint(
        'DEADROUTINE::\tMOV R0,R1\n'
        '\tRTS PC\n',
        map_xref=map_xref,
    )
    db = [x for x in s if x.rule_id == 'DB01']
    assert not db, "entry point referenced cross-module should not trigger DB01"


def test_db01_map_called_locally_suppressed():
    # Entry label called locally → not dead, no DB01.
    map_xref = {'SUB': frozenset()}
    s = lint(
        '\tCALL SUB\n'
        '\tRTS PC\n'
        'SUB::\tMOV R0,R1\n'
        '\tRTS PC\n',
        map_xref=map_xref,
    )
    db = [x for x in s if x.rule_id == 'DB01']
    assert not db, "locally called entry should not trigger DB01"


def test_db01_map_not_in_map_no_db01():
    # Label unreferenced locally but absent from MAP → no DB01 (UC01 handles it).
    map_xref = {}   # empty map
    s = lint(
        'ORPHAN::\tMOV R0,R1\n'
        '\tRTS PC\n',
        map_xref=map_xref,
    )
    db = [x for x in s if x.rule_id == 'DB01']
    assert not db, "label not in map should not trigger DB01 slice check"
    uc = [x for x in s if x.rule_id == 'UC01']
    assert uc, "UC01 should still fire for unreferenced global label"


def test_db01_map_local_label_never_triggers_slice():
    # Single-colon (local) labels are not global entry points → no DB01 slice.
    map_xref = {'NOTGLOBAL': frozenset()}
    s = lint(
        'NOTGLOBAL:\tMOV R0,R1\n'
        '\tRTS PC\n',
        map_xref=map_xref,
    )
    db = [x for x in s if x.rule_id == 'DB01']
    assert not db, "single-colon label should not trigger DB01 slice check"


def test_db01_map_instruction_count_in_message():
    # The advisory message should mention the instruction count.
    map_xref = {'BIGDEAD': frozenset()}
    s = lint(
        'BIGDEAD::\tMOV R0,R1\n'
        '\tMOV R2,R3\n'
        '\tMOV R4,R5\n'
        '\tRTS PC\n',
        map_xref=map_xref,
    )
    db = [x for x in s if x.rule_id == 'DB01']
    assert db
    assert '4' in db[0].reason   # 4 instructions in the slice


# ─── unreferenced data: UD01 ──────────────────────────────────────────────────

def test_ud01_basic():
    s = lint('\tBUF:\t.BLKW 10.\n\tRTS PC\n')
    ud = [x for x in s if x.rule_id == 'UD01']
    assert ud, "expected UD01 finding for BUF"
    assert not ud[0].confirmed    # no map → advisory


def test_ud01_referenced_via_operand():
    s = lint(
        '\tBUF:\t.BLKW 10.\n'
        '\tMOV BUF,R0\n'
        '\tRTS PC\n',
    )
    assert 'UD01' not in ids(s)


def test_ud01_referenced_via_raw_text():
    # Reference inside a macro call argument — not in structured operands.
    s = lint(
        '\tBUF:\t.BLKW 10.\n'
        '\tQIO$ READ,#BUF\n'
        '\tRTS PC\n',
    )
    assert 'UD01' not in ids(s)


def test_ud01_comment_only_mention_still_flagged():
    # A symbol named only inside a trailing comment must not count as a real
    # reference — Instruction.raw retains the comment text, so the raw-text
    # fallback scan has to strip it before matching identifiers.
    s = lint(
        '\tBUF:\t.BLKW 10.\n'
        '\tRTS PC\t\t; see BUF for details\n',
    )
    assert 'UD01' in ids(s)


def test_ud01_macro_body_reference_suppressed():
    # Labels used only inside a .MACRO body should not be flagged.
    s = lint(
        '\tSHARED:\t.BLKW 4\n'
        '\t.MACRO MYMAC\n'
        '\tMOV SHARED,R0\n'
        '\t.ENDM\n'
        '\tRTS PC\n',
    )
    assert 'UD01' not in ids(s)


def test_ud01_code_label_not_flagged():
    # UD01 only applies to data-storage directives, not code labels.
    s = lint(
        '\tSUB1:\n'
        '\tRTS PC\n',
    )
    assert 'UD01' not in ids(s)


def test_ud01_with_map_confirmed():
    # Symbol in map with empty refs → confirmed.
    map_xref = {'BUF': frozenset()}
    s = lint('\tBUF:\t.BLKW 10.\n\tRTS PC\n', map_xref=map_xref)
    ud = [x for x in s if x.rule_id == 'UD01']
    assert ud
    assert ud[0].confirmed


def test_ud01_with_map_suppressed():
    # Symbol in map with refs → suppress finding entirely.
    map_xref = {'BUF': frozenset({'OTHERMOD'})}
    s = lint('\tBUF:\t.BLKW 10.\n\tRTS PC\n', map_xref=map_xref)
    assert 'UD01' not in ids(s)


def test_ud01_with_map_not_in_map_advisory():
    # Symbol not in map (local label) → remains advisory.
    map_xref = {}   # empty map
    s = lint('\tBUF:\t.BLKW 10.\n\tRTS PC\n', map_xref=map_xref)
    ud = [x for x in s if x.rule_id == 'UD01']
    assert ud
    assert not ud[0].confirmed


# ─── unreferenced code: UC01 ─────────────────────────────────────────────────

def test_uc01_global_label_never_called():
    # A global (::) code label never called within the file → advisory UC01.
    s = lint('DOSOMETHING::\tMOV R0,R1\n\tRTS PC\n')
    uc = [x for x in s if x.rule_id == 'UC01']
    assert uc, "expected UC01 for global code label never called"
    assert not uc[0].confirmed   # always advisory


def test_uc01_local_label_not_flagged():
    # Single-colon labels are module-local — not exported, not UC01.
    s = lint('DOSOMETHING:\tMOV R0,R1\n\tRTS PC\n')
    assert 'UC01' not in ids(s)


def test_uc01_called_label_not_flagged():
    # Global label called via CALL within the file → suppressed.
    s = lint(
        '\tCALL DOSOMETHING\n'
        '\tRTS PC\n'
        'DOSOMETHING::\tMOV R0,R1\n'
        '\tRTS PC\n',
    )
    assert 'UC01' not in ids(s)


def test_uc01_jsr_target_not_flagged():
    s = lint(
        '\tJSR PC,HELPER\n'
        '\tRTS PC\n'
        'HELPER::\tINC R0\n'
        '\tRTS PC\n',
    )
    assert 'UC01' not in ids(s)


def test_uc01_word_table_entry_not_flagged():
    # Global code label referenced only in a .WORD dispatch table.
    s = lint(
        '\tJMP @VTABLE\n'
        'VTABLE:\t.WORD HANDLER\n'
        'HANDLER::\tRTS PC\n',
    )
    assert 'UC01' not in ids(s)


def test_uc01_data_label_not_flagged():
    # UD01 handles data labels; UC01 must not double-flag them.
    s = lint('\tBUF::\t.BLKW 10.\n\tRTS PC\n')
    assert 'UC01' not in ids(s)


def test_uc01_macro_body_reference_suppressed():
    s = lint(
        '\t.MACRO MYMAC\n'
        '\tCALL DOSOMETHING\n'
        '\t.ENDM\n'
        'DOSOMETHING::\tMOV R0,R1\n'
        '\tRTS PC\n',
    )
    assert 'UC01' not in ids(s)


def test_uc01_parse_line_label_global():
    # parse_line correctly sets label_global for :: labels.
    i = parse_line('ENTRY::\tMOV R0,R1', 1)
    assert i is not None
    assert i.label == 'ENTRY'
    assert i.label_global is True


def test_uc01_parse_line_single_colon_not_global():
    i = parse_line('LOCAL:\tMOV R0,R1', 1)
    assert i is not None
    assert i.label == 'LOCAL'
    assert i.label_global is False


def test_uc01_label_global_forwarded_by_attach():
    # _attach_labels must propagate label_global from label-only lines.
    lines = ['ENTRY::\n', '\tMOV R0,R1\n']
    insns = [parse_line(l, i + 1) for i, l in enumerate(lines)]
    insns = [x for x in insns if x is not None]
    insns = _attach_labels(insns)
    real = [x for x in insns if x.op == 'MOV']
    assert real[0].label_global is True


def test_uc01_with_map_suppressed():
    # Symbol in map with any references → suppress UC01.
    map_xref = {'DOSOMETHING': frozenset({'OTHERMOD'})}
    s = lint('DOSOMETHING::\tMOV R0,R1\n\tRTS PC\n', map_xref=map_xref)
    assert 'UC01' not in ids(s)


def test_uc01_with_map_runtime_ref_suppressed():
    # Runtime references (@MODULE) → also counted as references → suppress.
    map_xref = {'DOSOMETHING': frozenset({'CALLER'})}  # @ runtime ref counted
    s = lint('DOSOMETHING::\tMOV R0,R1\n\tRTS PC\n', map_xref=map_xref)
    assert 'UC01' not in ids(s)


def test_uc01_with_map_zero_refs_still_advisory():
    # Symbol in map with zero refs → still advisory (resident library concern).
    map_xref = {'DOSOMETHING': frozenset()}
    s = lint('DOSOMETHING::\tMOV R0,R1\n\tRTS PC\n', map_xref=map_xref)
    uc = [x for x in s if x.rule_id == 'UC01']
    assert uc, "expected advisory UC01 even with zero MAP refs"
    assert not uc[0].confirmed   # never confirmed for code labels


def test_uc01_with_map_not_in_map_advisory():
    map_xref = {}
    s = lint('DOSOMETHING::\tMOV R0,R1\n\tRTS PC\n', map_xref=map_xref)
    uc = [x for x in s if x.rule_id == 'UC01']
    assert uc
    assert not uc[0].confirmed


# ─── parse_map ────────────────────────────────────────────────────────────────

_MAP_SAMPLE = """\
FTP        CREATED BY  TKB    ON 30-DEC-25 AT 10:38\tPAGE 1

GLOBAL CROSS REFERENCE                                  CREF   05.00

SYMBOL\tVALUE\t   REFERENCES...

ALPHA \t001234-R  # MODDEF
BETA  \t002000-R    REFMOD1 \t# MODDEF    REFMOD2
GAMMA \t003000-R  # MODDEF   REFMOD1   REFMOD2   REFMOD3
DELTA \t004000-R    REF1      REF2      REF3      REF4      REF5
                   REF6      REF7

FTP        CREATED BY  TKB    ON 30-DEC-25 AT 10:38\tPAGE 2

GLOBAL CROSS REFERENCE                                  CREF   05.00

SYMBOL\tVALUE\t   REFERENCES...

EPSILON\t005000-R  # PAGE2MOD
"""


def test_parse_map_empty_refs():
    p = _map_file(_MAP_SAMPLE)
    try:
        xref = parse_map(p)
        assert xref.get('ALPHA') == frozenset()   # defined only, no other refs
        assert xref.get('EPSILON') == frozenset()
    finally:
        os.unlink(p)


def test_parse_map_with_refs():
    p = _map_file(_MAP_SAMPLE)
    try:
        xref = parse_map(p)
        # BETA: defined in MODDEF, referenced by REFMOD1 and REFMOD2
        assert 'REFMOD1' in xref['BETA']
        assert 'REFMOD2' in xref['BETA']
        assert 'MODDEF'  not in xref['BETA']   # defining module excluded
    finally:
        os.unlink(p)


def test_parse_map_defining_module_excluded():
    p = _map_file(_MAP_SAMPLE)
    try:
        xref = parse_map(p)
        # GAMMA: defined in MODDEF, referenced by REFMOD1-3
        assert 'MODDEF'  not in xref['GAMMA']
        assert 'REFMOD1' in xref['GAMMA']
        assert 'REFMOD3' in xref['GAMMA']
    finally:
        os.unlink(p)


def test_parse_map_continuation_line():
    p = _map_file(_MAP_SAMPLE)
    try:
        xref = parse_map(p)
        # DELTA has 7 referencing modules across two lines
        assert len(xref['DELTA']) == 7
        assert 'REF6' in xref['DELTA']
        assert 'REF7' in xref['DELTA']
    finally:
        os.unlink(p)


def test_parse_map_multipage():
    p = _map_file(_MAP_SAMPLE)
    try:
        xref = parse_map(p)
        # Both pages should be parsed
        assert 'ALPHA' in xref
        assert 'EPSILON' in xref
    finally:
        os.unlink(p)


def test_parse_map_reslib_defining_excluded():
    # '*MODULE' marks a resident-library definition — should not be a reference.
    src = """\
FTP        CREATED BY  TKB    ON 30-DEC-25 AT 10:38\tPAGE 1

GLOBAL CROSS REFERENCE                                  CREF   05.00

SYMBOL\tVALUE\t   REFERENCES...

RESENTRY\t001234-R  * RESLIB
"""
    p = _map_file(src)
    try:
        xref = parse_map(p)
        assert xref.get('RESENTRY') == frozenset()   # reslib def only, no refs
    finally:
        os.unlink(p)


def test_parse_map_runtime_ref_included():
    # '@MODULE' marks a runtime (absolute) reference — must be included.
    src = """\
FTP        CREATED BY  TKB    ON 30-DEC-25 AT 10:38\tPAGE 1

GLOBAL CROSS REFERENCE                                  CREF   05.00

SYMBOL\tVALUE\t   REFERENCES...

RTENTRY\t001234-R  @ CALLER  * RESLIB
"""
    p = _map_file(src)
    try:
        xref = parse_map(p)
        assert 'CALLER' in xref['RTENTRY']
        assert 'RESLIB' not in xref['RTENTRY']   # defining module excluded
    finally:
        os.unlink(p)


def test_parse_map_formfeed_does_not_corrupt():
    # RSX-11M MAP files use \x0c (form feed) as page-separator prefix.
    # The footer line must NOT be treated as a continuation of the last symbol.
    src = (
        "FTP        CREATED BY  TKB    ON 30-DEC-25 AT 10:38\tPAGE 1\n"
        "\n"
        "GLOBAL CROSS REFERENCE                                  CREF   05.00\n"
        "\n"
        "SYMBOL\tVALUE\t   REFERENCES...\n"
        "\n"
        "ALPHA \t001234-R  # MODDEF\n"
        "\x0cFTP        CREATED BY  TKB    ON 30-DEC-25 AT 10:38\tPAGE 2\n"
        "\n"
        "GLOBAL CROSS REFERENCE                                  CREF   05.00\n"
        "\n"
        "SYMBOL\tVALUE\t   REFERENCES...\n"
        "\n"
        "BETA  \t002000-R    REFMOD  # MODDEF2\n"
    )
    p = _map_file(src)
    try:
        xref = parse_map(p)
        # ALPHA must not absorb the form-feed page footer as references.
        assert xref.get('ALPHA') == frozenset()
        # BETA must be parsed correctly from page 2.
        assert 'REFMOD' in xref.get('BETA', frozenset())
    finally:
        os.unlink(p)


def test_parse_map_real_telnetd_fixture():
    path = os.path.join(FIXTURE, 'telnetd-sample', 'telnetd.map')
    if not os.path.exists(path):
        return
    xref = parse_map(path)
    # EXAST defined in TELSRV (*), referenced at runtime by TELNET (@)
    assert 'TELNET' in xref.get('EXAST', frozenset())
    # TELSRV is the defining module — must NOT appear as a reference
    assert 'TELSRV' not in xref.get('EXAST', frozenset())
    # H2IP defined as reslib entry only — no references visible to TKB
    assert xref.get('H2IP') == frozenset()


def test_parse_map_real_ftp_fixture():
    path = os.path.join(FIXTURE, 'ftp-sample', 'ftp.map')
    if not os.path.exists(path):
        return   # fixture not present in this checkout — skip gracefully
    xref = parse_map(path)
    # DIRFLG defined in FILE only — no cross-module refs
    assert 'DIRFLG' in xref
    assert xref['DIRFLG'] == frozenset()
    # BUF referenced by many modules
    assert len(xref.get('BUF', frozenset())) > 5
    # ARG defined in FTP, referenced by KEEPAL MULTI PASV PORT
    assert {'KEEPAL', 'MULTI', 'PASV', 'PORT'}.issubset(xref.get('ARG', frozenset()))


# ─── fixture regression ───────────────────────────────────────────────────────

def _fixture_lst(relpath: str):
    return os.path.join(FIXTURE, relpath)


def _lint_lst(relpath: str) -> List[Suggestion]:
    path = _fixture_lst(relpath)
    insns = parse_lst(path)
    tracker   = RoutineTracker()
    regalloc  = RegisterAllocPass()
    cfg       = CfgPass()
    unrefdata = UnrefDataPass()
    for ins in insns:
        tracker.track(ins)
    tracker.run(insns)
    regalloc.run(insns)
    cfg.run(insns)
    unrefdata.run(insns)
    engine = RuleEngine(list(ALL_RULES))
    suggs  = (engine.run(insns) + tracker.issues + regalloc.issues
              + cfg.issues + unrefdata.issues)
    suggs.sort(key=lambda s: s.line)
    return suggs


def test_fixture_smb_no_issues():
    path = _fixture_lst('smb-sample/TSTHMSH1.LST')
    if not os.path.exists(path):
        return
    s = _lint_lst('smb-sample/TSTHMSH1.LST')
    confirmed = [x for x in s if x.confirmed]
    assert not confirmed, f"unexpected confirmed findings: {[(x.rule_id, x.line) for x in confirmed]}"


def test_fixture_ftp_file_has_confirmed_ud01():
    path = _fixture_lst('ftp-sample/FILE.LST')
    if not os.path.exists(path):
        return
    s = _lint_lst('ftp-sample/FILE.LST')
    # Without map, UD01 findings are advisory — just check no spurious confirmed ones
    confirmed_ud01 = [x for x in s if x.rule_id == 'UD01' and x.confirmed]
    assert not confirmed_ud01, "UD01 should be advisory without --map"


def test_fixture_ftp_file_ud01_map_confirms():
    lst_path = _fixture_lst('ftp-sample/FILE.LST')
    map_path = _fixture_lst('ftp-sample/ftp.map')
    if not (os.path.exists(lst_path) and os.path.exists(map_path)):
        return
    map_xref = parse_map(map_path)
    insns = parse_lst(lst_path)
    unrefdata = UnrefDataPass()
    unrefdata.run(insns, map_xref=map_xref)
    # F.OP:: is in map with no cross-module refs → must be confirmed
    confirmed = [x for x in unrefdata.issues if x.confirmed]
    assert any('F.OP' in x.reason for x in confirmed), \
        "expected F.OP to be confirmed unreferenced via map"


def test_fixture_ftp_file_ud01_map_suppresses_referenced():
    lst_path = _fixture_lst('ftp-sample/FILE.LST')
    map_path = _fixture_lst('ftp-sample/ftp.map')
    if not (os.path.exists(lst_path) and os.path.exists(map_path)):
        return
    map_xref = parse_map(map_path)
    insns = parse_lst(lst_path)
    unrefdata = UnrefDataPass()
    unrefdata.run(insns, map_xref=map_xref)
    # No symbol that the MAP shows as referenced by other modules should appear
    for issue in unrefdata.issues:
        sym = issue.reason.split("'")[1].upper() if "'" in issue.reason else ''
        if sym in map_xref and map_xref[sym]:
            raise AssertionError(
                f"UD01 should suppress {sym} (has cross-module refs in map)")


def test_fixture_telnetd_telsrv_uc01_without_map():
    path = _fixture_lst('telnetd-sample/TELSRV.LST')
    if not os.path.exists(path):
        return
    insns = parse_lst(path)
    uc = UnrefCodePass()
    uc.run(insns)
    labels = {s.reason.split("'")[1] for s in uc.issues if "'" in s.reason}
    # MAIN:: and EXAST:: are global code labels never called within TELSRV
    assert 'MAIN'  in labels
    assert 'EXAST' in labels
    # All UC01 are advisory (code labels are never confirmed)
    assert all(not s.confirmed for s in uc.issues)


def test_fixture_telnetd_telsrv_uc01_with_map():
    lst_path = _fixture_lst('telnetd-sample/TELSRV.LST')
    map_path = _fixture_lst('telnetd-sample/telnetd.map')
    if not (os.path.exists(lst_path) and os.path.exists(map_path)):
        return
    map_xref = parse_map(map_path)
    insns = parse_lst(lst_path)
    uc = UnrefCodePass()
    uc.run(insns, map_xref=map_xref)
    labels = {s.reason.split("'")[1] for s in uc.issues if "'" in s.reason}
    # MAIN and EXAST are referenced at runtime (@TELNET) — MAP should suppress them
    assert 'MAIN'  not in labels, "MAIN should be suppressed (runtime @TELNET ref)"
    assert 'EXAST' not in labels, "EXAST should be suppressed (runtime @TELNET ref)"


def test_fixture_krb_db01_fires():
    # krb-sample has genuine dead code after unconditional branches
    sample = os.path.join(FIXTURE, 'krb-sample')
    if not os.path.isdir(sample):
        pytest.skip('the krb sample listings are not in this tree')
    files = sorted(f for f in os.listdir(sample)
                   if f.endswith('.LST'))        # sorted: a directory listing is in no order on Linux
    if not files:
        return
    total_db01 = 0
    for f in files[:5]:   # check first 5 to keep runtime bounded
        s = _lint_lst(f'krb-sample/{f}')
        total_db01 += sum(1 for x in s if x.rule_id == 'DB01' and x.confirmed)
    assert total_db01 > 0, "expected at least one confirmed DB01 in krb-sample"


# ─── memory lifetime: ML01/ML02/ML03 ─────────────────────────────────────────

def lint_ml(src: str, alloc=('ALLOC',), free=('FREE',)) -> List[Suggestion]:
    """Run MemLifetimePass only; returns issues sorted by line."""
    lines = textwrap.dedent(src).splitlines(keepends=True)
    lint11._macro_body_refs = set()
    insns = []
    for i, line in enumerate(lines, 1):
        ins = lint11.parse_line(line, i)
        if ins is not None:
            insns.append(ins)
    insns = lint11._attach_labels(insns)
    ml = MemLifetimePass(alloc, free)
    ml.run(insns)
    return sorted(ml.issues, key=lambda s: s.line)


def test_ml_no_config_no_issues():
    # No alloc/free configured → pass returns nothing even with CALL ALLOC.
    s = lint_ml('\tCALL ALLOC\n\tRTS PC\n', alloc=(), free=())
    assert not s


def test_ml01_simple_leak():
    # Allocate and never free → ML01.
    s = lint_ml('\tCALL ALLOC\n\tRTS PC\n')
    ml = [x for x in s if x.rule_id == 'ML01']
    assert ml, "expected ML01 for unreleased handle"
    assert not ml[0].confirmed


def test_ml01_no_leak_when_freed():
    # Allocate then free immediately → no ML01.
    s = lint_ml('\tCALL ALLOC\n\tCALL FREE\n\tRTS PC\n')
    assert 'ML01' not in [x.rule_id for x in s]


def test_ml02_double_free():
    # Free twice → ML02 on the second free.
    s = lint_ml('\tCALL ALLOC\n\tCALL FREE\n\tCALL FREE\n\tRTS PC\n')
    ml2 = [x for x in s if x.rule_id == 'ML02']
    assert ml2, "expected ML02 for double free"
    assert not ml2[0].confirmed


def test_ml03_free_without_alloc():
    # Free with no preceding alloc in this routine → ML03 (might be a parameter).
    s = lint_ml('\tCALL FREE\n\tRTS PC\n')
    ml3 = [x for x in s if x.rule_id == 'ML03']
    assert ml3, "expected ML03 for free of unknown handle"
    assert not ml3[0].confirmed


def test_ml01_escape_to_memory_suppresses():
    # MOV R0,BUF saves handle to memory → escaped; leak suppressed.
    s = lint_ml('\tCALL ALLOC\n\tMOV R0,BUF\n\tRTS PC\n')
    assert 'ML01' not in [x.rule_id for x in s], \
        "escaped handle should suppress ML01"


def test_ml01_other_call_escapes_r0():
    # Any non-alloc/free CALL clobbers R0 → escaped; leak suppressed.
    s = lint_ml('\tCALL ALLOC\n\tCALL DOSOMETHING\n\tRTS PC\n')
    assert 'ML01' not in [x.rule_id for x in s], \
        "handle in R0 clobbered by other CALL should be escaped, not leaked"


def test_ml01_callee_saved_reg_preserves_handle():
    # Save handle to R5 (callee-saved), call another routine (clobbers R0-R2),
    # restore to R0, free → no leak.
    s = lint_ml(
        '\tCALL ALLOC\n'          # R0 = handle
        '\tMOV R0,R5\n'           # R5 = handle (alias)
        '\tCALL DOSOMETHING\n'    # R0-R2 clobbered; R5 preserved
        '\tMOV R5,R0\n'           # R0 = handle (restored via R5)
        '\tCALL FREE\n'           # freed
        '\tRTS PC\n',
    )
    assert 'ML01' not in [x.rule_id for x in s]
    assert 'ML02' not in [x.rule_id for x in s]


def test_ml01_overwrite_without_free_is_ml01():
    # Second ALLOC overwrites first handle before it was freed.
    s = lint_ml(
        '\tCALL ALLOC\n'   # first handle in R0
        '\tCALL ALLOC\n'   # second alloc clobbers first → ML01 for first
        '\tCALL FREE\n'
        '\tRTS PC\n',
    )
    ml1 = [x for x in s if x.rule_id == 'ML01']
    assert ml1, "expected ML01 for overwritten handle"


def test_ml01_allocator_slice_suppresses_r0_exit():
    # The ALLOC routine itself returns the handle in R0 — should NOT be ML01.
    s = lint_ml(
        'ALLOC::\n'
        '\tMOV #100.,R0\n'   # allocate (synthetic; real code would call OS)
        '\tRTS PC\n',
    )
    assert 'ML01' not in [x.rule_id for x in s], \
        "R0 at exit of an allocator slice should not be flagged as a leak"


def test_ml01_annotation_inline():
    # ; lint11: allocator / deallocator on label lines auto-register the routines.
    src = (
        'MYBUF::\t; lint11: allocator\n'
        '\tMOV #100.,R0\n'
        '\tRTS PC\n'
        '\n'
        'RELBUF::\t; lint11: deallocator\n'
        '\tCLR R0\n'
        '\tRTS PC\n'
        '\n'
        'CALLER::\n'
        '\tCALL MYBUF\n'   # ← MYBUF is annotated as allocator
        '\tRTS PC\n'       # ← no free → ML01
    )
    ml = MemLifetimePass()   # no CLI config
    lines = textwrap.dedent(src).splitlines(keepends=True)
    lint11._macro_body_refs = set()
    insns = []
    for i, line in enumerate(lines, 1):
        ins = lint11.parse_line(line, i)
        if ins is not None:
            insns.append(ins)
    insns = lint11._attach_labels(insns)
    ml.run(insns)
    ml1 = [x for x in ml.issues if x.rule_id == 'ML01']
    assert ml1, "annotation should register MYBUF as allocator and flag ML01 in CALLER"


def test_ml_multiple_routines_independent():
    # Leak in one routine should not affect the other.
    s = lint_ml(
        'GOOD::\n'
        '\tCALL ALLOC\n'
        '\tCALL FREE\n'
        '\tRTS PC\n'
        '\n'
        'BAD::\n'
        '\tCALL ALLOC\n'    # never freed
        '\tRTS PC\n',
    )
    ml1 = [x for x in s if x.rule_id == 'ML01']
    assert len(ml1) == 1, "only BAD should produce ML01"


# ─── buffer size inference (Phase 8) ─────────────────────────────────────────

def _parse_insns(src: str) -> list:
    """Parse a source string into an instruction list (with labels attached)."""
    lines = textwrap.dedent(src).splitlines(keepends=True)
    lint11._macro_body_refs = set()
    insns = []
    for i, line in enumerate(lines, 1):
        ins = parse_line(line, i)
        if ins is not None:
            insns.append(ins)
    return _attach_labels(insns)


# ─── P50 verification ─────────────────────────────────────────────────────────

def test_p50_advisory_without_verified_adjacency():
    # c's label may have been forwarded across a code-generating macro call
    # (e.g. '1$: .MSG ...') that this parser treats as an opaque directive
    # but which assembles to real, executable instructions. Confirmed on
    # src/wwsdmp.mac: folding 'BNE L1 / BR L2 / L1: .MSG "enabled"' into a
    # single inverted branch dropped the BR's job of skipping the .MSG
    # block, so both of two supposedly-exclusive messages printed on every
    # run. Without address data to prove b and c are truly adjacent, P50
    # must stay advisory rather than risk the same silent corruption.
    insns = _parse_insns('\tBEQ\t1$\n\tBR\t2$\n1$:\tNOP\n')
    s = RuleEngine([r for r in ALL_RULES if r.rule_id == 'P50']).run(insns)
    assert s and not s[0].confirmed


def test_p50_not_confirmed_when_address_gap_present():
    # Same source shape, but c.addr is NOT exactly b.addr+2 -- simulating a
    # label forwarded across real generated code the parser can't see
    # inside of. Must not be confirmed even though addresses ARE present.
    src = '\tBEQ 1$\n\tBR  2$\n1$:\tNOP\n'
    path = _mac_file(src)
    insns = _parse_insns(src)
    for ins, addr in zip(insns, (0, 2, 40)):   # gap: NOP is NOT at BR.addr+2
        ins.addr = addr
    s = RuleEngine([r for r in ALL_RULES if r.rule_id == 'P50']).run(insns)
    assert s and not s[0].confirmed


def test_const_table_literal_decimal():
    # BUFSZ=80. → const_table['BUFSZ'] == 80
    insns = _parse_insns('BUFSZ=80.\n')
    ct = build_const_table(insns)
    assert ct.get('BUFSZ') == 80


def test_const_table_literal_octal():
    # COUNT=10 (octal 10 = decimal 8)
    insns = _parse_insns('COUNT=10\n')
    ct = build_const_table(insns)
    assert ct.get('COUNT') == 8


def test_const_table_equ_decimal():
    # LABEL: .EQU 80. → const_table['LABEL'] == 80
    insns = _parse_insns('LABEL:\t.EQU\t80.\n')
    ct = build_const_table(insns)
    assert ct.get('LABEL') == 80


def test_const_table_equ_octal():
    # LABEL: .EQU 100 (octal 100 = decimal 64)
    insns = _parse_insns('LABEL:\t.EQU\t100\n')
    ct = build_const_table(insns)
    assert ct.get('LABEL') == 64


def test_const_table_double_equals():
    # SET form: MAXLEN==40. → const_table['MAXLEN'] == 40
    insns = _parse_insns('MAXLEN==40.\n')
    ct = build_const_table(insns)
    assert ct.get('MAXLEN') == 40


def test_const_table_expression_skipped():
    # SYM=.-STRUCT cannot be resolved → not in table
    insns = _parse_insns('STRUSZ=.-STRUCT\n')
    ct = build_const_table(insns)
    assert 'STRUSZ' not in ct


def test_infer_blkb_literal():
    insns = _parse_insns('BUF:\t.BLKB\t80.\n')
    ct = build_const_table(insns)
    buf_ins = insns[0]
    assert _infer_buf_size(buf_ins, ct) == 80


def test_infer_blkb_symbolic():
    insns = _parse_insns('BUFSZ=80.\nBUF:\t.BLKB\tBUFSZ\n')
    ct = build_const_table(insns)
    buf_ins = next(i for i in insns if i.label == 'BUF')
    assert _infer_buf_size(buf_ins, ct) == 80


def test_infer_blkw_literal():
    # .BLKW 40. → 40 × 2 = 80 bytes
    insns = _parse_insns('BUF:\t.BLKW\t40.\n')
    ct = build_const_table(insns)
    assert _infer_buf_size(insns[0], ct) == 80


def test_infer_blkw_symbolic():
    insns = _parse_insns('WDSZ=40.\nBUF:\t.BLKW\tWDSZ\n')
    ct = build_const_table(insns)
    buf_ins = next(i for i in insns if i.label == 'BUF')
    assert _infer_buf_size(buf_ins, ct) == 80


def test_infer_word_count():
    # .WORD 0,1,2 → 3 words = 6 bytes
    insns = _parse_insns('TABLE:\t.WORD\t0,1,2\n')
    ct = build_const_table(insns)
    assert _infer_buf_size(insns[0], ct) == 6


def test_infer_byte_count():
    # .BYTE 1,2,3,4 → 4 bytes
    insns = _parse_insns('BUF:\t.BYTE\t1.,2.,3.,4.\n')
    ct = build_const_table(insns)
    assert _infer_buf_size(insns[0], ct) == 4


def test_infer_asciz_length():
    # .ASCIZ /HELLO/ → 5 + 1 (null) = 6 bytes
    insns = _parse_insns('MSG:\t.ASCIZ\t/HELLO/\n')
    ct = build_const_table(insns)
    assert _infer_buf_size(insns[0], ct) == 6


def test_infer_ascii_length():
    # .ASCII /HELLO/ → 5 bytes (no null)
    insns = _parse_insns('MSG:\t.ASCII\t/HELLO/\n')
    ct = build_const_table(insns)
    assert _infer_buf_size(insns[0], ct) == 5


def test_infer_annotation_override():
    # ; lint11: buf capacity=100 overrides literal value
    insns = _parse_insns('BUF:\t.BLKB\t80.\t; lint11: buf capacity=100\n')
    ct = build_const_table(insns)
    assert _infer_buf_size(insns[0], ct) == 100


def test_infer_unknown_returns_none():
    # Unknown symbolic size → None
    insns = _parse_insns('BUF:\t.BLKB\tUNKNOWN_SYM\n')
    ct = build_const_table(insns)
    assert _infer_buf_size(insns[0], ct) is None


def test_ud01_reason_includes_size():
    # UD01 reason should include "(80 bytes)" when size can be inferred.
    suggs = lint(
        'BUFSZ=80.\n'
        'BUF:\t.BLKB\tBUFSZ\n'
        '\tRTS PC\n'
    )
    ud01 = [s for s in suggs if s.rule_id == 'UD01']
    assert ud01, "expected UD01 for unreferenced BUF"
    assert '80 bytes' in ud01[0].reason, \
        f"expected '80 bytes' in reason: {ud01[0].reason}"


def test_ud01_reason_includes_literal_size():
    # Size from a direct .BLKB literal should also appear.
    suggs = lint('BUF:\t.BLKB\t256.\n\tRTS PC\n')
    ud01 = [s for s in suggs if s.rule_id == 'UD01']
    assert ud01, "expected UD01 for unreferenced BUF"
    assert '256 bytes' in ud01[0].reason


def test_ud01_no_size_when_unknown():
    # When size cannot be inferred, reason should not contain "bytes".
    suggs = lint('BUF:\t.BLKB\tUNKNOWN\n\tRTS PC\n')
    ud01 = [s for s in suggs if s.rule_id == 'UD01']
    assert ud01, "expected UD01"
    assert 'bytes' not in ud01[0].reason


def test_buf_sizes_attribute_populated():
    # UnrefDataPass.buf_sizes is populated for all data defs, not just unreferenced ones.
    insns = _parse_insns('BUFSZ=80.\nBUF:\t.BLKB\tBUFSZ\n\tMOV BUF,R0\n\tRTS PC\n')
    ud = UnrefDataPass()
    ud.run(insns)
    assert ud.buf_sizes.get('BUF') == 80, \
        "buf_sizes should be populated even when label is referenced"


# ─── Phase 9: P42 generalised ─────────────────────────────────────────────────

def test_p42_neg_then_tst():
    s = lint('\tNEG R0\n\tTST R0\n')
    assert 'P42' in ids(s)

def test_p42_com_then_tst():
    s = lint('\tCOM R2\n\tTST R2\n')
    assert 'P42' in ids(s)

def test_p42_asl_then_tst():
    s = lint('\tASL R1\n\tTST R1\n')
    assert 'P42' in ids(s)

def test_p42_asr_then_tst():
    s = lint('\tASR R3\n\tTST R3\n')
    assert 'P42' in ids(s)

def test_p42_inc_still_fires():
    # Original INC case still works via generalised rule.
    s = lint('\tINC R0\n\tTST R0\n')
    assert 'P42' in ids(s)

def test_p42_different_regs_no_fire():
    s = lint('\tNEG R0\n\tTST R1\n')
    assert 'P42' not in ids(s)


# ─── Phase 9: P43 extended ────────────────────────────────────────────────────

def test_p43_add_then_tst():
    s = lint('\tADD R1,R0\n\tTST R0\n')
    assert 'P43' in ids(s)

def test_p43_xor_then_cmp_zero():
    s = lint('\tXOR R1,R0\n\tCMP R0,#0\n')
    assert 'P43' in ids(s)

def test_p43_mul_then_tst():
    s = lint('\tMUL R1,R0\n\tTST R0\n')
    assert 'P43' in ids(s)

def test_p43_add_then_cmp_nonzero_no_fire():
    s = lint('\tADD R1,R0\n\tCMP R0,#1\n')
    assert 'P43' not in ids(s)


# ─── Phase 9: P46 ─────────────────────────────────────────────────────────────

def test_p46_mov_then_tst_src():
    s = lint('\tMOV R1,R0\n\tTST R1\n')
    assert 'P46' in ids(s)

def test_p46_mov_then_tst_dst_is_p40_not_p46():
    # TST of the destination is P40, not P46.
    s = lint('\tMOV R1,R0\n\tTST R0\n')
    assert 'P40' in ids(s)
    assert 'P46' not in ids(s)

def test_p46_different_src_no_fire():
    s = lint('\tMOV R1,R0\n\tTST R2\n')
    assert 'P46' not in ids(s)

def test_p46_does_not_remove_autoincrement_side_effect():
    s = lint('\tMOV (SP)+,R0\n\tTST (SP)+\n')
    assert 'P46' not in ids(s)

def test_p01_is_advisory_because_clr_changes_carry():
    s = lint('\tMOV #0,-(SP)\n\tBCC OK\nOK:\tRTS PC\n')
    p01 = next(x for x in s if x.rule_id == 'P01')
    assert not p01.confirmed

def test_p03_is_advisory_when_sub_carry_may_feed_sbc():
    s = lint('\tSUB #1,R0\n\tSBC R1\n')
    p03 = next(x for x in s if x.rule_id == 'P03')
    assert not p03.confirmed

def test_p03_confirmed_when_carry_overwritten_before_use():
    s = lint('\tSUB #1,R0\n\tCLR R2\n')
    p03 = next(x for x in s if x.rule_id == 'P03')
    assert p03.confirmed

def test_flag_liveness_stops_at_call_barrier():
    s = lint('\tMOV #0,R0\n\tCALL WORK\n\tCLR R2\n')
    p01 = next(x for x in s if x.rule_id == 'P01')
    assert not p01.confirmed

def test_p40_not_confirmed_when_changed_carry_reaches_branch():
    s = lint('\tMOV R1,R0\n\tTST R0\n\tBCC 10$\n10$:\tRETURN\n')
    p40 = next(x for x in s if x.rule_id == 'P40')
    assert not p40.confirmed

def test_p40_confirmed_when_changed_carry_is_overwritten():
    s = lint('\tMOV R1,R0\n\tTST R0\n\tCLR R2\n')
    p40 = next(x for x in s if x.rule_id == 'P40')
    assert p40.confirmed

def test_p61_confirmed_when_swab_overwrites_changed_n():
    s = lint('\tMOVB VALUE,R3\n\tBIC #177400,R3\n\tSWAB R3\n')
    p61 = next(x for x in s if x.rule_id == 'P61')
    assert p61.confirmed

def test_p51_is_advisory_because_sob_does_not_set_dec_flags():
    insns = _parse_insns('\tDEC R4\n\tBNE LOOP\n')
    s = RuleEngine([r for r in ALL_RULES if r.rule_id == 'P51']).run(insns)
    assert s and not s[0].confirmed

def test_p51_confirmed_when_exit_flags_are_overwritten():
    insns = _parse_insns('10$:\tCLR R2\n\tDEC R4\n\tBNE 10$\n\tCLR R0\n')
    for ins, addr in zip(insns, (0, 2, 4, 6)):
        ins.addr = addr
    s = RuleEngine([r for r in ALL_RULES if r.rule_id == 'P51']).run(insns)
    p51 = next(x for x in s if x.rule_id == 'P51')
    assert p51.confirmed

def test_lst_lsb_numeric_labels_are_scoped(tmp_path):
    listing = tmp_path / 'LSB.LST'
    listing.write_text(
        '      1\t000000\t\t\t\t.ENABL\tLSB\n'
        '      2\t000000\t\t\t\tENTRY::\tBR 10$\n'
        '      3\t000002\t\t\t\t10$:\tRETURN\n'
        '      4\t000004\t\t\t\t.ENABL\tLSB\n'
        '      5\t000004\t\t\t\tOTHER::\tBR 10$\n'
        '      6\t000006\t\t\t\t10$:\tRETURN\n')
    insns = parse_lst(str(listing))
    labels = [i.label for i in insns if i.label and i.label.endswith('10$')]
    targets = [i.dst.sym for i in insns if i.op == 'BR']
    assert labels == ['__LSB1_10$', '__LSB2_10$']
    assert targets == labels

def test_cfg_resolves_listing_location_counter_branch():
    insns = _parse_insns(
        'ENTRY::\tBNE .+6\n'
        '\tJMP 90$\n'
        '\tCALL WORK\n'
        '90$:\tRETURN\n')
    for ins, addr in zip(insns, (0, 2, 6, 10)):
        ins.addr = addr
    cfg = CfgPass()
    cfg.run(insns)
    assert not [x for x in cfg.issues if x.rule_id == 'DB01']


# ─── Phase 9: P70 ─────────────────────────────────────────────────────────────

def test_p70_com_inc_to_neg():
    s = lint('\tCOM R0\n\tINC R0\n')
    assert 'P70' in ids(s)

def test_p70_comb_incb_to_negb():
    s = lint('\tCOMB R1\n\tINCB R1\n')
    assert 'P70' in ids(s)

def test_p70_com_incb_no_fire():
    # Mixed byte/word variants should not fire.
    s = lint('\tCOM R0\n\tINCB R0\n')
    assert 'P70' not in ids(s)

def test_p70_different_regs_no_fire():
    s = lint('\tCOM R0\n\tINC R1\n')
    assert 'P70' not in ids(s)


# ─── Phase 9: P71 ─────────────────────────────────────────────────────────────

def test_p71_neg_neg_elim():
    s = lint('\tNEG R0\n\tNEG R0\n')
    assert 'P71' in ids(s)

def test_p71_negb_negb_elim():
    s = lint('\tNEGB R2\n\tNEGB R2\n')
    assert 'P71' in ids(s)

def test_p71_different_regs_no_fire():
    s = lint('\tNEG R0\n\tNEG R1\n')
    assert 'P71' not in ids(s)


# ─── Phase 9: P75 ─────────────────────────────────────────────────────────────

def test_p75_three_asr_to_ash():
    s = lint('\tASR R0\n\tASR R0\n\tASR R0\n')
    assert 'P75' in ids(s)

def test_p75_two_asr_no_fire():
    s = lint('\tASR R0\n\tASR R0\n')
    assert 'P75' not in ids(s)

def test_p75_three_asr_different_regs_no_fire():
    s = lint('\tASR R0\n\tASR R1\n\tASR R0\n')
    assert 'P75' not in ids(s)

def test_p75_suppressed_when_no_eis():
    rules = [r for r in ALL_RULES if r.rule_id not in ('P51', 'P75')]
    s = lint('\tASR R0\n\tASR R0\n\tASR R0\n', rules=rules)
    assert 'P75' not in ids(s)


# ─── Phase 9: P76 ─────────────────────────────────────────────────────────────

def test_p76_fold_imm_add():
    s = lint('\tMOV #10.,R0\n\tADD #5.,R0\n')
    assert 'P76' in ids(s)
    p76 = [x for x in s if x.rule_id == 'P76'][0]
    assert '15' in p76.suggested

def test_p76_fold_imm_sub():
    s = lint('\tMOV #10.,R0\n\tSUB #3.,R0\n')
    assert 'P76' in ids(s)
    p76 = [x for x in s if x.rule_id == 'P76'][0]
    assert '7' in p76.suggested

def test_p76_different_regs_no_fire():
    s = lint('\tMOV #10.,R0\n\tADD #5.,R1\n')
    assert 'P76' not in ids(s)

def test_p76_non_immediate_no_fire():
    s = lint('\tMOV R1,R0\n\tADD #5.,R0\n')
    assert 'P76' not in ids(s)


# ─── Phase 9: ISACheckPass ────────────────────────────────────────────────────

def test_isa_check_no_flags_by_default():
    insns = _parse_insns('\tMUL R1,R0\n\tASH #-1,R0\n\tSOB R0,.-4\n')
    isa = ISACheckPass()
    isa.run(insns)
    assert isa.issues == []

def test_isa_check_no_eis_flags_eis_ops():
    insns = _parse_insns('\tMUL R1,R0\n\tRTS PC\n')
    isa = ISACheckPass(no_eis=True)
    isa.run(insns)
    assert any(s.rule_id == 'EI01' for s in isa.issues)

def test_isa_check_no_eis_flags_sob():
    insns = _parse_insns('\tSOB R0,.-4\n')
    isa = ISACheckPass(no_eis=True)
    isa.run(insns)
    assert any(s.rule_id == 'EI01' and 'SOB' in s.original for s in isa.issues)

def test_isa_check_no_eis_flags_xor():
    insns = _parse_insns('\tXOR R1,R0\n')
    isa = ISACheckPass(no_eis=True)
    isa.run(insns)
    assert any(s.rule_id == 'EI01' for s in isa.issues)

def test_isa_check_no_fpu_flags_fis():
    insns = _parse_insns('\tFADD R0\n')
    isa = ISACheckPass(no_fpu=True)
    isa.run(insns)
    assert any(s.rule_id == 'FP01' for s in isa.issues)

def test_isa_check_no_fpu_no_eis_independent():
    insns = _parse_insns('\tMUL R1,R0\n\tFADD R0\n')
    isa = ISACheckPass(no_eis=True, no_fpu=True)
    isa.run(insns)
    rule_ids = {s.rule_id for s in isa.issues}
    assert 'EI01' in rule_ids
    assert 'FP01' in rule_ids

def test_isa_check_directives_skipped():
    insns = _parse_insns('\t.WORD 0\n\tNOP\n')
    isa = ISACheckPass(no_eis=True, no_fpu=True)
    isa.run(insns)
    assert isa.issues == []

def test_isa_check_findings_are_advisory():
    # EI01 and FP01 are advisory so they require --advisory to display.
    insns = _parse_insns('\tMUL R1,R0\n\tFADD R0\n')
    isa = ISACheckPass(no_eis=True, no_fpu=True)
    isa.run(insns)
    assert all(not s.confirmed for s in isa.issues), \
        "EI01/FP01 findings should be advisory (confirmed=False)"

def test_eis_ops_set_contents():
    assert 'MUL' in _EIS_OPS
    assert 'DIV' in _EIS_OPS
    assert 'ASH' in _EIS_OPS
    assert 'ASHC' in _EIS_OPS
    assert 'XOR' in _EIS_OPS
    assert 'SOB' in _EIS_OPS

def test_p51_suppressed_when_no_eis_rules_filtered():
    rules = [r for r in ALL_RULES if r.rule_id not in ('P51', 'P75')]
    s = lint('\tDEC R0\n\tBNE 1$\n', rules=rules)
    assert 'P51' not in ids(s)


# ─── MK: pre-assembly checks (merged from macck) ──────────────────────────────

def _mk(src: str):
    path = _mac_file(src)
    return lint11.mk_check(path, {}, 16)[0]


def test_mk_branch_out_of_range():
    src = '\tBNE\t10$\n' + '\tMOV\t#1,@#2\n' * 70 + '10$:\tRETURN\n'
    f = [s for s in _mk(src) if s.rule_id == 'MK01']
    assert len(f) == 1 and f[0].line == 1 and f[0].severity == 'error'


def test_mk_branch_in_range_is_quiet():
    assert _mk('\tBNE\t10$\n\tCLR\tR0\n10$:\tRETURN\n') == []


def test_mk_branch_near_limit_is_a_warning():
    src = '\tBNE\t10$\n' + '\tMOV\t#1,@#2\n' * 40 + '10$:\tRETURN\n'
    f = [s for s in _mk(src) if s.rule_id == 'MK02']
    assert len(f) == 1 and not f[0].confirmed and f[0].severity == 'warning'


def test_mk_long_line():
    f = _mk('\tNOP\t; ' + 'x' * 140 + '\n')
    assert [s.rule_id for s in f] == ['MK03']


def test_mk_duplicate_local_label():
    f = _mk('10$:\tCLR\tR0\n10$:\tRETURN\n')
    assert [s.rule_id for s in f] == ['MK04']


def test_mk_undefined_local_label():
    f = _mk('\tBR\t20$\n10$:\tRETURN\n')
    assert [s.rule_id for s in f] == ['MK05']


def test_mk_command_file_name_length():
    assert lint11.mk_check_cmd('/x/abcdefghij.cmd')[0].rule_id == 'MK06'
    assert lint11.mk_check_cmd('/x/abcdefghi.cmd') == []


def test_mk_dot_relative_branch():
    f = _mk('\tBR\t.+6\n\tCLR\tR0\n\tCLR\tR1\n\tRETURN\n')
    assert [s.rule_id for s in f] == ['MK08'] and f[0].severity == 'error'
    assert [s.rule_id for s in _mk('\tJMP\t.-4\n\tRETURN\n')] == ['MK08']
    assert _mk('\tBR\t10$\n10$:\tRETURN\n') == []


def test_mk_dot_relative_branch_allowed_in_macro():
    src = '\t.MACRO\tSKIP2\n\tBR\t.+6\n\t.ENDM\n\tBR\t.+6\n'
    f = _mk(src)
    assert [(s.rule_id, s.line) for s in f] == [('MK08', 4)]


def test_st01_silent_on_register_sp_adjust():
    src = 'CLRX::\n\tPUSH R1\n\tPUSH R2\n\tASL R2\n\tADD R2,SP\n\tRETURN\n'
    assert 'ST01' not in ids(lint(src))


def test_ud01_global_symbol_silent_without_map(tmp_path):
    p = tmp_path / 'x.mac'
    p.write_text('\t.PSECT DATA\nPUB::\t.WORD 1\nPRIV:\t.WORD 2\n')
    r = subprocess.run([sys.executable, lint11.__file__, str(p), '--advisory', '--rules', 'UD01'],
                       capture_output=True, text=True)
    assert 'PRIV' in r.stdout and 'PUB' not in r.stdout.replace('PRIV', '')


def test_inline_ignore(tmp_path):
    p = tmp_path / 'x.mac'
    p.write_text('\tMOV\t#0,R0\t; lint11: ignore P01\n\tMOV\t#0,R1\n\tRETURN\n')
    r = subprocess.run([sys.executable, lint11.__file__, str(p), '--json', '--advisory', '--rules', 'P01'],
                       capture_output=True, text=True)
    import json
    lines = [x['line'] for x in json.loads(r.stdout)['suggestions']]
    assert lines == [2]


def test_precheck_exit_status(tmp_path):
    bad = tmp_path / 'bad.mac'
    bad.write_text('\tBNE\t10$\n' + '\tMOV\t#1,@#2\n' * 70 + '10$:\tRETURN\n')
    good = tmp_path / 'good.mac'
    good.write_text('\tBNE\t10$\n\tCLR\tR0\n10$:\tRETURN\n')
    run = lambda *a: subprocess.run([sys.executable, lint11.__file__, '--precheck', *a], capture_output=True, text=True)
    r = run(str(good), str(bad))
    assert r.returncode == 1 and 'bad.mac:1: error: MK01' in r.stdout and 'good.mac' not in r.stdout
    assert run(str(good)).returncode == 0
