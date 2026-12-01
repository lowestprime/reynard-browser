#!/usr/bin/env python3
"""Restore only the pinned Swift compatibility runtime after the app links.

Preserves the original runtime in the final app without exposing it to the SDK
linker search path. The unmodified final 18-payload audit remains mandatory.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import stat
import struct
import sys
import tempfile
import zipfile

OFFICIAL_IPA_SHA256 = "adb83d0d2885b591e06ffc130e8cfb32d825a594903914781b9c559417c42316"
ORIGINAL_RUNTIME_SHA256 = "3e0b8c4fecb053de59493792939baed058f1e9894db1725743cd98aa5d0faa99"
AUDITOR_SHA256 = "30b720ee483eb9fa14f8485205e10e796b3069d70f4406d38dd39db7a1d7dc5a"
MEMBER = "Payload/Reynard.app/Frameworks/libswift_Concurrency.dylib"
CRITICAL_FIELDS = (
    "cpu_type", "cpu_subtype", "file_type", "flags", "reserved", "dylibs",
    "rpaths", "build", "uuid", "encryption",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def file_digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def differences(reference, candidate):
    """Record every differing byte, grouped into contiguous ranges, without guessing cause."""
    result = []
    limit = max(len(reference), len(candidate))
    index = 0
    while index < limit:
        old = reference[index] if index < len(reference) else None
        new = candidate[index] if index < len(candidate) else None
        if old == new:
            index += 1
            continue
        start = index
        while index < limit:
            old = reference[index] if index < len(reference) else None
            new = candidate[index] if index < len(candidate) else None
            if old == new:
                break
            index += 1
        result.append({"offset": start, "extent_bytes": index - start,
                       "reference_hex": reference[start:index].hex(),
                       "candidate_hex": candidate[start:index].hex()})
    return result


def load_commands(raw):
    count = struct.unpack_from("<I", raw, 16)[0]
    offset = 32
    commands = []
    for index in range(count):
        kind, size = struct.unpack_from("<II", raw, offset)
        commands.append({"index": index, "offset": offset, "kind": hex(kind),
                         "bytes": size, "raw_hex": raw[offset:offset + size].hex()})
        offset += size
    return commands


def atomic_write(path, raw, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".pinned-runtime-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--audit-helper", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    reference, runtime, audit_path, output = (path.absolute() for path in (
        args.reference, args.runtime, args.audit_helper, args.output
    ))
    require(file_digest(reference) == OFFICIAL_IPA_SHA256, "Official IPA hash mismatch")
    require(file_digest(audit_path) == AUDITOR_SHA256, "Final auditor changed; refusing an unreviewed parser")
    require(runtime.name == "libswift_Concurrency.dylib" and runtime.parent.name == "Frameworks"
            and runtime.parent.parent.name == "Reynard.app", "Target is not the app's root Frameworks runtime")
    require(runtime.is_file() and not runtime.is_symlink(), "Runtime must be a regular non-symlink file")
    app = runtime.parent.parent
    require(not output.resolve().is_relative_to(app.resolve()), "Provenance output must be outside the app")
    main_executable = app / "Reynard"
    require(main_executable.is_file(), "Enclosing main executable is missing")
    require(not (app / "_CodeSignature" / "CodeResources").exists(),
            "Enclosing app already has a resource seal; restoration must precede app signing")
    framework = runtime.parent / "GeckoView.framework"
    framework_seal = framework / "_CodeSignature" / "CodeResources"
    require(framework_seal.is_file(), "Rebuilt GeckoView framework resource seal is missing")
    require(not runtime.resolve().is_relative_to(framework.resolve()),
            "Runtime unexpectedly lies inside the sealed GeckoView framework")
    seal_before = file_digest(framework_seal)
    spec = importlib.util.spec_from_file_location("unchanged_native_reuse_auditor", audit_path)
    require(spec is not None and spec.loader is not None, "Could not load verified auditor")
    audit = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(audit)
    app_signature = audit.parse_macho(main_executable.read_bytes())["signature"]
    require(app_signature is None, "Enclosing app is signed; restore must run before app signing")
    candidate = runtime.read_bytes()
    with zipfile.ZipFile(reference) as archive:
        original = archive.read(MEMBER)
        require(len(original) == 557376 and digest(original) == ORIGINAL_RUNTIME_SHA256,
                "Pinned original Swift runtime hash/size mismatch")
        require(stat.S_IMODE(archive.getinfo(MEMBER).external_attr >> 16) == 0o755,
                "Pinned original runtime mode mismatch")
        old, new = audit.parse_macho(original), audit.parse_macho(candidate)
        require(len(old["sections"]) == len(new["sections"]) == 35,
                "Expected exactly 35 runtime sections")
        require(old["sections"] == new["sections"], "Runtime section layouts, flags, or hashes differ")
        identity = {key: {"reference": old[key], "candidate": new[key], "equal": old[key] == new[key]}
                    for key in CRITICAL_FIELDS}
        require(all(value["equal"] for value in identity.values()),
                "Runtime architecture/dependency/build identity changed")
        original_signature = audit.audit_signature(original, old, archive, MEMBER)
        candidate_signature = audit.audit_signature(candidate, new, archive, MEMBER)
        require(original_signature["status"] == candidate_signature["status"] == "pass",
                "Original or Xcode-embedded runtime signature hashes are invalid")
    comparison_before = audit.compare_native(original, candidate)
    byte_differences = differences(original, candidate)
    original_commands, candidate_commands = load_commands(original), load_commands(candidate)
    command_differences = []
    for index in range(max(len(original_commands), len(candidate_commands))):
        old_command = original_commands[index] if index < len(original_commands) else None
        new_command = candidate_commands[index] if index < len(candidate_commands) else None
        if old_command != new_command:
            command_differences.append({"index": index, "reference": old_command, "candidate": new_command})
    backup = output.parent / "libswift_Concurrency.before-restoration.dylib"
    require(not backup.resolve().is_relative_to(app.resolve()), "Runtime evidence must be outside the app")
    atomic_write(backup, candidate)
    atomic_write(runtime, original, mode=0o755)
    require(runtime.read_bytes() == original and stat.S_IMODE(runtime.stat().st_mode) == 0o755,
            "Restored runtime bytes or executable mode differ")
    require(file_digest(framework_seal) == seal_before, "Framework resource seal unexpectedly changed")
    comparison_after = audit.compare_native(original, runtime.read_bytes())
    require(comparison_after["passed"] and comparison_after["byte_identical"], "Restored runtime failed strict equality")
    result = {
        "schema_version": 1, "generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "helper_sha256": file_digest(__file__), "unchanged_auditor_sha256": AUDITOR_SHA256,
        "official_ipa_sha256": OFFICIAL_IPA_SHA256, "runtime_path": str(runtime),
        "reference_sha256": ORIGINAL_RUNTIME_SHA256, "candidate_before_sha256": digest(candidate),
        "restored_sha256_before_optional_resigning": file_digest(runtime),
        "reference_bytes": len(original), "candidate_before_bytes": len(candidate),
        "restored_bytes": runtime.stat().st_size, "restored_mode": oct(stat.S_IMODE(runtime.stat().st_mode)),
        "section_count": 35, "all_section_layouts_and_hashes_equal_before_restore": True,
        "critical_identity": identity, "sections": old["sections"],
        "original_signature_hash_checks": original_signature,
        "candidate_before_signature_hash_checks": candidate_signature,
        "comparison_before": {key: value for key, value in comparison_before.items() if key != "sections"},
        "all_differing_byte_ranges_before_restore": byte_differences,
        "load_command_differences_before_restore": command_differences,
        "cause_attribution": "No cause assumed for metadata/padding differences; exact bytes and load commands recorded.",
        "pre_restoration_runtime_evidence": {"path": str(backup), "sha256": file_digest(backup)},
        "enclosing_app_unsigned": True, "enclosing_app_resource_seal_absent": True,
        "outside_geckoview_framework_seal": True,
        "geckoview_resource_seal_sha256_unchanged": seal_before,
        "exact_original_bytes_restored": True,
        "subsequent_requirements": "Re-sign only this runtime if desired; then package and run the unchanged strict all-18-payload audit, signature hashes and resource seals on the final IPA.",
        "physical_device_validation": "Not performed by this helper.",
    }
    atomic_write(output, (json.dumps(result, indent=2) + "\n").encode())
    print(json.dumps({key: result[key] for key in (
        "candidate_before_sha256", "reference_sha256", "restored_sha256_before_optional_resigning",
        "restored_bytes", "restored_mode", "section_count", "exact_original_bytes_restored",
        "enclosing_app_unsigned", "outside_geckoview_framework_seal"
    )}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        print("Pinned Swift runtime restoration failed: " + str(error), file=sys.stderr)
        sys.exit(1)
