"""Offline address ownership for the reviewed Haiwell LD subset (X/Y/M/V).

The native operand encoding is not a hardware map or a CPU memory capacity
specification. Physical X/Y membership comes from decoded S1 module rows.
M/V are logical allocations and do not imply a connection or retention.
"""
from typing import NamedTuple
import re


class AddressError(ValueError):
    """A reviewed allocation cannot be represented or safely reserved."""


class AddressClaim(NamedTuple):
    address: str
    cells: tuple[int, ...]
    # Zero-based index into the decoded S1 rows; None is a logical address.
    module_slot: int | None


class AddressReservations:
    """One ownership namespace per controller, shared by ports and scratch.

    ``native`` is gpcprog; ``s1`` is the actual hardware section to emit.
    Do not omit S1 if claiming physical points. With no hardware section, only
    logical M/V claims are available. This does not verify wiring or polarity.
    """

    def __init__(self, native, s1=None):
        self._native = native
        self._owners = {}
        self._points = {}
        if s1 is None:
            return
        hw = native.gpchw
        rows = hw.modules(s1)
        if not rows or hw.MODULES[rows[0]['code']][6] != 1:
            raise AddressError('Haiwell S1 does not contain a decoded CPU-first channel map')
        for slot, row in enumerate(rows):
            if slot and hw.MODULES[row['code']][6] == 1:
                raise AddressError(f'Haiwell S1 contains an extra CPU at module slot {slot}')
            for area, first, count in (('X', 'first_x', 'di'), ('Y', 'first_y', 'do')):
                start, size = row[first], row[count]
                base, limit = native.BIT_AREAS[area]
                if not 0 <= start <= start + size <= limit:
                    raise AddressError(f'Haiwell S1 slot {slot}: {area} range exceeds the native address area')
                for cell in range(base + start, base + start + size):
                    if cell in self._points:
                        raise AddressError(f'Haiwell S1 slot {slot}: overlapping physical point {area}{cell - base}')
                    self._points[cell] = slot

    def claim(self, label, address, *, areas, width=1):
        """Reserve one bit/word cell, or two consecutive V cells for a double word.

        ``areas`` is an iterable of permitted area names, e.g. 'XM' for BOOL
        inputs, 'YM' for BOOL outputs, 'M' for scratch and 'V' for USINT words.
        T/TV and other areas are deliberately unsupported rather than assumed
        to be independent merely because their operand codes differ.
        """
        match = re.fullmatch(r'([XYMV])(0|[1-9][0-9]{0,4})', address) if isinstance(address, str) else None
        if not match or match[1] not in areas:
            raise AddressError(f'{label}: expected a canonical reviewed Haiwell address in {areas}')
        area, index = match[1], int(match[2])
        if type(width) is not int or width not in (1, 2) or (width == 2 and area != 'V'):
            raise AddressError(f'{label}: width must be one cell, or two cells for V')
        table = self._native.WORD_AREAS if area == 'V' else self._native.BIT_AREAS
        base, size = table[area]
        if index + width > size:
            raise AddressError(f'{label}: {address} footprint exceeds {area}{size - 1}')
        cells = tuple(range(base + index, base + index + width))
        module_slot = self._points.get(cells[0]) if area in 'XY' else None
        if area in 'XY' and module_slot is None:
            raise AddressError(f'{label}: {address} is not a configured physical channel')
        for cell in cells:
            if cell in self._owners:
                raise AddressError(f'{label}: overlapping Haiwell allocation {self._native.decode_address(cell)} '
                                   f'already reserved by {self._owners[cell]}')
        for cell in cells:
            self._owners[cell] = label
        return AddressClaim(address, cells, module_slot)
