#!/usr/bin/env python3
"""Independently verify a Reynard IPA that reuses official 0.23.3 native code.

Reads archives only; writes evidence and the two checked JavaScript modules to
--output. Does not sign/install an IPA or authenticate an Apple certificate.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import plistlib
import posixpath
import shutil
import stat
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

OFFICIAL_SHA256 = "adb83d0d2885b591e06ffc130e8cfb32d825a594903914781b9c559417c42316"
MAP_SHA256 = "055c73c3577c9c79ac3ed2c72a550d75dbffdbc51f72222f95175b2ab7afd20f"
APP = "Payload/Reynard.app"
FRAMEWORK = APP + "/Frameworks/GeckoView.framework"
ENGINE = FRAMEWORK + "/Frameworks"
REBUILT = {
    APP + "/Reynard",
    FRAMEWORK + "/GeckoView",
    APP + "/PlugIns/OpenIn.appex/OpenIn",
    APP + "/PlugIns/Reynard Helper.appex/Reynard Helper",
}
UTILITIES = {ENGINE + "/" + n for n in (
    "certutil", "pk12util", "pingsender", "plugin-container", "xpcshell"
)}
EXPECTED_JS = {
    ENGINE + "/actors/GeckoViewContentChild.sys.mjs":
        "df1b71e7a3373cc57f4afc9dc858dddcaf3f49d1c8f96e8c265328f8eabfb110",
    ENGINE + "/modules/GeckoViewContent.sys.mjs":
        "842c9592e5ad890f57a0d62412fac5a7c21df2262e64fdadc39a86d550717f5d",
}
MAGICS = {bytes.fromhex(x) for x in (
    "cffaedfe", "cefaedfe", "feedfacf", "feedface",
    "cafebabe", "bebafeca", "cafebabf", "bfbafeca"
)}
HASHES = {1: hashlib.sha1, 2: hashlib.sha256, 3: hashlib.sha256, 4: hashlib.sha384}
ZEROFILL = {1, 12, 18}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def version(value):
    return f"{value >> 16}.{value >> 8 & 255}.{value & 255}"


def text_field(raw):
    return raw.split(b"\0", 1)[0].decode("utf-8", errors="strict")


def parse_macho(raw):
    """Parse the expected thin, little-endian, 64-bit Mach-O without third parties."""
    require(raw[:4] == bytes.fromhex("cffaedfe"), "Expected a thin little-endian 64-bit Mach-O")
    require(len(raw) >= 32, "Truncated Mach-O header")
    cpu, subtype, filetype, ncmds, sizeofcmds, flags, reserved = struct.unpack_from("<7I", raw, 4)
    end = 32 + sizeofcmds
    require(end <= len(raw), "Load commands exceed file")
    header = bytearray(raw[:32])
    commands, segments, sections = [], [], []
    signatures, dylibs, rpaths, encryption = [], [], [], []
    build, uuid = None, None
    offset = 32
    for _ in range(ncmds):
        require(offset + 8 <= end, "Truncated load command")
        kind, size = struct.unpack_from("<II", raw, offset)
        require(size >= 8 and size % 8 == 0 and offset + size <= end, "Invalid load command length")
        command = bytearray(raw[offset:offset + size])
        base = kind & 0x7fffffff
        if kind == 0x19:
            require(size >= 72, "Truncated segment command")
            name = text_field(command[8:24])
            vmaddr, vmsize, fileoff, filesize = struct.unpack_from("<4Q", command, 24)
            count = struct.unpack_from("<I", command, 64)[0]
            require(size == 72 + 80 * count, "Unexpected section command size")
            require(fileoff + filesize <= len(raw), "Segment exceeds file")
            segments.append({"name": name, "vmaddr": vmaddr, "vmsize": vmsize,
                             "fileoff": fileoff, "filesize": filesize})
            if name == "__LINKEDIT":
                # Only its virtual/file *sizes* can grow when a signature is replaced.
                # Its VM address, file offset and all other fields remain compared.
                require(count == 0, "Unexpected __LINKEDIT sections")
                struct.pack_into("<Q", command, 32, 0)
                struct.pack_into("<Q", command, 48, 0)
            for index in range(count):
                at = offset + 72 + 80 * index
                section_name, segment_name = text_field(raw[at:at+16]), text_field(raw[at+16:at+32])
                address, length, file_at = struct.unpack_from("<QQI", raw, at + 32)
                section_flags = struct.unpack_from("<I", raw, at + 64)[0]
                is_zero = section_flags & 0xff in ZEROFILL
                if not is_zero:
                    require(file_at + length <= len(raw), "Section exceeds file")
                sections.append({"segment": segment_name, "name": section_name,
                                 "address": address, "bytes": length, "offset": file_at,
                                 "flags": hex(section_flags), "zero_fill": is_zero,
                                 "sha256": None if is_zero else digest(memoryview(raw)[file_at:file_at+length])})
        elif base == 0x1d:
            require(size == 16, "Unexpected signature command size")
            at, length = struct.unpack_from("<II", raw, offset + 8)
            require(at >= end and length >= 12 and at + length == len(raw),
                    "Signature must be a bounded file tail")
            signatures.append({"command_offset": offset, "offset": at, "bytes": length})
        elif base in (0xc, 0xd, 0x18, 0x1f, 0x20, 0x23, 0x1c):
            require(size >= 12, "Truncated dylib/rpath command")
            start = struct.unpack_from("<I", raw, offset + 8)[0]
            require(8 <= start < size, "Invalid dylib/rpath string offset")
            value = text_field(raw[offset + start:offset + size])
            if base == 0x1c:
                rpaths.append(value)
            else:
                dylibs.append({"command": hex(kind), "path": value})
        elif base == 0x32:
            platform, minimum, sdk = struct.unpack_from("<3I", raw, offset + 8)
            build = {"platform": platform, "minimum": version(minimum), "sdk": version(sdk)}
        elif base in (0x24, 0x25, 0x2f, 0x30):
            minimum, sdk = struct.unpack_from("<II", raw, offset + 8)
            build = {"legacy_command": hex(kind), "minimum": version(minimum), "sdk": version(sdk)}
        elif base == 0x1b:
            uuid = raw[offset + 8:offset + 24].hex()
        elif base in (0x21, 0x2c):
            at, length, cryptid = struct.unpack_from("<3I", raw, offset + 8)
            encryption.append({"offset": at, "bytes": length, "cryptid": cryptid})
        if base != 0x1d:
            commands.append(bytes(command))
        offset += size
    require(offset == end, "Load-command size/count mismatch")
    require(len(signatures) <= 1, "Multiple signature commands")
    signature = signatures[0] if signatures else None
    linkedit = [segment for segment in segments if segment["name"] == "__LINKEDIT"]
    require(len(linkedit) == 1, "Expected one __LINKEDIT segment")
    require(linkedit[0]["fileoff"] + linkedit[0]["filesize"] == len(raw), "__LINKEDIT must reach file end")
    require(linkedit[0]["vmsize"] >= linkedit[0]["filesize"], "__LINKEDIT virtual size too small")
    if signature:
        require(signature["offset"] >= linkedit[0]["fileoff"], "Signature outside __LINKEDIT")
    struct.pack_into("<II", header, 16, len(commands), sum(map(len, commands)))
    canonical_commands = bytes(header) + b"".join(commands)
    return {"cpu_type": cpu, "cpu_subtype": subtype, "file_type": filetype,
            "flags": hex(flags), "reserved": reserved, "load_commands_end": end,
            "normalized_commands": canonical_commands, "segments": segments,
            "sections": sections, "signature": signature, "dylibs": dylibs,
            "rpaths": rpaths, "build": build, "uuid": uuid, "encryption": encryption}


def compare_native(reference, candidate):
    """Allow signature tails/commands and __LINKEDIT sizes, retaining all other bytes."""
    old, new = parse_macho(reference), parse_macho(candidate)
    errors = []
    if old["normalized_commands"] != new["normalized_commands"]:
        errors.append("A non-signature load command or Mach-O header field changed")
    if old["sections"] != new["sections"]:
        errors.append("Native section layout/flags or bytes changed")
    start = max(old["load_commands_end"], new["load_commands_end"])
    for label, raw, parsed in (("reference", reference, old), ("candidate", candidate, new)):
        if any(raw[parsed["load_commands_end"]:start]):
            errors.append(f"{label}: nonzero bytes would be hidden by load-command growth")
        first_file_section = min((s["offset"] for s in parsed["sections"]
                                  if not s["zero_fill"] and s["bytes"]), default=len(raw))
        if first_file_section < start:
            errors.append(f"{label}: command growth overlaps a native section")
    old_end = old["signature"]["offset"] if old["signature"] else len(reference)
    new_end = new["signature"]["offset"] if new["signature"] else len(candidate)
    end = min(old_end, new_end)
    if old_end != new_end:
        # Signing a formerly unsigned executable may add at most alignment padding.
        aligned = (old["signature"] is None and new["signature"] is not None
                   and old_end <= new_end <= old_end + 15
                   and not any(candidate[old_end:new_end]))
        if not aligned:
            errors.append("Non-signature payload extent changed beyond zero signature alignment")
    old_hash = hashlib.sha256(old["normalized_commands"])
    new_hash = hashlib.sha256(new["normalized_commands"])
    old_hash.update(memoryview(reference)[start:end])
    new_hash.update(memoryview(candidate)[start:end])
    if old_hash.digest() != new_hash.digest():
        errors.append("Bytes outside signature metadata/tail changed")
    return {"passed": not errors, "errors": errors,
            "reference_sha256": digest(reference), "candidate_sha256": digest(candidate),
            "byte_identical": reference == candidate,
            "reference_bytes": len(reference), "candidate_bytes": len(candidate),
            "normalized_reference_sha256": old_hash.hexdigest(),
            "normalized_candidate_sha256": new_hash.hexdigest(),
            "compared_body_start": start, "compared_body_end": end,
            "reference_signature": old["signature"], "candidate_signature": new["signature"],
            "section_count": len(old["sections"]), "sections": new["sections"]}


def bundle_base(path):
    parts = path.split("/")
    found = [index for index, part in enumerate(parts[:-1])
             if part.endswith((".app", ".appex", ".framework", ".bundle"))]
    if not found:
        return None
    base = "/".join(parts[:found[-1] + 1])
    # Loose binaries inside a framework/app are not its primary executable.
    return base if len(parts) == found[-1] + 2 else None


def audit_signature(raw, parsed, archive, path):
    signature = parsed["signature"]
    if signature is None:
        return {"status": "unsigned", "code_directories": [], "entitlements": None}
    superblob = raw[signature["offset"]:signature["offset"] + signature["bytes"]]
    magic, length, count = struct.unpack_from(">3I", superblob)
    require(magic == 0xfade0cc0, "Expected embedded signature superblob")
    require(12 + 8 * count <= length <= len(superblob), "Malformed signature index")
    blobs = {}
    for index in range(count):
        kind, at = struct.unpack_from(">II", superblob, 12 + 8 * index)
        require(at >= 12 + 8 * count and at + 8 <= length, "Signature blob offset out of range")
        blob_magic, size = struct.unpack_from(">II", superblob, at)
        require(size >= 8 and at + size <= length, "Signature blob length out of range")
        require(kind not in blobs, "Duplicate signature slot")
        blobs[kind] = (blob_magic, superblob[at:at + size])
    entitlements = None
    if 5 in blobs:
        require(blobs[5][0] == 0xfade7171, "Unexpected XML entitlement magic")
        entitlements = plistlib.loads(blobs[5][1][8:])
    external = {}
    external_sources = {}
    base = bundle_base(path)
    if base is not None:
        for slot, suffix in ((1, "/Info.plist"), (3, "/_CodeSignature/CodeResources")):
            name = base + suffix
            if name in archive.namelist():
                external[slot] = archive.read(name)
                external_sources[slot] = "bundle-file"
    if 1 not in external:
        embedded_info = [section for section in parsed["sections"]
                         if section["segment"] == "__TEXT" and section["name"] == "__info_plist"]
        require(len(embedded_info) <= 1, "Multiple embedded Info.plist sections")
        if embedded_info:
            section = embedded_info[0]
            external[1] = raw[section["offset"]:section["offset"] + section["bytes"]]
            external_sources[1] = "embedded-info-plist-section"
    directories = []
    for kind, (blob_magic, blob) in sorted(blobs.items()):
        if blob_magic != 0xfade0c02:
            continue
        require(len(blob) >= 44, "Truncated CodeDirectory")
        ver, flags, hash_offset, ident_offset, nspecial, ncode, limit = struct.unpack_from(">7I", blob, 8)
        hash_size, hash_type, _, page_exp = struct.unpack_from("4B", blob, 36)
        require(hash_type in HASHES, "Unsupported CodeDirectory hash type")
        fn = HASHES[hash_type]
        require(0 < hash_size <= fn().digest_size, "Invalid CodeDirectory hash size")
        require(hash_offset - nspecial * hash_size >= 0 and hash_offset + ncode * hash_size <= len(blob),
                "CodeDirectory hash table out of range")
        require(ident_offset < len(blob), "CodeDirectory identifier out of range")
        if ver >= 0x20100:
            require(struct.unpack_from(">I", blob, 44)[0] == 0, "Scatter CodeDirectory requires a dedicated verifier")
        if ver >= 0x20300:
            large_limit = struct.unpack_from(">Q", blob, 56)[0]
            if limit == 0:
                limit = large_limit
        require(limit == signature["offset"], "CodeDirectory does not seal every pre-signature byte")
        page_size = 1 << page_exp if page_exp else max(1, limit)
        require(ncode == math.ceil(limit / page_size), "CodeDirectory page count mismatch")
        failed_pages = []
        for index in range(ncode):
            expected = blob[hash_offset + index * hash_size:hash_offset + (index + 1) * hash_size]
            actual = fn(memoryview(raw)[index * page_size:min((index + 1) * page_size, limit)]).digest()[:hash_size]
            if actual != expected:
                failed_pages.append(index)
        specials = []
        for slot in range(1, nspecial + 1):
            expected = blob[hash_offset - slot * hash_size:hash_offset - (slot - 1) * hash_size]
            if not any(expected):
                continue
            material = external.get(slot)
            source = external_sources.get(slot, "embedded-blob")
            if material is None and slot in blobs:
                material = blobs[slot][1]
            status = "unresolved" if material is None else (
                "pass" if fn(material).digest()[:hash_size] == expected else "fail")
            specials.append({"slot": slot, "source": source, "status": status})
        directories.append({"slot": kind, "version": hex(ver), "flags": hex(flags),
                            "identifier": text_field(blob[ident_offset:]), "hash_type": hash_type,
                            "cdhash": fn(blob).digest()[:20].hex(), "pages": ncode,
                            "code_limit": limit, "failed_pages": failed_pages,
                            "special_slots": specials,
                            "passed": not failed_pages and all(s["status"] == "pass" for s in specials)})
    require(bool(directories), "Signed Mach-O has no CodeDirectory")
    return {"status": "pass" if all(d["passed"] for d in directories) else "fail",
            "code_directories": directories, "entitlements": entitlements,
            "cms_blob_present": 0x10000 in blobs,
            "certificate_trust_validated": False}


def inventory(archive):
    infos = archive.infolist()
    names = [info.filename for info in infos]
    require(len(names) == len(set(names)), "Duplicate ZIP member names")
    members, machos = [], []
    for info in infos:
        require(not info.filename.startswith("/") and ".." not in Path(info.filename).parts,
                "Unsafe archive path")
        raw = archive.read(info)  # zipfile also validates the CRC for every read.
        mode = info.external_attr >> 16
        members.append({"path": info.filename, "directory": info.is_dir(), "bytes": len(raw),
                        "compressed_bytes": info.compress_size, "crc32": f"{info.CRC:08x}",
                        "unix_mode": oct(mode), "sha256": digest(raw)})
        if not info.is_dir() and raw[:4] in MAGICS:
            machos.append(info.filename)
    return {"entries": len(infos), "files": sum(not i.is_dir() for i in infos),
            "uncompressed_bytes": sum(i.file_size for i in infos),
            "crc_validated": True, "members": members, "macho_paths": sorted(machos)}


def nested_cdhashes(archive, relative, base, signatures):
    nested = posixpath.normpath(base + "/" + relative)
    direct = signatures.get(nested)
    if direct is None:
        plist_name = nested + "/Info.plist"
        if plist_name not in archive.namelist():
            return []
        executable = plistlib.loads(archive.read(plist_name)).get("CFBundleExecutable")
        direct = signatures.get(nested + "/" + executable) if executable else None
    return [bytes.fromhex(d["cdhash"]) for d in (direct or {}).get("code_directories", [])]


def audit_resource_seals(archive, signatures):
    names = set(archive.namelist())
    result = {}
    for name in sorted(n for n in names if n.endswith("/_CodeSignature/CodeResources")):
        base = name.rsplit("/_CodeSignature/", 1)[0]
        doc = plistlib.loads(archive.read(name))
        checks = []
        for table in ("files", "files2"):
            for relative, value in doc.get(table, {}).items():
                require(not relative.startswith("/") and ".." not in relative.split("/"), "Unsafe sealed path")
                fields = {"hash": value} if isinstance(value, bytes) else value
                require(isinstance(fields, dict), "Unexpected resource-seal entry type")
                path = base + "/" + relative
                entry = {"table": table, "path": relative, "checks": []}
                for key, fn in (("hash", hashlib.sha1), ("hash2", hashlib.sha256)):
                    if key in fields:
                        status = "missing"
                        if path in names:
                            status = "pass" if fn(archive.read(path)).digest() == fields[key] else "fail"
                        elif fields.get("optional"):
                            status = "optional-missing"
                        entry["checks"].append({"kind": key, "status": status})
                if "symlink" in fields:
                    status = "missing"
                    if path in names:
                        is_link = stat.S_ISLNK(archive.getinfo(path).external_attr >> 16)
                        status = "pass" if is_link and archive.read(path).decode() == fields["symlink"] else "fail"
                    entry["checks"].append({"kind": "symlink", "status": status})
                if "cdhash" in fields:
                    available = nested_cdhashes(archive, relative, base, signatures)
                    entry["checks"].append({"kind": "cdhash", "status": "pass" if fields["cdhash"] in available else "fail"})
                    entry["requirements_authentication"] = "not evaluated; cdhash linkage only"
                if not entry["checks"]:
                    entry["checks"].append({"kind": "unsupported", "status": "unresolved"})
                entry["passed"] = all(check["status"] in ("pass", "optional-missing") for check in entry["checks"])
                checks.append(entry)
        result[name] = {"sha256": digest(archive.read(name)), "entries": len(checks),
                        "passed": all(check["passed"] for check in checks), "checks": checks}
    framework_seal = FRAMEWORK + "/_CodeSignature/CodeResources"
    require(framework_seal in result, "Rebuilt GeckoView framework has no resource seal")
    doc = plistlib.loads(archive.read(framework_seal))
    for path in list(EXPECTED_JS) + [ENGINE + "/.purgecaches"]:
        relative = path[len(FRAMEWORK) + 1:]
        value = doc.get("files2", {}).get(relative)
        require(isinstance(value, dict) and value.get("hash2") == hashlib.sha256(archive.read(path)).digest(),
                "Modified module/cache marker is absent or stale in framework SHA-256 seal: " + relative)
    return result


def markdown_report(report):
    failures = [c for c in report["checks"] if not c["passed"]]
    native = report.get("native_comparison", {})
    rows = ["# Final IPA native engine reuse audit", "",
            f"Status: **{'PASS' if report['passed'] else 'FAIL / REVIEW REQUIRED'}**", "",
            f"Candidate: `{report['candidate']['name']}`", "",
            f"SHA-256: `{report['candidate']['sha256']}`", "",
            "## Checks", "", "| Check | Result | Detail |", "|---|---|---|"]
    for check in report["checks"]:
        detail = check.get("detail", "").replace("|", "\\|").replace("\n", " ")
        rows.append(f"| {check['name']} | {'PASS' if check['passed'] else 'FAIL'} | {detail} |")
    rows += ["", "## Native payload comparison", "",
             "All non-signature header/load-command fields, every section layout/hash, and every byte after the load-command area up to the signature are compared. Only the code-signature command/tail and the __LINKEDIT virtual/file sizes can differ. Inserting a signature into an unsigned binary can consume zero-filled command padding and add at most 15 zero alignment bytes. A library replacement or relink is a failure, including Apple's Swift concurrency compatibility library.", "",
             "| Native payload | Exact bytes | Normalized code and data |", "|---|---|---|"]
    for path, value in native.items():
        rows.append(f"| `{path.removeprefix(APP + '/')}` | {'same' if value.get('byte_identical') else 'different'} | {'PASS' if value.get('passed') else 'FAIL'} |")
    rows += ["", "## Boundaries", "",
             "These are offline ZIP, Mach-O, signature-hash, resource-seal and JavaScript-syntax checks on the exact candidate bytes. CodeDirectory page/special-slot hashes and nested cdhash linkage do not authenticate an Apple certificate, verify a provisioning grant, or prove installation/JIT/Google Docs behavior on a device. The main app, Swift framework and two extensions are expected to be rebuilt; only the 18 stated native engine payloads are expected to retain their native bytes. The two complete Google Docs modules are parsed without executing them or resolving Gecko-specific imports. Physical iOS, Apple free-account entitlements and UI validation remain separate.", ""]
    if failures:
        rows += ["## Failed checks", ""] + [f"- {c['name']}: {c.get('detail', '')}" for c in failures] + [""]
    return "\n".join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--reference-map", type=Path,
                        default=Path(__file__).with_name("official-dist-bin-map.json"))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    report = {"generated_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
              "helper_sha256": file_digest(__file__), "checks": [],
              "reference": {"name": args.reference.name, "sha256": file_digest(args.reference)},
              "candidate": {"name": args.candidate.name, "bytes": args.candidate.stat().st_size,
                            "sha256": file_digest(args.candidate)}}
    checks = report["checks"]
    def check(name, passed, detail=""):
        checks.append({"name": name, "passed": bool(passed), "detail": detail})
    try:
        require(report["reference"]["sha256"] == OFFICIAL_SHA256, "Reference is not the audited official 0.23.3 IPA")
        require(file_digest(args.reference_map) == MAP_SHA256, "Official resource map hash differs")
        check("Official input and resource map", True, "Pinned IPA and map SHA-256 match")
        mapping = json.loads(args.reference_map.read_text())["reconstructable_dist_bin_files"]
        with zipfile.ZipFile(args.reference) as old, zipfile.ZipFile(args.candidate) as new:
            inv = inventory(new)
            report["inventory"] = inv
            check("Archive CRCs and member uniqueness", True, f"{inv['files']} files; {inv['entries']} entries")
            native_paths = []
            for entry in mapping:
                with old.open(entry["path"]) as stream:
                    if stream.read(4) in MAGICS:
                        native_paths.append(entry["path"])
            require(len(native_paths) == 18, "Official native-payload map must contain 18 Mach-Os")
            expected_mach = set(native_paths) | REBUILT
            check("Mach-O inventory", set(inv["macho_paths"]) == expected_mach,
                  f"Expected 22; actual {len(inv['macho_paths'])}; missing={sorted(expected_mach-set(inv['macho_paths']))}; extra={sorted(set(inv['macho_paths'])-expected_mach)}")
            comparisons = {}
            for path in sorted(native_paths):
                try:
                    comparisons[path] = compare_native(old.read(path), new.read(path))
                except (KeyError, ValueError, struct.error) as exc:
                    comparisons[path] = {"passed": False, "errors": [str(exc)]}
            report["native_comparison"] = comparisons
            check("18 native payloads retain code and data", all(c["passed"] for c in comparisons.values()),
                  "; ".join(path + ": " + ", ".join(c["errors"]) for path, c in comparisons.items() if not c["passed"]) or "All 18 normalized byte comparisons and section hashes match")
            modes = {path: oct(new.getinfo(path).external_attr >> 16)
                     for path in inv["macho_paths"]}
            report["executable_modes"] = modes
            bad_modes = [path for path in modes if stat.S_IMODE(new.getinfo(path).external_attr >> 16) != 0o755
                         or not stat.S_ISREG(new.getinfo(path).external_attr >> 16)]
            check("Mach-O executable modes", not bad_modes and UTILITIES <= set(modes),
                  "All Mach-Os, including five nested utilities, are regular files with mode 0755" if not bad_modes else str(bad_modes))
            changed_resources, missing_resources, expected_replacements = [], [], []
            resource_count = 0
            names = set(new.namelist())
            for entry in mapping:
                path = entry["path"]
                if path in native_paths:
                    continue
                resource_count += 1
                if path not in names:
                    missing_resources.append(path)
                    continue
                actual = digest(new.read(path))
                expected = EXPECTED_JS.get(path, entry["sha256"])
                if actual != expected:
                    changed_resources.append({"path": path, "expected_sha256": expected, "actual_sha256": actual})
                elif path in EXPECTED_JS:
                    expected_replacements.append(path)
            mapped_nested = {entry["path"] for entry in mapping if entry["path"].startswith(ENGINE + "/")}
            extra_nested = sorted({i.filename for i in new.infolist() if not i.is_dir() and i.filename.startswith(ENGINE + "/")} - mapped_nested)
            report["engine_resources"] = {"files_checked": resource_count, "missing": missing_resources,
                                          "unexpected_changes": changed_resources,
                                          "expected_replacements": expected_replacements,
                                          "extra_nested_files": extra_nested}
            check("Engine resource preservation", not missing_resources and not changed_resources and not extra_nested,
                  f"{resource_count} resources; {len(expected_replacements)} intended JS replacements; {len(missing_resources)} missing; {len(changed_resources)} unexpected changes; {len(extra_nested)} extra nested files")
            purge = ENGINE + "/.purgecaches"
            purge_ok = purge in names and new.read(purge) == old.read(purge) == b"\n"
            check("One-time Gecko cache invalidation marker", purge_ok, "Exact original one-byte .purgecaches marker is present" if purge_ok else "Missing/changed .purgecaches")
            manifest = new.read(ENGINE + "/chrome.manifest").decode("utf-8")
            theme_count = manifest.splitlines().count("resource default-theme file:default-theme/")
            check("Default theme registration", theme_count == 1, f"Exact theme registration appears {theme_count} time(s)")
            node = shutil.which("node")
            require(node is not None, "Node is required for actual built-module syntax checks")
            report["node_version"] = subprocess.check_output([node, "--version"], text=True).strip()
            js_checks = {}
            js_dir = args.output / "built-google-docs-modules"
            js_dir.mkdir(exist_ok=True)
            for path, expected in EXPECTED_JS.items():
                raw = new.read(path)
                extracted = js_dir / Path(path).name
                extracted.write_bytes(raw)
                result = subprocess.run([node, "--check", str(extracted)], capture_output=True, text=True, timeout=30)
                js_checks[path] = {"sha256": digest(raw), "expected_sha256": expected,
                                   "bytes": len(raw), "parser_exit_code": result.returncode,
                                   "parser_stdout": result.stdout, "parser_stderr": result.stderr,
                                   "passed": digest(raw) == expected and result.returncode == 0}
            report["javascript"] = js_checks
            check("Two actual built Google Docs modules", all(v["passed"] for v in js_checks.values()),
                  "Exact expected SHA-256 and Node --check on both full built modules")
            machos, signatures = {}, {}
            for path in inv["macho_paths"]:
                raw = new.read(path)
                parsed = parse_macho(raw)
                signatures[path] = audit_signature(raw, parsed, new, path)
                machos[path] = {key: value for key, value in parsed.items()
                                if key not in ("normalized_commands", "sections", "segments")}
            report["machos"], report["signatures"] = machos, signatures
            check("Architecture and encryption", all(m["cpu_type"] == 0x100000c and not any(e["cryptid"] for e in m["encryption"]) for m in machos.values()), "All thin arm64, no encrypted payload")
            cds = [cd for value in signatures.values() for cd in value["code_directories"]]
            check("CodeDirectory code and special-slot hashes", all(v["status"] in ("unsigned", "pass") for v in signatures.values()),
                  f"{len(cds)} CodeDirectories; {sum(cd['pages'] for cd in cds)} code pages; {sum(v['status']=='unsigned' for v in signatures.values())} unsigned Mach-Os (developer signing remains required)")
            resources = audit_resource_seals(new, signatures)
            report["resource_seals"] = resources
            fw_signature = signatures.get(FRAMEWORK + "/GeckoView", {})
            seals_authenticated = all(any(s["slot"] == 3 and s["status"] == "pass" for s in cd["special_slots"])
                                      for cd in fw_signature.get("code_directories", []))
            check("Rebuilt framework signature links its resource seal", bool(fw_signature.get("code_directories")) and seals_authenticated,
                  "Framework CodeDirectory special slot 3 validates its CodeResources bytes")
            old_seal = old.read(FRAMEWORK + "/_CodeSignature/CodeResources")
            new_seal = new.read(FRAMEWORK + "/_CodeSignature/CodeResources")
            check("Regenerated resource seals", old_seal != new_seal and all(s["passed"] for s in resources.values()),
                  f"{len(resources)} seals; {sum(s['entries'] for s in resources.values())} entries; explicit SHA-256 seals for both modified modules and .purgecaches")
            bundles = {}
            for path in sorted(REBUILT):
                base = path.rsplit("/", 1)[0]
                plist = plistlib.loads(new.read(base + "/Info.plist"))
                bundles[base] = {key: plist.get(key) for key in (
                    "CFBundleIdentifier", "CFBundleExecutable", "CFBundleShortVersionString",
                    "CFBundleVersion", "MinimumOSVersion", "NSExtension") if key in plist}
            report["bundles"] = bundles
            report["embedded_profiles"] = sorted(n for n in names if n.endswith(".mobileprovision"))
            check("Main app and both extensions retained", all(p in names for p in REBUILT),
                  "Reynard, rebuilt GeckoView, OpenIn and Reynard Helper executables/plists are present")
    except Exception as exc:
        check("Audit execution", False, type(exc).__name__ + ": " + str(exc))
    report["passed"] = all(c["passed"] for c in checks)
    (args.output / "audit.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    (args.output / "audit.md").write_text(markdown_report(report))
    print(json.dumps({"passed": report["passed"], "candidate_sha256": report["candidate"]["sha256"],
                      "checks": len(checks), "failed": [c for c in checks if not c["passed"]]}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
