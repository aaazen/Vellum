"""Install the built Vellum XPI into the active local Zotero profile on macOS."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN_ID = "pdf2zh-codex-mac@local.zotero"


def find_profile():
    profiles_dir = Path.home() / "Library/Application Support/Zotero/Profiles"
    candidates = sorted(
        (p for p in profiles_dir.iterdir() if p.is_dir() and (p / "extensions.json").is_file()),
        key=lambda p: (p / "extensions.json").stat().st_mtime,
        reverse=True,
    )
    if not candidates:
        raise RuntimeError(f"No Zotero profile found under {profiles_dir}")
    return candidates[0]


def main():
    manifest = json.loads((ROOT / "plugin/manifest.json").read_text(encoding="utf-8"))
    version = manifest["version"]
    xpi = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "release" / f"Vellum-Mac-arm64-{version}.xpi"
    if not xpi.is_file():
        raise RuntimeError(f"XPI not found: {xpi} (run .venv/bin/python -B tools/build.py first)")

    profile = find_profile()
    subprocess.run(["osascript", "-e", 'tell application "Zotero" to quit'], check=False)
    for _ in range(30):
        res = subprocess.run(["pgrep", "-x", "zotero"], capture_output=True)
        if res.returncode != 0:
            break
        time.sleep(0.5)

    ext_dir = profile / "extensions"
    ext_dir.mkdir(exist_ok=True)
    shutil.copy2(xpi, ext_dir / f"{PLUGIN_ID}.xpi")
    (profile / "addonStartup.json.lz4").unlink(missing_ok=True)
    (profile / "pdf2zh-codex" / "cli-status.json").unlink(missing_ok=True)

    subprocess.run(["open", "-a", "Zotero", "--args", "-purgecaches"], check=True)
    for _ in range(20):
        time.sleep(1)
        try:
            data = json.loads((profile / "extensions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for addon in data.get("addons", []):
            if addon.get("id") == PLUGIN_ID and addon.get("version") == version:
                print(
                    f"Installed: {addon['defaultLocale']['name']} v{addon['version']} "
                    f"(active={addon['active']}) -> {profile.name}"
                )
                return
    raise RuntimeError("Timed out waiting for Zotero to reload Vellum")


if __name__ == "__main__":
    main()
