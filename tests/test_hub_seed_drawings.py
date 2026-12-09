"""hub/seed/drawing-kit — schemes in PDF are read without a model: words with their places, designators, mechanisms,
the channels of the controller. The PDF of the tests is written here by hand, letter by letter, the way a CAD draws a
text; it holds no customer data. On real schemes of three objects (kept outside the repository) the same code was
checked by hand: see docs/opo/plan-2026-11/STATUS.md, П5."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("pypdfium2")
SEED = Path(__file__).resolve().parent.parent / "hub" / "seed" / "drawing-kit"
sys.path.append(str(SEED))
import drawkit  # noqa: E402

from app.net import hub  # noqa: E402

TOOLS = ["draw_project", "draw_sheets", "draw_devices", "draw_channels", "draw_find", "draw_text", "draw_table"]


# the advance of a Helvetica glyph, 1/1000 of the size: letters of a word stand as a CAD puts them
_WIDTH = {"-": 333, " ": 278, ".": 278, "(": 333, ")": 333, "I": 278, "F": 611, "T": 611, "L": 556, "M": 833, "Q": 778, "O": 778,
          "W": 944, "i": 222, "l": 222, "r": 333, "t": 278, "f": 278, "w": 722, "m": 833, "s": 500, "c": 500, "v": 500, "k": 500}


def _pdf(pages, size=(1191, 842), strokes=None, cad=True) -> bytes:
    """A PDF whose every character is placed on its own, as a CAD exports text: pages — [[(x, y_from_top, text)]]."""
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", None, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for index, words in enumerate(pages):
        ops = [f"{x0} {size[1]-y0} m {x1} {size[1]-y1} l S"
               for x0, y0, x1, y1 in (strokes or {}).get(index, [])]
        ops.append("BT /F1 8 Tf")
        for x, y, text in words:
            if not cad:
                esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                ops.append(f"1 0 0 1 {x:.2f} {size[1] - y:.1f} Tm ({esc}) Tj")
                continue
            cx = x
            for ch in text:
                if ch != " ":
                    esc = ch.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
                    ops.append(f"1 0 0 1 {cx:.2f} {size[1] - y:.1f} Tm ({esc}) Tj")
                cx += _WIDTH.get(ch, 556 if ch.isdigit() or ch.islower() else 700) * 8 / 1000
        ops.append("ET")
        stream = "\n".join(ops)
        objs.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        objs.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {size[0]} {size[1]}] /Contents {len(objs)} 0 R "
                    "/Resources << /Font << /F1 3 0 R >> >> >>")
        kids.append(f"{len(objs)} 0 R")
    objs[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out, offsets = b"%PDF-1.4\n", []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{o:010d} 00000 n \n".encode() for o in offsets)
    return out + f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()


@pytest.fixture
def scheme(tmp_path):
    power = [(180, 300, "10QF1"), (180, 420, "10KM1"), (180, 560, "10M1"), (300, 300, "11QF1"), (300, 420, "11KM1"),
             (300, 560, "11M1"), (900, 800, "Noria 10 power")]
    inputs = [(600, 80, "TM3DI32K (A1.1)"), (640, 300, "10SR1"), (700, 300, "10SQ1"), (760, 300, "10SQ2"), (820, 300, "1X17"),
              (640, 440, "I14"), (700, 440, "I15"), (760, 440, "I16"), (820, 440, "I17"), (640, 200, "speed"), (700, 200, "belt low"),
              (300, 520, "TM3DQ32TK"), (300, 600, "Q3"), (300, 700, "10K1"), (100, 500, "1K8")]
    file = tmp_path / "materials" / "E3.pdf"
    file.parent.mkdir()
    file.write_bytes(_pdf([power, inputs, []]))
    return file


def test_the_tool_passes_the_hub_check():
    files = {str(p.relative_to(SEED)).replace(os.sep, "/"): p.read_bytes() for p in SEED.rglob("*")
             if p.is_file() and "__pycache__" not in p.parts}
    meta, report = hub.check(files)
    assert report["errors"] == [] and meta["name"] == "drawing-kit" and meta["kind"] == "mcp"
    assert [t.strip() for t in meta["tools"].split(",")] == TOOLS
    assert "pypdfium2" in files["requirements.txt"].decode()
    assert not any(w in p.read_text(encoding="utf-8") for p in SEED.glob("*.py") for w in ("import socket", "urllib", "requests", "subprocess"))


def test_cyrillic_a_cad_wrote_as_bytes_is_put_back():
    broken = "".join(chr(int.from_bytes(ch.encode("utf-8"), "big")) for ch in "Нория") + " НС-А.10.08 10KM1"
    assert drawkit.fix_text(broken) == "Нория НС-А.10.08 10KM1"
    assert drawkit.fix_text("\u84961") == "№1"
    assert drawkit.fix_text("Нория 10KM1 한글") == "Нория 10KM1 한글"   # what is not such a pair stays
    assert drawkit.designator("10КМ1")[:3] == ("10", "KM", "1") and drawkit.designator("10km1")[3] == "контактор"   # Cyrillic «КМ»
    assert drawkit.designator("QF2")[:3] == ("", "QF", "2") and drawkit.designator("L11") is None and drawkit.designator("2.5") is None


def test_sheets_devices_mechanisms_and_channels_of_a_scheme(scheme, tmp_path):
    cache = tmp_path / "cache"
    doc = drawkit.load(str(scheme), str(cache))
    assert len(list(cache.iterdir())) == 1 and drawkit.load(str(scheme), str(cache))["pages"] == doc["pages"]   # read once
    words = {w["t"] for w in doc["pages"][0]["words"]}
    assert {"10QF1", "10KM1", "10M1", "Noria", "power"} <= words          # letters placed one by one are words again
    s = drawkit.sheets(doc)
    assert s["pages"] == 3 and s["scans"] == 1 and s["sheets"][2]["scan"]  # a sheet without words is said to be one
    assert s["sheets"][0]["kinds"] == {"QF": 2, "KM": 2, "M": 2} and s["sheets"][0]["mechanisms"] == ["10", "11"]
    assert s["sheets"][1]["modules"] == ["TM3DI32K", "TM3DQ32TK"] and s["sheets"][1]["channels"] == 5
    assert [d["name"] for d in drawkit.devices(doc, kind="km")] == ["10KM1", "11KM1"]
    assert sorted(d["name"] for d in drawkit.devices(doc, mechanism="10")) == ["10K1", "10KM1", "10M1", "10QF1", "10SQ1", "10SQ2", "10SR1"]
    mech = {m["mechanism"]: m for m in drawkit.mechanisms(doc)}
    assert mech["10"]["drive"] and mech["11"]["drive"] and mech["10"]["sheets"] == [1, 2]
    assert not mech["1"]["drive"] and "1X17" not in mech["1"]["devices"]    # a terminal is not a device of a mechanism
    chan = {c["channel"]: c for c in drawkit.channel_map(doc["pages"][1])}
    assert chan["I14"]["device"] == "10SR1" and chan["I15"]["device"] == "10SQ1" and chan["I16"]["device"] == "10SQ2"
    assert "device" not in chan["I17"]                                       # a terminal above it is not what the input reads
    assert chan["Q3"]["device"] == "10K1" and chan["Q3"]["dir"] == "out" and chan["I14"]["module"] == "TM3DI32K" and chan["Q3"]["module"] == "TM3DQ32TK"
    hit = drawkit.find(doc, "10sq2")
    assert [(h["page"], h["zone"]) for h in hit] == [(2, 6)] and "10SQ1" in hit[0]["near"]
    assert drawkit.text(doc, 2, 5)["lines"] and all("TM3DQ32TK" not in line for line in drawkit.text(doc, 2, 5)["lines"])
    assert drawkit.text(doc, 1, limit=12)["truncated"]
    with pytest.raises(drawkit.DrawError, match="листа 9 нет"):
        drawkit.text(doc, 9)
    with pytest.raises(drawkit.DrawError, match="нужен PDF"):
        drawkit.load(str(Path(__file__)))


def test_the_server_answers_in_pages(scheme, tmp_path):
    def call(name, **args):
        return {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": name, "arguments": args}}
    lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
             call("draw_sheets", dir=str(scheme.parent)), call("draw_devices", file=str(scheme), mechanisms=True),
             call("draw_channels", file=str(scheme), limit=2), call("draw_find", dir=str(scheme.parent), query="10M1"),
             call("draw_text", file=str(scheme), page=2, zone=5), call("draw_table", file=str(scheme), page=1),
             call("draw_text", file=str(scheme), page=7)]
    out = subprocess.run([sys.executable, str(SEED / "server.py")], input="\n".join(json.dumps(x) for x in lines) + "\n",
                         capture_output=True, text=True, timeout=120, encoding="utf-8",
                         env={**os.environ, "SYSAI_DRAWING_CACHE": str(tmp_path / "c")}).stdout.splitlines()
    replies = [json.loads(x) for x in out]
    assert replies[0]["result"]["serverInfo"] == {"name": "drawing-kit", "title": "Схемы и чертежи в PDF", "version": "1.5.2"}
    assert [t["name"] for t in replies[1]["result"]["tools"]] == TOOLS
    assert len(json.dumps(replies[1]["result"]["tools"], ensure_ascii=False)) < 7000     # the definitions stay small
    data = [json.loads(r["result"]["content"][0]["text"]) for r in replies[2:8]]
    assert data[0]["files"][0]["pages"] == 3 and data[0]["files"][0]["scans"] == 1
    assert data[1]["with_drive"] == 2
    assert data[2]["count"] == 5 and data[2]["returned"] == 2 and data[2]["next_offset"] == 2 and data[2]["with_device"] == 4
    assert data[3]["found"][0]["page"] == 1 and data[4]["lines"] and data[5]["rows"]
    assert replies[8]["result"]["isError"] and "листа 7 нет" in replies[8]["result"]["content"][0]["text"]


def test_channels_named_x_and_y_are_read_on_a_scheme_that_uses_them(tmp_path):
    """Haiwell, Mitsubishi, Delta name inputs X… and outputs Y…; on a scheme with I… / Q… the same «Y3» is a terminal."""
    xy = [(600, 80, "H40S2R"), *[(100 + 60 * i, 440, f"X{i}") for i in range(8)], *[(100 + 60 * i, 600, f"Y{i}") for i in range(6)],
          (100, 300, "4SB1"), (160, 300, "4SQ1"), (100, 700, "4K1")]
    file = tmp_path / "hw.pdf"
    file.write_bytes(_pdf([xy]))
    doc = drawkit.load(str(file))
    assert doc["style"] == "xy" and drawkit.sheets(doc)["channel_style"] == "xy" and drawkit.sheets(doc)["sheets"][0]["channels"] == 14
    chan = {c["channel"]: c for c in drawkit.channel_map(doc["pages"][0], style="xy")}
    assert chan["X0"]["dir"] == "in" and chan["X0"]["device"] == "4SB1" and chan["X1"]["device"] == "4SQ1"
    assert chan["Y0"]["dir"] == "out" and chan["Y0"]["device"] == "4K1"
    iq = [(100 + 60 * i, 440, f"I{i}") for i in range(12)] + [(100 + 60 * i, 600, f"Y{i}") for i in range(4)]
    other = tmp_path / "se.pdf"
    other.write_bytes(_pdf([iq]))
    doc = drawkit.load(str(other))
    assert doc["style"] == "iq" and {c["name"] for c in drawkit.card(doc["pages"][0])["channels"]} == {f"I{i}" for i in range(12)}


def test_the_schemes_of_a_project_are_read_once(scheme, tmp_path, monkeypatch):
    """Owner 04.12: «ищет 1 тип переменных — прогоняет 60 страниц, потом другой тип — ещё 60; за раз нельзя всё сложить,
    а потом уточнять?». One pass over materials/ writes everything the specification needs — the mechanisms, every
    channel with its device and caption, the models on the sheets — into _work/drawing; a second pass reads nothing."""
    project = scheme.parent.parent
    got = drawkit.project_digest(str(project), cache_dir=str(tmp_path / "c"))
    assert got["read"] == ["materials/E3.pdf"] and got["kept"] == [] and got["errors"] == []
    f = got["files"][0]
    assert f["pages"] == 3 and f["with_drive"] == 2 and len(f["channels"]) == 5 and f["with_device"] == 4
    assert {"TM3DI32K", "TM3DQ32TK"} <= set(f["parts"]) and "10KM1" not in f["parts"] and "I14" not in f["parts"]
    table = (project / f["tables"]["channels"]).read_text(encoding="utf-8").splitlines()
    assert table[0].startswith("лист\tмодуль\tканал") and any("I14\tin\t10SR1" in row for row in table)
    assert "10\tда" in (project / f["tables"]["mechanisms"]).read_text(encoding="utf-8")
    assert drawkit.read_digest(str(project))["files"][0]["sha256"] == f["sha256"]
    monkeypatch.setattr(drawkit, "read_pages", lambda path: (_ for _ in ()).throw(AssertionError("прочитано второй раз")))
    again = drawkit.project_digest(str(project))
    assert again["read"] == [] and again["kept"] == ["materials/E3.pdf"] and again["files"][0]["channels"] == f["channels"]


def test_the_server_reads_the_project_in_one_call(scheme, tmp_path):
    project = scheme.parent.parent
    lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}},
             {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "draw_project", "arguments": {"project_dir": str(project)}}}]
    out = subprocess.run([sys.executable, str(SEED / "server.py")], input="\n".join(json.dumps(x) for x in lines) + "\n",
                         capture_output=True, text=True, timeout=120, encoding="utf-8",
                         env={**os.environ, "SYSAI_DRAWING_CACHE": str(tmp_path / "c")}).stdout.splitlines()
    data = json.loads(json.loads(out[1])["result"]["content"][0]["text"])
    assert data["read_now"] == ["materials/E3.pdf"] and data["files"][0]["channels"] == 5
    assert (project / "_work" / "drawing" / "scheme.json").is_file()
    assert len(json.dumps(data, ensure_ascii=False)) < 3000, "ответ короткий: всё подробное — в файлах"


def test_plc_units_finds_the_cabinets_on_the_schemes_in_one_pass(tmp_path):
    """The whole first pass the way an engineer does it: two schemes in materials/, one per cabinet → plc_units
    {project_dir} reads them once, names a controller per cabinet with its panel and the links both can do; a second
    call reads no PDF and keeps PLC1 on the same cabinet."""
    mat = tmp_path / "materials"
    mat.mkdir()
    (mat / "ShU1.pdf").write_bytes(_pdf([[(100, 100, "TM241CE40T"), (300, 100, "CMT3072XH"), (500, 100, "10KM1")]]))
    (mat / "ShU2.pdf").write_bytes(_pdf([[(100, 100, "T60S0T"), (300, 100, "H40DI"), (500, 100, "20KM1")]]))
    plc = SEED.parent / "plc-kit" / "server.py"

    def call(**args):
        lines = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}},
                 {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "plc_units", "arguments": args}}]
        out = subprocess.run([sys.executable, str(plc)], input="\n".join(json.dumps(x) for x in lines) + "\n",
                             capture_output=True, text=True, timeout=120, encoding="utf-8",
                             env={**os.environ, "SYSAI_DRAWING_CACHE": str(tmp_path / "c")}).stdout.splitlines()
        return json.loads(out[1])["result"]

    got = call(project_dir=str(tmp_path))
    data = got["structuredContent"] if "structuredContent" in got else json.loads(got["content"][-1]["text"])
    units = {u["src"]: u for u in data["units"]}
    assert set(units) == {"materials/ShU1.pdf", "materials/ShU2.pdf"}, got["content"][0]["text"]
    assert (units["materials/ShU1.pdf"]["id"], units["materials/ShU1.pdf"]["program"]) == ("PLC1", "machine_expert")
    assert units["materials/ShU1.pdf"]["panel"] == "cMT3072XH" and units["materials/ShU1.pdf"]["links"]
    assert units["materials/ShU2.pdf"]["program"] == "haiwell_happy" and any("H40DI" in a for a in data["ask_scheme"])
    assert (tmp_path / "_work" / "drawing" / "scheme.json").is_file()


def test_mixed_drawing_keeps_sheet_locators_and_repairs_overprinted_glyphs(tmp_path):
    mat = tmp_path / 'materials'
    mat.mkdir()
    pdf = mat / 'combined.pdf'
    first = [(100, 100, 'TM241CE40T'), (300, 100, 'A1'), (100, 400, 'I0'), (300, 200, 'Electrical control drawing with discrete inputs')]
    second = [(100, 100, 'T60S0P-E'), (300, 100, 'A2'), (300, 200, 'Electrical control drawing with discrete inputs')]
    second += [(100 + 40 * i, 400, f'X{i}') for i in range(10)]
    pdf.write_bytes(_pdf([first * 2, second * 2, []]))
    f = drawkit.project_digest(str(tmp_path))['files'][0]
    assert f['scans'] == 1 and f['inventory_status'] == 'needs_review'
    assert f['parts']['TM241CE40T']['count'] == 1
    assert f['parts']['TM241CE40T']['locations'][0]['page'] == 1
    assert f['parts']['T60S0P-E']['locations'][0]['page'] == 2
    assert f['sheets'][0]['component_refs'][0]['ref'] == 'A1'
    assert f['sheets'][1]['component_refs'][0]['ref'] == 'A2'
    assert {(c['page'], c['channel']) for c in f['channels']} == {(1, 'I0')} | {(2, f'X{i}') for i in range(10)}
    assert all('x' in c and 'y' in c for c in f['channels'])


def test_intake_reports_bad_files_and_keeps_docx_mentions_unassigned(tmp_path):
    import zipfile

    mat = tmp_path / 'materials'
    mat.mkdir()
    docx = mat / 'ambiguous.docx'
    with zipfile.ZipFile(docx, 'w') as z:
        z.writestr('word/document.xml', '''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
            <w:body><w:p><w:r><w:t>TM241CE40T or T60S0P-E</w:t></w:r></w:p>
            <w:tbl><w:tr><w:tc><w:p><w:r><w:t>TM3DI32K</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>module</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
            </w:body></w:document>''')
    (mat / 'broken.docx').write_bytes(b'broken')
    (mat / 'broken.pdf').write_bytes(b'%PDF-1.4\nnot a PDF')
    (mat / 'drawing.dwg').write_bytes(b'AC1032')
    got = drawkit.project_digest(str(tmp_path))
    assert {e['file'] for e in got['errors']} == {'materials/broken.docx', 'materials/broken.pdf', 'materials/drawing.dwg'}
    assert [f['file'] for f in got['files']] == ['materials/ambiguous.docx']
    f = got['files'][0]
    assert f['sha256'] == drawkit.sha256(docx) and f['parts'] == {} and f['tables'] == {}
    assert f['references'] == [{'model': 'TM241CE40T', 'block': 1}, {'model': 'T60S0P-E', 'block': 1},
                               {'model': 'TM3DI32K', 'block': 2, 'row': 1, 'column': 1}]
    assert drawkit.read_digest(str(tmp_path))['errors'] == got['errors']


def test_encrypted_pdf_has_no_extracted_observations(tmp_path):
    pypdf = pytest.importorskip('pypdf')
    mat = tmp_path / 'materials'
    mat.mkdir()
    pdf = mat / 'protected.pdf'
    writer = pypdf.PdfWriter()
    writer.add_blank_page(100, 100)
    writer.encrypt('local-test-password')
    with pdf.open('wb') as f:
        writer.write(f)
    r = drawkit.project_digest(str(tmp_path))
    assert r['files'] == [] and r['errors'][0]['file'] == 'materials/protected.pdf'
    assert r['errors'][0]['sha256'] == drawkit.sha256(pdf)


def test_saved_digest_invalidates_changed_removed_and_added_sources(scheme):
    project = str(scheme.parent.parent)
    first = drawkit.project_digest(project)['files'][0]
    scheme.write_bytes(_pdf([[(100, 100, 'T60S0P-E')]]))
    assert drawkit.read_digest(project) == {}
    second = drawkit.project_digest(project)['files'][0]
    assert second['sha256'] != first['sha256'] and set(second['parts']) == {'T60S0P-E'}
    scheme.write_bytes(b'broken replacement')
    assert drawkit.read_digest(project) == {}
    assert drawkit.project_digest(project)['files'] == []
    scheme.unlink()
    assert drawkit.read_digest(project) == {}
    drawkit.project_digest(project)
    scheme.with_suffix('.dwg').write_bytes(b'AC1032')
    assert drawkit.read_digest(project) == {}


def test_explicit_digest_never_masquerades_as_complete_intake_and_tables_do_not_alias(tmp_path):
    mat = tmp_path / 'materials'
    (mat / 'one').mkdir(parents=True)
    for pdf in (mat / 'one' / 'two.pdf', mat / 'one__two.pdf'):
        pdf.write_bytes(_pdf([[(100, 100, 'I0')]]))
    assert len(drawkit.project_digest(str(tmp_path), ['materials/one__two.pdf'])['files']) == 1
    assert drawkit.read_digest(str(tmp_path)) == {}
    got = drawkit.project_digest(str(tmp_path))
    assert len({f['tables']['channels'] for f in got['files']}) == 2


def test_small_dot_of_module_designator_stays_with_original_baseline():
    glyphs = [('A', 10, 10, 12, 20, 30, False, 0), ('1', 22, 10, 9, 20, 30, False, 1),
              ('.', 30, 28, 2, 2, 30, False, 2), ('5', 34, 10, 9, 20, 30, False, 3)]
    assert [w['t'] for w in drawkit._words(glyphs)] == ['A1.5']


def test_private_bugry_observations_match_ground_truth_without_claiming_cabinets():
    path = os.environ.get('SYSAI_INTAKE_GROUNDTRUTH')
    if not path:
        pytest.skip('private fixture manifest not configured')
    import re

    manifest = json.loads(Path(path).read_text(encoding='utf-8'))
    source = manifest['sources']['bugry_e3']
    doc = drawkit.load(source['path'])
    assert doc['sha256'] == source['sha256']
    f = drawkit.digest(doc)
    assert not any(s['cabinets'] for s in f['sheets'])
    for group in manifest['bugry_551_01']['controller_groups']:
        assert group['physical_cabinet_id'] is None and group['line_id'] is None
        observations = [{'ref': group['controller_ref'], 'model': group['model'], 'locator': group['locator']},
                        *group['modules']]
        for observation in observations:
            page = int(re.search(r'PDF page (\d+)', observation['locator'])[1])
            assert page in f['parts'][observation['model']]['pages']
            assert observation['ref'] in {r['ref'] for r in f['sheets'][page - 1]['component_refs']}
    exact_slots = manifest['bugry_551_01']['controller_groups']
    expected = {r['ref']: r['model'] for g in exact_slots for r in g['modules']}
    assert len(expected) == 14
    assert {(r['ref'], r['model']) for r in f['module_slots']} == set(expected.items())
    main = {r['ref']: r for r in f['module_slots'] if r['page'] in (67, 68)}
    assert set(main) == set(expected)
    assert main['A2.6']['block'] != main['A2.7']['block']
    assert all(r['model_x'] > 0 and r['model_y'] > 0 and r['x'] > 0 and r['y'] > 0 and
               r['owner'] == r['ref'].split('.')[0] for r in main.values())
    rows = f['wiring_rows']
    expected_io = {(r['device'], r['pin'], r['direction'].lower(), r['drawing_wire'])
                   for g in exact_slots for r in g['drawing_io']}
    digital = {(r['device'], r['pin'], r['group'], r['wire']) for r in rows if r['group'] in ('di', 'do')}
    assert len(expected_io) == 480 and digital == expected_io
    assert {(r['device'], r['channel'], r['wire']) for r in rows if r['group'] == 'ai'} == {
        ('A2.7', 'A(I0+)', '27/3'), ('A2.7', 'B(I0-)', '28/3'),
        ('A2.7', 'A(I1+)', '37/3'), ('A2.7', 'B(I1-)', '38/3')}
    assert any(r['device'] == 'A1' and r['pin'] == 'I0' and r['connected_element'] == '1К1' for r in rows)
    assert all(r['owner'] == r['device'].split('.')[0] and r['page'] and r['row'] for r in rows)
    observations = f['mechanism_observations']
    joined = {(r['owner'], r['device'], r['pin'], r['wire'], r['position']) for r in observations
              if r['status'] == 'explicit_position'}
    audited_positions = {(r['device'], r['pin']): {p for v in r['variants']
                         for p in v['mechanism_positions_literal']}
                         for g in exact_slots for r in g['drawing_io']}
    checked = [(device, pin, position) for _, device, pin, _, position in joined
               if audited_positions.get((device, pin))]
    assert len(checked) > 200
    assert all(position in audited_positions[device, pin] for device, pin, position in checked)
    assert len(joined) == 356
    assert ("A1", "A1.1", "I5", "1X5", "20015") in joined
    assert ("A1", "A1.3", "I6", "3X6", "10700") in joined
    assert {(r["device"], r["pin"], r["role_literal"]) for r in observations if (r["device"], r["pin"]) in {("A1.1", "I5"), ("A1.3", "I6")}} == {
        ("A1.1", "I5", "ДКС"), ("A1.3", "I6", "Местный Стоп")}
    assert ('A2', 'A2', 'I0', '2-Х0', '50300') in joined
    assert {(r['channel'], r['position'], r['wire']) for r in observations if r['group'] == 'ai'} == {
        ('A(I0+)', '30410', '27/3'), ('B(I0-)', '30410', '28/3'),
        ('A(I1+)', '30420', '37/3'), ('B(I1-)', '30420', '38/3')}
    assert all(r['sha256'] == source['sha256'] for r in observations)
    assert any(r['status'] == 'ambiguous_position' and '20001-20006' in r['position_literals']
               and not r['position'] for r in observations)
    assert f['channels'] and f['mechanisms'] and f['inventory_status'] == 'needs_review'


def test_mixed_pdf_preserves_explicit_scope_slots_and_sparse_haiwell(tmp_path):
    def sheet(n, model, io=(), devices=()):
        return [(900, 790, f'CABINET {n} LINE {n * 10}'), (100, 80, model),
                (550, 80, 'Electrical equipment installation wiring diagram'), *io, *devices]

    source = tmp_path / 'mixed.pdf'
    source.write_bytes(_pdf([
        sheet(1, 'TM241CE40T', [(100, 300, 'I0'), (220, 560, 'Q0')],
              [(100, 250, '10SQ1'), (220, 610, '10KM1'), (500, 700, '10M1')]),
        sheet(2, 'T60S0T', [(100, 300, 'X0'), (220, 560, 'Y0')],
              [(100, 250, '20SQ1'), (220, 610, '20KM1'), (500, 700, '20M1')]),
        sheet(1, 'Module 2 TM3DQ16TK', [(100, 300, 'Q7')], [(100, 250, '11KM1')]),
        sheet(1, 'Module 1 TM3DI16', [(100, 300, 'I7')], [(100, 250, '11SQ1'), (500, 700, '11M1')]),
        sheet(2, 'Module 1 H16DI', [(100, 300, 'X7')], [(100, 250, '21SQ1'), (500, 700, '21M1')]),
        [(100, 80, 'H16DI'), (100, 300, 'X8')],  # Not scoped by adjacent PDF pages.
        sheet(1, 'TM3DI16', [(100, 300, 'Y7')]),  # Schneider terminal; no slot label.
        [(900, 790, 'CABINET 2 LINE 30'), (100, 300, 'X9')],  # Same label, different line.
    ]))
    item = drawkit.digest(drawkit.load(str(source)))
    assert item['sha256'] == drawkit.sha256(str(source))
    sheets = item['sheets']
    assert [(s['cabinets'], s['lines']) for s in sheets[:5]] == [
        ([f'CABINET-{n}'], [str(n * 10)]) for n in (1, 2, 1, 1, 2)]
    assert (sheets[5]['cabinets'], sheets[5]['lines']) == ([], [])
    assert [(row['kind'], row['literal'], row['page']) for row in sheets[1]['scope_labels']] == [
        ('cabinet', 'CABINET 2', 2), ('line', 'LINE 20', 2)]
    assert [(r['slot'], r['model'], r['page']) for r in item['module_slots']] == [
        (2, 'TM3DQ16TK', 3), (1, 'TM3DI16', 4), (1, 'H16DI', 5)]
    assert all(r['literal'] and r['x'] > 0 and r['y'] > 0 for r in item['module_slots'])
    assert sheets[4]['channel_style_source']['page'] == 2
    assert {(r['page'], r['channel'], r['device']) for r in item['channels'] if r['channel'].startswith(('X', 'Y'))} == {
        (2, 'X0', '20SQ1'), (2, 'Y0', '20KM1'), (5, 'X7', '21SQ1')}
    assert item['inventory_status'] == 'needs_review'


def test_conflicting_cpu_conventions_do_not_assign_sparse_terminals(tmp_path):
    source = tmp_path / 'mixed.pdf'
    source.write_bytes(_pdf([
        [(900, 790, 'CABINET 2 LINE 20'), (100, 80, 'T60S0T'), (100, 300, 'X7')],
        [(900, 790, 'CABINET 2 LINE 20'), (100, 80, 'TM241CE40T'), (100, 300, 'I7')],
    ]))
    item = drawkit.digest(drawkit.load(str(source)))
    assert not any('channel_style_source' in s for s in item['sheets'])
    assert [(r['page'], r['channel']) for r in item['channels']] == [(2, 'I7')]


def test_prior_digest_schema_requires_rescan(scheme):
    project = scheme.parent.parent
    digest = drawkit.project_digest(str(project))
    path = project / drawkit.DIGEST_DIR / drawkit.DIGEST_FILE
    digest['version'] = drawkit.DIGEST_VERSION - 1
    path.write_text(json.dumps(digest), encoding='utf-8')
    assert drawkit.read_digest(str(project)) == {}


def test_ruled_io_table_requires_printed_reference_and_keeps_rows_distinct(tmp_path):
    entries = [(108, 119, 'Pin'), (163, 119, 'Wire'), (224, 119, 'Comment'),
               (115, 148, 'I0'), (160, 148, '2-1X0'), (225, 148, 'Reserve'),
               (115, 168, 'I1'), (160, 168, '2-1X1'), (225, 168, 'Sensor')]
    grid = [(100, y, 400, y) for y in (100, 132, 152, 172)]
    grid += [(x, 100, x, 172) for x in (100, 153, 212, 400)]
    source = tmp_path / 'grid.pdf'
    source.write_bytes(_pdf([[*entries, (111, 94, 'A2.1')],
                             [*entries, (415, 94, 'A9.1')],
                             [*entries, (111, 94, 'A2.1'), (260, 94, 'A2.2')],
                             [*entries, (111, 94, 'A2.1')]], strokes={0: grid, 1: grid, 2: grid}))
    found = drawkit.digest(drawkit.load(str(source)))['wiring_rows']
    assert [(r['page'], r['owner'], r['device'], r['pin'], r['wire'], r['explicit_reserve']) for r in found] == [
        (1, 'A2', 'A2.1', 'I0', '2-1X0', True), (1, 'A2', 'A2.1', 'I1', '2-1X1', False)]


def test_module_blocks_do_not_pair_off_grid_refs_or_models_on_same_sheet(tmp_path):
    source = tmp_path / 'blocks.pdf'
    grid = [(100, y, 260, y) for y in (100, 130, 158)]
    grid += [(x, 100, x, 158) for x in (100, 260)]
    source.write_bytes(_pdf([
        [(109, 95, 'A2.6'), (120, 121, 'TM3DQ16TK'), (370, 121, 'TM3AI4'), (360, 95, 'A2.7')],
        [(109, 95, 'A2.6'), (120, 121, 'TM3DQ16TK')],
        [(270, 95, 'A2.6'), (120, 121, 'TM3DQ16TK')],
    ], strokes={0: grid, 2: grid}, cad=False))
    found = drawkit.digest(drawkit.load(str(source)))['module_slots']
    assert [(r['page'], r['owner'], r['slot'], r['model']) for r in found] == [(1, 'A2', 6, 'TM3DQ16TK')]


def test_mechanism_position_is_bound_to_its_printed_row_not_a_repeated_element(tmp_path):
    grid = [(100, y, 510, y) for y in (100, 132, 152, 172, 192, 212, 232)]
    grid += [(x, 100, x, 232) for x in (100, 153, 212, 400, 450, 510)]
    headers = [(108, 119, 'Pin'), (163, 119, 'Wire'), (224, 119, 'Comment'),
               (405, 119, 'Sheet'), (455, 119, 'Connected element')]

    def page(owner, captions):
        return [(111, 94, owner), *headers, *[(x, 148 + n*20, value)
            for n, caption in enumerate(captions) for x, value in
            [(115, f'I{n}'), (160, f'2-1X{n}'), (224, caption), (405, '8.7'), (455, 'X2:4')]]]

    src = tmp_path / 'positions.pdf'
    src.write_bytes(_pdf([
        page('A1.1', ['Local stop conveyor (pos. 10110)', 'Reserve (pos. 90000)',
                      'Conveyor (pos. 10111-10115)', 'A1.1', 'Conveyor (pos. 10120']),
        page('A2.1', ['Motor protection conveyor (pos. 20220)']),
        page('A1.1', ['Local stop conveyor (pos. 10110)']),
        page('A3.1', ['Local stop conveyor (pos. 30330)']),  # Unruled page
    ], strokes={0: grid, 1: grid, 2: grid}, cad=False))
    item = drawkit.digest(drawkit.load(str(src)))
    rows = item['mechanism_observations']
    assert [(r['page'], r['owner'], r['pin'], r['status'], r['position']) for r in rows] == [
        (1, 'A1', 'I0', 'explicit_position', '10110'),
        (1, 'A1', 'I2', 'ambiguous_position', ''),
        (1, 'A1', 'I3', 'unidentified_position', ''),
        (1, 'A1', 'I4', 'ambiguous_position', ''),
        (2, 'A2', 'I0', 'explicit_position', '20220'),
        (3, 'A1', 'I0', 'explicit_position', '10110'),
    ]
    assert rows[0]['role'] == 'local_stop' and rows[0]['family'] == 'conveyor'
    assert rows[0]['sheet_reference'] == '8.7' and rows[0]['connected_element'] == 'X2:4'
    assert all(r['sha256'] == item['sha256'] for r in rows)


def test_conflicting_pin_rows_and_explicit_elevator_variants():
    base = dict(association='printed_table', owner='A1', device='A1.1', pin='I0', channel='I0',
                group='di', wire='1X0', page=1, x=1, y=2, row=[0, 1, 2, 3], literal='printed row')
    variants = [dict(base, caption='ДКС Z-образной нории (поз.10110)'),
                dict(base, page=2, caption='ДКС обычной нории (поз.20220)'),
                dict(base, device='A1.2', caption='ДКС нории (поз.30330)')]
    rows = list(drawkit.drawtables.mechanism_observations(variants, 'test-sha'))
    assert [r['status'] for r in rows] == ['conflicting_signal', 'conflicting_signal', 'explicit_position']
    assert [r['position'] for r in rows] == ['', '', '30330']
    assert [r['variant'] for r in rows] == ['z', 'ordinary', '']


def test_bounded_caption_can_reorder_only_glyphs_observed_in_the_cell():
    order = drawkit.drawtables._caption_order
    assert order('( 20015) поз.', '(поз.20015)') == '(поз.20015)'
    assert order('( 20015) поз.', '(поз.20016)') == '( 20015) поз.'


def test_haiwell_ruled_schedule_keeps_literal_owner_position_and_pin(tmp_path):
    grid = [(100, y, 400, y) for y in (100, 132, 152, 172, 192, 212, 232)]
    grid += [(x, 100, x, 232) for x in (100, 153, 212, 400)]
    entries = [(110, 94, 'A2'), (180, 94, 'T60S0T'), (108, 119, 'Pin'),
               (163, 119, 'Wire'), (224, 119, 'Comment')]
    for i, pin in enumerate(('X0', 'Y007', 'AI0', 'AQ0', 'X2:3')):
        y = 148 + i * 20
        entries += [(115, y, pin), (160, y, f'W{i}'), (225, y, f'Conveyor (pos. {50300+i})')]
    src = tmp_path / 'haiwell.pdf'
    src.write_bytes(_pdf([entries, [v for v in entries if v[2] != 'T60S0T'],
                          [(x, y, 'TM241CE40T' if text == 'T60S0T' else text) for x, y, text in entries],
                          [*entries, (280, 94, 'A3')], [*entries, (280, 94, 'TM241CE40T')]],
                         strokes={i: grid for i in range(5)}, cad=False))
    result = drawkit.digest(drawkit.load(str(src)))
    assert [(r['owner'], r['device'], r['pin'], r['channel'], r['group'], r['wire'], r['position'])
            for r in result['mechanism_observations']] == [
        ('A2', 'A2', 'X0', 'X0', 'di', 'W0', '50300'),
        ('A2', 'A2', 'Y007', 'Y007', 'do', 'W1', '50301'),
        ('A2', 'A2', 'AI0', 'AI0', 'ai', 'W2', '50302'),
        ('A2', 'A2', 'AQ0', 'AQ0', 'ao', 'W3', '50303'),
    ]
    assert all(r['page'] == 1 and r['row'] and r['sha256'] == drawkit.sha256(src)
               for r in result['mechanism_observations'])
