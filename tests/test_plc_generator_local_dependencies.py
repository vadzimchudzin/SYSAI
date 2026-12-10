"""A local generator must not interpret transport or arbitrary links as contacts."""
from test_plc_mechanism_binding import binding, instance, plan


def edge(source, target, kind, relationship):
    return dict(source=source, target=target, kind=kind, relationship=relationship, requirement='next')


def test_running_prerequisites_use_stop_direction_and_deduplicate():
    p = plan()
    p['instances'] = [instance('A'), instance('B'), instance('C')]
    p['dependencies'] = [edge('A', 'B', 'route', 'feeds'), edge('B', 'a', 'interlock', 'stops'),
                         edge('A', 'C', 'interlock', 'requires_running')]
    assert binding.local_dependency_issues(p, 'plc1') == []
    p['dependencies'].append(edge('A', 'B', 'interlock', 'stops'))
    assert [i['code'] for i in binding.local_dependency_issues(p, 'PLC1')] == ['local_running_cycle']


def test_directed_transport_is_not_a_local_dependency_in_either_slice():
    p = plan()
    p['instances'] = [instance('A'), instance('B', controller='PLC2'), instance('C')]
    p['dependencies'] = [dict(edge('A', 'B', 'route', 'feeds'), link='remote'),
                         edge('A', 'C', 'interlock', 'status_feedback')]
    assert [i['code'] for i in binding.local_dependency_issues(p, 'PLC1')] == [
        'nonlocal_dependency', 'unsupported_local_dependency']
    assert [i['code'] for i in binding.local_dependency_issues(p, 'PLC2')] == ['nonlocal_dependency']
