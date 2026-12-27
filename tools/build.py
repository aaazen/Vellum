"""Build a self-contained Vellum Zotero Mac XPI from the pinned local .venv."""

import hashlib
import json
import platform
import sys
import tarfile
import tempfile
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
WEIGHTS = Path.home() / ".cache/babeldoc/models" / MODEL
MODEL_SHA = "fece9af02f618b603ff7921ccec6861d13e7e1f9830e091dfb7e8ad9311e5b21"


def build_runtime(target):
    if (
        platform.machine() != "arm64"
        or sys.platform != "darwin"
        or platform.python_version() != "3.12.12"
    ):
        raise RuntimeError(
            "Run via .venv/bin/python (Python 3.12.12) on Apple Silicon Mac"
        )
    if not WEIGHTS.is_file():
        raise RuntimeError(f"Missing layout model: {WEIGHTS}")
    if hashlib.sha256(WEIGHTS.read_bytes()).hexdigest() != MODEL_SHA:
        raise RuntimeError("Unexpected model checksum")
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
        add(WEIGHTS, MODEL)
        for name in ("worker.py", "provider.py", "render.py", "layout.py"):
            add(ENGINE / name, name)


def main():
    dest = ROOT / "release"
    dest.mkdir(exist_ok=True)
    manifest = json.loads((PLUGIN / "manifest.json").read_text(encoding="utf-8"))
    name = "Vellum-Mac-arm64-" + manifest["version"] + ".xpi"
    out = dest / name
    with tempfile.TemporaryDirectory() as tmp:
        runtime = Path(tmp) / "runtime.tar.gz"
        build_runtime(runtime)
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
