#!/usr/bin/env python3
"""Stage the pinned official Reynard 0.23.3 engine after genuine header export.

Uses only Python's standard library. Replaces obj-aarch64-apple-ios/dist/bin,
leaving dist/include and the patched Firefox source tree untouched. The SDK
Swift concurrency compatibility runtime is verified but excluded from Gecko
link inputs; unchanged Xcode CopySwiftLibs embeds it later. The two
Google Docs modules must already contain the exact reviewed custom patches.
This helper does not generate headers, sign an app or prove device behavior.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import sys
import tempfile
import uuid
import zipfile

OFFICIAL_SHA256 = "adb83d0d2885b591e06ffc130e8cfb32d825a594903914781b9c559417c42316"
MAP_SHA256 = "055c73c3577c9c79ac3ed2c72a550d75dbffdbc51f72222f95175b2ab7afd20f"
APP_FRAMEWORKS = "Payload/Reynard.app/Frameworks/"
ENGINE_RESOURCES = APP_FRAMEWORKS + "GeckoView.framework/Frameworks/"
THEME_LINE = b"resource default-theme file:default-theme/\n"
SDK_EMBEDDED_FILES = {"libswift_Concurrency.dylib"}
EXPECTED_JS = {
    "actors/GeckoViewContentChild.sys.mjs": {
        "source": "mobile/shared/actors/GeckoViewContentChild.sys.mjs",
        "sha256": "df1b71e7a3373cc57f4afc9dc858dddcaf3f49d1c8f96e8c265328f8eabfb110",
    },
    "modules/GeckoViewContent.sys.mjs": {
        "source": "mobile/shared/modules/geckoview/GeckoViewContent.sys.mjs",
        "sha256": "842c9592e5ad890f57a0d62412fac5a7c21df2262e64fdadc39a86d550717f5d",
    },
}
NATIVE_FILES = {"XUL", "certutil", "pk12util", "pingsender", "plugin-container", "xpcshell"} | {
    "lib" + name + ".dylib" for name in (
        "EGL", "GLESv2", "freebl3", "lgpllibs", "mozinference", "softokn3",
        "mozavutil", "mozglue", "gkcodecs", "mozavcodec", "nss3", "swift_Concurrency"
    )
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha256_file(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_relative(value):
    path = PurePosixPath(value)
    require(value and not path.is_absolute() and ".." not in path.parts,
            "Unsafe mapped relative path: " + value)
    require(str(path) == value and "\\" not in value, "Noncanonical mapped path: " + value)
    return path


def write_json_atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=".stage-provenance-", dir=path.parent)
    try:
        with os.fdopen(handle, "w") as stream:
            json.dump(value, stream, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument("--reference-map", required=True, type=Path)
    parser.add_argument("--firefox", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path, help="Provenance JSON outside dist/bin")
    args = parser.parse_args()
    reference, map_path, firefox, output = (path.resolve() for path in (
        args.reference, args.reference_map, args.firefox, args.output
    ))
    require(firefox.is_dir(), "Patched Firefox source directory is missing")
    require(sha256_file(reference) == OFFICIAL_SHA256, "Official IPA SHA-256 mismatch")
    require(sha256_file(map_path) == MAP_SHA256, "Official engine map SHA-256 mismatch")
    mapping = json.loads(map_path.read_text())
    require(mapping["source_ipa_sha256"] == OFFICIAL_SHA256, "Map names a different reference IPA")
    entries = mapping["reconstructable_dist_bin_files"]
    require(len(entries) == 2719, "Expected exactly 2,719 mapped engine files")
    relative_names = [entry["dist_relative"] for entry in entries]
    require(len(set(relative_names)) == len(relative_names), "Duplicate mapped output paths")
    require(len({entry["path"] for entry in entries}) == len(entries), "Duplicate mapped archive paths")
    require(NATIVE_FILES <= set(relative_names) and len(NATIVE_FILES) == 18,
            "Native payload list is incomplete")
    require({".purgecaches", "chrome.manifest"} | set(EXPECTED_JS) <= set(relative_names),
            "Required cache/manifest/JavaScript resource is missing from the map")
    replacements = {}
    for relative, expected in EXPECTED_JS.items():
        source = firefox / expected["source"]
        require(source.is_file(), "Missing freshly patched Firefox module: " + expected["source"])
        require(sha256_file(source) == expected["sha256"],
                "Freshly patched module SHA-256 mismatch: " + expected["source"])
        replacements[relative] = source.read_bytes()
    dist = firefox / "obj-aarch64-apple-ios" / "dist"
    destination = dist / "bin"
    require(not output.is_relative_to(destination), "Provenance output must be outside dist/bin")
    require(not reference.is_relative_to(destination) and not map_path.is_relative_to(destination),
            "Inputs must be outside the replaced dist/bin directory")
    dist.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".reynard-official-stage-", dir=dist))
    backup = None
    installed = False
    records = []
    deferred = []
    try:
        with zipfile.ZipFile(reference) as archive:
            members = archive.namelist()
            require(len(members) == len(set(members)), "Reference ZIP has duplicate names")
            for entry in entries:
                relative = str(safe_relative(entry["dist_relative"]))
                original = entry["path"]
                if original.startswith(ENGINE_RESOURCES):
                    require(relative == original[len(ENGINE_RESOURCES):], "Engine resource map path mismatch")
                else:
                    require(original == APP_FRAMEWORKS + relative and "/" not in relative
                            and (relative == "XUL" or relative.endswith(".dylib")),
                            "Map includes an unexpected app/framework artifact: " + original)
                info = archive.getinfo(original)
                mode = info.external_attr >> 16
                expected_mode = int(entry["unix_mode"], 8)
                require(mode == expected_mode and stat.S_ISREG(mode), "Unexpected source file mode: " + relative)
                source_bytes = archive.read(info)  # Also checks this member's ZIP CRC.
                original_hash = hashlib.sha256(source_bytes).hexdigest()
                require(len(source_bytes) == entry["bytes"] and original_hash == entry["sha256"],
                        "Original mapped resource hash/size mismatch: " + relative)
                if relative in SDK_EMBEDDED_FILES:
                    require(relative in NATIVE_FILES and source_bytes[:4] == bytes.fromhex("cffaedfe")
                            and stat.S_IMODE(mode) == 0o755, "Unexpected SDK runtime metadata")
                    deferred.append({"dist_relative": relative, "archive_path": original,
                                     "reference_sha256": original_hash, "reference_bytes": len(source_bytes),
                                     "mode": oct(stat.S_IMODE(mode)),
                                     "reason": "Xcode CopySwiftLibs supplies this SDK compatibility runtime after linking; placing it in Gecko dist/bin shadows current SDK link inputs.",
                                     "final_requirement": "Final IPA must still pass the unchanged strict 18-payload native-equivalence audit, including this library."})
                    continue
                data, change = source_bytes, "unchanged"
                if relative in replacements:
                    data, change = replacements[relative], "reviewed Google Docs module"
                elif relative == "chrome.manifest":
                    require(source_bytes.endswith(THEME_LINE), "Original theme registration is not terminal")
                    require(source_bytes.splitlines().count(THEME_LINE.rstrip(b"\n")) == 1,
                            "Original manifest does not have exactly one theme registration")
                    data, change = source_bytes[:-len(THEME_LINE)], "remove terminal theme line before AddGecko reappends it"
                    require(data + THEME_LINE == source_bytes, "Theme normalization changed unrelated manifest bytes")
                path = stage / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                path.chmod(stat.S_IMODE(mode))
                actual_hash = sha256_file(path)
                expected_hash = EXPECTED_JS[relative]["sha256"] if relative in EXPECTED_JS else (
                    hashlib.sha256(data).hexdigest() if relative == "chrome.manifest" else entry["sha256"]
                )
                require(actual_hash == expected_hash, "Staged file hash mismatch: " + relative)
                require(stat.S_IMODE(path.stat().st_mode) == stat.S_IMODE(mode), "Staged mode mismatch: " + relative)
                is_macho = data[:4] == bytes.fromhex("cffaedfe")
                require(is_macho == (relative in NATIVE_FILES), "Unexpected Mach-O payload classification: " + relative)
                if relative in NATIVE_FILES:
                    require(actual_hash == original_hash and stat.S_IMODE(mode) == 0o755,
                            "Native payload bytes or executable mode changed: " + relative)
                records.append({"dist_relative": relative, "archive_path": original,
                                "reference_sha256": original_hash, "staged_sha256": actual_hash,
                                "reference_bytes": len(source_bytes), "staged_bytes": len(data),
                                "mode": oct(stat.S_IMODE(mode)), "native_payload": relative in NATIVE_FILES,
                                "change": change})
        # Path iteration includes hidden files; no wildcard expansion is used.
        staged_files = {str(path.relative_to(stage)) for path in stage.rglob("*") if path.is_file()}
        require(staged_files == set(relative_names) - SDK_EMBEDDED_FILES,
                "Staged inventory must equal the reference map minus the one Xcode-embedded SDK runtime")
        require({record["dist_relative"] for record in deferred} == SDK_EMBEDDED_FILES,
                "SDK runtime reference metadata was not verified")
        require(not (stage / "libswift_Concurrency.dylib").exists(),
                "SDK compatibility runtime must not shadow SDK library lookup in Gecko dist/bin")
        require((stage / ".purgecaches").read_bytes() == b"\n", "Original .purgecaches marker not preserved")
        require(not (stage / "GeckoView").exists() and not (stage / "_CodeSignature").exists(),
                "Old Swift wrapper/signature must not be staged as native engine resources")
        # Temporary directories default to 0700; packaging expects traversable directories.
        stage.chmod(0o755)
        for path in stage.rglob("*"):
            if path.is_dir():
                path.chmod(0o755)
        if destination.exists() or destination.is_symlink():
            require(destination.is_dir() and not destination.is_symlink(),
                    "Refusing to replace a non-directory or symlinked dist/bin")
            backup = dist / (".reynard-previous-bin-" + uuid.uuid4().hex)
            destination.rename(backup)
        try:
            stage.rename(destination)
            installed = True
        except BaseException:
            if backup is not None:
                backup.rename(destination)
                backup = None
            raise
        provenance = {
            "schema_version": 2,
            "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "helper_sha256": sha256_file(__file__),
            "reference_ipa": {"name": reference.name, "bytes": reference.stat().st_size, "sha256": OFFICIAL_SHA256},
            "reference_map_sha256": MAP_SHA256,
            "destination": str(destination),
            "source_modules": {relative: {"source": expected["source"], "sha256": expected["sha256"]}
                               for relative, expected in EXPECTED_JS.items()},
            "reference_mapped_files": len(entries),
            "staged_files": len(records),
            "staged_bytes": sum(record["staged_bytes"] for record in records),
            "native_payloads": sum(record["native_payload"] for record in records),
            "xcode_embedded_native_payloads": deferred,
            "final_native_payloads_required_by_unchanged_auditor": len(NATIVE_FILES),
            "unchanged_files": sum(record["change"] == "unchanged" for record in records),
            "modified_files": [record["dist_relative"] for record in records if record["change"] != "unchanged"],
            "purgecaches_preserved": True,
            "executable_modes_preserved": True,
            "old_swift_wrapper_and_seal_excluded": True,
            "default_theme_registration_removed_once_for_addgecko": True,
            "dist_include_preexisting": (dist / "include").is_dir(),
            "header_export_validation": "Not performed by this helper; build must separately produce genuine matching generated headers. dist/include is untouched.",
            "signature_validation": "Reference bytes are pinned; final app/framework re-signing and final IPA audit are separate steps.",
            "files": records,
        }
        write_json_atomic(output, provenance)
        if backup is not None:
            shutil.rmtree(backup)
            backup = None
        print(json.dumps({key: provenance[key] for key in (
            "staged_files", "staged_bytes", "native_payloads", "unchanged_files", "modified_files",
            "purgecaches_preserved", "old_swift_wrapper_and_seal_excluded"
        )}, indent=2))
        return 0
    finally:
        if not installed and stage.exists():
            shutil.rmtree(stage)
        # A previous dist/bin is retained if a later provenance write fails.
        if backup is not None:
            print("Previous generated dist/bin retained for recovery: " + str(backup), file=sys.stderr)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print("Engine staging failed: " + str(error), file=sys.stderr)
        sys.exit(1)
