#!/usr/bin/env python3
"""Reject unsigned release packages missing the engine, helper or fork bridge."""
import hashlib
import plistlib
import subprocess
import sys
import zipfile
from pathlib import Path

ipa = Path(sys.argv[1])
source = subprocess.check_output(["git", "rev-parse", "--short=7", "HEAD"], text=True).strip()
with zipfile.ZipFile(ipa) as archive:
    bad = archive.testzip()
    if bad:
        raise SystemExit(f"Corrupt ZIP member: {bad}")
    root = "Payload/Reynard.app/"
    info = plistlib.loads(archive.read(root + "Info.plist"))
    if info["CFBundleShortVersionString"] != "0.23.3" or info["CFBundleVersion"] != source:
        raise SystemExit(f"Unexpected build identity: {info.get('CFBundleShortVersionString')} / {info.get('CFBundleVersion')}")
    for extension in ["Reynard Helper", "OpenIn"]:
        prefix = root + "PlugIns/" + extension + ".appex/"
        extension_info = plistlib.loads(archive.read(prefix + "Info.plist"))
        if not archive.read(prefix + extension_info["CFBundleExecutable"]):
            raise SystemExit(f"Empty executable: {extension}")
    engine = root + "Frameworks/GeckoView.framework/Frameworks/"
    archive.getinfo(root + "Frameworks/XUL")
    for utility in ["pingsender", "plugin-container", "xpcshell", "pk12util", "certutil"]:
        entry = archive.getinfo(engine + utility)
        if not (entry.external_attr >> 16) & 0o111:
            raise SystemExit(f"Executable mode lost for Gecko utility: {utility}")
    module = archive.read(engine + "modules/GeckoViewContent.sys.mjs")
    for event in [b"GeckoView:GoogleDocsPan", b"GeckoView:GoogleDocsContextMenu", b"GeckoView:GoogleDocsClipboardCommand"]:
        if event not in module:
            raise SystemExit(f"Missing packaged Docs event: {event.decode()}")
    print(f"Verified Reynard {info['CFBundleShortVersionString']} ({source}), engine and both extensions.")
print(f"SHA256 {hashlib.sha256(ipa.read_bytes()).hexdigest()}")
