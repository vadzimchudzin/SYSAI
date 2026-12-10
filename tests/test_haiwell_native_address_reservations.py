"""Address ownership and configured channel coverage, not physical wiring tests."""
import importlib.util
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parents[1] / 'hub/seed/haiwell-happy'


def load(filename):
    spec = importlib.util.spec_from_file_location(f'haiwell_addr_test_{filename}', KIT / f'{filename}.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


native = load('gpcprog')
addr = load('gpcaddress')
hw = native.gpchw


def test_native_address_fields_do_not_establish_runtime_independence():
    assert native.encode_address('X12') == 12  # decimal, not octal
    assert native.encode_address('M0') == 0x0C00
    assert native.encode_address('V0') == 0x8200
    assert native.encode_address('T0') == 0x3C00
    assert native.encode_address('TV0') == 0xBC00
    # Unlike T/TV, these even share the same operand code in the native table.
    assert native.encode_address('SV13120') == native.encode_address('LV0') == 0xF740
    reservations = addr.AddressReservations(native)
    for unsupported in ('T0', 'TV0', 'SV13120', 'LV0', 'V0.0'):
        with pytest.raises(addr.AddressError, match='canonical reviewed'):
            reservations.claim('outside subset', unsupported, areas={'T', 'TV', 'LV', 'SV', 'V'})


def test_logical_ports_and_scratch_detect_cross_role_collision():
    reservations = addr.AddressReservations(native)
    assert reservations.claim('logical stop', 'M0', areas='XM') == ('M0', (0x0C00,), None)
    assert reservations.claim('logical mode', 'V0', areas='V') == ('V0', (0x8200,), None)
    with pytest.raises(addr.AddressError, match='M0 already reserved by logical stop'):
        reservations.claim('scratch', 'M0', areas='M')
    with pytest.raises(addr.AddressError, match='V0 already reserved by logical mode'):
        reservations.claim('logical restart', 'V0', areas='V')
    for spelling in ('m0', 'M00', ' M0', 'M０', 'M0.0'):
        with pytest.raises(addr.AddressError, match='canonical reviewed'):
            reservations.claim('scratch', spelling, areas='M')
    with pytest.raises(addr.AddressError, match='not a configured physical channel'):
        reservations.claim('physical input without S1', 'X0', areas='X')


def test_double_word_overlap_is_detected_on_either_half_and_failed_claim_is_atomic():
    reservations = addr.AddressReservations(native)
    assert reservations.claim('counter word', 'V4', areas='V').cells == (0x8204,)
    with pytest.raises(addr.AddressError, match='V4 already reserved by counter word'):
        reservations.claim('double counter', 'V3', areas='V', width=2)
    assert reservations.claim('atomicity check', 'V3', areas='V').cells == (0x8203,)
    assert reservations.claim('double counter', 'V5', areas='V', width=2).cells == (0x8205, 0x8206)
    with pytest.raises(addr.AddressError, match='V6 already reserved by double counter'):
        reservations.claim('overlapping word', 'V6', areas='V')
    with pytest.raises(addr.AddressError, match='exceeds V14847'):
        reservations.claim('would enter TV', 'V14847', areas='V', width=2)
    assert reservations.claim('last native V word', 'V14847', areas='V').cells == (0xBBFF,)
    with pytest.raises(addr.AddressError, match='width'):
        reservations.claim('not a word', 'M1', areas='M', width=2)


def coverage(s1, area):
    reservations = addr.AddressReservations(native, s1)
    points = {}
    for n in range(native.BIT_AREAS[area][1]):
        try:
            claim = reservations.claim(f'point {area}{n}', f'{area}{n}', areas=area)
        except addr.AddressError as exc:
            assert 'not a configured physical channel' in str(exc)
        else:
            points[n] = claim.module_slot
    return points


def test_captured_ac10s0r_cpu_points_are_narrower_than_encoded_x_y_areas():
    s1 = hw.cpu_s1('AC10S0R')
    assert s1
    assert coverage(s1, 'X') == dict.fromkeys(range(6), 0)
    assert coverage(s1, 'Y') == dict.fromkeys(range(4), 0)
    assert native.encode_address('X6') == 6 and native.encode_address('Y4') == 0x0604


@pytest.mark.parametrize(('models', 'x', 'y'), [
    ('AC10S0R H64XDT', [(0, 6, 0), (8, 40, 1)], [(0, 4, 0), (8, 40, 1)]),
    ('T60S0T H40DI H64XDT', [(0, 36, 0), (40, 80, 1), (80, 112, 2)], [(0, 24, 0), (24, 56, 2)]),
])
def test_decoded_s1_cpu_and_expansions_leave_alignment_holes_and_zero_output_slots(models, x, y):
    s1 = hw.build_s1(hw.plan(hw.find_models(models)))
    for area, spans in [('X', x), ('Y', y)]:
        assert coverage(s1, area) == {channel: slot for start, end, slot in spans for channel in range(start, end)}


@pytest.mark.parametrize(('first_x', 'message'), [(5, 'overlapping physical point X5'),
                                                   (1535, 'X range exceeds')])
def test_malformed_physical_coverage_fails_closed(first_x, message):
    rows = hw.plan(hw.find_models('AC10S0R H64XDT'))
    rows[1]['first_x'] = first_x
    with pytest.raises(addr.AddressError, match=message):
        addr.AddressReservations(native, hw.build_s1(rows))


def test_unreadable_s1_does_not_fall_back_to_template_points():
    with pytest.raises(addr.AddressError, match='does not contain a decoded CPU-first channel map'):
        addr.AddressReservations(native, bytes(120))


def test_configured_point_reservation_checks_role_and_duplicate_ownership():
    reservations = addr.AddressReservations(native, hw.cpu_s1('AC10S0R'))
    with pytest.raises(addr.AddressError, match='canonical reviewed'):
        reservations.claim('output', 'X0', areas='YM')
    assert reservations.claim('input 1', 'X0', areas='XM') == ('X0', (0,), 0)
    with pytest.raises(addr.AddressError, match='X0 already reserved by input 1'):
        reservations.claim('input 2', 'X0', areas='XM')
    assert reservations.claim('output 1', 'Y0', areas='YM') == ('Y0', (0x0600,), 0)
