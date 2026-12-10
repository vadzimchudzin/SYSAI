"""Haiwell Happy instruction set: how every instruction of the program section (S2) is laid out, and a generic
decoder built on it.

The table is Instruction_EN.lst of HaiwellHappy V2.2.13 (zlib -> CSV): opcode, name, the f6 field, the number of
inputs and every pin (name, type). The layout rules below were inferred from it and checked on 434 project files
(help examples in five languages + object projects): a decoded block has exactly the instruction count of its
network layout in S3. See docs/opo/HAIWELL_GPC_FORMAT.md, section "Instructions".

    box (first pin is the power flow "En"/"In", mask 12351):
        opcode, [variant byte], flags (1 byte for <= 4 inputs, 2 bytes for more), 06 42 (power flow),
        one operand per input after the power flow, then the encoded outputs, then optional f3 + u16 ENO
    En: 06 42 is the power flow of the rung; a box chained to another box's output has that bit address here
    variant byte: when f6 == 0 and for CTU/CTD/CTUD/GHLB: 00 the 16-bit form, 01 the 32-bit one — «D.ADD»,
        «D.MOV», «D.CMP» in Happy (ЕФБШ-600.01: 368 D.ADD, 277 D.MOV)
    flags: 2 bits per input pin from the power flow on: 00 address (u16), 10 16-bit constant (u16),
        11 32-bit constant / float (4 bytes; the IP of TCP instructions, last octet first)
    an output address ff ff is an output left unconnected
    compare contact (not in the table): 0a, sub = 0x20 * type + 4 * mode + position, flags (2 bits per
        operand), two operands. type 1 word, 2/3 low/high byte, 4 double word, 5 float; mode = <> > >= < <=;
        position 0 LD (starts a network), 1 LD of a branch, 2 AND, 3 OR
    timers: the top two bits of the flags are the time base (00 1s, 01 100ms, 10 10ms)
    encoded outputs: Eno is never an operand (it is the f3 tail); a compare writes the first of its three bits;
        a timer/counter writes only its own number; positioning (PLSY, MPTO, SYNP, DVIT, ECAM, JOGP) do not
        write Pn/Pos/SPos (they live with the axis)
    no power flow (STL, LBL, NEXT, MCR...): opcode + u16 per pin
"""
from __future__ import annotations

import struct

# opcode: (name, f6, number of inputs, has power flow, ((pin name, pin type), ...))
# pin types: 1 bit, 2 word, 3 float, 4 constant N, 8 axis, 9 port, 10 slave, 11 function code, 13 protocol,
# 18/19 interrupt, 20 subroutine, others: special tables
OPS = {
    0x01: ('AND', 2, 15, True, (('In1', 1), ('In2', 1), ('In3', 1), ('In4', 1), ('In5', 1), ('In6', 1), ('In7', 1), ('In8', 1), ('In9', 1), ('In10', 1), ('In11', 1), ('In12', 1), ('In13', 1), ('In14', 1), ('In15', 1), ('Out', 1))),
    0x02: ('OR', 2, 15, True, (('In1', 1), ('In2', 1), ('In3', 1), ('In4', 1), ('In5', 1), ('In6', 1), ('In7', 1), ('In8', 1), ('In9', 1), ('In10', 1), ('In11', 1), ('In12', 1), ('In13', 1), ('In14', 1), ('In15', 1), ('Out', 1))),
    0x03: ('XOR', 2, 15, True, (('In1', 1), ('In2', 1), ('In3', 1), ('In4', 1), ('In5', 1), ('In6', 1), ('In7', 1), ('In8', 1), ('In9', 1), ('In10', 1), ('In11', 1), ('In12', 1), ('In13', 1), ('In14', 1), ('In15', 1), ('Out', 1))),
    0x04: ('STL', 2, 1, False, (('S', 1),)),
    0x05: ('SFROM', 2, 0, False, ()),   # a prefix of the contact that names the step: 05 · LD S40 (sfrom_zrst)
    0x06: ('OUT', 2, 1, True, (('In', 1), ('Out', 1))),
    0x07: ('SET', 2, 1, True, (('In', 1), ('Out', 1))),
    0x08: ('RST', 2, 1, True, (('In', 1), ('Out', 1))),
    0x09: ('ALT', 2, 1, True, (('In', 1), ('Out', 1))),
    0x0b: ('TON', 2, 2, True, (('In', 1), ('Pt', 2), ('Out', 1), ('TV', 2))),
    0x0c: ('TOF', 2, 2, True, (('In', 1), ('Pt', 2), ('Out', 1), ('TV', 2))),
    0x0d: ('TP', 2, 2, True, (('In', 1), ('Pt', 2), ('Out', 1), ('TV', 2))),
    0x0f: ('SHC', 2, 5, True, (('En', 1), ('PV', 2), ('Dir', 1), ('Reset', 1), ('X', 1), ('Out', 1), ('HVal', 2))),
    0x10: ('CTU', 2, 2, True, (('Cu', 1), ('PV', 2), ('Out', 1), ('CV', 2))),
    0x11: ('CTD', 2, 2, True, (('Cd', 1), ('PV', 2), ('Out', 1), ('CV', 2))),
    0x12: ('CTUD', 2, 3, True, (('Cu', 1), ('Cd', 1), ('PV', 2), ('Out', 1), ('CV', 2))),
    0x13: ('STO', 2, 1, True, (('In', 1), ('Out', 1))),
    0x14: ('STEND', 2, 0, False, ()),
    0x15: ('RESH', 2, 3, True, (('En', 1), ('IO', 2), ('N', 4), ('Eno', 1))),
    0x16: ('HHSC', 2, 5, True, (('En', 1), ('PV', 2), ('N', 4), ('Mod', 5), ('HSCx', 7), ('Out', 1), ('HVal', 2), ('HFre', 2))),
    0x17: ('HCWR', 2, 4, True, (('En', 1), ('Val', 2), ('Kind', 6), ('HSCx', 7), ('Eno', 1))),
    0x18: ('SPD', 2, 3, True, (('En', 1), ('TnP', 2), ('X', 1), ('Eno', 1), ('HFre', 2))),
    0x19: ('PWM', 2, 3, True, (('En', 1), ('PulR', 2), ('PulF', 2), ('Out', 1))),
    0x1a: ('PLSY', 0, 4, True, (('En', 1), ('PulF', 2), ('PulN', 2), ('PLSx', 8), ('Eno', 1), ('Pn', 2), ('Pos', 2))),
    0x1b: ('PLSR', 0, 5, True, (('En', 1), ('MaxF', 2), ('PulN', 2), ('Tms', 2), ('PLSx', 8), ('Eno', 1), ('Pn', 2), ('Pos', 2))),
    0x1c: ('ZRN', 2, 6, True, (('En', 1), ('DOG', 2), ('PulF', 2), ('DPulF', 2), ('Tms', 2), ('PLSx', 8), ('Eno', 1), ('End', 1), ('Pos', 2))),
    0x1d: ('SETZ', 2, 2, True, (('En', 1), ('PLSx', 8), ('Eno', 1))),
    0x1e: ('PPMR', 2, 8, True, (('En', 1), ('XTpos', 2), ('YTpos', 2), ('PulF', 2), ('ATms', 2), ('DTms', 2), ('XPLSx', 8), ('YPLSx', 8), ('Eno', 1), ('End', 1))),
    0x1f: ('CIMR', 2, 10, True, (('En', 1), ('XTpos', 2), ('YTpos', 2), ('CR', 2), ('PulF', 2), ('ATms', 2), ('DTms', 2), ('Dir', 14), ('XPLSx', 8), ('YPLSx', 8), ('Eno', 1), ('End', 1))),
    0x20: ('LBST', 2, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x21: ('HBST', 2, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x22: ('SPLS', 2, 4, True, (('En', 1), ('MaxF', 2), ('PulN', 2), ('Tms', 2), ('Out', 1), ('End', 1), ('Pn', 2))),
    0x23: ('CMP', 0, 3, True, (('En', 1), ('In1', 2), ('In2', 2), ('>', 1), ('=', 1), ('<', 1))),
    0x24: ('ZCP', 0, 4, True, (('En', 1), ('In', 2), ('Up', 2), ('Down', 2), ('>', 1), ('( )', 1), ('<', 1))),
    0x25: ('TCMP', 2, 2, True, (('En', 1), ('Clock', 2), ('>', 1), ('=', 1), ('<', 1))),
    0x26: ('FCMP', 2, 3, True, (('En', 1), ('In1', 3), ('In2', 3), ('>', 1), ('=', 1), ('<', 1))),
    0x27: ('FZCP', 2, 4, True, (('En', 1), ('In', 3), ('Up', 3), ('Down', 3), ('>', 1), ('( )', 1), ('<', 1))),
    0x28: ('MPTO', 2, 5, True, (('En', 1), ('Tbl', 2), ('N', 4), ('Tms', 2), ('PLSx', 8), ('Eno', 1), ('Pn', 2), ('Pos', 2))),
    0x29: ('SYNP', 2, 6, True, (('En', 1), ('Rmul', 2), ('Rdiv', 2), ('PulN', 2), ('Maxis', 1), ('SPLSx', 8), ('Eno', 1), ('SPos', 2))),
    0x2a: ('PSTOP', 2, 2, True, (('En', 1), ('PLSx', 8), ('Eno', 1))),
    0x2b: ('MATC', 0, 4, True, (('En', 1), ('In', 2), ('Par', 2), ('N', 4), ('Out', 1))),
    0x2c: ('ABSC', 0, 4, True, (('En', 1), ('In', 2), ('Par', 2), ('N', 4), ('Out', 1))),
    0x2d: ('BON', 2, 3, True, (('En', 1), ('In', 2), ('N', 4), ('Out', 1))),
    0x2e: ('MOV', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x2f: ('BMOV', 2, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Des', 2))),
    0x30: ('FILL', 2, 3, True, (('En', 1), ('In', 2), ('N', 4), ('Eno', 1), ('Des', 2))),
    0x31: ('XCH', 0, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1))),
    0x32: ('BXCH', 2, 4, True, (('En', 1), ('Sou1', 2), ('Sou2', 2), ('N', 4), ('Eno', 1))),
    0x33: ('SHL', 2, 5, True, (('En', 1), ('In', 2), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 1))),
    0x34: ('SHR', 2, 5, True, (('En', 1), ('In', 2), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 1))),
    0x35: ('WSHL', 2, 5, True, (('En', 1), ('In', 2), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 2))),
    0x36: ('WSHR', 2, 5, True, (('En', 1), ('In', 2), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 2))),
    0x37: ('ROL', 2, 4, True, (('En', 1), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 1))),
    0x38: ('ROR', 2, 4, True, (('En', 1), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 1))),
    0x39: ('WROL', 2, 4, True, (('En', 1), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 2))),
    0x3a: ('WROR', 2, 4, True, (('En', 1), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 2))),
    0x3b: ('BSHL', 2, 5, True, (('En', 1), ('In', 2), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 2))),
    0x3c: ('BSHR', 2, 5, True, (('En', 1), ('In', 2), ('Sou', 2), ('N', 4), ('Num', 4), ('Eno', 1), ('Out', 2))),
    0x3d: ('ENCO', 2, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x3e: ('DECO', 2, 3, True, (('En', 1), ('In', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x3f: ('BTOW', 2, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x40: ('WTOB', 2, 3, True, (('En', 1), ('In', 2), ('N', 4), ('Eno', 1), ('Out', 1))),
    0x41: ('HEX', 0, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x42: ('ASCI', 0, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x43: ('BUNB', 2, 2, True, (('En', 1), ('Table', 23), ('Eno', 1), ('Des', 2))),
    0x44: ('BUNW', 2, 2, True, (('En', 1), ('Table', 23), ('Eno', 1), ('Des', 2))),
    0x45: ('WUNW', 2, 2, True, (('En', 1), ('Table', 24), ('Eno', 1), ('Des', 2))),
    0x46: ('BDIB', 2, 3, True, (('En', 1), ('Sou', 2), ('Table', 23), ('Eno', 1))),
    0x47: ('WDIB', 2, 3, True, (('En', 1), ('Sou', 2), ('Table', 23), ('Eno', 1))),
    0x48: ('WDIW', 2, 3, True, (('En', 1), ('Sou', 2), ('Table', 24), ('Eno', 1))),
    0x49: ('BCD', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x4a: ('BIN', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x4b: ('GHLB', 2, 3, True, (('En', 1), ('In', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x4c: ('ITOL', 2, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x4d: ('ATBL', 2, 4, True, (('En', 1), ('In', 2), ('Tbl', 2), ('N', 4), ('Eno', 1))),
    0x4e: ('FIFO', 2, 2, True, (('En', 1), ('Tbl', 2), ('Eno', 1), ('Out', 2))),
    0x4f: ('LIFO', 2, 2, True, (('En', 1), ('Tbl', 2), ('Eno', 1), ('Out', 2))),
    0x50: ('BONC', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x51: ('WNOT', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x52: ('WAND', 0, 3, True, (('En', 1), ('In1', 2), ('In2', 2), ('Eno', 1), ('Out', 2))),
    0x53: ('WOR', 0, 3, True, (('En', 1), ('In1', 2), ('In2', 2), ('Eno', 1), ('Out', 2))),
    0x54: ('WXOR', 0, 3, True, (('En', 1), ('In1', 2), ('In2', 2), ('Eno', 1), ('Out', 2))),
    0x55: ('MAX', 0, 3, True, (('En', 1), ('Par', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x56: ('MIN', 0, 3, True, (('En', 1), ('Par', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x57: ('SEL', 0, 4, True, (('En', 1), ('G', 1), ('In1', 2), ('In2', 2), ('Eno', 1), ('Out', 2))),
    0x58: ('MUX', 0, 4, True, (('En', 1), ('K', 2), ('Par', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x59: ('GRAY', 2, 3, True, (('En', 1), ('In', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x5a: ('GBIN', 2, 3, True, (('En', 1), ('In', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x5b: ('ADD', 0, 3, True, (('En', 1), ('In1', 2), ('In2', 2), ('Eno', 1), ('Out', 2))),
    0x5c: ('SUB', 0, 3, True, (('En', 1), ('In1', 2), ('In2', 2), ('Eno', 1), ('Out', 2))),
    0x5d: ('INC', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1))),
    0x5e: ('DEC', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1))),
    0x5f: ('MUL', 0, 3, True, (('En', 1), ('In1', 2), ('In2', 2), ('Eno', 1), ('Out', 2))),
    0x60: ('DIV', 0, 3, True, (('En', 1), ('In1', 2), ('In2', 2), ('Eno', 1), ('Out', 2))),
    0x61: ('ACCU', 0, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x62: ('AVG', 0, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x63: ('ABS', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1))),
    0x64: ('NEG', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x65: ('GETB', 2, 4, True, (('En', 1), ('Sou', 2), ('Start', 4), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x66: ('BCMP', 0, 4, True, (('En', 1), ('In1', 2), ('In2', 2), ('N', 4), ('Out', 1))),
    0x67: ('SORT', 2, 6, True, (('En', 1), ('UpDown', 1), ('Sou', 2), ('Row', 4), ('Col', 4), ('Index', 4), ('Eno', 1), ('Out', 2))),
    0x68: ('FMOV', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 3))),
    0x69: ('FADD', 2, 3, True, (('En', 1), ('In1', 3), ('In2', 3), ('Eno', 1), ('Out', 3))),
    0x6a: ('FSUB', 2, 3, True, (('En', 1), ('In1', 3), ('In2', 3), ('Eno', 1), ('Out', 3))),
    0x6b: ('FMUL', 2, 3, True, (('En', 1), ('In1', 3), ('In2', 3), ('Eno', 1), ('Out', 3))),
    0x6c: ('FDIV', 2, 3, True, (('En', 1), ('In1', 3), ('In2', 3), ('Eno', 1), ('Out', 3))),
    0x6d: ('FTOI', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 2))),
    0x6e: ('ITOF', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 3))),
    0x6f: ('FABS', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1))),
    0x70: ('FSQR', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 3))),
    0x71: ('FSIN', 2, 2, True, (('En', 1), ('Angle', 3), ('Eno', 1), ('Out', 3))),
    0x72: ('FCOS', 2, 2, True, (('En', 1), ('Angle', 3), ('Eno', 1), ('Out', 3))),
    0x73: ('FTAN', 2, 2, True, (('En', 1), ('Angle', 3), ('Eno', 1), ('Out', 3))),
    0x74: ('FASIN', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 3))),
    0x75: ('FACOS', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 3))),
    0x76: ('FATAN', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 3))),
    0x77: ('FLN', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 3))),
    0x78: ('FLOG', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 3))),
    0x79: ('FEXP', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 3))),
    0x7a: ('FRAD', 2, 2, True, (('En', 1), ('Angle', 3), ('Eno', 1), ('Out', 3))),
    0x7b: ('FDEG', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Angle', 3))),
    0x7c: ('FXY', 2, 3, True, (('En', 1), ('X', 3), ('Y', 3), ('Eno', 1), ('Out', 3))),
    0x7d: ('ITOC', 0, 2, True, (('En', 1), ('In', 2), ('Eno', 1), ('Out', 2))),
    0x7e: ('CTOI', 2, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x7f: ('FTOC', 2, 2, True, (('En', 1), ('In', 3), ('Eno', 1), ('Out', 2))),
    0x80: ('CTOF', 2, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 3))),
    0x81: ('ZRST', 2, 2, True, (('En', 1), ('N', 4), ('Eno', 1), ('Des', 1))),
    0x82: ('TACCU', 2, 2, True, (('En', 1), ('Rst', 1), ('Eno', 1), ('CT', 2))),
    0x83: ('SCLK', 2, 2, True, (('En', 1), ('Clock', 2), ('Eno', 1))),
    0x84: ('TIME', 2, 4, True, (('En', 1), ('OnTime', 2), ('OffTime', 2), ('Act', 2), ('Out', 1))),
    0x85: ('DATE', 2, 3, True, (('En', 1), ('OnDate', 2), ('OffDate', 2), ('Out', 1))),
    0x86: ('INVT', 2, 2, True, (('En', 1), ('Clock', 2), ('Out', 1), ('RT', 2))),
    0x87: ('BCC', 0, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x88: ('CRC', 0, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x89: ('LRC', 0, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x8a: ('COMM', 0, 7, True, (('En', 1), ('Txd', 2), ('Tn', 4), ('Rn', 4), ('Protocol/IP', 12), ('Port', 9), ('Mod', 16), ('Out', 1), ('Err', 1), ('Rxd', 2))),
    0x8b: ('MODR', 2, 7, True, (('En', 1), ('Slave', 10), ('Code', 11), ('Read', 2), ('N', 4), ('Protocol', 13), ('Port', 9), ('Out', 1), ('Rxd', 2))),
    0x8c: ('MODW', 2, 8, True, (('En', 1), ('Slave', 10), ('Code', 11), ('Write', 2), ('Val', 2), ('N', 4), ('Protocol', 13), ('Port', 9), ('Out', 1))),
    0x8d: ('HWRD', 2, 4, True, (('En', 1), ('Slave', 10), ('Table', 21), ('Port', 9), ('Out', 1))),
    0x8e: ('HWWR', 2, 4, True, (('En', 1), ('Slave', 10), ('Table', 22), ('Port', 9), ('Out', 1))),
    0x8f: ('RCV', 2, 6, True, (('En', 1), ('Schr', 2), ('Echr', 2), ('Rn', 4), ('Protocol', 12), ('Port', 9), ('Out', 1), ('Rxd', 2))),
    0x90: ('XMT', 0, 5, True, (('En', 1), ('Txd', 2), ('Tn', 4), ('Protocol', 12), ('Port', 9), ('Out', 1))),
    0x91: ('MC', 2, 2, True, (('En', 1), ('N', 4), ('Eno', 1))),
    0x92: ('MCR', 2, 1, False, (('N', 4),)),
    0x93: ('FROM', 2, 4, True, (('En', 1), ('Slot', 2), ('CR', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0x94: ('TO', 2, 5, True, (('En', 1), ('Slot', 2), ('CR', 2), ('Val', 2), ('N', 4), ('Eno', 1))),
    0x95: ('FOR', 2, 4, True, (('En', 1), ('Index', 2), ('Init', 2), ('Final', 2), ('Eno', 1))),
    0x96: ('NEXT', 2, 0, False, ()),
    0x97: ('ATCH', 2, 3, True, (('En', 1), ('Int', 18), ('IntP', 19), ('Eno', 1))),
    0x98: ('DTCH', 2, 2, True, (('En', 1), ('Int', 18), ('Eno', 1))),
    0x99: ('ENI', 2, 1, True, (('En', 1),)),
    0x9a: ('DISI', 2, 1, True, (('En', 1),)),
    0x9b: ('WAIT', 2, 2, True, (('En', 1), ('Tms', 2), ('Eno', 1))),
    0x9c: ('CALL', 2, 12, True, (('En', 1), ('SubP', 20), ('', 2), ('', 2), ('', 2), ('', 2), ('', 2), ('', 2), ('', 2), ('', 2), ('', 2), ('', 2), ('Eno', 1), ('', 2), ('', 2), ('', 2))),
    0x9d: ('JMPC', 2, 2, True, (('En', 1), ('N', 4), ('Eno', 1))),
    0x9e: ('REWD', 2, 1, True, (('En', 1),)),
    0x9f: ('GPWM', 2, 3, True, (('En', 1), ('PulR', 2), ('PulT', 2), ('Out', 1))),
    0xa0: ('FTC', 2, 4, True, (('En', 1), ('PV', 2), ('SV', 2), ('Act', 1), ('Out', 1), ('MV', 2))),
    0xa1: ('SUM', 0, 3, True, (('En', 1), ('Sou', 2), ('N', 4), ('Eno', 1), ('Out', 2))),
    0xa2: ('PID', 2, 13, True, (('En', 1), ('Act', 1), ('PV', 2), ('SV', 2), ('P', 2), ('I', 2), ('D', 2), ('T', 2), ('Span', 2), ('PVH', 2), ('PVL', 2), ('MVH', 2), ('MVL', 2), ('Eno', 1), ('MV', 2))),
    0xa3: ('HAL', 0, 4, True, (('En', 1), ('In', 2), ('Up', 2), ('Span', 2), ('Out', 1))),
    0xa4: ('LAL', 0, 4, True, (('En', 1), ('In', 2), ('Down', 2), ('Span', 2), ('Out', 1))),
    0xa5: ('LIM', 0, 4, True, (('En', 1), ('In', 2), ('Up', 2), ('Down', 2), ('Eno', 1), ('Out', 2))),
    0xa6: ('SC', 0, 6, True, (('En', 1), ('In', 2), ('InUp', 2), ('InDown', 2), ('OutUp', 2), ('OutDown', 2), ('Eno', 1), ('Out', 2))),
    0xa7: ('VC', 2, 8, True, (('En', 1), ('OLim', 1), ('CLim', 1), ('JOG', 1), ('PV', 2), ('SV', 2), ('Span', 2), ('Ts', 2), ('Open', 1), ('Close', 1))),
    0xa8: ('TTC', 2, 5, True, (('En', 1), ('Begin', 2), ('End', 2), ('Ts', 2), ('Act', 2), ('Eno', 1), ('Out', 1), ('Val', 2), ('Ct', 2))),
    0xa9: ('FACCU', 2, 3, True, (('En', 1), ('Sou', 3), ('N', 4), ('Eno', 1), ('Out', 3))),
    0xaa: ('FAVG', 2, 3, True, (('En', 1), ('Sou', 3), ('N', 4), ('Eno', 1), ('Out', 3))),
    0xab: ('TCPMDR', 2, 6, True, (('En', 1), ('IP', 2), ('Code', 11), ('Read', 2), ('N', 4), ('Slave', 10), ('Out', 1), ('Rxd', 2))),
    0xac: ('TCPMDW', 2, 7, True, (('En', 1), ('IP', 2), ('Code', 11), ('Write', 2), ('Val', 2), ('N', 4), ('Slave', 10), ('Out', 1))),
    0xad: ('TCPHWR', 2, 4, True, (('En', 1), ('IP', 2), ('Table', 21), ('Slave', 10), ('Out', 1))),
    0xae: ('TCPHWW', 2, 4, True, (('En', 1), ('IP', 2), ('Table', 22), ('Slave', 10), ('Out', 1))),
    0xaf: ('FMAX', 2, 3, True, (('En', 1), ('Sou', 3), ('N', 4), ('Eno', 1), ('Out', 3))),
    0xb0: ('FMIN', 2, 3, True, (('En', 1), ('Sou', 3), ('N', 4), ('Eno', 1), ('Out', 3))),
    0xb1: ('APID', 2, 8, True, (('En', 1), ('Act', 1), ('Start', 1), ('PV', 2), ('SV', 2), ('P', 2), ('I', 2), ('D', 2), ('Eno', 1), ('MV', 2))),
    0xb2: ('DVIT', 2, 8, True, (('En', 1), ('MaxF', 2), ('PulN', 2), ('Tms', 2), ('X', 1), ('OutF', 2), ('OutN', 2), ('PLSx', 8), ('Eno', 1), ('Pn', 2), ('Pos', 2))),
    0xb3: ('ECAM', 2, 8, True, (('En', 1), ('Pval', 2), ('Step', 4), ('MMaxF', 2), ('Tms', 2), ('Mod', 15), ('Maxis', 1), ('SPLSx', 8), ('Eno', 1), ('StepN', 2), ('SPos', 2))),
    0xb4: ('JOGP', 2, 5, True, (('En', 1), ('FWD', 1), ('REV', 1), ('PulF', 2), ('PLSx', 8), ('Eno', 1), ('Pos', 2))),
    0xd9: ('LD', 2, 1, True, (('', 1),)),
    0xda: ('LDI', 2, 1, True, (('', 1),)),
    0xdb: ('LDU', 2, 1, True, (('', 1),)),
    0xdc: ('LDD', 2, 1, True, (('', 1),)),
    0xdd: ('LD', 2, 1, True, (('', 1),)),
    0xde: ('LDI', 2, 1, True, (('', 1),)),
    0xdf: ('LDU', 2, 1, True, (('', 1),)),
    0xe0: ('LDD', 2, 1, True, (('', 1),)),
    0xe1: ('AND', 2, 1, True, (('', 1),)),
    0xe2: ('ANDI', 2, 1, True, (('', 1),)),
    0xe3: ('ANDU', 2, 1, True, (('', 1),)),
    0xe4: ('ANDD', 2, 1, True, (('', 1),)),
    0xe5: ('OR', 2, 1, True, (('', 1),)),
    0xe6: ('ORI', 2, 1, True, (('', 1),)),
    0xe7: ('ORU', 2, 1, True, (('', 1),)),
    0xe8: ('ORD', 2, 1, True, (('', 1),)),
    0xe9: ('ANDB', 2, 0, False, ()),
    0xea: ('ORB', 2, 0, False, ()),
    0xeb: ('CRO', 2, 0, False, ()),
    0xec: ('MPS', 2, 0, False, ()),
    0xed: ('MRD', 2, 0, False, ()),
    0xee: ('MPP', 2, 0, False, ()),
    0xf2: ('EXIT', 2, 1, True, (('En', 1),)),
    0xf3: ('ENO', 2, 0, False, (('Out', 1),)),
    0xf4: ('LBL', 2, 1, False, (('N', 4),)),
}

COMPARE = {"CMP", "ZCP", "TCMP", "FCMP", "FZCP"}
TIMERS = {"TON", "TOF", "TP"}
COUNTERS = {"CTU", "CTD", "CTUD"}
VARIANT = COUNTERS | {"GHLB"}
AXIS_OUTPUTS = {"PLSY": {"Pn", "Pos"}, "MPTO": {"Pn", "Pos"}, "SYNP": {"SPos"}, "DVIT": {"Pn", "Pos"},
                "ECAM": {"SPos"}, "JOGP": {"Pos"}, "HHSC": {"HVal", "HFre"}}   # HHSC: they live with the counter
POWER = 0x4206
ENO = 0xF3
COMPARE_CONTACT = 0x0A
CMP_TYPES = {1: "", 2: ".LB", 3: ".HB", 4: "D", 5: "F"}      # 2/3 and 4 are inferred, 5 (float) is certain
CMP_MODES = ("=", "<>", ">", ">=", "<", "<=")
CMP_POSITIONS = ("LD", "LD", "AND", "OR")


class DecodeError(ValueError):
    pass


def outputs(op: int) -> list:
    """Names of the output pins written as operands."""
    name, _f6, nin, _power, pins = OPS[op]
    outs = [p for p, _t in pins[nin:] if p.lower() != "eno"]
    if name in COMPARE:
        return outs[:1]
    if name in TIMERS or name in COUNTERS:
        return outs[:1]
    # an instruction driving an axis (a PLSx/SPLSx pin, type 8) keeps Pn/Pos/SPos with the axis, not as operands
    skip = AXIS_OUTPUTS.get(name, set()) | ({"Pn", "Pos", "SPos"} if any(t == 8 for _p, t in pins) else set())
    return [p for p in outs if p not in skip]


def layout(op: int) -> tuple:
    """(variant byte?, flag bytes) of a box instruction."""
    name, f6, nin, _power, _pins = OPS[op]
    return (f6 == 0 or name in VARIANT), (2 * nin + 7) // 8


def compare_contact(code: bytes, i: int, fmt_operand) -> tuple:
    """0a sub flags a b -> (name like "AND>=", [a, b], next index, opens a branch)."""
    sub, flags = code[i + 1], code[i + 2]
    t, mode, pos = sub >> 5, (sub >> 2) & 7, sub & 3
    if t not in CMP_TYPES or mode >= len(CMP_MODES):
        raise DecodeError(f"compare contact 0x{sub:02x} at {i}: unknown type/mode")
    j, args = i + 3, []
    for k in range(2):
        bits = (flags >> (2 * k)) & 3
        if bits == 3:
            raw = code[j:j + 4]
            args.append(fmt_operand(struct.unpack("<f" if t == 5 else "<i", raw)[0], "float" if t == 5 else "const32"))
            j += 4
        else:
            args.append(fmt_operand(struct.unpack_from("<H", code, j)[0], "const" if bits == 2 else "addr"))
            j += 2
    prefix = CMP_TYPES[t]
    return f"{CMP_POSITIONS[pos]}{prefix}{CMP_MODES[mode]}", args, j, pos == 1


LOGIC_BOX = {0x01: "AND", 0x02: "OR", 0x03: "XOR"}
# 2 bits per input of a logic box; 01 — the input is inverted (a circle on the pin in Happy).
# 10 is seen once (a bit constant) — kept as it is: K<value>.
NEGATED = "~"


def logic_box(code: bytes, i: int, fmt_operand) -> tuple:
    """AND/OR/XOR box (2..15 inputs, not in the instruction table's form): code · n · flags (2 bits per input,
    ceil(2n/8) bytes) · n inputs · output -> (name, [In1, ..., Out], next index). No power flow, no ENO."""
    n = code[i + 1]
    if not 2 <= n <= 15:
        raise DecodeError(f"{LOGIC_BOX[code[i]]} box at {i}: {n} inputs")
    nflags = (2 * n + 7) // 8
    flags = int.from_bytes(code[i + 2:i + 2 + nflags], "little")
    j, args = i + 2 + nflags, []
    for k in range(n + 1):
        v = struct.unpack_from("<H", code, j)[0]
        j += 2
        bits = (flags >> (2 * k)) & 3 if k < n else 0
        if bits == 2:
            args.append(fmt_operand(v, "const"))
        elif bits == 1:
            args.append(NEGATED + fmt_operand(v, "addr"))
        elif bits == 0:
            args.append(fmt_operand(v, "addr"))
        else:
            raise DecodeError(f"{LOGIC_BOX[code[i]]} box at {i}: input flags 11")
    return LOGIC_BOX[code[i]], args, j


SLAVE_FROM = 0x05   # from which format the LATER_PINS are there (04: absent in all help examples; 0d: present)


CALL = 0x9C
CALL_ADDR, CALL_CONST, CALL_OUTPUTS = 0x22, 0x23, 0xF5


def call(code: bytes, i: int, fmt_operand) -> tuple:
    """CALL of a subroutine with parameters (help example call1):
    9c · flags (00) · En · subroutine number · n · n × (22 addr | 23 const16) · f5 · m · m × (22 · LV of the
    subroutine's output · where it goes) · [f3 ENO]
    -> ("CALL", [P<number>, in..., "LV5=V100"...], next index). The output names the parameter it takes."""
    if code[i + 1] != 0:
        raise DecodeError(f"CALL at {i}: flags {code[i + 1]:02x}")
    en = struct.unpack_from("<H", code, i + 2)[0]
    number, n = code[i + 4], code[i + 5]
    args = [] if en == POWER else [fmt_operand(en, "en")]
    args.append(f"P{number}")
    j = i + 6
    for _ in range(n):
        tag, v = code[j], struct.unpack_from("<H", code, j + 1)[0]
        if tag == CALL_ADDR:
            args.append(fmt_operand(v, "addr"))
        elif tag == CALL_CONST:
            args.append(fmt_operand(v, "const"))
        else:
            raise DecodeError(f"CALL at {i}: parameter tag {tag:02x}")
        j += 3
    if code[j] != CALL_OUTPUTS:
        raise DecodeError(f"CALL at {i}: no output list")
    for _ in range(code[j + 1]):
        if code[j + 2] != CALL_ADDR:
            raise DecodeError(f"CALL at {i}: output tag {code[j + 2]:02x}")
        local, dest = struct.unpack_from("<HH", code, j + 3)
        args.append(f"{fmt_operand(local, 'addr')}={fmt_operand(dest, 'addr')}")
        j += 5
    j += 2
    eno = j < len(code) and code[j] == ENO
    return "CALL", args, j + (3 if eno else 0), eno


# Inputs added to an instruction by later versions of Happy: absent in project files of an older format (the third
# byte of 02 02 xx 40). TCP: Slave; COMM: Mod — both missing in the help examples (format 04), present at 0d.
LATER_PINS = {0xAB: "Slave", 0xAC: "Slave", 0xAD: "Slave", 0xAE: "Slave", 0x8A: "Mod"}


def decode(code: bytes, i: int, fmt_operand, minor: int = 0x0D) -> tuple:
    """One instruction at i -> (name, [operand text], next index, has ENO). fmt_operand(value, kind) gives text;
    minor — the third byte of the file format (02 02 xx 40): the old TCP instructions have no Slave input."""
    op = code[i]
    if op in LOGIC_BOX:
        name, args, j = logic_box(code, i, fmt_operand)
        return name, args, j, False
    if op == CALL:
        return call(code, i, fmt_operand)
    if op not in OPS:
        raise DecodeError(f"opcode 0x{op:02x} at {i} is not in the instruction table")
    name, f6, nin, power, pins = OPS[op]
    if op in LATER_PINS and minor < SLAVE_FROM:
        pins = tuple(p for p in pins if p[0] != LATER_PINS[op])
        nin -= 1
    if not power:
        args, j = [], i + 1
        for pname, ptype in pins:
            v = struct.unpack_from("<H", code, j)[0]
            args.append(fmt_operand(v, "const" if ptype == 4 else "addr"))
            j += 2
        return name, args, j, False
    variant = layout(op)[0]
    nflags = (2 * nin + 7) // 8
    j = i + 1
    var = None
    if variant:
        var = code[j]
        j += 1
    flags = int.from_bytes(code[j:j + nflags], "little")
    j += nflags
    en = struct.unpack_from("<H", code, j)[0]
    j += 2
    args = [] if en == POWER else [fmt_operand(en, "en")]
    for k in range(1, nin):
        bits = (flags >> (2 * k)) & 3
        if bits == 3:
            raw = code[j:j + 4]
            if pins[k][1] == 3:
                args.append(fmt_operand(struct.unpack("<f", raw)[0], "float"))
            elif pins[k][0] == "IP":
                args.append(fmt_operand(".".join(str(x) for x in reversed(raw)), "ip"))
            else:
                args.append(fmt_operand(struct.unpack("<i", raw)[0], "const32"))
            j += 4
        else:
            v = struct.unpack_from("<H", code, j)[0]
            args.append(fmt_operand(v, "const" if bits == 2 else "addr"))
            j += 2
    for _ in outputs(op):
        v = struct.unpack_from("<H", code, j)[0]
        args.append(fmt_operand(v, "addr"))
        j += 2
    if var:
        name = f"D.{name}" if var == 1 else f"{name}#{var}"
    if name in TIMERS:
        args.append(("1s", "100ms", "10ms", "base3")[flags >> 6 & 3])
    eno = j < len(code) and code[j] == ENO
    if eno:
        j += 3
    return name, args, j, eno


BY_NAME = {}
for _op, (_name, *_rest) in sorted(OPS.items()):
    BY_NAME.setdefault(_name.upper(), _op)
_CMP_SUFFIX = {">": 0, "=": 1, "<": 2}
_NUM = __import__("re").compile(r"[Kk]?(-?\d+)$")
_FLOAT = __import__("re").compile(r"[Kk]?-?\d+(\.\d*)?([eE][-+]?\d+)?$")
_IP = __import__("re").compile(r"(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})$")


def has_eno(op: int) -> bool:
    """The f3 + ENO tail is there exactly when the table gives the instruction an Eno pin (no exception on the
    corpus: CMP, BON, TCPMDR, MODR have none)."""
    return any(p.lower() == "eno" for p, _ in OPS[op][4])


def opcode_of(name: str):
    """«TCPMDR» -> (opcode, 0); «D.ADD» -> (opcode, 1) — the 32-bit form."""
    up = str(name).upper()
    wide = up.startswith("D.")
    if wide:
        up = up[2:]
    if up in BY_NAME and (not wide or layout(BY_NAME[up])[0]):
        return BY_NAME[up], 1 if wide else 0
    return None, None


def _input(text: str, ptype: int, pname: str, encode_address, wide: bool = False) -> tuple:
    """(flag bits, bytes) of one input operand. wide — the 32-bit form (D.): a constant takes 2 bytes only when it
    fits 16 bits with the sign (D.PLSR K50000: 4 bytes, K4000: 2 — help example setz)."""
    s = str(text).strip()
    ip = _IP.match(s)
    if ip and pname == "IP":
        return 3, bytes(int(x) for x in reversed(ip.groups()))
    if ptype == 3 and _FLOAT.match(s):
        return 3, struct.pack("<f", float(s.lstrip("Kk")))
    m = _NUM.match(s)
    if m:
        v = int(m.group(1))
        if -32768 <= v <= (32767 if wide else 65535):
            return 2, struct.pack("<H", v & 0xFFFF)
        if -2 ** 31 <= v < 2 ** 32:
            return 3, struct.pack("<I", v & 0xFFFFFFFF)
        raise DecodeError(f"constant {s} does not fit 32 bits")
    return 0, struct.pack("<H", 0xFFFF if s == "-" else encode_address(s))


def encode_logic_box(name: str, args: list, encode_address) -> bytes:
    """«AND X0, ~X1, M0, M5» -> the logic box (2..15 inputs, the last operand is the output); the inverse of
    logic_box()."""
    op = {v: k for k, v in LOGIC_BOX.items()}[name.upper()]
    ins, out = [str(a).strip() for a in args[:-1]], str(args[-1]).strip()
    if not 2 <= len(ins) <= 15:
        raise DecodeError(f"{name} box takes 2..15 inputs and an output")
    flags, body = 0, b""
    for k, a in enumerate(ins):
        if a.startswith(NEGATED):
            flags |= 1 << (2 * k)
            a = a[len(NEGATED):]
        m = _NUM.match(a)
        if m:
            flags |= 2 << (2 * k)
            body += struct.pack("<H", int(m.group(1)) & 0xFFFF)
        else:
            body += struct.pack("<H", encode_address(a))
    return bytes([op, len(ins)]) + flags.to_bytes((2 * len(ins) + 7) // 8, "little") + body \
        + struct.pack("<H", encode_address(out))


def encode_call(args: list, encode_address, eno=None) -> bytes:
    """«CALL P2, V0, K1500, LV5=V100» -> CALL of subroutine 2 with its inputs and outputs; the inverse of call()."""
    args = [str(a).strip() for a in args]
    en = POWER
    if args and args[0].upper().startswith("EN="):
        en = encode_address(args.pop(0)[3:])
    if not args or not args[0].upper().startswith("P") or not args[0][1:].isdigit():
        raise DecodeError("CALL takes the subroutine first: CALL P2, V0, K10, LV2=V100")
    number = int(args.pop(0)[1:])
    ins = [a for a in args if "=" not in a]
    outs = [a for a in args if "=" in a]
    if args != ins + outs:
        raise DecodeError("CALL: the inputs first, then the outputs LVn=address")
    if not 1 <= number <= 255 or len(ins) > 255 or len(outs) > 255:
        raise DecodeError("CALL: target is P1..P255 and each parameter count must fit one byte")
    body = bytes([CALL, 0]) + struct.pack("<H", en) + bytes([number, len(ins)])
    for a in ins:
        m = _NUM.match(a)
        if m:
            value = int(m.group(1))
            if not -32768 <= value <= 65535:
                raise DecodeError(f"CALL: constant {a} does not fit 16 bits")
            body += bytes([CALL_CONST]) + struct.pack("<H", value & 0xFFFF)
        else:
            body += bytes([CALL_ADDR]) + struct.pack("<H", encode_address(a))
    body += bytes([CALL_OUTPUTS, len(outs)])
    for a in outs:
        local, dest = a.split("=", 1)
        body += bytes([CALL_ADDR]) + struct.pack("<HH", encode_address(local), encode_address(dest))
    return body + (bytes([ENO]) + struct.pack("<H", eno) if eno is not None else b"")


def encode(name: str, args: list, encode_address, eno=None, minor: int = 0x0D) -> bytes:
    """The bytes of one instruction of the table, the inverse of decode(): «TCPMDR 192.168.1.112, K2, K16, K40, K1,
    -, M8000», «SEL M0, AI0, AI1, V0», «ADD EN=M0, V10, K200, AQ0». eno: the ENO number (f3 + u16) or None."""
    if str(name).upper() == "CALL":
        return encode_call(args, encode_address, eno)
    op, var = opcode_of(name)
    if op is None:
        raise DecodeError(f"instruction {name} is not in the instruction table")
    nm, _f6, nin, power, pins = OPS[op]
    if op in LATER_PINS and minor < SLAVE_FROM:   # an older project format (see decode)
        pins = tuple(p for p in pins if p[0] != LATER_PINS[op])
        nin -= 1
    args = [str(a).strip() for a in args]
    if not power:
        if len(args) != len(pins):
            raise DecodeError(f"{nm} takes {len(pins)} operand(s): {', '.join(p for p, _ in pins)}")
        out = bytes([op])
        for a in args:
            m = _NUM.match(a)
            out += struct.pack("<H", (int(m.group(1)) & 0xFFFF) if m else encode_address(a))
        return out
    en = 0x4206
    if args and args[0].upper().startswith("EN="):
        en = encode_address(args.pop(0)[3:])
    base = 0
    if nm in TIMERS and args and args[-1].lower() in ("1s", "100ms", "10ms"):
        base = ("1s", "100ms", "10ms").index(args.pop().lower()) << 6
    outs = outputs(op)
    want = (nin - 1) + len(outs)
    nflags = (2 * nin + 7) // 8
    if len(args) != want:
        names = [p for p, _ in pins[1:nin]] + outs
        raise DecodeError(f"{nm} takes {want} operand(s): {', '.join(names)}")
    variant = layout(op)[0]
    flags, body = base, b""
    for k in range(1, nin):
        bits, raw = _input(args[k - 1], pins[k][1], pins[k][0], encode_address, var == 1)
        if bits == 3 and (nm in TIMERS or (nm in {"MOV", "ADD", "SUB"} and var == 0)):
            raise DecodeError(f"{nm}: constant {args[k - 1]} does not fit 16 bits")
        flags |= bits << (2 * k)
        body += raw
    for a in args[nin - 1:]:
        body += struct.pack("<H", 0xFFFF if a == "-" else encode_address(a))
    head = bytes([op]) + (bytes([var]) if variant else b"") + flags.to_bytes(nflags, "little")
    tail = bytes([ENO]) + struct.pack("<H", eno) if eno is not None and has_eno(op) else b""
    return head + struct.pack("<H", en) + body + tail
