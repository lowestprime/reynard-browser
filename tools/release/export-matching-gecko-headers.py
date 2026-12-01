#!/usr/bin/env python3
"""Run the official iOS configuration through Firefox's authentic export tiers."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIREFOX = ROOT / "engine/firefox"
PROVENANCE = ROOT / "provenance"
BUILD_SCRIPT_SHA256 = "bfefe11b3eb8aa29decea85d84c95bf4c293dd7daadb1544aef5887218b4ea15"
FIREFOX_COMMIT = "9c70d5d48c866afc2e581d6b7ff6de98a1371d99"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    PROVENANCE.mkdir(exist_ok=True)
    actual = subprocess.check_output(["git", "-C", str(FIREFOX), "rev-parse", "HEAD"], text=True).strip()
    require(actual == FIREFOX_COMMIT, f"Unexpected Firefox source: {actual}")
    script = ROOT / "tools/development/build-gecko.sh"
    require(sha256(script) == BUILD_SCRIPT_SHA256, "Official build-gecko.sh changed; re-review configuration")
    source = script.read_text()
    needle = "./mach build\n"
    require(source.count(needle) == 1, "Expected exactly one full-build command in official script")
    # Preserve every official configuration option and its setup/cleanup. Only
    # select the documented preparation/export targets instead of full compile.
    replacement = ('cp "$FIREFOX_DIR/.mozconfig" "$ROOT_DIR/provenance/header-export.mozconfig"\n'
                   './mach configure\n./mach build pre-export\n./mach build export\n')
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", prefix=".gecko-export-", suffix=".sh",
                                         dir=script.parent, delete=False) as stream:
            stream.write(source.replace(needle, replacement))
            temporary = Path(stream.name)
        temporary.chmod(0o755)
        subprocess.run([str(temporary), "--use-sccache", "--auto-clobber"], cwd=ROOT, check=True)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    include = FIREFOX / "obj-aarch64-apple-ios/dist/include"
    required = ["mozilla-config.h", "nsError.h", "ErrorList.h", "mozilla/Likely.h",
                "GeckoView/GeckoViewSwiftSupport.h", "GeckoView/IOSBootstrap.h"]
    evidence = {}
    for relative in required:
        path = include / relative
        require(path.is_file() and path.stat().st_size > 0, f"Missing genuine exported header: {relative}")
        resolved = path.resolve()
        require(resolved.is_relative_to(FIREFOX.resolve()), f"Header escapes matching source/object tree: {relative}")
        evidence[relative] = {"bytes": path.stat().st_size, "sha256": sha256(path),
                              "source_relative": str(resolved.relative_to(FIREFOX.resolve()))}
    config = (include / "mozilla-config.h").read_text()
    require(re.search(r'^#define MOZILLA_VERSION "161\.0"$', config, re.M), "Generated Gecko version is not 161.0")
    for exported, original in [("GeckoView/GeckoViewSwiftSupport.h", "widget/uikit/GeckoViewSwiftSupport.h"),
                               ("GeckoView/IOSBootstrap.h", "toolkit/xre/IOSBootstrap.h")]:
        require((include / exported).read_bytes() == (FIREFOX / original).read_bytes(),
                f"Exported header differs from matching patched source: {exported}")
    report = {"firefox_commit": actual, "official_build_script_sha256": BUILD_SCRIPT_SHA256,
              "targets": ["configure", "build pre-export", "build export"],
              "full_native_engine_compile_requested": False, "headers": evidence}
    (PROVENANCE / "genuine-header-export.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
