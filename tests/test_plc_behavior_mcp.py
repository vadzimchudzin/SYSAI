"""Review source-bound behavior from a ruled PDF in fresh MCP processes."""
import pytest

from test_plc_intake_mcp import call
from test_plc_ownership_mcp import _drawing, _ok


def test_behavior_review_keeps_unit_snapshot_and_source_identity(tmp_path):
    pytest.importorskip('pypdfium2')
    project = tmp_path / 'behavior'
    source = _drawing(project, caption='Bucket elevator local stop')

    def plc(name, **args):
        return call('plc-kit', 'plc_intake_' + name, project_dir=str(project), **args)

    def respond(state, question, answer, unit=None):
        return plc('clarify', unit=unit or question['unit'], snapshot=state['snapshot'],
                   answers={'question': question['key'], 'answer': answer})

    assert not call('drawing-kit', 'draw_project', project_dir=str(project)).get('isError')
    before = _ok(plc('start'))
    graph = before['mechanism_ownership']['behaviors']
    first, other = sorted(graph['questions'], key=lambda q: q['unit'])
    assert first['key'].startswith('behavior-contract:') and first['subject'] != other['subject']
    choice = 'noria:ordinary:1'
    assert choice in {row['id'] for row in first['choices']}
    assert respond(before, first, choice, other['unit']).get('isError')
    assert respond(before, first, 'noria:invented:1').get('isError')
    assert respond(before, first, 1).get('isError')
    assert _ok(plc('read')) == before

    saved = _ok(respond(before, first, choice))
    assert _ok(plc('read')) == saved
    assert respond(before, first, choice).get('isError')
    after_graph = saved['mechanism_ownership']['behaviors']
    selection, = [row for row in after_graph['rows'] if row['unit'] == first['unit']]
    assert selection['selection']['choice'] == choice and not selection['generation_allowed']
    assert other in after_graph['questions']
    withdrawn = _ok(respond(saved, first, None))
    assert first in withdrawn['mechanism_ownership']['behaviors']['questions']
    source.write_bytes(source.read_bytes() + b'\n% updated diagram\n')
    assert _ok(plc('read'))['status'] == 'stale'
    assert respond(withdrawn, first, choice).get('isError')
