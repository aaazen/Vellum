"""Mac worker contract: run inside an owner-only job directory, return result.json."""

import time
START = time.perf_counter()
import hashlib
import json
import tempfile
import os
import sys
from pathlib import Path
from threading import Lock

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from layout import MODEL, Layout, pdf, select
from provider import (
    BACKENDS,
    Problem,
    check,
    list_models,
    normalize_backend,
    probe_all,
    translate,
)
from render import build_reference_index, configure_font, replace, save_outputs

_WRITE_LOCK = Lock()


def write(folder, name, data):
    path = folder / name
    with _WRITE_LOCK:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)


class LayoutCache:
    """Store detector labels and rectangles only, per exact PDF and runtime."""
    def __init__(self, model_path, source, folder):
        self.model_path = model_path
        self.model = None
        self.boxes = {}
        self.hits = 0
        self.path = None
        if not folder.name.startswith("job-"):
            return
        try:
            with source.open("rb") as f:
                key = hashlib.file_digest(f, "sha256").hexdigest()
            cache = folder.parent / ("layout-" + ROOT.name)
            cache.mkdir(mode=0o700, exist_ok=True)
            self.path = cache / (key + ".json")
            if self.path.is_file() and self.path.stat().st_size < 8_000_000:
                raw = self.path.read_bytes()
                digest, data = raw.split(b"\n", 1)
                if hashlib.sha256(data).hexdigest().encode() == digest:
                    self.boxes = json.loads(data)
        except (OSError, ValueError):
            pass

    def predict(self, page):
        key = str(page.number)
        if key in self.boxes:
            self.hits += 1
            return [(name, pdf.Rect(box)) for name, box in self.boxes[key]]
        if self.model is None:
            self.model = Layout(self.model_path)
        boxes = self.model.predict(page)
        self.boxes[key] = [(name, list(box)) for name, box in boxes]
        return boxes

    def save(self):
        if not self.path or not self.model:
            return
        try:
            data = json.dumps(self.boxes, separators=(",", ":")).encode()
            if len(data) > 8_000_000:
                return
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
                f.write(hashlib.sha256(data).hexdigest().encode() + b"\n" + data)
            Path(f.name).replace(self.path)
            files = sorted(self.path.parent.glob("*.json"), key=lambda p:p.stat().st_mtime)
            for old in files[:-24]:
                old.unlink(missing_ok=True)
        except OSError:
            pass


def run(folder, model_path, provider=translate):
    timings = {}
    def elapsed():
        return round(time.perf_counter() - START, 3)

    options = json.loads((folder / "job.json").read_text())
    if options.get("probe"):
        return {"status": "probe", "backends": probe_all()}
    backend = normalize_backend(options.get("backend", "codex"))
    label = BACKENDS[backend]["name"]
    prefix = BACKENDS[backend]["prefix"]

    def status(msg):
        if msg.startswith(f"{label} 已提交"):
            timings.setdefault("first_submit", elapsed())
        write(folder, "progress.json", {"message": msg})

    def cancelled():
        return (folder / "cancel").exists()

    preview = options.get("formats") == ["preview"]
    if provider is translate and not preview:
        status(f"正在检查 {label} 登录")
        cli = check(backend)
    else:
        cli = None
    if options.get("check"):
        Layout(model_path)
        res = {"status": "ready", "message": f"本机版面模型和 {label} 登录正常。"}
        if backend == "antigravity" and cli:
            models = list_models(cli, backend)
            if models:
                res["models"] = models
        return res
    formats = options.get("formats", ["dual"])
    if not preview and (
        not isinstance(formats, list)
        or not formats
        or len(formats) != len(set(formats))
        or not set(formats) <= {"dual", "mono", "alternating", "columns"}
    ):
        raise Problem("无效的输出格式。")
    source = folder / "input.pdf"
    if source.stat().st_size > 300 * 1024**2:
        raise Problem("PDF 超过 300 MB。")
    with pdf.open(source) as orig, pdf.open(source) as doc:
        if doc.needs_pass or not doc.is_pdf:
            raise Problem("需要未加密的 PDF。")
        model = LayoutCache(model_path, source, folder)
        pages = []
        skipped = []
        def scan_pages():
            ended = False
            timings["layout_start"] = elapsed()
            for i, page in enumerate(doc):
                if cancelled():
                    raise Problem("已取消。")
                status(f"分析正文和图表 {i + 1}/{len(doc)}")
                if page.rotation or any(
                    a.type[0] == pdf.PDF_ANNOT_REDACT for a in page.annots()
                ):
                    skipped.append(i + 1)
                    pages.append(([], []))
                    continue
                paras, nums, ended, scan = select(page, model, ended)
                if scan or (not paras and not ended):
                    skipped.append(i + 1)
                pages.append((paras, nums))
                yield from paras
            model.save()
            timings["layout_end"] = elapsed()
            timings["cached_pages"] = model.hits
            model.model = None

        if preview or provider is not translate:
            paragraphs = list(scan_pages())
        else:
            paragraphs = scan_pages()
        if preview:
            for i, (paras, nums) in enumerate(pages):
                page = doc[i]
                for box, color in [(p.box, (0, 0.52, 0.36)) for p in paras] + [
                    (n.rect, (0.88, 0.35, 0.04)) for n in nums
                ]:
                    page.draw_rect(
                        box, color=color, fill=color, fill_opacity=0.13, width=0.65
                    )
            preview_name = f"{prefix}-preview.pdf"
            doc.save(folder / preview_name, garbage=3, deflate=True)
            return {
                "files": [preview_name],
                "status": "preview",
                "translated": 0,
                "total": len(paragraphs),
                "numbers": sum(len(ns) for _, ns in pages),
            }
        if not paragraphs:
            raise Problem("没有找到可安全翻译的英文正文。扫描件请先 OCR。")
        font = options.get("font", "default")
        latin_font = options.get("latinFont", "same")
        math_font = options.get("mathFont", "original")
        scale = options.get("scale", 100)
        configure_font(font, scale, latin=latin_font, math=math_font)
        settings = {}
        if provider is translate:
            settings = dict(
                workers=options.get("workers", 5),
                model=options.get("model", ""),
                effort=options.get("effort", "") if backend == "codex" else "",
                backend=backend,
            )
        results = provider(paragraphs, cli, status, cancelled, **settings)
        timings["translation_end"] = elapsed()
        paragraphs = [p for ps, _ in pages for p in ps]
        if font != "default" or latin_font != "same" or math_font != "same":
            status("正在嵌入译文字体")
            configure_font(
                font,
                scale,
                "".join(results.values()),
                latin=latin_font,
                math=math_font,
                source_doc=orig,
            )
        ref_index = build_reference_index(orig)
        done = set()
        for i, (paras, nums) in enumerate(pages):
            if cancelled():
                raise Problem("已取消。")
            status(f"回填译文 {i + 1}/{len(doc)}")
            done.update(
                replace(
                    doc[i],
                    paras,
                    [] if options.get("keepNumbers") else nums,
                    results,
                    ref_index=ref_index,
                )
            )
        if not done:
            raise Problem("未能安全回填译文。")
        dual_order = options.get("dualOrder", "en-zh")
        if dual_order not in ("en-zh", "zh-en"):
            raise Problem("无效的双语对照顺序。")
        status("正在保存和检查 PDF")
        files = save_outputs(
            orig, doc, folder, formats, prefix=prefix, dual_order=dual_order
        )
        missing = [p.key for p in paragraphs if p.key not in done]
        return {
            "timings": dict(timings, export_end=elapsed()),
            "status": "partial" if missing or skipped else "success",
            "files": files,
            "translated": len(done),
            "total": len(paragraphs),
            "untranslated": missing,
            "skipped": skipped,
            "numbers": sum(len(ns) for _, ns in pages),
        }


if __name__ == "__main__":
    os.umask(0o077)
    folder = Path(sys.argv[1]).resolve()
    try:
        result = run(folder, ROOT / MODEL)
    except Problem as e:
        result = {"status": "error", "message": str(e)}
    except Exception as e:
        result = {
            "status": "error",
            "message": f"处理失败 ({type(e).__name__})，请检查 PDF 和可用磁盘空间。",
        }
    write(folder, "result.json", result)
