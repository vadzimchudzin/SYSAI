"""Haiwell Happy hardware section (S1): the controller and its expansion modules.

S1 = settings header, u8 module count, then 18 bytes per module (CPU first):
    u8 module code (Modlue_EN.lst of HaiwellHappy V2.2.13), 01 00 (00 00 in the B series), u16 offset of the
    module's settings block in S1, u8 input filter (3 if the module has inputs, else 0), u8 DI count,
    u16 first X address, u8 DO count, u16 first Y address, u8 AI count, u16 first AI address,
    u8 AQ count, u16 first AQ address
then the settings blocks, CPU first, one after another (u8 length - 1, then the settings; see build_s1). All 436
project files of the collection follow this chain. Checked on 434 project files: 415 read, the rest are
projects whose header is laid out differently (see docs/opo/HAIWELL_GPC_FORMAT.md, section "Hardware").
"""
from __future__ import annotations

import json
import pathlib
import re
import struct

# code: (name, DI, DO, AI, AO, description, kind, high-speed inputs, pulse outputs) — Modlue_EN.lst;
# kind: 1 CPU, 2 digital I/O, 3 analog, 4 temperature, 5 special, 6 communication
MODULES = {
    1: ('C10S2R', 6, 4, 0, 0, 'CPU module 6*DI 4*DO relay AC220V power supply 2 communication port', 1, 0, 0),
    2: ('C10S2T', 6, 4, 0, 0, 'CPU module 6*DI 4*DO transistor AC220V power supply 2 communication port', 1, 0, 0),
    3: ('C16S2R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay AC220V power supply 2 communication port', 1, 0, 0),
    4: ('C16S2T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor AC220V power supply 2 communication port', 1, 0, 0),
    5: ('C24S2R', 16, 8, 0, 0, 'CPU module 16*DI 8*DO relay AC220V power supply 2 communication port', 1, 0, 0),
    6: ('C24S2T', 16, 8, 0, 0, 'CPU module 16*DI 8*DO transistor AC220V power supply 2 communication port', 1, 0, 0),
    7: ('H16S2R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    8: ('H16S2T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor AC220V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output 2 communication port', 1, 4, 4),
    9: ('H24S2R', 12, 12, 0, 0, 'CPU module 12*DI 12*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    10: ('H24S2T', 12, 12, 0, 0, 'CPU module 12*DI 12*DO transistor AC220V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port', 1, 6, 6),
    11: ('H32S2R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    12: ('H32S2T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor AC220V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port', 1, 6, 6),
    13: ('C32S2R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay AC220V power supply 2 communication port', 1, 0, 0),
    14: ('C32S2T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor AC220V power supply 2 communication port', 1, 0, 0),
    15: ('C48S2R', 28, 20, 0, 0, 'CPU module 28*DI 20*DO relay AC220V power supply 2 communication port', 1, 0, 0),
    16: ('C48S2T', 28, 20, 0, 0, 'CPU module 28*DI 20*DO transistor AC220V power supply 2 communication port', 1, 0, 0),
    17: ('C60S2R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay AC220V power supply 2 communication port', 1, 0, 0),
    18: ('C60S2T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor AC220V power supply 2 communication port', 1, 0, 0),
    19: ('C10S0R', 6, 4, 0, 0, 'CPU module 6*DI 4*DO relay DC24V power supply 2 communication port', 1, 0, 0),
    20: ('C10S0T', 6, 4, 0, 0, 'CPU module 6*DI 4*DO transistor DC24V power supply 2 communication port', 1, 0, 0),
    21: ('C16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 2 communication port', 1, 0, 0),
    22: ('C16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 2 communication port', 1, 0, 0),
    23: ('H40S2R', 20, 20, 0, 0, 'CPU module 20*DI 20*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    24: ('H40S2T', 20, 20, 0, 0, 'CPU module 20*DI 20*DO transistor AC220V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port', 1, 8, 8),
    25: ('H60S2R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    26: ('H60S2T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor AC220V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port', 1, 8, 8),
    27: ('C24S0R', 16, 8, 0, 0, 'CPU module 16*DI 8*DO relay DC24V power supply 2 communication port', 1, 0, 0),
    28: ('C24S0T', 16, 8, 0, 0, 'CPU module 16*DI 8*DO transistor DC24V power supply 2 communication port', 1, 0, 0),
    29: ('C32S0R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay DC24V power supply 2 communication port', 1, 0, 0),
    30: ('C32S0T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor DC24V power supply 2 communication port', 1, 0, 0),
    31: ('C48S0R', 28, 20, 0, 0, 'CPU module 28*DI 20*DO relay DC24V power supply 2 communication port', 1, 0, 0),
    32: ('C48S0T', 28, 20, 0, 0, 'CPU module 28*DI 20*DO transistor DC24V power supply 2 communication port', 1, 0, 0),
    33: ('C60S0R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay DC24V power supply 2 communication port', 1, 0, 0),
    34: ('C60S0T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor DC24V power supply 2 communication port', 1, 0, 0),
    35: ('T16S2R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    36: ('T16S2T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    37: ('H16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    38: ('H16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output 2 communication port', 1, 4, 4),
    39: ('H24S0R', 12, 12, 0, 0, 'CPU module 12*DI 12*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    40: ('H24S0T', 12, 12, 0, 0, 'CPU module 12*DI 12*DO transistor DC24V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port', 1, 6, 6),
    41: ('H32S0R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    42: ('H32S0T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor DC24V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port', 1, 6, 6),
    43: ('H40S0R', 20, 20, 0, 0, 'CPU module 20*DI 20*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    44: ('H40S0T', 20, 20, 0, 0, 'CPU module 20*DI 20*DO transistor DC24V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port', 1, 8, 8),
    45: ('H60S0R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port', 1, 4, 0),
    46: ('H60S0T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor DC24V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port', 1, 8, 8),
    47: ('T24S2R', 16, 8, 0, 0, 'CPU module 16*DI 8*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    48: ('T24S2T', 16, 8, 0, 0, 'CPU module 16*DI 8*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    49: ('T32S2R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    50: ('T32S2T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    51: ('T48S2R', 28, 20, 0, 0, 'CPU module 28*DI 20*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    52: ('T48S2T', 28, 20, 0, 0, 'CPU module 28*DI 20*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    53: ('T60S2R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    54: ('T60S2T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    55: ('N16S2T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor AC220V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output 2 communication port', 1, 4, 4),
    56: ('N24S2T', 12, 12, 0, 0, 'CPU module 12*DI 12*DO transistor AC220V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port', 1, 6, 6),
    57: ('N40S2T', 20, 20, 0, 0, 'CPU module 20*DI 20*DO transistor AC220V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port', 1, 8, 8),
    58: ('N60S2T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor AC220V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port', 1, 8, 8),
    59: ('N16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output 2 communication port', 1, 4, 4),
    60: ('N24S0T', 12, 12, 0, 0, 'CPU module 12*DI 12*DO transistor DC24V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port', 1, 6, 6),
    61: ('N40S0T', 20, 20, 0, 0, 'CPU module 20*DI 20*DO transistor DC24V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port', 1, 8, 8),
    62: ('N60S0T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor DC24V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port', 1, 8, 8),
    63: ('T16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    64: ('T16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    65: ('T24S0R', 16, 8, 0, 0, 'CPU module 16*DI 8*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    66: ('T24S0T', 16, 8, 0, 0, 'CPU module 16*DI 8*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    67: ('T32S0R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    68: ('T32S0T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    69: ('T48S0R', 28, 20, 0, 0, 'CPU module 28*DI 20*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    70: ('T48S0T', 28, 20, 0, 0, 'CPU module 28*DI 20*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    71: ('T60S0R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port', 1, 2, 0),
    72: ('T60S0T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port', 1, 2, 2),
    73: ('AT16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 2 channel 200KHz pulse input LAN + RS485', 1, 2, 0),
    74: ('AT16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output LAN + RS485', 1, 2, 2),
    75: ('AT12M0R', 4, 4, 2, 2, 'CPU module 4*DI 4*DO relay 2*AI analog input 2*AO analog output DC24V power supply 1 channel 200KHz pulse input LAN + RS485', 1, 1, 0),
    76: ('AT12M0T', 4, 4, 2, 2, 'CPU module 4*DI 4*DO transistor 2*AI analog input 2*AO analog output DC24V power supply 1 channel 200KHz pulse input 1 channel 200KHz pulse output LAN + RS485', 1, 1, 1),
    77: ('AB16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 2 channel 200KHz pulse input LAN + CAN', 1, 2, 0),
    78: ('AB16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output LAN + CAN', 1, 2, 2),
    79: ('AH16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 4 channel 200KHz pulse input LAN + RS485', 1, 4, 0),
    80: ('AH16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output LAN + RS485', 1, 4, 4),
    81: ('H08DI', 8, 0, 0, 0, 'Digital input module 8*DI', 2, 0, 0),
    82: ('H08DOR', 0, 8, 0, 0, 'Digital output module 8*DO relay', 2, 0, 0),
    83: ('H08DOT', 0, 8, 0, 0, 'Digital output module 8*DO transistor', 2, 0, 0),
    84: ('H08XDR', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO relay', 2, 0, 0),
    85: ('H08XDT', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO transistor', 2, 0, 0),
    86: ('H16DI', 16, 0, 0, 0, 'Digital input module 16*DI. with RS485 communication port Support for remote connection', 2, 0, 0),
    87: ('H16DOR', 0, 16, 0, 0, 'Digital output module 16*DO relay. with RS485 communication port Support for remote connection', 2, 0, 0),
    88: ('H16DOT', 0, 16, 0, 0, 'Digital output module 16*DO transistor. with RS485 communication port Support for remote connection', 2, 0, 0),
    89: ('H16XDR', 8, 8, 0, 0, 'Digital I/O module 8*DI 8*DO relay. with RS485 communication port Support for remote connection', 2, 0, 0),
    90: ('H16XDT', 8, 8, 0, 0, 'Digital I/O module 8*DI 8*DO transistor. with RS485 communication port Support for remote connection', 2, 0, 0),
    91: ('H24DI', 24, 0, 0, 0, 'Digital input module 24*DI. with RS485 communication port Support for remote connection', 2, 0, 0),
    94: ('H24XDR', 12, 12, 0, 0, 'Digital I/O module 12*DI 12*DO relay. with RS485 communication port Support for remote connection', 2, 0, 0),
    95: ('H24XDT', 12, 12, 0, 0, 'Digital I/O module 12*DI 12*DO transistor. with RS485 communication port Support for remote connection', 2, 0, 0),
    96: ('H40DI', 40, 0, 0, 0, 'Digital input module 40*DI. with RS485 communication port Support for remote connection', 2, 0, 0),
    97: ('H36DOR', 0, 36, 0, 0, 'Digital output module 36*DO relay. with RS485 communication port Support for remote connection', 2, 0, 0),
    98: ('H36DOT', 0, 36, 0, 0, 'Digital output module 36*DO transistor. with RS485 communication port Support for remote connection', 2, 0, 0),
    99: ('H40XDR', 20, 20, 0, 0, 'Digital I/O module 20*DI 20*DO relay. with RS485 communication port Support for remote connection', 2, 0, 0),
    100: ('H40XDT', 20, 20, 0, 0, 'Digital I/O module 20*DI 20*DO transistor. with RS485 communication port Support for remote connection', 2, 0, 0),
    102: ('H64XDR', 32, 32, 0, 0, 'Digital I/O module 32*DI 32*DO relay. with RS485 communication port Support for remote connection', 2, 0, 0),
    103: ('H64XDT', 32, 32, 0, 0, 'Digital I/O module 32*DI 32*DO transistor. with RS485 communication port Support for remote connection', 2, 0, 0),
    104: ('A16DI', 16, 0, 0, 0, 'Digital input module 16*DI', 2, 0, 0),
    105: ('A16DOR', 0, 16, 0, 0, 'Digital output module 16*DO relay', 2, 0, 0),
    106: ('A16DOT', 0, 16, 0, 0, 'Digital output module 16*DO transistor', 2, 0, 0),
    107: ('A16XDR', 8, 8, 0, 0, 'Digital I/O module 8*DI 8*DO relay', 2, 0, 0),
    108: ('A16XDT', 8, 8, 0, 0, 'Digital I/O module 8*DI 8*DO transistor', 2, 0, 0),
    109: ('LR08DI', 8, 0, 0, 0, 'Digital input module 8*DI. LoRa wireless communication port Support for remote connection', 2, 0, 0),
    110: ('LR08DOR', 0, 8, 0, 0, 'Digital output module 8*DO relay. LoRa wireless communication port Support for remote connection', 2, 0, 0),
    111: ('LR08DOT', 0, 8, 0, 0, 'Digital output module 8*DO transistor. LoRa wireless communication port Support for remote connection', 2, 0, 0),
    112: ('LR08XDR', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO relay. LoRa wireless communication port Support for remote connection', 2, 0, 0),
    113: ('LR08XDT', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO transistor. LoRa wireless communication port Support for remote connection', 2, 0, 0),
    114: ('A08DI', 8, 0, 0, 0, 'Digital input module 8*DI', 2, 0, 0),
    115: ('A08DOR', 0, 8, 0, 0, 'Digital output module 8*DO relay', 2, 0, 0),
    116: ('A08DOT', 0, 8, 0, 0, 'Digital output module 8*DO transistor', 2, 0, 0),
    117: ('A08XDR', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO relay', 2, 0, 0),
    118: ('A08XDT', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO transistor', 2, 0, 0),
    120: ('AC10S0R', 6, 4, 0, 0, 'CPU module 6*DI 4*DO relay DC24V power LAN + RS485', 1, 0, 0),
    121: ('AC10S0T', 6, 4, 0, 0, 'CPU module 6*DI 4*DO transistor DC24V power LAN + RS485', 1, 0, 0),
    122: ('AC16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power LAN + RS485', 1, 0, 0),
    123: ('AC16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power LAN + RS485', 1, 0, 0),
    124: ('AC12M0R', 4, 4, 2, 2, 'CPU module 4*DI 4*DO relay 2*AI analog input 2*AO analog output DC24V power LAN + RS485', 1, 0, 0),
    125: ('AC12M0T', 4, 4, 2, 2, 'CPU module 4*DI 4*DO transistor 2*AI analog input 2*AO analog output DC24V power LAN + RS485', 1, 0, 0),
    126: ('AN16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output LAN + RS485', 1, 4, 4),
    127: ('AL16S0R', 8, 8, 0, 0, 'Lora CPU module 8*DI 8*DO relay DC24V power supply LAN + LoRa', 1, 0, 0),
    128: ('AL16S0T', 8, 8, 0, 0, 'Lora CPU module 8*DI 8*DO transistor DC24V power supply LAN + LoRa', 1, 0, 0),
    129: ('A8', 8, 0, 0, 0, 'Smartlink CPU module 8*DI DC24V power supply LAN + 485 with wifi optional 4G', 1, 0, 0),
    130: ('T16M2R', 8, 6, 1, 1, 'CPU module 8*DI 6*DO relay 1*AI analog input 1*AO analog output AC220V power supply 2 communication port', 1, 0, 0),
    131: ('T16M2T', 8, 6, 1, 1, 'CPU module 8*DI 6*DO transistor 1*AI analog input 1*AO analog output AC220V power supply 2 communication port', 1, 0, 0),
    132: ('T20M2R', 8, 6, 4, 2, 'CPU module 8*DI 6*DO relay 4*AI analog input 2*AO analog output AC220V power supply 2 communication port', 1, 0, 0),
    133: ('T20M2T', 8, 6, 4, 2, 'CPU module 8*DI 6*DO transistor 4*AI analog input 2*AO analog output AC220V power supply 2 communication port', 1, 0, 0),
    134: ('T16M0R', 8, 6, 1, 1, 'CPU module 8*DI 6*DO relay 1*AI analog input 1*AO analog output DC24V power supply 2 communication port', 1, 0, 0),
    135: ('T16M0T', 8, 6, 1, 1, 'CPU module 8*DI 6*DO transistor 1*AI analog input 1*AO analog output DC24V power supply 2 communication port', 1, 0, 0),
    136: ('T20M0R', 8, 6, 4, 2, 'CPU module 8*DI 6*DO relay 4*AI analog input 2*AO analog output DC24V power supply 2 communication port', 1, 0, 0),
    137: ('T20M0T', 8, 6, 4, 2, 'CPU module 8*DI 6*DO transistor 4*AI analog input 2*AO analog output DC24V power supply 2 communication port', 1, 0, 0),
    151: ('S04AI024N', 0, 0, 4, 0, 'Analog input module 4*AI analog input. with RS485 communication port Support for remote connection', 3, 0, 0),
    152: ('S04AO024N', 0, 0, 0, 4, 'Analog output module 4*AO analog output. with RS485 communication port Support for remote connection', 3, 0, 0),
    153: ('S04XA024N', 0, 0, 2, 2, 'Analog I/O module 2*AI analog input 2*AO analog output. with RS485 communication port Support for remote connection', 3, 0, 0),
    154: ('S08AI024N', 0, 0, 8, 0, 'Analog input module 8*AI analog input. with RS485 communication port Support for remote connection', 3, 0, 0),
    155: ('S08AO', 0, 0, 0, 8, 'Analog output module 8*AO analog output. with RS485 communication port Support for remote connection', 3, 0, 0),
    156: ('S08XA024N', 0, 0, 4, 4, 'Analog I/O module 4*AI analog input 4*AO analog output. with RS485 communication port Support for remote connection', 3, 0, 0),
    157: ('S04TC024N', 0, 0, 4, 0, 'Thermocouple input module 4*AIThermocouple. with RS485 communication port Support for remote connection', 4, 0, 0),
    158: ('S08TC024N', 0, 0, 8, 0, 'Thermocouple input module 8*AIThermocouple. with RS485 communication port Support for remote connection', 4, 0, 0),
    159: ('S04RC024N', 0, 0, 4, 0, 'RTD input module 4*AI 2 or 3 line RTD. with RS485 communication port Support for remote connection', 4, 0, 0),
    160: ('S08RC024N', 0, 0, 8, 0, 'RTD input module 8*AI 2 or 3 lineRTD. with RS485 communication port Support for remote connection', 4, 0, 0),
    161: ('A04AI', 0, 0, 4, 0, 'Analog input module 4*AI analog input', 3, 0, 0),
    162: ('A04AO', 0, 0, 0, 4, 'Analog output module 4*AO analog output', 3, 0, 0),
    163: ('A04XA', 0, 0, 2, 2, 'Analog I/O module 2*AI analog input 2*AO analog output', 3, 0, 0),
    164: ('A08AI', 0, 0, 8, 0, 'Analog input module 8*AI analog input', 3, 0, 0),
    165: ('A08AO', 0, 0, 0, 8, 'Analog output module 8*AO analog output', 3, 0, 0),
    166: ('A08XA', 0, 0, 4, 4, 'Analog I/O module 4*AI analog input 4*AO analog output', 3, 0, 0),
    167: ('A04TC', 0, 0, 4, 0, 'Thermocouple input module 4*Thermocouple', 4, 0, 0),
    168: ('A08TC', 0, 0, 8, 0, 'Thermocouple input module 8*Thermocouple', 4, 0, 0),
    169: ('A04RC', 0, 0, 4, 0, 'RTD input module 4*AI 2 or 3 line RTD', 4, 0, 0),
    171: ('A04DT', 0, 0, 4, 0, 'Analog input module 4 road DS18xx series temperature sensor or SHTxx series temperature and humidity sensor', 4, 0, 0),
    172: ('H04DT', 0, 0, 4, 0, 'Analog input module 4 road DS18xx series temperature sensor or SHTxx series temperature and humidity sensor', 4, 0, 0),
    173: ('H32DT', 0, 0, 0, 0, 'Analog input module 2-channel has 32 DS18xx series temperature sensor. with RS485 communication port Support for remote connection', 4, 0, 0),
    174: ('LR04AI', 0, 0, 4, 0, 'Analog input module 4*AI analog input. LoRa wireless communication port Support for remote connection', 3, 0, 0),
    175: ('LR04AO', 0, 0, 0, 4, 'Analog output module 4*AO analog output. LoRa wireless communication port Support for remote connection', 3, 0, 0),
    176: ('LR04XA', 0, 0, 2, 2, 'Analog I/O module 2*AI analog input 2*AO analog output. LoRa wireless communication port Support for remote connection', 3, 0, 0),
    177: ('LR04DT', 0, 0, 4, 0, 'Analog input module 4 road DS18xx series temperature sensor or SHTxx series temperature and humidity sensor. LoRa wireless communication port Support for remote connection', 4, 0, 0),
    178: ('LR04TC', 0, 0, 4, 0, 'Thermocouple input module 4*Thermocouple. LoRa wireless communication port Support for remote connection', 4, 0, 0),
    179: ('LR04RC', 0, 0, 4, 0, 'RTD input module 4*AI 2 or 3 line RTD. LoRa wireless communication port Support for remote connection', 4, 0, 0),
    180: ('H02PW', 0, 0, 4, 4, '2 channels programmable power module 4*AI current/voltage 4*AQ current/voltage output. with RS485 communication port Support for remote connection', 5, 0, 0),
    181: ('H01WG', 0, 0, 0, 0, '1 channel weigh module. with RS485 communication port Support for remote connection', 5, 0, 0),
    182: ('H02WG', 0, 0, 0, 0, '2 channels weigh module.', 5, 0, 0),
    183: ('H01DL', 0, 0, 0, 0, '1 channel dali module. with RS485 communication port Support for remote connection', 5, 0, 0),
    184: ('A01WG', 0, 0, 0, 0, '1 channel weigh module', 5, 0, 0),
    185: ('A02WG', 0, 0, 0, 0, '2 channels weigh module', 5, 0, 0),
    190: ('H01GF', 3, 0, 2, 1, '', 5, 0, 0),
    240: ('A02RS', 0, 0, 0, 0, '2 serial port RS232/RS485 support Modbus/Haiwellbus/free protocol Master/Slave', 6, 0, 0),
    241: ('H01ZB', 0, 0, 0, 0, 'ZigBee wireless communication, support Modbus/Haiwellbus/free protocol Master/Slave', 6, 0, 0),
    242: ('S01RS', 0, 0, 0, 0, '1 serial port RS232/RS485 support Modbus/Haiwellbus/free protocol Master/Slave', 6, 0, 0),
    243: ('A01RS', 0, 0, 0, 0, '1 serial port RS232/RS485 support Modbus/Haiwellbus/free protocol Master/Slave', 6, 0, 0),
    249: ('KT30M0R', 10, 14, 6, 0, '', 1, 0, 0),
    250: ('B20M0R/T', 8, 6, 6, 0, 'CPU module 8*DI 6*DO 6*AI analog input DC24V power supply 1 channel 20KHz pulse input 1 channel 10KHz pulse output 2 communication port', 1, 1, 1),
    251: ('B30M0R/T', 12, 12, 4, 2, 'CPU module 12*DI 12*DO 4*AI 2*AO DC24V power supply 1 channel 20KHz pulse input 1 channel 10KHz pulse output 2 communication port', 1, 1, 1),
    252: ('D16S0R/T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO DC24V power supply 1 channel 20KHz pulse input 1 channel 10KHz pulse output 2 communication port with LED display', 1, 1, 1),
    253: ('B38M0R/T', 16, 16, 4, 2, 'CPU module 16*DI 16*DO 4*AI 2*AO DC24V power supply 1 channel 20KHz pulse input 1 channel 10KHz pulse output 2 communication port', 1, 1, 1),
    254: ('B16S0R/T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO DC24V power supply 2 communication port', 1, 0, 0),
}

RECORD = 18


def _records(s1: bytes, p: int):
    n = s1[p]
    if not 1 <= n <= 40 or p + 1 + RECORD * n > len(s1):
        return None
    out = []
    for k in range(n):
        r = s1[p + 1 + RECORD * k:p + 1 + RECORD * (k + 1)]
        if r[1] not in (0, 1) or r[2] != 0 or r[0] not in MODULES:      # 00 00 in the B series, else 01 00
            return None
        di, x, do, y, ai, ai0, aq, aq0 = r[6], *struct.unpack_from("<H", r, 7), r[9], \
            *struct.unpack_from("<H", r, 10), r[12], *struct.unpack_from("<H", r, 13), r[15], \
            *struct.unpack_from("<H", r, 16)
        if not (0x8000 <= ai0 < 0x8100 and 0x8100 <= aq0 < 0x8200 and x < 0x600 and 0x600 <= y < 0xC00):
            return None
        out.append((r[0], di, x, do, y - 0x600, ai, ai0 - 0x8000, aq, aq0 - 0x8100))
    return out


def _list_at(s1: bytes):
    """Offset of the module count in S1 (the header before it is 46–60 bytes long); None if the list is not there."""
    return next((p for p in range(20, min(len(s1), 120)) if _records(s1, p)), None)


def modules(s1: bytes) -> list:
    """[{code, name, description, di, first_x, do, first_y, ai, first_ai, aq, first_aq}] — CPU first; [] if the
    module list is not where it is expected."""
    for p in range(20, min(len(s1), 120)):
        recs = _records(s1, p)
        if recs:
            return [{"code": c, "name": MODULES[c][0], "description": MODULES[c][5], "di": di, "first_x": x,
                     "do": do, "first_y": y, "ai": ai, "first_ai": a0, "aq": aq, "first_aq": q0}
                    for (c, di, x, do, y, ai, a0, aq, q0) in recs]
    return []


KINDS = {1: "cpu", 2: "digital", 3: "analog", 4: "temperature", 5: "special", 6: "communication"}
_BY_NAME = {}
for _code, _m in MODULES.items():
    _BY_NAME.setdefault(_m[0].upper(), _code)
    if "/" in _m[0]:                                   # «B20M0R/T» is sold as B20M0R and B20M0T
        head, tail = _m[0].upper().split("/", 1)
        _BY_NAME.setdefault(head, _code)
        _BY_NAME.setdefault(head[:-len(tail)] + tail, _code)
_NAMES = sorted(_BY_NAME, key=len, reverse=True)
_MODEL_RE = re.compile(
    r"(?:(?<![\w/])(\d{1,2})\s*(?:[×xхX*]|шт\.?\s*[×xх]?)\s*)?(?<![\w])(" + "|".join(map(re.escape, _NAMES)) +
    r")(?:/P)?(?![\w])(?:\s*(?:[×xхX*]\s*(\d{1,2})|[-–—]?\s*(\d{1,2})\s*шт))?", re.IGNORECASE)


# Cyrillic letters that look like Latin ones: «Т60S0Т» typed in a Russian document is T60S0T
_LOOKALIKES = str.maketrans("АВСЕНКМОРТХаеорсх", "ABCEHKMOPTXaeopcx")


def find_models(text: str) -> list:
    """Haiwell models named in a text, in order: [{name, code, kind, count, di, do, ai, ao, description}].
    Recognises «T60S0T», «2×H64XDT», «H64XDT x2», «H64XDT - 2 шт»; a name that is not a Haiwell module is not found."""
    out = []
    for m in _MODEL_RE.finditer((text or "").translate(_LOOKALIKES)):
        code = _BY_NAME[m.group(2).upper()]
        name, di, do, ai, ao, desc, kind, _hsc, _pls = MODULES[code]
        count = int(m.group(1) or m.group(3) or m.group(4) or 1)
        out.append({"name": name, "code": code, "kind": KINDS.get(kind, str(kind)), "count": count, "di": di,
                    "do": do, "ai": ai, "ao": ao, "description": desc})
    return out


def plan(models: list) -> list:
    """The address map Happy gives a controller and its expansions, in the order they are plugged in: every module
    starts its X and its Y at the next multiple of 8 after the previous one (T60S0T: X0..X35, then H40DI from X40),
    AI and AQ follow on. models: find_models() output (count expanded). Checked on ЕФБШ-600.01 and ЕФБШ-648.03."""
    out, x, y, ai, aq = [], 0, 0, 0, 0
    for m in models:
        for _ in range(int(m.get("count", 1))):
            code = m["code"]
            name, di, do, nai, nao, desc, kind, _h, _p = MODULES[code]
            out.append({"code": code, "name": name, "kind": KINDS.get(kind, str(kind)), "di": di, "first_x": x,
                        "do": do, "first_y": y, "ai": nai, "first_ai": ai, "aq": nao, "first_aq": aq,
                        "description": desc})
            x = (x + di + 7) // 8 * 8 if di else x
            y = (y + do + 7) // 8 * 8 if do else y
            ai += nai
            aq += nao
    return out


CPU_S1 = pathlib.Path(__file__).with_name("templates") / "cpu_s1.json"
_cpu_s1 = None


def cpu_s1(name: str):
    """S1 that Haiwell Happy V2.2.13 itself writes for a new project on this CPU (File → New project, saved as is) —
    templates/cpu_s1.json, made on the stand by tools/re/haiwell_gold.py. None if the CPU is not there."""
    global _cpu_s1
    if _cpu_s1 is None:
        _cpu_s1 = json.loads(CPU_S1.read_text(encoding="utf-8")) if CPU_S1.is_file() else {}
    raw = _cpu_s1.get(name)
    return bytes.fromhex(raw) if raw else None


# A CPU with no project of its own from the stand, written with the S1 of a captured CPU that Modlue_EN.lst
# describes the same way in every field but the name. The eight captured pairs alike in this way (H…T and N…T)
# have the same S1 but for the code byte (tests/test_hub_seed_haiwell_catalog.py), so only the code byte is
# changed. An inference: not opened in Haiwell Happy. A CPU whose row differs in anything else (AB: CAN, AL: LoRa)
# has no twin: no captured CPU shows what Happy writes for that port.
CPU_TWINS = {"AN16S0T": "AH16S0T"}


def cpu_twin(name: str):
    """The captured CPU whose S1 stands in for this one, or None: Happy's own S1 is there, or there is neither."""
    return None if cpu_s1(name) is not None else CPU_TWINS.get(name)


def cpu_base(name: str):
    """S1 to build a project on this CPU from: Happy's own, else its twin's (build_s1 puts the CPU code in). None if
    there is neither — the CPU cannot be written."""
    own = cpu_s1(name)
    return own if own is not None else cpu_s1(CPU_TWINS.get(name, ""))


# Settings block of a module that has analog channels — as Happy writes it for a newly plugged module (seen in
# projects; the e8 03 / 34 21 words are the channel defaults). A module of another kind with no entry here cannot
# be written: its settings are not known.
ANALOG_BLOCKS = {
    "S04AI024N": "23 04 00 00" + " 00 05 e8 03 00 00 00 00" * 4,
    "S04RC024N": "23 04 00 00" + " 10 05 34 21 30 f8 00 00" * 4,
    "S04XA024N": "23 0c 00 00 00 05 e8 03 00 00 00 00 00 05 e8 03 00 00 00 00 10 00 e8 03 00 00 00 00 00 00 e8 03"
                 " 00 00 00 00",
}


def _module_block(m: dict):
    """Settings block of an expansion module in the tail of S1: u8 length - 1, then the settings. Digital modules:
    00 with no outputs, else 02 and ceil(DO / 8) + 2 zero bytes (A16XDT, H40XDT, H64XDT, H36DOT). None if the
    settings of the module are not known."""
    if m["kind"] == "digital":
        if not m["do"]:
            return b"\x00"
        n = (m["do"] + 7) // 8
        return bytes([n + 3, 2]) + bytes(n + 2)
    raw = ANALOG_BLOCKS.get(m["name"])
    return bytes.fromhex(raw) if raw else None


class HardwareError(ValueError):
    """The controller or one of its modules cannot be written to S1: the bytes Happy writes for it are not known."""


_KIND_SAID = {"digital": "дискретный", "analog": "аналоговый", "temperature": "температурный",
              "special": "специальный", "communication": "связи"}


def _why_not_cpu(m: dict):
    """Why a project on this CPU cannot be written, or None if it can."""
    name = m["name"]
    if cpu_base(name) is None:
        return (f"процессор {name}: нет его секции конфигурации — её пишет сама Haiwell Happy для нового "
                f"проекта, а проекта на {name} нет (нужен пустой проект, сохранённый в Happy на этом процессоре)")
    return None


def _why_not_module(m: dict):
    """Why this expansion of the plan cannot be written, or None if it can."""
    name = m["name"]
    if m["kind"] == "cpu":
        return f"процессор {name} стоит не первым: в конфигурации процессор один, за ним модули"
    if _module_block(m) is None:
        return (f"модуль {name} ({_KIND_SAID.get(m['kind'], m['kind'])}): неизвестен его блок настроек — нужен "
                f"проект Happy, в котором этот модуль стоит; без него модуль убирают из состава контроллера и "
                f"добавляют в Happy вручную")
    return None


def unsupported(modules: list, base: bytes | None = None) -> list:
    """Why this hardware (plan() output, CPU first) cannot be written to a .gpc: a line per model, [] if it can.
    base: S1 the caller supplies for the CPU, which then needs none of its own."""
    if not modules:
        return []
    said = [None if base is not None else _why_not_cpu(modules[0])] + [_why_not_module(m) for m in modules[1:]]
    return list(dict.fromkeys(s for s in said if s))


def require_writable(modules: list, base: bytes | None = None) -> None:
    """One error naming every model of the plan that cannot be written, instead of a project on another CPU."""
    why = unsupported(modules, base)
    if not why:
        return
    known = (". Блоки настроек известны у дискретных модулей и у " + ", ".join(sorted(ANALOG_BLOCKS))
             if any(m["kind"] != "cpu" and _module_block(m) is None for m in modules[1:]) else "")
    raise HardwareError("контроллер нельзя записать в проект .gpc — проект не собран. " + "; ".join(why) + known)


def _record(code: int, mark: int, ptr: int, flt: int, m: dict) -> bytes:
    return struct.pack("<BBBHBBHBHBHBH", code, mark, 0, ptr, flt, m["di"], m["first_x"], m["do"],
                       0x600 + m["first_y"], m["ai"], 0x8000 + m["first_ai"], m["aq"], 0x8100 + m["first_aq"])


def build_s1(modules: list, base: bytes | None = None):
    """S1 for the controller of the object and its expansions (plan() output, CPU first), or None to keep the
    template's when no controller is named. base: S1 to take the settings header, the CPU record and the CPU
    settings from — by default the one Happy writes for a new project on this CPU (cpu_base). Every record points
    (u16, absolute) at its settings block in the tail; the blocks follow one another; the CPU block holds one more
    absolute pointer at its byte 2. A CPU or a module with no known bytes is a HardwareError, never another CPU."""
    if not modules or modules[0]["kind"] != "cpu":
        return None
    require_writable(modules, base)
    if base is None:
        base = cpu_base(modules[0]["name"])
    p = _list_at(base)
    if p is None:
        raise ValueError("в шаблоне конфигурации не найден список модулей")
    head, cpu_rec = base[:p], bytes([modules[0]["code"]]) + base[p + 2:p + 1 + RECORD]
    old = struct.unpack_from("<H", cpu_rec, 3)[0]
    cpu_blk = bytearray(base[old:old + base[old] + 1])
    blocks = [_module_block(m) for m in modules[1:]]
    at = p + 1 + RECORD * len(modules)
    inner = struct.unpack_from("<H", cpu_blk, 2)[0]
    if inner:   # 0 where the CPU block has nothing to point at (C, AC, A8: bit 0x10 of its byte 1 is clear)
        struct.pack_into("<H", cpu_blk, 2, inner - old + at)
    recs = [cpu_rec[:3] + struct.pack("<H", at) + cpu_rec[5:]]
    at += len(cpu_blk)
    for m, blk in zip(modules[1:], blocks):
        recs.append(_record(m["code"], cpu_rec[1], at, 3 if m["di"] else 0, m))
        at += len(blk)
    return head + bytes([len(modules)]) + b"".join(recs) + bytes(cpu_blk) + b"".join(blocks)
