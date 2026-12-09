"""Document-to-card intake checks over the same stdio MCP transport as the Hub."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SEED = Path(__file__).resolve().parents[1] / "hub" / "seed"


def exchange(kit, *requests):
    """Run a new server process per batch so persistent read-back cannot use memory."""
    messages = [{"jsonrpc": "2.0", "id": i, "method": method, "params": params}
                for i, (method, params) in enumerate(requests, 1)]
    proc = subprocess.run(
        [sys.executable, *(["-S"] if kit == "plc-kit" else []), str(SEED / kit / "server.py")],
        input="".join(json.dumps(m) + "\n" for m in messages),
        capture_output=True, text=True, encoding="utf-8", timeout=45, check=False,
    )
    if proc.returncode:
        raise AssertionError(f"{kit} MCP quit with {proc.returncode}: {proc.stderr}")
    replies = [json.loads(line) for line in proc.stdout.splitlines()]
    if [reply.get("id") for reply in replies] != list(range(1, len(messages) + 1)):
        raise AssertionError(f"Unexpected MCP replies: {replies!r}; stderr: {proc.stderr}")
    if any("error" in reply for reply in replies):
        raise AssertionError(f"MCP transport error: {replies!r}")
    return [reply["result"] for reply in replies]


def tools(kit):
    initialize, listed = exchange(kit, ("initialize", {"protocolVersion": "2025-06-18"}),
                                  ("tools/list", {}))
    assert "tools" in initialize["capabilities"], initialize
    return {tool["name"]: tool for tool in listed["tools"]}


def call(kit, name, **arguments):
    return exchange(kit, ("tools/call", {"name": name, "arguments": arguments}))[0]


class IntakeMcpTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.project = Path(work.name) / "Линии"
        self.materials = self.project / "materials"
        self.materials.mkdir(parents=True)

    def source(self, name, text):
        path = self.materials / name
        path.write_bytes(text.encode("utf-8"))
        return path

    def test_document_text_is_available_without_creating_a_spec(self):
        path = self.source("ТЗ.md", "# Линия 1\n\nКонтроллер TM241CE40T.\n")
        result = call("doc-kit", "doc_text", file=str(path))
        self.assertFalse(result.get("isError"), result)
        self.assertIn("TM241CE40T", result["content"][0]["text"])
        self.assertFalse((self.project / "_work").exists())

    def test_legacy_document_drawing_and_spec_tools_remain_discoverable(self):
        self.assertTrue({"doc_outline", "doc_text", "doc_export", "doc_check"} <= tools("doc-kit").keys())
        self.assertTrue({"draw_project", "draw_devices", "draw_channels"} <= tools("drawing-kit").keys())
        self.assertTrue({"plc_units", "plc_spec_new", "plc_spec_check", "plc_stage_update"} <= tools("plc-kit").keys())

    def plc(self, action, **kwargs):
        return call("plc-kit", f"plc_intake_{action}", project_dir=str(self.project), **kwargs)

    def payload(self, reply):
        self.assertFalse(reply.get("isError"), reply)
        data = reply["structuredContent"]
        self.assertEqual(json.loads(reply["content"][0]["text"]), data)
        return data

    def tool_error(self, reply, message=None):
        # JSON-RPC remained healthy; this is a refused tool operation, not a server failure.
        self.assertTrue(reply.get("isError"), reply)
        if message:
            self.assertIn(message, reply["content"][0]["text"])

    def scan(self):
        result = call("drawing-kit", "draw_project", project_dir=str(self.project))
        self.assertFalse(result.get("isError"), result)
        return json.loads(result["content"][0]["text"])

    @staticmethod
    def sheet(n, model, io=(), devices=()):
        return [(900, 790, f"CABINET {n} LINE {n * 10}"), (100, 80, model),
                (550, 80, "Electrical equipment installation wiring diagram"), *io, *devices]

    def pdf(self, pages):
        try:
            import pypdfium2  # noqa: F401
        except ImportError:
            self.skipTest("drawing-kit PDF test requires pypdfium2")
        from test_hub_seed_drawings import _pdf

        source = self.materials / "two-lines.pdf"
        source.write_bytes(_pdf(pages))
        return source

    def test_intake_discovery_and_strict_arguments(self):
        listed = tools("plc-kit")
        for action, read_only in (("start", False), ("read", True), ("clarify", False)):
            name = f"plc_intake_{action}"
            with self.subTest(tool=name):
                self.assertEqual(listed[name]["annotations"]["readOnlyHint"], read_only)
                self.assertFalse(listed[name]["inputSchema"]["additionalProperties"])
                self.tool_error(call("plc-kit", name), "нужны параметры")
        self.assertEqual(set(listed["plc_intake_clarify"]["inputSchema"]["required"]),
                         {"project_dir", "unit", "snapshot", "answers"})
        alternatives = listed["plc_intake_clarify"]["inputSchema"]["properties"]["answers"]["oneOf"]
        ide, = [candidate for candidate in alternatives if candidate["required"] == ["ide"]]
        self.assertFalse(ide["additionalProperties"])
        self.assertEqual(ide["properties"]["ide"]["enum"], ["machine_expert", "haiwell_happy"])
        ownership, = [c for c in alternatives if set(c["required"]) == {"cabinet_id", "line_id"}]
        self.assertFalse(ownership["additionalProperties"])
        for prop in ownership["properties"].values():
            self.assertEqual(prop, {"type": "string", "minLength": 1, "maxLength": 120})
        self.tool_error(self.plc("start", facts={"units": []}), "Лишние параметры")
        self.tool_error(call("plc-kit", "plc_intake_read", project_dir=[str(self.project)]), "непустая строка")
        self.tool_error(self.plc("clarify", unit="PLC1", snapshot="stale", answers={"language": "ST"}), "код st или ld")
        self.tool_error(self.plc("clarify", unit="PLC1", snapshot="stale", answers={"language": "st", "question": "x", "answer": 1}),
                        "Нужен один ответ")
        self.tool_error(self.plc("clarify", unit="PLC1", snapshot="stale", answers={"approved": True}), "Нужен один ответ")
        self.tool_error(self.plc("clarify", unit="PLC1", snapshot="stale", answers={"question": "x", "answer": True}),
                  "допустимый ответ")

    def test_empty_or_missing_index_is_not_a_fabricated_card(self):
        self.assertEqual(self.payload(self.plc("read"))["status"], "not_started")
        refused = self.plc("start")
        self.tool_error(refused, "draw_project")
        self.assertEqual(refused["structuredContent"], {"status": "error", "error": refused["content"][0]["text"]})
        self.assertEqual(self.payload(self.plc("read"))["status"], "not_started")
        self.scan()
        result = self.payload(self.plc("start"))
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(result["units"], [])
        self.assertEqual(result["sources"], {})
        self.assertTrue(result["questions"] or result["problems"])

    def test_partial_index_is_refused_and_unsupported_document_is_visible(self):
        uploaded = self.source("unparsed.md", "# An unstructured controller mention: T60S0T\n")
        call("drawing-kit", "draw_project", project_dir=str(self.project), files=["materials/unparsed.md"])
        self.tool_error(self.plc("start"), "полный индекс")
        self.scan()
        result = self.payload(self.plc("start"))
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(result["units"], [])
        self.assertEqual(result["sources"], {"materials/unparsed.md": hashlib.sha256(uploaded.read_bytes()).hexdigest()})
        self.assertTrue(any("materials/unparsed.md" in q["question"] for q in result["questions"]))

    def test_docx_reference_does_not_become_an_installed_controller(self):
        src = self.project / "source.md"
        src.write_text("# Equipment\n\nTM241CE40T and T60S0T are controller references.\n", encoding="utf-8")
        document = self.materials / "references.docx"
        exported = call("doc-kit", "doc_export", md_file=str(src), out_file=str(document))
        self.assertFalse(exported.get("isError"), exported)
        read = call("doc-kit", "doc_text", file=str(document))
        self.assertFalse(read.get("isError"), read)
        self.assertIn("TM241CE40T", read["content"][0]["text"])
        self.assertEqual(self.scan()["errors"], [])
        result = self.payload(self.plc("start"))
        sha = hashlib.sha256(document.read_bytes()).hexdigest()
        self.assertEqual(result["sources"], {"materials/references.docx": sha})
        self.assertEqual(result["units"], [])
        self.assertEqual(result["status"], "needs_clarification")
        self.assertTrue(result["references"])
        for ref in result["references"]:
            self.assertEqual(ref["source"]["sha256"], sha)

    def test_cpu_review_two_cards_ready_and_persisted(self):
        # Simulate the managed drawing parser's output at its file boundary. All intake
        # operations below use independent stdio MCP sessions and the real source digest.
        source = self.pdf([self.sheet(1, "TM241CE40T"), self.sheet(2, "T60S0T")])
        sha = hashlib.sha256(source.read_bytes()).hexdigest()
        rel = source.relative_to(self.project).as_posix()
        candidates = [("A1", "TM241CE40T", "TM3DI16", "I0", "machine_expert", "st"),
                      ("A2", "T60S0T", "H16DI", "X0", "haiwell_happy", "ld")]
        digest = {"file": rel, "sha256": sha, "parts": {}, "controller_anchors": [],
                  "module_slots": [], "wiring_rows": [], "mechanism_observations": []}
        for page, (ref, cpu, module, channel, _, _) in enumerate(candidates, 1):
            digest["parts"][cpu] = {"pages": [page]}
            digest["controller_anchors"].append({"ref": ref, "model": cpu, "page": page,
                                                  "association": "candidate", "x": 80, "y": 80})
            digest["module_slots"].append({"owner": ref, "slot": 1, "model": module, "page": page,
                                           "x": 100, "y": 200, "literal": f"{ref}.1 {module}"})
            wiring = {"owner": ref, "page": page, "channel": channel,
                      "x": 100, "y": 400, "device": ref, "pin": channel, "wire": "X0",
                      "caption": f"Local stop (position {page}0)", "group": "di"}
            digest["wiring_rows"].append(wiring)
            digest["mechanism_observations"].append({**wiring, "sha256": sha, "status": "explicit_position",
                                                       "position": f"{page}0", "role": "local_stop"})
        index = self.project / "_work/drawing/scheme.json"
        index.parent.mkdir(parents=True)
        index.write_text(json.dumps({"version": 2, "scope": "materials", "files": [digest], "errors": [],
                                     "sources": [{"file": rel, "sha256": sha}]}), encoding="utf-8")
        state = self.payload(self.plc("start"))
        self.assertEqual(state["status"], "needs_clarification")
        a, b = state["units"]
        self.assertEqual([u["controller_ref"] for u in (a, b)], ["A1", "A2"])
        q = next(q for q in a["intake_questions"] if "expected_cpu" in q)
        self.tool_error(self.plc("clarify", unit=a["id"], snapshot=state["snapshot"],
                                 answers={"question": q["key"], "answer": "T60S0T"}), "не совпадает")
        self.tool_error(self.plc("clarify", unit=b["id"], snapshot=state["snapshot"],
                                 answers={"question": q["key"], "answer": q["expected_cpu"]}), "не открыт")
        self.tool_error(self.plc("clarify", unit=a["id"], snapshot=state["snapshot"],
                                 answers={"question": "controller:forged", "answer": "TM241CE40T"}),
                        "допустимый ответ")
        self.assertEqual(self.payload(self.plc("read")), state)
        for page, (ref, cpu, module, _, ide, language) in enumerate(candidates, 1):
            unit = next(u for u in state["units"] if u["controller_ref"] == ref)
            q = next(q for q in unit["intake_questions"] if "expected_cpu" in q)
            self.assertEqual(q["expected_cpu"], cpu)
            bus = next(q for q in unit["intake_questions"] if "expected_models" in q)
            self.assertEqual(bus["expected_models"], [module])
            for answer in ({"ide": ide}, {"language": language},
                           {"question": q["key"], "answer": cpu},
                           {"question": bus["key"], "answer": [module]},
                           {"cabinet_id": f"Panel {page}", "line_id": f"Line {page}"}):
                state = self.payload(self.plc("clarify", unit=unit["id"], snapshot=state["snapshot"], answers=answer))
        self.assertEqual((state["status"], state["questions"], state["problems"]), ("ready", [], []))
        self.assertEqual({s["unit"] for s in state["mechanism_ownership"]["signals"]}, {a["id"], b["id"]})
        self.assertTrue(all(s["mechanism_id"] for s in state["mechanism_ownership"]["signals"]))
        for card, (_, _, _, _, ide, language) in zip(state["units"], candidates, strict=True):
            self.assertEqual((card["status"], card["ide"], card["language"]), ("ready", ide, language))
            self.assertEqual(card["evidence"]["controller_review"]["source"]["sha256"], sha)
        self.assertEqual(self.payload(self.plc("read")), state)
        self.assertEqual(self.payload(self.plc("start")), state)

    def test_engineer_ownership_answers_persist_and_reset_on_source_change(self):
        source = self.pdf([self.sheet(1, "A1 TM241CE40T")[1:]])
        source = source.rename(self.materials / "first.pdf")
        self.pdf([self.sheet(2, "A2 T60S0T")[1:]])
        self.assertEqual(self.scan()["errors"], [])
        first = self.payload(self.plc("start"))
        a, b = first["units"]
        for card in (a, b):
            self.assertTrue(any(q.get("accepts_ownership") for q in card["intake_questions"]))
            self.assertFalse(card["evidence"].get("ownership"))
        answer = {"cabinet_id": "Panel A", "line_id": "Line 1"}
        self.tool_error(self.plc("clarify", unit=a["id"], snapshot=first["snapshot"],
                                 answers={"cabinet_id": "Panel A"}), "Нужен один ответ")
        self.tool_error(self.plc("clarify", unit=a["id"], snapshot=first["snapshot"],
                                 answers={**answer, "line_id": "  "}), "непустые строки")
        self.assertEqual(self.payload(self.plc("read")), first)
        mapped = self.payload(self.plc("clarify", unit=a["id"], snapshot=first["snapshot"], answers=answer))
        left, right = mapped["units"]
        self.assertEqual({k: left[k] for k in answer}, answer)
        self.assertEqual(left["evidence"]["ownership"]["kind"], "engineer_confirmation")
        self.assertEqual(left["evidence"]["ownership"]["basis"], a["evidence"]["controller"])
        self.assertEqual(left["evidence"]["cabinet"], a["evidence"]["cabinet"])
        self.assertEqual(mapped["sources"], first["sources"])
        self.assertEqual(right, b)
        self.tool_error(self.plc("clarify", unit=b["id"], snapshot=mapped["snapshot"],
                                 answers={"cabinet_id": "panel a", "line_id": "Line 2"}), "уже используется")
        self.assertEqual(self.payload(self.plc("read")), mapped)
        source.write_bytes(source.read_bytes() + b"\n% revised source\n")
        self.assertEqual(self.payload(self.plc("read"))["status"], "stale")
        self.tool_error(self.plc("clarify", unit=a["id"], snapshot=mapped["snapshot"], answers=answer), "устарел")
        self.assertEqual(self.scan()["errors"], [])
        revised = self.payload(self.plc("start"))
        self.assertEqual([u["id"] for u in revised["units"]], [a["id"], b["id"]])
        self.assertEqual([u.get("cabinet_id") for u in revised["units"]], [a.get("cabinet_id"), b.get("cabinet_id")])
        self.assertFalse(any(u["evidence"].get("ownership") for u in revised["units"]))

    def test_document_to_two_cards_and_saved_language_with_source_revalidation(self):
        pages = [
            self.sheet(1, "TM241CE40T", [(100, 300, "I0"), (220, 560, "Q0")],
                       [(100, 250, "10SQ1"), (220, 610, "10KM1"), (500, 700, "10M1")]),
            self.sheet(2, "T60S0T", [(100, 300, "X0"), (220, 560, "Y0")],
                       [(100, 250, "20SQ1"), (220, 610, "20KM1"), (500, 700, "20M1")]),
            self.sheet(1, "Module 2 TM3DQ16TK", [(100, 300, "Q7")], [(100, 250, "11KM1")]),
            self.sheet(1, "Module 1 TM3DI16", [(100, 300, "I7")], [(100, 250, "11SQ1"), (500, 700, "11M1")]),
            self.sheet(2, "Module 1 H16DI", [(100, 300, "X7")], [(100, 250, "21SQ1"), (500, 700, "21M1")]),
        ]
        source = self.pdf(pages)
        self.assertEqual(self.scan()["errors"], [])
        first = self.payload(self.plc("start"))
        self.assertEqual(first, self.payload(self.plc("read")))
        sha = hashlib.sha256(source.read_bytes()).hexdigest()
        self.assertEqual(first["sources"], {"materials/two-lines.pdf": sha})
        units = {u["line_id"]: u for u in first["units"]}
        self.assertEqual(set(units), {"10", "20"}, first)
        line10, line20 = units["10"], units["20"]
        self.assertEqual((line10["cabinet_id"], line20["cabinet_id"]), ("CABINET-1", "CABINET-2"))
        self.assertNotEqual(line10["id"], line20["id"])
        self.assertEqual(line10["controller"], "TM241CE40T + TM3DI16 + TM3DQ16TK")
        self.assertEqual(line20["controller"], "T60S0T + H16DI")
        self.assertEqual((line10["program"], line20["program"]), ("machine_expert", "haiwell_happy"))
        self.assertEqual([o["ide"] for o in line10["ide_options"]], ["machine_expert"])
        self.assertEqual([o["ide"] for o in line20["ide_options"]], ["haiwell_happy"])
        self.assertEqual((line10["ide"], line20["ide"]), ("", ""))
        self.assertEqual({q["unit"] for q in first["questions"] if q["key"] == "ide"},
                         {line10["id"], line20["id"]})
        self.tool_error(self.plc("clarify", unit=line10["id"], snapshot=first["snapshot"],
                                 answers={"ide": "haiwell_happy"}), "недоступна")
        self.tool_error(self.plc("clarify", unit=line10["id"], snapshot=first["snapshot"],
                                 answers={"ide": "invented"}), "ide_options")
        self.assertEqual([m["source"]["pages"] for m in line10["evidence"]["modules"]], [[4], [3]])
        self.assertEqual(line10["evidence"]["controller"]["sha256"], sha)
        self.assertEqual({m["mechanism"] for m in line10["evidence"]["mechanisms"]}, {"10", "11"})
        self.assertEqual({m["mechanism"] for m in line20["evidence"]["mechanisms"]}, {"20", "21"})
        self.assertEqual({r["channel"] for r in line10["evidence"]["io"]["di"]}, {"I0", "I7"})
        self.assertEqual({r["channel"] for r in line20["evidence"]["io"]["do"]}, {"Y0"})
        self.assertEqual({v["language"] for v in line10["languages"]}, {"st", "ld"})
        self.assertEqual([v["language"] for v in line20["languages"]], ["ld"])
        self.assertEqual(line20["language"], "ld")
        self.assertEqual(first["status"], "needs_clarification")
        self.tool_error(self.plc("clarify", unit=line20["id"], snapshot=first["snapshot"], answers={"language": "st"}),
                  "недоступен")
        self.tool_error(self.plc("clarify", unit="PLC999", snapshot=first["snapshot"], answers={"language": "st"}),
                  "неизвестный unit")
        self.assertEqual(self.payload(self.plc("read")), first)
        selected = self.payload(self.plc("clarify", unit=line10["id"], snapshot=first["snapshot"], answers={"language": "st"}))
        self.assertNotEqual(selected["snapshot"], first["snapshot"])
        self.assertEqual(self.payload(self.plc("read")), selected)
        self.assertEqual({u["line_id"]: u["language"] for u in selected["units"]}, {"10": "st", "20": "ld"})
        pipeline = self.project / "pipeline.json"
        self.assertEqual({u["line_id"]: u["language"] for u in json.loads(pipeline.read_text(encoding="utf-8"))["facts"]["units"]},
                         {"10": "st", "20": "ld"})
        first_ide = self.payload(self.plc("clarify", unit=line10["id"], snapshot=selected["snapshot"],
                                          answers={"ide": "machine_expert"}))
        self.assertNotEqual(first_ide["snapshot"], selected["snapshot"])
        self.assertEqual({u["line_id"]: u["ide"] for u in first_ide["units"]}, {"10": "machine_expert", "20": ""})
        self.assertEqual(self.payload(self.plc("read")), first_ide)
        self.tool_error(self.plc("clarify", unit=line20["id"], snapshot=selected["snapshot"],
                                 answers={"ide": "haiwell_happy"}), "устарел")
        confirmed = self.payload(self.plc("clarify", unit=line20["id"], snapshot=first_ide["snapshot"],
                                          answers={"ide": "haiwell_happy"}))
        self.assertEqual({u["line_id"]: u["ide"] for u in confirmed["units"]},
                         {"10": "machine_expert", "20": "haiwell_happy"})
        self.assertEqual({u["line_id"]: u["language"] for u in confirmed["units"]}, {"10": "st", "20": "ld"})
        self.assertEqual(self.payload(self.plc("read")), confirmed)
        self.assertEqual(self.payload(self.plc("start")), confirmed)

        # Same path and models, different raw bytes and page order: the old hash and choices are not usable.
        self.pdf([pages[1], pages[0], *pages[2:]])
        self.assertEqual(self.payload(self.plc("read"))["status"], "stale")
        self.tool_error(self.plc("clarify", unit=line10["id"], snapshot=confirmed["snapshot"], answers={"language": "ld"}),
                  "устарел")
        self.tool_error(self.plc("start"), "устарел")
        self.assertEqual(self.scan()["errors"], [])
        again = self.payload(self.plc("start"))
        self.assertNotEqual(again["sources"], first["sources"])
        self.assertNotEqual(again["snapshot"], confirmed["snapshot"])
        self.assertEqual({u["line_id"]: u["ide"] for u in again["units"]}, {"10": "", "20": ""})
        self.assertEqual({u["line_id"]: u["id"] for u in again["units"]}, {k: v["id"] for k, v in units.items()})
        self.assertEqual({u["line_id"]: u["language"] for u in again["units"]}, {"10": "", "20": "ld"})
        facts = json.loads(pipeline.read_text(encoding="utf-8"))["facts"]["units"]
        self.assertFalse(next(u for u in facts if u["id"] == line10["id"]).get("language"))

    def test_conflicting_module_clarification_is_rejected_without_mutation(self):
        self.pdf([self.sheet(1, "TM241CE40T", [(100, 300, "I0")], [(100, 250, "10SQ1")]),
                  self.sheet(1, "TM3DI16", [(100, 300, "I7")], [(100, 250, "11SQ1")])])
        self.scan()
        first = self.payload(self.plc("start"))
        unit, = first["units"]
        question, = [q for q in unit["intake_questions"] if q["key"].startswith("modules:")]
        self.assertEqual(question["allowed_models"], ["TM3DI16"])
        self.assertEqual(unit["controller"], "TM241CE40T")
        options = {"unit": unit["id"], "snapshot": first["snapshot"]}
        self.tool_error(self.plc("clarify", **options, answers={"question": question["key"], "answer": ["TM3DI32K"]}),
                  "отсутствует среди кандидатов")
        self.assertEqual(self.payload(self.plc("read")), first)
        saved = self.payload(self.plc("clarify", **options, answers={"question": question["key"], "answer": ["TM3DI16"]}))
        self.assertEqual(saved["units"][0]["controller"], "TM241CE40T + TM3DI16")
        self.assertNotEqual(saved["snapshot"], first["snapshot"])
        self.assertEqual(self.payload(self.plc("read")), saved)

    def test_changed_drawing_invalidates_saved_choice_and_old_snapshot(self):
        page = self.sheet(1, "TM241CE40T", [(100, 300, "I0")], [(100, 250, "10SQ1")])
        self.pdf([page])
        self.scan()
        first = self.payload(self.plc("start"))
        unit, = first["units"]
        saved = self.payload(self.plc("clarify", unit=unit["id"], snapshot=first["snapshot"],
                                     answers={"language": "st"}))
        self.assertEqual(saved["units"][0]["language"], "st")
        self.assertEqual(self.payload(self.plc("read")), saved)

        self.pdf([page + [(300, 180, "Wiring revision B")]])
        self.assertEqual(self.payload(self.plc("read"))["status"], "stale")
        self.tool_error(self.plc("clarify", unit=unit["id"], snapshot=saved["snapshot"],
                                 answers={"language": "ld"}), "устарел")
        self.tool_error(self.plc("start"), "устарел")
        self.scan()
        rebuilt = self.payload(self.plc("start"))
        self.assertNotEqual(rebuilt["sources"], saved["sources"])
        self.assertNotEqual(rebuilt["snapshot"], saved["snapshot"])
        self.assertEqual(rebuilt["units"][0]["id"], unit["id"])
        self.assertFalse(rebuilt["units"][0]["language"])
        self.assertEqual(self.payload(self.plc("read")), rebuilt)
