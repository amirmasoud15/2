#!/usr/bin/env python3
"""Redirect Android fstab entries to the USB disk used by the P291 test image."""
from __future__ import annotations

import argparse
import json
import re
import stat
from pathlib import Path

# MBR layout produced by make_usb_image.py. The USB drive is /dev/block/sda.
USB_BY_MOUNT = {
    "/system": "/dev/block/sda5",
    "/vendor": "/dev/block/sda6",
    "/product": "/dev/block/sda7",
    "/odm": "/dev/block/sda8",
    "/data": "/dev/block/sda9",
    "/metadata": "/dev/block/sda10",
    "/cache": "/dev/block/sda11",
}

# These flags are deliberately removed for the disposable USB test image. The
# source firmware's vbmeta is not used by this direct U-Boot USB boot path.
DROP_FS_MGR = re.compile(r"^(?:forceencrypt|encryptable|fileencryption|metadata_encryption|verify|avb)(?:=.*)?$")


def mount_key(value: str) -> str | None:
    key = value.rstrip("/") or "/"
    return key if key in USB_BY_MOUNT else None


def rewrite_standard(parts: list[str]) -> tuple[list[str], str] | None:
    if len(parts) < 3:
        return None
    key = mount_key(parts[1])
    if not key:
        return None
    parts[0] = USB_BY_MOUNT[key]
    if key in ("/data", "/metadata", "/cache") and len(parts) >= 3:
        parts[2] = "ext4"
    if key == "/data" and len(parts) >= 5:
        flags = [f for f in parts[4].split(",") if f and not DROP_FS_MGR.match(f)]
        if "wait" not in flags:
            flags.insert(0, "wait")
        parts[4] = ",".join(flags)
    return parts, key


def rewrite_twrp(parts: list[str]) -> tuple[list[str], str] | None:
    if len(parts) < 3:
        return None
    key = mount_key(parts[0])
    if not key:
        return None
    # TWRP recovery.fstab form: mountpoint fstype device flags=...
    parts[2] = USB_BY_MOUNT[key]
    if key in ("/data", "/metadata", "/cache"):
        parts[1] = "ext4"
    return parts, key


def inspect_data_entries(lines: list[str]) -> list[dict[str, object]]:
    """Report every /data record, including entries in an unknown syntax."""
    entries: list[dict[str, object]] = []
    for line_number, line in enumerate(lines, 1):
        body = line.partition("#")[0]
        parts = body.split()
        if not any(mount_key(part) == "/data" for part in parts):
            continue
        if len(parts) >= 3 and mount_key(parts[1]) == "/data":
            device, syntax = parts[0], "android"
        elif len(parts) >= 3 and mount_key(parts[0]) == "/data":
            device, syntax = parts[2], "twrp"
        else:
            device, syntax = None, "unrecognized"
        entries.append({"line": line_number, "device": device, "syntax": syntax})
    return entries


def data_entries_are_usb(entries: list[dict[str, object]]) -> bool:
    return bool(entries) and all(entry.get("device") == USB_BY_MOUNT["/data"] for entry in entries)


def patch_file(path: Path) -> tuple[list[str], list[str]]:
    original = path.read_text(encoding="utf-8", errors="replace")
    output: list[str] = []
    changed: list[str] = []
    for line in original.splitlines(keepends=True):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            output.append(line)
            continue
        body, sep, comment = line.partition("#")
        parts = body.split()
        result = rewrite_standard(parts)
        if result is None:
            result = rewrite_twrp(parts)
        if result is None:
            output.append(line)
            continue
        new_parts, key = result
        newline = "\n" if line.endswith("\n") else ""
        new_line = " ".join(new_parts)
        if sep:
            new_line += "  #" + comment.rstrip("\r\n")
        new_line += newline
        output.append(new_line)
        if new_line != line:
            changed.append(key)

    updated = "".join(output)
    if updated != original:
        mode = stat.S_IMODE(path.stat().st_mode)
        path.write_text(updated, encoding="utf-8")
        path.chmod(mode)
    return changed, output


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path, help="Mounted root of the Android vendor/system/odm images")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if not args.root.is_dir():
        raise SystemExit(f"not a directory: {args.root}")

    report: dict[str, object] = {"usb_device": "/dev/block/sda", "changed_files": [], "mounts_redirected": []}
    changed_mounts: set[str] = set()
    data_entries: list[dict[str, object]] = []
    candidates = sorted(p for p in args.root.rglob("*") if p.is_file() and "fstab" in p.name.lower())
    for path in candidates:
        changed, output = patch_file(path)
        if changed:
            report["changed_files"].append(str(path.relative_to(args.root)))
            changed_mounts.update(changed)
        for entry in inspect_data_entries(output):
            data_entries.append({"file": str(path.relative_to(args.root)), **entry})
    report["mounts_redirected"] = sorted(changed_mounts)
    report["fstab_files_found"] = [str(p.relative_to(args.root)) for p in candidates]
    report["data_fstab_entries"] = data_entries
    report["data_redirected"] = data_entries_are_usb(data_entries)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if not candidates:
        print("WARNING: no fstab file was found in this partition; the DTB fstab still redirects system/vendor/product/odm.")
    if "/data" not in changed_mounts:
        print("WARNING: no /data entry was redirected in this partition; inspect the device-tree/vendor fstab before physical boot.")


if __name__ == "__main__":
    main()
