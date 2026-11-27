"""Haiwell Happy hardware section (S1): the controller and its expansion modules.

S1 = settings header, u8 module count, then 18 bytes per module (CPU first):
    u8 module code (Modlue_EN.lst of HaiwellHappy V2.2.13), 01 00, u8 id, 00, u8 kind (03 digital, 00 analog),
    u8 DI count, u16 first X address, u8 DO count, u16 first Y address, u8 AI count, u16 first AI address,
    u8 AQ count, u16 first AQ address
then per-channel settings of analog modules (not decoded). Checked on 434 project files: 415 read, the rest are
projects whose header is laid out differently (see docs/opo/HAIWELL_GPC_FORMAT.md, section "Hardware").
"""
from __future__ import annotations

import struct

# code: (name, DI, DO, AI, AO, description) — Modlue_EN.lst
MODULES = {
    1: ('C10S2R', 6, 4, 0, 0, 'CPU module 6*DI 4*DO relay AC220V power supply 2 communication port'),
    2: ('C10S2T', 6, 4, 0, 0, 'CPU module 6*DI 4*DO transistor AC220V power supply 2 communication port'),
    3: ('C16S2R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay AC220V power supply 2 communication port'),
    4: ('C16S2T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor AC220V power supply 2 communication port'),
    5: ('C24S2R', 16, 8, 0, 0, 'CPU module 16*DI 8*DO relay AC220V power supply 2 communication port'),
    6: ('C24S2T', 16, 8, 0, 0, 'CPU module 16*DI 8*DO transistor AC220V power supply 2 communication port'),
    7: ('H16S2R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port'),
    8: ('H16S2T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor AC220V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output 2 communication port'),
    9: ('H24S2R', 12, 12, 0, 0, 'CPU module 12*DI 12*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port'),
    10: ('H24S2T', 12, 12, 0, 0, 'CPU module 12*DI 12*DO transistor AC220V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port'),
    11: ('H32S2R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port'),
    12: ('H32S2T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor AC220V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port'),
    13: ('C32S2R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay AC220V power supply 2 communication port'),
    14: ('C32S2T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor AC220V power supply 2 communication port'),
    15: ('C48S2R', 28, 20, 0, 0, 'CPU module 28*DI 20*DO relay AC220V power supply 2 communication port'),
    16: ('C48S2T', 28, 20, 0, 0, 'CPU module 28*DI 20*DO transistor AC220V power supply 2 communication port'),
    17: ('C60S2R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay AC220V power supply 2 communication port'),
    18: ('C60S2T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor AC220V power supply 2 communication port'),
    19: ('C10S0R', 6, 4, 0, 0, 'CPU module 6*DI 4*DO relay DC24V power supply 2 communication port'),
    20: ('C10S0T', 6, 4, 0, 0, 'CPU module 6*DI 4*DO transistor DC24V power supply 2 communication port'),
    21: ('C16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 2 communication port'),
    22: ('C16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 2 communication port'),
    23: ('H40S2R', 20, 20, 0, 0, 'CPU module 20*DI 20*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port'),
    24: ('H40S2T', 20, 20, 0, 0, 'CPU module 20*DI 20*DO transistor AC220V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port'),
    25: ('H60S2R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay AC220V power supply 4 channel 200KHz pulse input 2 communication port'),
    26: ('H60S2T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor AC220V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port'),
    27: ('C24S0R', 16, 8, 0, 0, 'CPU module 16*DI 8*DO relay DC24V power supply 2 communication port'),
    28: ('C24S0T', 16, 8, 0, 0, 'CPU module 16*DI 8*DO transistor DC24V power supply 2 communication port'),
    29: ('C32S0R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay DC24V power supply 2 communication port'),
    30: ('C32S0T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor DC24V power supply 2 communication port'),
    31: ('C48S0R', 28, 20, 0, 0, 'CPU module 28*DI 20*DO relay DC24V power supply 2 communication port'),
    32: ('C48S0T', 28, 20, 0, 0, 'CPU module 28*DI 20*DO transistor DC24V power supply 2 communication port'),
    33: ('C60S0R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay DC24V power supply 2 communication port'),
    34: ('C60S0T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor DC24V power supply 2 communication port'),
    35: ('T16S2R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port'),
    36: ('T16S2T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    37: ('H16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port'),
    38: ('H16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output 2 communication port'),
    39: ('H24S0R', 12, 12, 0, 0, 'CPU module 12*DI 12*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port'),
    40: ('H24S0T', 12, 12, 0, 0, 'CPU module 12*DI 12*DO transistor DC24V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port'),
    41: ('H32S0R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port'),
    42: ('H32S0T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor DC24V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port'),
    43: ('H40S0R', 20, 20, 0, 0, 'CPU module 20*DI 20*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port'),
    44: ('H40S0T', 20, 20, 0, 0, 'CPU module 20*DI 20*DO transistor DC24V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port'),
    45: ('H60S0R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay DC24V power supply 4 channel 200KHz pulse input 2 communication port'),
    46: ('H60S0T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor DC24V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port'),
    47: ('T24S2R', 16, 8, 0, 0, 'CPU module 16*DI 8*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port'),
    48: ('T24S2T', 16, 8, 0, 0, 'CPU module 16*DI 8*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    49: ('T32S2R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port'),
    50: ('T32S2T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    51: ('T48S2R', 28, 20, 0, 0, 'CPU module 28*DI 20*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port'),
    52: ('T48S2T', 28, 20, 0, 0, 'CPU module 28*DI 20*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    53: ('T60S2R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay AC220V power supply 2 channel 200KHz pulse input 2 communication port'),
    54: ('T60S2T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor AC220V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    55: ('N16S2T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor AC220V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output 2 communication port'),
    56: ('N24S2T', 12, 12, 0, 0, 'CPU module 12*DI 12*DO transistor AC220V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port'),
    57: ('N40S2T', 20, 20, 0, 0, 'CPU module 20*DI 20*DO transistor AC220V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port'),
    58: ('N60S2T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor AC220V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port'),
    59: ('N16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output 2 communication port'),
    60: ('N24S0T', 12, 12, 0, 0, 'CPU module 12*DI 12*DO transistor DC24V power supply 6 channel 200KHz pulse input 6 channel 200KHz pulse output 2 communication port'),
    61: ('N40S0T', 20, 20, 0, 0, 'CPU module 20*DI 20*DO transistor DC24V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port'),
    62: ('N60S0T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor DC24V power supply 8 channel 200KHz pulse input 8 channel 200KHz pulse output 2 communication port'),
    63: ('T16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port'),
    64: ('T16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    65: ('T24S0R', 16, 8, 0, 0, 'CPU module 16*DI 8*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port'),
    66: ('T24S0T', 16, 8, 0, 0, 'CPU module 16*DI 8*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    67: ('T32S0R', 16, 16, 0, 0, 'CPU module 16*DI 16*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port'),
    68: ('T32S0T', 16, 16, 0, 0, 'CPU module 16*DI 16*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    69: ('T48S0R', 28, 20, 0, 0, 'CPU module 28*DI 20*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port'),
    70: ('T48S0T', 28, 20, 0, 0, 'CPU module 28*DI 20*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    71: ('T60S0R', 36, 24, 0, 0, 'CPU module 36*DI 24*DO relay DC24V power supply 2 channel 200KHz pulse input 2 communication port'),
    72: ('T60S0T', 36, 24, 0, 0, 'CPU module 36*DI 24*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output 2 communication port'),
    73: ('AT16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 2 channel 200KHz pulse input LAN + RS485'),
    74: ('AT16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output LAN + RS485'),
    75: ('AT12M0R', 4, 4, 2, 2, 'CPU module 4*DI 4*DO relay 2*AI analog input 2*AO analog output DC24V power supply 1 channel 200KHz pulse input LAN + RS485'),
    76: ('AT12M0T', 4, 4, 2, 2, 'CPU module 4*DI 4*DO transistor 2*AI analog input 2*AO analog output DC24V power supply 1 channel 200KHz pulse input 1 channel 200KHz pulse output LAN + RS485'),
    77: ('AB16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 2 channel 200KHz pulse input LAN + CAN'),
    78: ('AB16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 2 channel 200KHz pulse input 2 channel 200KHz pulse output LAN + CAN'),
    79: ('AH16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power supply 4 channel 200KHz pulse input LAN + RS485'),
    80: ('AH16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output LAN + RS485'),
    81: ('H08DI', 8, 0, 0, 0, 'Digital input module 8*DI'),
    82: ('H08DOR', 0, 8, 0, 0, 'Digital output module 8*DO relay'),
    83: ('H08DOT', 0, 8, 0, 0, 'Digital output module 8*DO transistor'),
    84: ('H08XDR', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO relay'),
    85: ('H08XDT', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO transistor'),
    86: ('H16DI', 16, 0, 0, 0, 'Digital input module 16*DI. with RS485 communication port Support for remote connection'),
    87: ('H16DOR', 0, 16, 0, 0, 'Digital output module 16*DO relay. with RS485 communication port Support for remote connection'),
    88: ('H16DOT', 0, 16, 0, 0, 'Digital output module 16*DO transistor. with RS485 communication port Support for remote connection'),
    89: ('H16XDR', 8, 8, 0, 0, 'Digital I/O module 8*DI 8*DO relay. with RS485 communication port Support for remote connection'),
    90: ('H16XDT', 8, 8, 0, 0, 'Digital I/O module 8*DI 8*DO transistor. with RS485 communication port Support for remote connection'),
    91: ('H24DI', 24, 0, 0, 0, 'Digital input module 24*DI. with RS485 communication port Support for remote connection'),
    94: ('H24XDR', 12, 12, 0, 0, 'Digital I/O module 12*DI 12*DO relay. with RS485 communication port Support for remote connection'),
    95: ('H24XDT', 12, 12, 0, 0, 'Digital I/O module 12*DI 12*DO transistor. with RS485 communication port Support for remote connection'),
    96: ('H40DI', 40, 0, 0, 0, 'Digital input module 40*DI. with RS485 communication port Support for remote connection'),
    97: ('H36DOR', 0, 36, 0, 0, 'Digital output module 36*DO relay. with RS485 communication port Support for remote connection'),
    98: ('H36DOT', 0, 36, 0, 0, 'Digital output module 36*DO transistor. with RS485 communication port Support for remote connection'),
    99: ('H40XDR', 20, 20, 0, 0, 'Digital I/O module 20*DI 20*DO relay. with RS485 communication port Support for remote connection'),
    100: ('H40XDT', 20, 20, 0, 0, 'Digital I/O module 20*DI 20*DO transistor. with RS485 communication port Support for remote connection'),
    102: ('H64XDR', 32, 32, 0, 0, 'Digital I/O module 32*DI 32*DO relay. with RS485 communication port Support for remote connection'),
    103: ('H64XDT', 32, 32, 0, 0, 'Digital I/O module 32*DI 32*DO transistor. with RS485 communication port Support for remote connection'),
    104: ('A16DI', 16, 0, 0, 0, 'Digital input module 16*DI'),
    105: ('A16DOR', 0, 16, 0, 0, 'Digital output module 16*DO relay'),
    106: ('A16DOT', 0, 16, 0, 0, 'Digital output module 16*DO transistor'),
    107: ('A16XDR', 8, 8, 0, 0, 'Digital I/O module 8*DI 8*DO relay'),
    108: ('A16XDT', 8, 8, 0, 0, 'Digital I/O module 8*DI 8*DO transistor'),
    109: ('LR08DI', 8, 0, 0, 0, 'Digital input module 8*DI. LoRa wireless communication port Support for remote connection'),
    110: ('LR08DOR', 0, 8, 0, 0, 'Digital output module 8*DO relay. LoRa wireless communication port Support for remote connection'),
    111: ('LR08DOT', 0, 8, 0, 0, 'Digital output module 8*DO transistor. LoRa wireless communication port Support for remote connection'),
    112: ('LR08XDR', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO relay. LoRa wireless communication port Support for remote connection'),
    113: ('LR08XDT', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO transistor. LoRa wireless communication port Support for remote connection'),
    114: ('A08DI', 8, 0, 0, 0, 'Digital input module 8*DI'),
    115: ('A08DOR', 0, 8, 0, 0, 'Digital output module 8*DO relay'),
    116: ('A08DOT', 0, 8, 0, 0, 'Digital output module 8*DO transistor'),
    117: ('A08XDR', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO relay'),
    118: ('A08XDT', 4, 4, 0, 0, 'Digital I/O module 4*DI 4*DO transistor'),
    120: ('AC10S0R', 6, 4, 0, 0, 'CPU module 6*DI 4*DO relay DC24V power LAN + RS485'),
    121: ('AC10S0T', 6, 4, 0, 0, 'CPU module 6*DI 4*DO transistor DC24V power LAN + RS485'),
    122: ('AC16S0R', 8, 8, 0, 0, 'CPU module 8*DI 8*DO relay DC24V power LAN + RS485'),
    123: ('AC16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power LAN + RS485'),
    124: ('AC12M0R', 4, 4, 2, 2, 'CPU module 4*DI 4*DO relay 2*AI analog input 2*AO analog output DC24V power LAN + RS485'),
    125: ('AC12M0T', 4, 4, 2, 2, 'CPU module 4*DI 4*DO transistor 2*AI analog input 2*AO analog output DC24V power LAN + RS485'),
    126: ('AN16S0T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO transistor DC24V power supply 4 channel 200KHz pulse input 4 channel 200KHz pulse output LAN + RS485'),
    127: ('AL16S0R', 8, 8, 0, 0, 'Lora CPU module 8*DI 8*DO relay DC24V power supply LAN + LoRa'),
    128: ('AL16S0T', 8, 8, 0, 0, 'Lora CPU module 8*DI 8*DO transistor DC24V power supply LAN + LoRa'),
    129: ('A8', 8, 0, 0, 0, 'Smartlink CPU module 8*DI DC24V power supply LAN + 485 with wifi optional 4G'),
    130: ('T16M2R', 8, 6, 1, 1, 'CPU module 8*DI 6*DO relay 1*AI analog input 1*AO analog output AC220V power supply 2 communication port'),
    131: ('T16M2T', 8, 6, 1, 1, 'CPU module 8*DI 6*DO transistor 1*AI analog input 1*AO analog output AC220V power supply 2 communication port'),
    132: ('T20M2R', 8, 6, 4, 2, 'CPU module 8*DI 6*DO relay 4*AI analog input 2*AO analog output AC220V power supply 2 communication port'),
    133: ('T20M2T', 8, 6, 4, 2, 'CPU module 8*DI 6*DO transistor 4*AI analog input 2*AO analog output AC220V power supply 2 communication port'),
    134: ('T16M0R', 8, 6, 1, 1, 'CPU module 8*DI 6*DO relay 1*AI analog input 1*AO analog output DC24V power supply 2 communication port'),
    135: ('T16M0T', 8, 6, 1, 1, 'CPU module 8*DI 6*DO transistor 1*AI analog input 1*AO analog output DC24V power supply 2 communication port'),
    136: ('T20M0R', 8, 6, 4, 2, 'CPU module 8*DI 6*DO relay 4*AI analog input 2*AO analog output DC24V power supply 2 communication port'),
    137: ('T20M0T', 8, 6, 4, 2, 'CPU module 8*DI 6*DO transistor 4*AI analog input 2*AO analog output DC24V power supply 2 communication port'),
    151: ('S04AI024N', 0, 0, 4, 0, 'Analog input module 4*AI analog input. with RS485 communication port Support for remote connection'),
    152: ('S04AO024N', 0, 0, 0, 4, 'Analog output module 4*AO analog output. with RS485 communication port Support for remote connection'),
    153: ('S04XA024N', 0, 0, 2, 2, 'Analog I/O module 2*AI analog input 2*AO analog output. with RS485 communication port Support for remote connection'),
    154: ('S08AI024N', 0, 0, 8, 0, 'Analog input module 8*AI analog input. with RS485 communication port Support for remote connection'),
    155: ('S08AO', 0, 0, 0, 8, 'Analog output module 8*AO analog output. with RS485 communication port Support for remote connection'),
    156: ('S08XA024N', 0, 0, 4, 4, 'Analog I/O module 4*AI analog input 4*AO analog output. with RS485 communication port Support for remote connection'),
    157: ('S04TC024N', 0, 0, 4, 0, 'Thermocouple input module 4*AIThermocouple. with RS485 communication port Support for remote connection'),
    158: ('S08TC024N', 0, 0, 8, 0, 'Thermocouple input module 8*AIThermocouple. with RS485 communication port Support for remote connection'),
    159: ('S04RC024N', 0, 0, 4, 0, 'RTD input module 4*AI 2 or 3 line RTD. with RS485 communication port Support for remote connection'),
    160: ('S08RC024N', 0, 0, 8, 0, 'RTD input module 8*AI 2 or 3 lineRTD. with RS485 communication port Support for remote connection'),
    161: ('A04AI', 0, 0, 4, 0, 'Analog input module 4*AI analog input'),
    162: ('A04AO', 0, 0, 0, 4, 'Analog output module 4*AO analog output'),
    163: ('A04XA', 0, 0, 2, 2, 'Analog I/O module 2*AI analog input 2*AO analog output'),
    164: ('A08AI', 0, 0, 8, 0, 'Analog input module 8*AI analog input'),
    165: ('A08AO', 0, 0, 0, 8, 'Analog output module 8*AO analog output'),
    166: ('A08XA', 0, 0, 4, 4, 'Analog I/O module 4*AI analog input 4*AO analog output'),
    167: ('A04TC', 0, 0, 4, 0, 'Thermocouple input module 4*Thermocouple'),
    168: ('A08TC', 0, 0, 8, 0, 'Thermocouple input module 8*Thermocouple'),
    169: ('A04RC', 0, 0, 4, 0, 'RTD input module 4*AI 2 or 3 line RTD'),
    171: ('A04DT', 0, 0, 4, 0, 'Analog input module 4 road DS18xx series temperature sensor or SHTxx series temperature and humidity sensor'),
    172: ('H04DT', 0, 0, 4, 0, 'Analog input module 4 road DS18xx series temperature sensor or SHTxx series temperature and humidity sensor'),
    173: ('H32DT', 0, 0, 0, 0, 'Analog input module 2-channel has 32 DS18xx series temperature sensor. with RS485 communication port Support for remote connection'),
    174: ('LR04AI', 0, 0, 4, 0, 'Analog input module 4*AI analog input. LoRa wireless communication port Support for remote connection'),
    175: ('LR04AO', 0, 0, 0, 4, 'Analog output module 4*AO analog output. LoRa wireless communication port Support for remote connection'),
    176: ('LR04XA', 0, 0, 2, 2, 'Analog I/O module 2*AI analog input 2*AO analog output. LoRa wireless communication port Support for remote connection'),
    177: ('LR04DT', 0, 0, 4, 0, 'Analog input module 4 road DS18xx series temperature sensor or SHTxx series temperature and humidity sensor. LoRa wireless communication port Support for remote connection'),
    178: ('LR04TC', 0, 0, 4, 0, 'Thermocouple input module 4*Thermocouple. LoRa wireless communication port Support for remote connection'),
    179: ('LR04RC', 0, 0, 4, 0, 'RTD input module 4*AI 2 or 3 line RTD. LoRa wireless communication port Support for remote connection'),
    180: ('H02PW', 0, 0, 4, 4, '2 channels programmable power module 4*AI current/voltage 4*AQ current/voltage output. with RS485 communication port Support for remote connection'),
    181: ('H01WG', 0, 0, 0, 0, '1 channel weigh module. with RS485 communication port Support for remote connection'),
    182: ('H02WG', 0, 0, 0, 0, '2 channels weigh module.'),
    183: ('H01DL', 0, 0, 0, 0, '1 channel dali module. with RS485 communication port Support for remote connection'),
    184: ('A01WG', 0, 0, 0, 0, '1 channel weigh module'),
    185: ('A02WG', 0, 0, 0, 0, '2 channels weigh module'),
    190: ('H01GF', 3, 0, 2, 1, ''),
    240: ('A02RS', 0, 0, 0, 0, '2 serial port RS232/RS485 support Modbus/Haiwellbus/free protocol Master/Slave'),
    241: ('H01ZB', 0, 0, 0, 0, 'ZigBee wireless communication, support Modbus/Haiwellbus/free protocol Master/Slave'),
    242: ('S01RS', 0, 0, 0, 0, '1 serial port RS232/RS485 support Modbus/Haiwellbus/free protocol Master/Slave'),
    243: ('A01RS', 0, 0, 0, 0, '1 serial port RS232/RS485 support Modbus/Haiwellbus/free protocol Master/Slave'),
    249: ('KT30M0R', 10, 14, 6, 0, ''),
    250: ('B20M0R/T', 8, 6, 6, 0, 'CPU module 8*DI 6*DO 6*AI analog input DC24V power supply 1 channel 20KHz pulse input 1 channel 10KHz pulse output 2 communication port'),
    251: ('B30M0R/T', 12, 12, 4, 2, 'CPU module 12*DI 12*DO 4*AI 2*AO DC24V power supply 1 channel 20KHz pulse input 1 channel 10KHz pulse output 2 communication port'),
    252: ('D16S0R/T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO DC24V power supply 1 channel 20KHz pulse input 1 channel 10KHz pulse output 2 communication port with LED display'),
    253: ('B38M0R/T', 16, 16, 4, 2, 'CPU module 16*DI 16*DO 4*AI 2*AO DC24V power supply 1 channel 20KHz pulse input 1 channel 10KHz pulse output 2 communication port'),
    254: ('B16S0R/T', 8, 8, 0, 0, 'CPU module 8*DI 8*DO DC24V power supply 2 communication port'),
}

RECORD = 18


def _records(s1: bytes, p: int):
    n = s1[p]
    if not 1 <= n <= 40 or p + 1 + RECORD * n > len(s1):
        return None
    out = []
    for k in range(n):
        r = s1[p + 1 + RECORD * k:p + 1 + RECORD * (k + 1)]
        if r[1:3] != b"\x01\x00" or r[0] not in MODULES:
            return None
        di, x, do, y, ai, ai0, aq, aq0 = r[6], *struct.unpack_from("<H", r, 7), r[9], \
            *struct.unpack_from("<H", r, 10), r[12], *struct.unpack_from("<H", r, 13), r[15], \
            *struct.unpack_from("<H", r, 16)
        if not (0x8000 <= ai0 < 0x8100 and 0x8100 <= aq0 < 0x8200 and x < 0x600 and 0x600 <= y < 0xC00):
            return None
        out.append((r[0], di, x, do, y - 0x600, ai, ai0 - 0x8000, aq, aq0 - 0x8100))
    return out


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
