"""A local generator must not interpret transport or arbitrary links as contacts."""
from test_plc_mechanism_binding import binding, instance, plan, typed_fixture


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


def test_opt_in_generation_review_rejects_links_that_structural_review_can_describe():
    p = plan()
    p['instances'] = [instance('A'), instance('B', controller='PLC2')]
    p['links'] = [dict(id='remote', source='PLC1', target='PLC2', reference='drawing-1')]
    p['dependencies'] = [dict(edge('A', 'B', 'route', 'feeds'), link='remote')]
    api = typed_fixture()
    ordinary = binding.review(p, api=api)
    local = binding.review(p, api=api, generation_controller='PLC1')
    assert 'nonlocal_dependency' not in {i['code'] for i in ordinary['issues']}
    assert 'nonlocal_dependency' in {i['code'] for i in local['issues']}
    assert local['generation_allowed'] is False
