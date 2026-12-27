"""Run with .venv/bin/python -B tests/test_vellum.py. No cloud requests."""

import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine"))
from layout import MODEL, Layout, Line, line_numbers, pdf, select
from provider import (
    AGY_SETTINGS,
    Problem,
    ask_antigravity,
    check,
    extract_agy_translations,
    list_models,
    normalize_backend,
    pack,
    parse_agy_models,
    parse_agy_stream,
    translate,
    validate,
)
from render import replace, save_outputs
from worker import run, write


class WorkerTests(unittest.TestCase):
    def test_numeric_sequences(self):
        for step in [1, 5, 10]:
            lines = [
                Line(pdf.Rect(32, 10 * i, 42, 10 * i + 6), str(15 + i * step), 6, False)
                for i in range(7)
            ]
            self.assertEqual(line_numbers(lines, 612, 10, []), set(range(7)))
            self.assertFalse(line_numbers(lines, 612, 10, [pdf.Rect(10, 0, 100, 100)]))
            self.assertFalse(line_numbers(lines[:2], 612, 10, []))

    def test_integrity(self):
        text = "Result [1] for mAP50 is 3.5."
        packed, locks = pack(text)
        self.assertIsNone(validate(text, "结果为3.5。", locks))
        self.assertIsNone(validate(text, "结果" + packed.replace("3.5", "3.6"), locks))
        self.assertIn("[1]", validate(text, "结果" + packed, locks))

    def test_retry_only_failed(self):
        seen = []

        def invoke(cli, rows, cancel):
            seen.append([r["id"] for r in rows])
            return [{"id": r["id"], "text": "译文 " + r["text"]} for r in rows[:1]]

        ps = [SimpleNamespace(key=k, text="Test") for k in ["a", "b"]]
        self.assertEqual(
            len(translate(ps, None, lambda x: None, lambda: False, invoke)), 2
        )
        self.assertEqual(seen, [["a", "b"], ["b"]])
        with self.assertRaises(Problem):
            translate(ps, None, lambda x: None, lambda: True, invoke)

    def test_parallel_order_and_model(self):
        from threading import Barrier
        barrier = Barrier(2, timeout=4)
        def invoke(cli, rows, cancel, model):
            self.assertEqual(model, "demo-id")
            barrier.wait()
            return [dict(id=r["id"], text="译文 " + r["text"]) for r in reversed(rows)]
        ps = [SimpleNamespace(key=str(i), text=f"Test {i}") for i in range(24)]
        out = translate(ps, None, lambda _: None, lambda: False, invoke,
                        model="demo-id", workers=2)
        self.assertEqual(list(out), [p.key for p in ps])
        self.assertEqual(out["13"], "译文 Test 13")
        for opts in [dict(workers=0), dict(workers=9), dict(model="--bad")]:
            with self.assertRaises(Problem):
                translate(ps, None, lambda _: None, lambda: False, invoke, **opts)

    def test_pipeline_starts_before_end_of_scan(self):
        from threading import Event
        started = Event()
        batches = []

        def feed():
            for i in range(13):
                if i == 12:
                    self.assertTrue(started.wait(5))
                yield SimpleNamespace(key=str(i), text="Body")

        def invoke(cli, rows, cancel):
            batches.append(len(rows))
            started.set()
            return [dict(id=r["id"], text="正文") for r in rows]

        out = translate(feed(), None, lambda _: None, lambda: False, invoke, workers=1)
        self.assertEqual(batches, [12, 1])
        self.assertEqual(len(out), 13)

    def test_layout_cache_identity_and_damage(self):
        from worker import LayoutCache
        with tempfile.TemporaryDirectory() as tmp, patch("worker.Layout") as layout:
            folder = Path(tmp) / "job-test"
            folder.mkdir()
            source = folder / "input.pdf"
            source.write_bytes(b"version1")
            page = SimpleNamespace(number=0)
            boxes = [("figure", pdf.Rect(1, 2, 3, 4))]
            layout.return_value.predict.return_value = boxes
            model = LayoutCache(None, source, folder)
            model.predict(page)
            model.save()
            self.assertEqual(LayoutCache(None, source, folder).predict(page), boxes)
            self.assertEqual(layout.call_count, 1)
            model.path.write_bytes(b"incomplete")
            LayoutCache(None, source, folder).predict(page)
            self.assertEqual(layout.call_count, 2)
            model.save()
            source.write_bytes(b"version2")
            LayoutCache(None, source, folder).predict(page)
            self.assertEqual(layout.call_count, 3)

    def test_fonts(self):
        import render
        self.addCleanup(render.configure_font, "default", 100, "", "same")
        text = "翻译测试 YOLO 2026 [1]"
        for key, (path, _) in render.FACES.items():
            if not Path(path).expanduser().is_file():
                continue
            render.configure_font(key, 110, text)
            with pdf.open() as doc:
                page = doc.new_page()
                writer = pdf.TextWriter(page.rect)
                writer.append((30, 50), text, font=render.FONT)
                writer.write_text(page)
                self.assertEqual(page.get_text().strip(), text)
        for latin_key, (path, _) in render.LATIN_FACES.items():
            if not Path(path).expanduser().is_file():
                continue
            render.configure_font("default", 100, text, latin=latin_key)
            runs = render.split_runs(text)
            self.assertGreaterEqual(len(runs), 2)
            self.assertTrue(any(f is render.LATIN_FONT for _, f in runs))
            self.assertTrue(any(f is render.FONT for _, f in runs))
            with pdf.open() as doc:
                page = doc.new_page()
                para = SimpleNamespace(
                    key="p0-0",
                    box=pdf.Rect(40, 40, 320, 90),
                    lines=[SimpleNamespace(rect=pdf.Rect(40, 45, 220, 58), size=10)],
                )
                rendered = replace(page, [para], [], {"p0-0": text})
                self.assertEqual(rendered, ["p0-0"])
                self.assertEqual(page.get_text().strip(), text)
        with self.assertRaises(Problem):
            render.configure_font("default", 100, text, latin="nonexistent")

    def test_output_modes(self):
        with tempfile.TemporaryDirectory() as tmp, pdf.open() as a, pdf.open() as b:
            for doc in [a, b]:
                doc.new_page().insert_text((80, 100), "Source")
            files = save_outputs(
                a, b, Path(tmp), ["mono", "dual", "alternating", "columns"]
            )
            for name, n in zip(files, [1, 1, 2, 2]):
                with pdf.open(Path(tmp) / name) as doc:
                    self.assertEqual(len(doc), n)

    def test_dual_keeps_last_page_when_mono_compacts_objects(self):
        with tempfile.TemporaryDirectory() as tmp, pdf.open() as a, pdf.open() as b:
            for doc in (a, b):
                doc.new_page().insert_text((80, 100), "Body")
                doc.new_page().insert_text((80, 100), "References")
            last = b[-1]
            last.add_redact_annot(pdf.Rect(10, 10, 20, 20))
            last.apply_redactions()
            files = save_outputs(a, b, Path(tmp), ["mono", "dual"])
            self.assertEqual(files, ["Codex-mono.pdf", "Codex-dual.pdf"])
            with pdf.open(Path(tmp) / files[1]) as dual:
                self.assertEqual(dual[-1].get_text().count("References"), 2)

    def test_preview_is_local(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write(folder, "job.json", {"formats": ["preview"]})
            with pdf.open() as doc:
                doc.new_page().insert_text(
                    (70, 350), "This is a test for the preview function."
                )
                doc.save(folder / "input.pdf")
            with (
                patch("worker.check", side_effect=AssertionError),
                patch("worker.Layout") as model,
            ):
                model.return_value.predict.return_value = [
                    ("plain text", pdf.Rect(65, 330, 290, 360))
                ]
                self.assertEqual(run(folder, None)["total"], 1)
                self.assertTrue((folder / "Codex-preview.pdf").exists())

    def test_antigravity_parsing(self):
        ndjson = "\n".join(
            [
                json.dumps({"event": "init", "conversation_id": "c1"}),
                json.dumps({"event": "step_update", "step_update": {"state": "DONE"}}),
                json.dumps(
                    {
                        "event": "result",
                        "result": {
                            "status": "SUCCESS",
                            "structured_output": {
                                "translations": [{"id": "p1", "text": "中文译文"}]
                            },
                            "response": '{"translations":[{"id":"p1","text":"中文译文"}]}',
                        },
                    }
                ),
            ]
        ).encode()
        parsed = parse_agy_stream(ndjson)
        self.assertEqual(
            extract_agy_translations(parsed), [{"id": "p1", "text": "中文译文"}]
        )
        fenced = {
            "status": "SUCCESS",
            "response": '```json\n{"translations":[{"id":"p2","text":"第二段"}]}\n```',
        }
        self.assertEqual(
            extract_agy_translations(fenced), [{"id": "p2", "text": "第二段"}]
        )
        models_out = (
            "Available models:\n"
            "gemini-4-neon-high            Gemini Neon (High)\n"
            "gemini-helium-medium          Gemini Helium (Medium)\n"
            "gemini-helium-medium          Duplicate\n"
            "invalid line without slug\n"
        )
        self.assertEqual(
            parse_agy_models(models_out),
            [
                {"slug": "gemini-4-neon-high", "label": "Gemini Neon (High)"},
                {"slug": "gemini-helium-medium", "label": "Gemini Helium (Medium)"},
            ],
        )
        with self.assertRaises(Problem):
            normalize_backend("unknown")

    def test_antigravity_cli_check_models_and_ask(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "agy"
            capture = Path(tmp) / "capture.json"
            fake.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "args = sys.argv[1:]\n"
                "if args == ['login', '--status']:\n"
                "    mode = os.environ.get('FAKE_LOGIN', 'ok')\n"
                "    if mode == 'ok':\n"
                "        print('Signed in')\n"
                "        sys.exit(0)\n"
                "    if mode == 'old':\n"
                "        print('unknown flag: --status', file=sys.stderr)\n"
                "        sys.exit(2)\n"
                "    print('not authenticated', file=sys.stderr)\n"
                "    sys.exit(1)\n"
                "if args == ['models']:\n"
                "    print('gemini-helium-medium   Gemini Helium (Medium)')\n"
                "    print('gemini-4-neon-high     Gemini Neon (High)')\n"
                "    sys.exit(0)\n"
                "stdin_text = sys.stdin.read()\n"
                f"open({str(capture)!r}, 'w').write(json.dumps({{'args': args, 'stdin': stdin_text, 'cwd_files': os.listdir('.')}}))\n"
                "req = json.loads(stdin_text.strip())\n"
                "content = req['message']['content']\n"
                "if 'ERR_MODEL' in content:\n"
                "    print(json.dumps({'event': 'result', 'result': {'status': 'ERROR', 'error': 'invalid model selection: model bad is not recognized'}}))\n"
                "    sys.exit(1)\n"
                "if 'ERR_QUOTA' in content:\n"
                "    print(json.dumps({'event': 'result', 'result': {'status': 'ERROR', 'error': 'quota exceeded 429'}}))\n"
                "    sys.exit(1)\n"
                "if 'ERR_AUTH' in content:\n"
                "    print(json.dumps({'event': 'result', 'result': {'status': 'ERROR', 'error': 'authentication required'}}))\n"
                "    sys.exit(1)\n"
                "if 'ERR_FLAG' in content:\n"
                "    print('unknown flag: --settings', file=sys.stderr)\n"
                "    sys.exit(2)\n"
                "print(json.dumps({'event': 'init', 'conversation_id': 'c-test'}))\n"
                "print(json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'structured_output': {'translations': [{'id': 'p1', 'text': '中文测试 42'}]}}})\n"
                ")\n"
            )
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)

            with patch("provider.executable", return_value=str(fake)):
                self.assertEqual(check("antigravity"), str(fake))
                self.assertEqual(
                    list_models(str(fake), "antigravity"),
                    [
                        {
                            "slug": "gemini-helium-medium",
                            "label": "Gemini Helium (Medium)",
                        },
                        {
                            "slug": "gemini-4-neon-high",
                            "label": "Gemini Neon (High)",
                        },
                    ],
                )
                with patch("provider.environment", return_value={"FAKE_LOGIN": "fail"}):
                    with self.assertRaises(Problem) as ctx:
                        check("antigravity")
                    self.assertIn("agy login", str(ctx.exception))
                with patch("provider.environment", return_value={"FAKE_LOGIN": "old"}):
                    with self.assertRaises(Problem) as ctx:
                        check("antigravity")
                    self.assertIn("agy update", str(ctx.exception))

            rows = ask_antigravity(
                str(fake),
                [{"id": "p1", "text": "English test 42"}],
                lambda: False,
                model="gemini-helium-medium",
            )
            self.assertEqual(rows, [{"id": "p1", "text": "中文测试 42"}])
            recorded = json.loads(capture.read_text())
            self.assertEqual(recorded["cwd_files"], [])
            args = recorded["args"]
            self.assertIn("--input-format", args)
            self.assertIn("stream-json", args)
            self.assertIn("--output-format", args)
            self.assertIn("--sandbox", args)
            self.assertIn("--disable-slash-commands", args)
            self.assertIn("--json-schema", args)
            self.assertIn("--model", args)
            self.assertEqual(args[args.index("--model") + 1], "gemini-helium-medium")
            settings_arg = json.loads(args[args.index("--settings") + 1])
            self.assertEqual(settings_arg, AGY_SETTINGS)
            self.assertEqual(settings_arg["toolPermission"], "strict")
            self.assertIn("command(*)", settings_arg["permissions"]["deny"])
            self.assertIn("read_file(*)", settings_arg["permissions"]["deny"])
            self.assertIn("write_file(*)", settings_arg["permissions"]["deny"])

            for marker, expected in [
                ("ERR_MODEL", "无法使用所选模型"),
                ("ERR_QUOTA", "额度或速率受限"),
                ("ERR_AUTH", "agy login"),
                ("ERR_FLAG", "agy update"),
            ]:
                with self.assertRaises(Problem) as ctx:
                    ask_antigravity(
                        str(fake), [{"id": "p1", "text": marker}], lambda: False
                    )
                self.assertIn(expected, str(ctx.exception))

    def test_antigravity_worker_check_preview_and_translate(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "check"
            folder.mkdir()
            write(folder, "job.json", {"check": True, "backend": "antigravity"})
            with (
                patch("worker.check", return_value="/fake/agy") as m_check,
                patch(
                    "worker.list_models",
                    return_value=[{"slug": "gemini-helium-medium", "label": "Helium"}],
                ),
                patch("worker.Layout"),
            ):
                res = run(folder, None)
                m_check.assert_called_once_with("antigravity")
                self.assertEqual(res["status"], "ready")
                self.assertIn("Antigravity", res["message"])
                self.assertEqual(res["models"][0]["slug"], "gemini-helium-medium")

            prev_dir = Path(tmp) / "preview"
            prev_dir.mkdir()
            write(
                prev_dir,
                "job.json",
                {"formats": ["preview"], "backend": "antigravity"},
            )
            with pdf.open() as doc:
                doc.new_page().insert_text(
                    (70, 350), "This is a test for Antigravity preview."
                )
                doc.save(prev_dir / "input.pdf")
            with (
                patch("worker.check", side_effect=AssertionError),
                patch("worker.Layout") as model,
            ):
                model.return_value.predict.return_value = [
                    ("plain text", pdf.Rect(65, 330, 290, 360))
                ]
                res = run(prev_dir, None)
                self.assertEqual(res["files"], ["Antigravity-preview.pdf"])
                self.assertTrue((prev_dir / "Antigravity-preview.pdf").exists())

            trans_dir = Path(tmp) / "translate"
            trans_dir.mkdir()
            write(
                trans_dir,
                "job.json",
                {
                    "formats": ["mono", "dual"],
                    "backend": "antigravity",
                    "model": "gemini-helium-medium",
                    "workers": 1,
                },
            )
            with pdf.open() as doc:
                doc.new_page().insert_text(
                    (70, 350), "This is a test paragraph for Antigravity."
                )
                doc.save(trans_dir / "input.pdf")
            seen_progress = []

            def fake_session_ask(self_sess, rows, cancel, retry=False):
                self.assertEqual(self_sess.cli, "/fake/agy")
                self.assertEqual(self_sess.model, "gemini-helium-medium")
                return [{"id": r["id"], "text": "这是 Antigravity 测试译文。"} for r in rows]

            with (
                patch("worker.check", return_value="/fake/agy"),
                patch("worker.Layout") as model,
                patch("provider.AgySession.ask", new=fake_session_ask),
            ):
                model.return_value.predict.return_value = [
                    ("plain text", pdf.Rect(65, 330, 320, 360))
                ]
                orig_write = write

                def spy_write(f, name, data):
                    if name == "progress.json":
                        seen_progress.append(data["message"])
                    return orig_write(f, name, data)

                with patch("worker.write", side_effect=spy_write):
                    res = run(trans_dir, None)
                self.assertEqual(res["status"], "success")
                self.assertEqual(
                    res["files"], ["Antigravity-mono.pdf", "Antigravity-dual.pdf"]
                )
                self.assertTrue((trans_dir / "Antigravity-mono.pdf").exists())
                self.assertTrue((trans_dir / "Antigravity-dual.pdf").exists())
                self.assertTrue(
                    any(m.startswith("Antigravity 已提交") for m in seen_progress)
                )

    def test_probe_worker_returns_both_backends_without_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "probe"
            folder.mkdir()
            write(folder, "job.json", {"probe": True})
            fake_probe = {
                "codex": {"ok": True, "summary": "已连接（ChatGPT 登录）", "models": []},
                "antigravity": {
                    "ok": True,
                    "summary": "已连接（user@example.com）",
                    "models": [{"slug": "gemini-helium-medium", "label": "Helium"}],
                },
            }
            with (
                patch("worker.probe_all", return_value=fake_probe),
                patch("worker.Layout", side_effect=AssertionError),
            ):
                res = run(folder, None)
                self.assertEqual(res["status"], "probe")
                self.assertTrue(res["backends"]["codex"]["ok"])
                self.assertTrue(res["backends"]["antigravity"]["ok"])
                self.assertEqual(
                    res["backends"]["antigravity"]["models"][0]["slug"],
                    "gemini-helium-medium",
                )

    def test_agy_session_reuses_single_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "agy"
            pids_file = Path(tmp) / "pids.txt"
            fake.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "turn = 0\n"
                "for line in sys.stdin:\n"
                "    line = line.strip()\n"
                "    if not line:\n"
                "        continue\n"
                "    turn += 1\n"
                f"    open({str(pids_file)!r}, 'a').write(str(os.getpid()) + '\\n')\n"
                "    req = json.loads(line)\n"
                "    body = req['message']['content']\n"
                "    arr = json.loads(body[body.index('['):])\n"
                "    # Force a retry on the first turn by omitting the last item once\n"
                "    subset = arr[:-1] if (turn == 1 and len(arr) > 1) else arr\n"
                "    out = [{'id': r['id'], 'text': '译文 ' + r['text']} for r in subset]\n"
                "    print(json.dumps({'event': 'result', 'result': {'status': 'SUCCESS', 'structured_output': {'translations': out}}}), flush=True)\n"
            )
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            ps = [SimpleNamespace(key=f"p{i}", text=f"Body paragraph {i}") for i in range(18)]
            res = translate(
                ps, str(fake), lambda _: None, lambda: False, workers=1, backend="antigravity"
            )
            self.assertEqual(len(res), 18)
            pids = pids_file.read_text().strip().splitlines()
            # 18 paragraphs -> 3 batches of 6 (batch 1 retries once) = 4 turns in 1 PID
            self.assertEqual(len(pids), 4)
            self.assertEqual(len(set(pids)), 1)

    def test_dropcap_inline_formula_indent_and_flow(self):
        import render
        self.addCleanup(render.configure_font, "default", 100, "", "same")
        render.configure_font("default", 100, "", "same")
        with pdf.open() as doc:
            page = doc.new_page(width=612, height=792)
            # Drop cap + 2 lines + inline superscript (placed in body region y > 0.21*h)
            page.insert_text((50, 322), "U", fontsize=28)
            page.insert_text((74, 308), "NMANNED aerial vehicles offer flexibility", fontsize=10)
            page.insert_text((74, 322), "and feature F in R", fontsize=10)
            page.insert_text((166, 318), "CxHxW", fontsize=6.5)
            page.insert_text((50, 336), "for modern aerial object detection tasks.", fontsize=10)
            # Adjacent second paragraph right below
            page.insert_text((62, 352), "Second paragraph starts immediately below", fontsize=10)
            page.insert_text((50, 366), "with additional experimental analysis here.", fontsize=10)

            model = SimpleNamespace(
                predict=lambda _: [
                    ("plain text", pdf.Rect(45, 294, 305, 340)),
                    ("plain text", pdf.Rect(45, 342, 305, 374)),
                ]
            )
            ps, _, _, _ = select(page, model, False)
            self.assertEqual(len(ps), 2)
            self.assertTrue(ps[0].text.startswith("UNMANNED"))
            self.assertTrue(render.should_indent(ps[0]))
            self.assertFalse(render.should_indent(SimpleNamespace(lines=ps[0].lines, text="continuation text")))

            done = replace(
                page,
                ps,
                [],
                {
                    ps[0].key: "无人机具备灵活机动性并在特征空间中完成航拍目标检测任务。",
                    ps[1].key: "第二段紧随其后给出进一步的实验分析与结论。",
                },
            )
            self.assertEqual(len(done), 2)
            txt = page.get_text()
            self.assertNotIn("NMANNED", txt)
            self.assertNotIn("CxHxW", txt)
            self.assertIn("无人机", txt)
            self.assertIn("第二段", txt)

    def test_inline_scripts_extracted_locked_and_rendered(self):
        import render
        self.addCleanup(render.configure_font, "default", 100, "", "same")
        render.configure_font("default", 100, "", "same")
        # 1. Provider locks inline script formulas cleanly
        sample = "Feature X_{i} in R^{C//G×H×W} uses g^{i×i} and A_{rf} with [X_{1}, X_{2}]."
        packed, locks = pack(sample)
        self.assertIn("X_{i}", locks.values())
        self.assertIn("R^{C//G×H×W}", locks.values())
        self.assertIn("g^{i×i}", locks.values())
        self.assertIn("A_{rf}", locks.values())
        self.assertIn("[X_{1}, X_{2}]", locks.values())
        restored = validate(sample, "特征 " + packed, locks)
        self.assertIsNotNone(restored)
        self.assertIn("R^{C//G×H×W}", restored)
        # 2. Renderer draws superscript higher and subscript lower at smaller font size
        with pdf.open() as doc:
            page = doc.new_page(width=400, height=200)
            para = SimpleNamespace(
                key="p1-1",
                text=sample,
                box=pdf.Rect(40, 40, 340, 120),
                lines=[SimpleNamespace(rect=pdf.Rect(40, 45, 320, 58), size=10)],
            )
            replace(page, [para], [], {"p1-1": "特征 X_{i} ∈ R^{C//G×H×W} 与 A_{rf}。"})
            spans = [
                s
                for b in page.get_text("dict")["blocks"]
                for l in b.get("lines", [])
                for s in l["spans"]
                if s["text"].strip()
            ]
            base_span = next(s for s in spans if "R" in s["text"] and "C//G" not in s["text"])
            sup_span = next(s for s in spans if "C//G" in s["text"])
            sub_span = next(s for s in spans if "rf" in s["text"])
            self.assertLess(sup_span["size"], base_span["size"] * 0.8)
            self.assertLess(sub_span["size"], base_span["size"] * 0.8)
            self.assertLess(sup_span["origin"][1], base_span["origin"][1] - 1.5)
            self.assertGreater(sub_span["origin"][1], base_span["origin"][1] + 0.5)

    def test_reference_hyperlinks_relocated_and_preserved(self):
        import render
        self.addCleanup(render.configure_font, "default", 100, "", "same")
        render.configure_font("default", 100, "", "same")
        with tempfile.TemporaryDirectory() as tmp, pdf.open() as orig, pdf.open() as trans:
            for d in (orig, trans):
                p0 = d.new_page(width=600, height=800)
                p0.insert_text((50, 100), "We follow protocols [1] and [2] on COCO.", fontsize=10)
                p1 = d.new_page(width=600, height=800)
                p1.insert_text((50, 80), "References", fontsize=12)
                p1.insert_text((50, 110), "[1] Redmon et al. YOLO 2016.", fontsize=9)
                p1.insert_text((50, 130), "[2] Bochkovskiy et al. YOLOv4 2020.", fontsize=9)
            # Only add an original link on [1]; [2] tests automatic ref_index fallback.
            orig[0].insert_link(
                {
                    "kind": pdf.LINK_GOTO,
                    "from": pdf.Rect(142, 88, 158, 102),
                    "page": 1,
                    "to": pdf.Point(50, 106),
                }
            )
            trans[0].insert_link(
                {
                    "kind": pdf.LINK_GOTO,
                    "from": pdf.Rect(142, 88, 158, 102),
                    "page": 1,
                    "to": pdf.Point(50, 106),
                }
            )
            ref_idx = render.build_reference_index(orig)
            self.assertIn("1", ref_idx)
            self.assertIn("2", ref_idx)
            para = SimpleNamespace(
                key="p1-1",
                text="We follow protocols [1] and [2] on COCO.",
                box=pdf.Rect(45, 86, 300, 115),
                lines=[SimpleNamespace(rect=pdf.Rect(50, 90, 260, 103), size=10)],
            )
            replace(
                trans[0],
                [para],
                [],
                {"p1-1": "我们在 COCO 上遵循既有协议 [1] 与 [2]。"},
                ref_index=ref_idx,
            )
            mono_links = trans[0].get_links()
            self.assertEqual(len(mono_links), 2)
            self.assertTrue(all(lk["page"] == 1 for lk in mono_links))
            files = save_outputs(
                orig, trans, Path(tmp), ["mono", "dual", "alternating", "columns"]
            )
            with pdf.open(Path(tmp) / files[1]) as dual:
                dual_links = dual[0].get_links()
                # 1 link on original left half + 2 links on translated right half
                self.assertEqual(len(dual_links), 3)
                right_links = [lk for lk in dual_links if lk["from"].x0 >= 600]
                self.assertEqual(len(right_links), 2)
                self.assertTrue(all(lk["page"] == 1 and lk["to"].x >= 600 for lk in right_links))
            with pdf.open(Path(tmp) / files[2]) as alt:
                # Page 0 is orig (dest page 2), page 1 is trans (dest page 3)
                self.assertEqual([lk["page"] for lk in alt[0].get_links()], [2])
                self.assertEqual([lk["page"] for lk in alt[1].get_links()], [3, 3])
            with pdf.open(Path(tmp) / files[3]) as cols:
                # Page 0 is left column of orig page 0 (contains all 3 links)
                col_links = cols[0].get_links()
                self.assertEqual(len(col_links), 3)
                self.assertTrue(all(lk["page"] == 2 for lk in col_links))

    def test_math_font_options_and_original_extraction(self):
        import render
        self.addCleanup(render.configure_font, "default", 100, "", "same", "same")
        sample = "特征 X_{i} ∈ R^{C//G×H×W} 与 g^{i×i}。"
        for math_key in ("same", "stix", "times", "georgia", "palatino", "charter"):
            if math_key in render.MATH_FACES and not all(
                Path(fp).expanduser().is_file() for fp, _ in render.MATH_FACES[math_key]
            ):
                continue
            render.configure_font("default", 100, sample, latin="same", math=math_key)
            with pdf.open() as doc:
                page = doc.new_page(width=420, height=200)
                para = SimpleNamespace(
                    key="p1-1",
                    text=sample,
                    box=pdf.Rect(40, 40, 360, 120),
                    lines=[SimpleNamespace(rect=pdf.Rect(40, 45, 320, 58), size=10)],
                )
                self.assertEqual(replace(page, [para], [], {"p1-1": sample}), ["p1-1"])
                txt = page.get_text()
                self.assertIn("特征", txt)
                self.assertIn("C//G", txt)
        with self.assertRaises(Problem):
            render.configure_font("default", 100, sample, math="unknown_math_font")
        archive_pdf = ROOT / "server/translated/1.5-Winter-YOLO.pdf"
        if archive_pdf.exists():
            with pdf.open(archive_pdf) as src:
                by_name, by_role = render.extract_doc_math_fonts(src)
                self.assertTrue(any("CMMI" in k for k in by_name))
                self.assertTrue(by_role["italic"])
                self.assertTrue(by_role["sym"])

    def test_superscript_fraction_extract_lock_and_render(self):
        import render
        self.addCleanup(render.configure_font, "default", 100, "", "same", "same")
        with pdf.open() as doc:
            page = doc.new_page(width=612, height=792)
            # Line 1 above fraction line (ensure numerator does NOT bleed into it)
            page.insert_text((312, 356), "the kernel size is K x K.", fontsize=10)
            # Line 2 with R^{\frac{ac}{r}xhxw}
            page.insert_text((312, 370), "feature X in R", fontsize=10)
            page.insert_text((385, 363.5), "ac", fontsize=5)
            page.draw_line(pdf.Point(384, 364.6), pdf.Point(394, 364.6), width=0.4)
            page.insert_text((387, 369.0), "r", fontsize=5)
            page.insert_text((396, 366.4), "xhxw", fontsize=7)
            page.insert_text((422, 370), "and output features.", fontsize=10)

            model = SimpleNamespace(
                predict=lambda _: [("plain text", pdf.Rect(308, 344, 560, 378))]
            )
            ps, _, _, _ = select(page, model, False)
            self.assertEqual(len(ps), 1)
            self.assertIn("K x K", ps[0].text)
            self.assertNotIn("K_{ac}", ps[0].text)
            self.assertIn("\\frac{ac}{r}", ps[0].text)
            self.assertIn("R^{\\frac{ac}{r}", ps[0].text)
            self.assertEqual(len(ps[0].frac_bars), 1)

            packed, locks = pack(ps[0].text)
            self.assertTrue(any("\\frac{ac}{r}" in v for v in locks.values()))
            zh = "卷积核大小为 K x K，特征 " + packed.split("feature ", 1)[1]
            restored = validate(ps[0].text, zh, locks)
            self.assertIsNotNone(restored)

            render.configure_font("default", 100, restored, latin="same", math="stix")
            done = replace(page, ps, [], {ps[0].key: restored})
            self.assertEqual(done, [ps[0].key])
            # New stacked fraction draws a vector fraction bar + num/den text
            txt = page.get_text()
            self.assertIn("ac", txt)
            self.assertIn("r", txt)
            self.assertGreaterEqual(len(page.get_drawings()), 2)

    def test_codex_effort_forwarding_and_validation(self):
        import provider
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "codex"
            capture = Path(tmp) / "args.json"
            fake.write_text(
                f"#!{sys.executable}\n"
                "import json, sys\n"
                f"open({str(capture)!r}, 'w').write(json.dumps(sys.argv[1:]))\n"
                "print(json.dumps({'translations': [{'id': 'p1', 'text': '译文测试'}]}))\n"
            )
            fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
            rows = provider.ask_codex(
                str(fake),
                [{"id": "p1", "text": "Hello"}],
                lambda: False,
                model="gpt-6.3-astra",
                effort="medium",
            )
            self.assertEqual(rows, [{"id": "p1", "text": "译文测试"}])
            args = json.loads(capture.read_text())
            self.assertIn("--model", args)
            self.assertEqual(args[args.index("--model") + 1], "gpt-6.3-astra")
            self.assertIn("--effort", args)
            self.assertEqual(args[args.index("--effort") + 1], "medium")
            with self.assertRaises(Problem):
                translate(
                    [SimpleNamespace(key="p1", text="Hello")],
                    str(fake),
                    lambda _: None,
                    lambda: False,
                    effort="--bad",
                    backend="codex",
                )
            models = list_models(None, "codex")
            if models:
                self.assertIn("label", models[0])
                self.assertTrue(any("@" in m["slug"] for m in models))
            # Combined slug@effort form is split cleanly by translate()
            capture.unlink(missing_ok=True)
            out = translate(
                [SimpleNamespace(key="p1", text="Hello")],
                str(fake),
                lambda _: None,
                lambda: False,
                model="gpt-6.3-astra@high",
                backend="codex",
                workers=1,
            )
            self.assertEqual(out, {"p1": "译文测试"})
            args2 = json.loads(capture.read_text())
            self.assertEqual(args2[args2.index("--model") + 1], "gpt-6.3-astra")
            self.assertEqual(args2[args2.index("--effort") + 1], "high")

    def test_dual_order_zh_en_swaps_sides_and_links(self):
        with tempfile.TemporaryDirectory() as tmp, pdf.open() as orig, pdf.open() as trans:
            orig.new_page(width=600, height=800).insert_text((50, 100), "EnglishOriginal", fontsize=10)
            orig.new_page(width=600, height=800).insert_text((50, 100), "OrigRef", fontsize=10)
            orig[0].insert_link(
                {
                    "kind": pdf.LINK_GOTO,
                    "from": pdf.Rect(50, 88, 120, 102),
                    "page": 1,
                    "to": pdf.Point(50, 96),
                }
            )
            trans.new_page(width=600, height=800).insert_text((50, 100), "ChineseTranslation", fontsize=10)
            trans.new_page(width=600, height=800).insert_text((50, 100), "TransRef", fontsize=10)
            trans[0].insert_link(
                {
                    "kind": pdf.LINK_GOTO,
                    "from": pdf.Rect(50, 88, 140, 102),
                    "page": 1,
                    "to": pdf.Point(50, 96),
                }
            )
            files = save_outputs(
                orig, trans, Path(tmp), ["dual", "columns"], dual_order="zh-en"
            )
            with pdf.open(Path(tmp) / files[0]) as dual:
                left_txt = dual[0].get_text(clip=pdf.Rect(0, 0, 600, 800))
                right_txt = dual[0].get_text(clip=pdf.Rect(600, 0, 1200, 800))
                self.assertIn("ChineseTranslation", left_txt)
                self.assertIn("EnglishOriginal", right_txt)
                lks = dual[0].get_links()
                left_lks = [lk for lk in lks if lk["from"].x0 < 600]
                right_lks = [lk for lk in lks if lk["from"].x0 >= 600]
                self.assertEqual(len(left_lks), 1)
                self.assertEqual(len(right_lks), 1)
                self.assertLess(left_lks[0]["to"].x, 600)
                self.assertGreaterEqual(right_lks[0]["to"].x, 600)
            with pdf.open(Path(tmp) / files[1]) as cols:
                left_col = cols[0].get_text(clip=pdf.Rect(0, 0, 300, 800))
                right_col = cols[0].get_text(clip=pdf.Rect(300, 0, 600, 800))
                self.assertIn("ChineseTranslation", left_col)
                self.assertIn("EnglishOriginal", right_col)
            with self.assertRaises(Problem):
                save_outputs(orig, trans, Path(tmp), ["dual"], dual_order="bad")

    def test_build_resolve_weights_supports_custom_and_env(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import build as vellum_build

        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / "custom_layout.onnx"
            fake.write_bytes(b"fake-onnx-weights")
            with self.assertRaises(RuntimeError):
                vellum_build.resolve_weights(explicit_path=str(fake), allow_custom_model=False)
            resolved = vellum_build.resolve_weights(explicit_path=str(fake), allow_custom_model=True)
            self.assertEqual(resolved, fake.resolve())

    @unittest.skipUnless(
        (ROOT / "server/translated/1.5-Winter-YOLO.pdf").exists(),
        "Private archive not bundled",
    )
    def test_archive(self):
        sys.path.insert(0, str(ROOT / "tools"))
        import build as vellum_build

        folder = ROOT / "server/translated"
        model = Layout(vellum_build.resolve_weights(auto_download=False))
        with pdf.open(folder / "1.5-Winter-YOLO.pdf") as doc:
            ended = False
            numbers = []
            for page in doc:
                ps, ns, ended, _ = select(page, model, ended)
                numbers.extend(int(n.text) for n in ns)
                if page.number == 7:
                    self.assertFalse(ps)
                    replace(page, ps, ns, {})
                    with tempfile.TemporaryDirectory() as tmp, pdf.open(doc.name) as src:
                        save_outputs(src, doc, Path(tmp), ["mono", "dual"])
                        with pdf.open(Path(tmp) / "Codex-dual.pdf") as dual, pdf.open(
                            Path(tmp) / "Codex-mono.pdf"
                        ) as mono:
                            for original, single, pair in zip(src, mono, dual):
                                w, h = original.rect.width, original.rect.height
                                self.assertEqual(
                                    single.get_text(),
                                    pair.get_text(clip=pdf.Rect(w, 0, w * 2, h)),
                                )
                if page.number == 1:
                    self.assertTrue(ps)
                    self.assertNotIn("LCRefiner65", " ".join(p.text for p in ps))
                if page.number in (3, 5):
                    rect = pdf.Rect(0, 0, 612, 373 if page.number == 3 else 383)
                    before = page.get_pixmap(clip=rect).samples
                    self.assertTrue(ps)
                    replace(page, ps, ns, {p.key: "中文测试" for p in ps})
                    self.assertEqual(before, page.get_pixmap(clip=rect).samples)
            self.assertEqual(sorted(numbers), list(range(1, 543)))
        with pdf.open(next(folder.glob("DPPNet*com).pdf"))) as doc:
            for page in [doc[7], doc[8]]:
                ps, ns, _, _ = select(page, model)
                self.assertFalse(ns)
                self.assertTrue(ps)


if __name__ == "__main__":
    unittest.main()
