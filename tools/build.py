"""Build a self-contained Vellum Zotero Mac XPI from the pinned local .venv."""

import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugin"
ENGINE = ROOT / "engine"
DEPS = {
    "fonttools": "4.60.1",
    "numpy": "2.3.4",
    "onnxruntime": "1.23.2",
    "pymupdf": "1.25.2",
    "pillow": "11.3.0",
}
MODEL = "doclayout_yolo_docstructbench_imgsz1024.onnx"
MODEL_SHA = "fece9af02f618b603ff7921ccec6861d13e7e1f9830e091dfb7e8ad9311e5b21"
DEFAULT_MODEL_CACHE = Path.home() / ".cache/vellum/models" / MODEL
LEGACY_MODEL_CACHES = [
    Path.home() / ".cache/babeldoc/models" / MODEL,
]
MODEL_URLS = [
    f"https://huggingface.co/wybxc/DocLayout-YOLO-DocStructBench-onnx/resolve/main/{MODEL}",
    f"https://modelscope.cn/models/AI-ModelScope/DocLayout-YOLO-DocStructBench-onnx/resolve/master/{MODEL}",
]


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _download_model(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    last_err = None
    for url in MODEL_URLS:
        tmp = dest.with_suffix(".onnx.part")
        try:
            print(f"Downloading general academic layout weights from {url} ...")
            req = urllib.request.Request(url, headers={"User-Agent": "Vellum-Build/2.0"})
            with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
                shutil.copyfileobj(resp, out)
            digest = _sha256(tmp)
            if digest != MODEL_SHA:
                tmp.unlink(missing_ok=True)
                raise RuntimeError(
                    f"Checksum mismatch for {url}: got {digest}, expected {MODEL_SHA}"
                )
            tmp.replace(dest)
            print(f"Cached layout weights at {dest}")
            return dest
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            last_err = exc
    raise RuntimeError(
        f"Failed to download {MODEL} from public mirrors ({last_err}). "
        f"You can pass --model /path/to/{MODEL} or set VELLUM_LAYOUT_MODEL."
    )


def resolve_weights(explicit_path=None, allow_custom_model=False, auto_download=True) -> Path:
    """Locate or download the general academic DocLayout-YOLO ONNX layout weights."""
    custom = explicit_path or os.environ.get("VELLUM_LAYOUT_MODEL")
    if custom:
        path = Path(custom).expanduser().resolve()
        if not path.is_file():
            raise RuntimeError(f"Layout model not found: {path}")
        if not allow_custom_model and _sha256(path) != MODEL_SHA:
            raise RuntimeError(
                f"Unexpected checksum for {path}. Pass --allow-custom-model to bundle custom weights."
            )
        return path

    for candidate in [DEFAULT_MODEL_CACHE, *LEGACY_MODEL_CACHES]:
        if candidate.is_file() and _sha256(candidate) == MODEL_SHA:
            return candidate

    if not auto_download:
        raise RuntimeError(
            f"Missing layout model: {DEFAULT_MODEL_CACHE} "
            f"(set VELLUM_LAYOUT_MODEL or run without --no-download)"
        )
    return _download_model(DEFAULT_MODEL_CACHE)


def build_runtime(target, weights_path: Path):
    if (
        platform.machine() != "arm64"
        or sys.platform != "darwin"
        or platform.python_version() != "3.12.12"
    ):
        raise RuntimeError(
            "Run via .venv/bin/python (Python 3.12.12) on Apple Silicon Mac"
        )
    if not weights_path.is_file():
        raise RuntimeError(f"Missing layout model: {weights_path}")
    py = Path(sys.base_prefix)
    deps = Path(sys.prefix) / "lib/python3.12/site-packages"
    for package, expected in DEPS.items():
        if version(package) != expected:
            raise RuntimeError(f"Require {package}=={expected}")

    def include(info):
        path = Path(info.name)
        if any(
            x in path.parts
            for x in ("__pycache__", "test", "tests", "mupdf-devel", ".DS_Store")
        ) or path.suffix in (".pyc", ".pyo"):
            return None
        if info.issym() or info.islnk():
            raise ValueError(info.name)
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        info.mode &= 0o755
        return info

    with tarfile.open(target, "w:gz", compresslevel=4) as tar:

        def add(src, dest):
            tar.add(src, arcname=dest, filter=include)

        for name in ["bin/python3.12", "lib/libpython3.12.dylib"]:
            add(py / name, name)
        for path in (py / "lib/python3.12").iterdir():
            if path.name != "site-packages":
                add(path, "lib/python3.12/" + path.name)
        for package in list(DEPS) + [f"{k}-{v}.dist-info" for k, v in DEPS.items()]:
            name = {"pillow": "PIL", "fonttools": "fontTools"}.get(package, package)
            add(deps / name, "lib/python3.12/site-packages/" + name)
        add(weights_path, MODEL)
        for name in ("worker.py", "provider.py", "render.py", "layout.py"):
            add(ENGINE / name, name)


def main():
    parser = argparse.ArgumentParser(description="Build self-contained Vellum Zotero Mac XPI.")
    parser.add_argument(
        "--model",
        help=f"Path to {MODEL} (or set VELLUM_LAYOUT_MODEL). Auto-downloads if absent.",
    )
    parser.add_argument(
        "--allow-custom-model",
        action="store_true",
        help="Allow bundling a custom DocLayout-YOLO ONNX file without matching the default SHA-256.",
    )
    parser.add_argument(
        "--no-download",
        action="store_true",
        help="Do not download the layout model if it is missing from local caches.",
    )
    args = parser.parse_args()
    weights = resolve_weights(
        explicit_path=args.model,
        allow_custom_model=args.allow_custom_model,
        auto_download=not args.no_download,
    )

    dest = ROOT / "release"
    dest.mkdir(exist_ok=True)
    manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
    name = "Vellum-Mac-arm64-" + manifest["version"] + ".xpi"
    out = dest / name
    with tempfile.TemporaryDirectory() as tmp:
        runtime = Path(tmp) / "runtime.tar.gz"
        build_runtime(runtime, weights)
        digest = hashlib.sha256(runtime.read_bytes()).hexdigest()
        with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.write(runtime, "runtime.tar.gz", compress_type=zipfile.ZIP_STORED)
            for path in sorted(PLUGIN.rglob("*")):
                if path.is_file() and path.suffix in (
                    ".js",
                    ".json",
                    ".ftl",
                    ".xhtml",
                    ".md",
                    ".svg",
                ):
                    z.writestr(
                        str(path.relative_to(PLUGIN)),
                        path.read_text(encoding="utf-8").replace(
                            "__RUNTIME_HASH__", digest
                        ),
                    )
            z.write(ROOT / "README.md", "README.md")
            z.write(ROOT / "LICENSE", "LICENSE")
    with zipfile.ZipFile(out) as z:
        assert not z.testzip()
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    (dest / "SHA256.txt").write_text(f"{sha}  {name}\n", encoding="utf-8")
    print(out)
    print(f"SHA256: {sha}")


if __name__ == "__main__":
    main()
