#!/usr/bin/env python3
"""Create a legacy-MBR USB disk image with Android partitions and a FAT boot area.

The first partition is FAT32 for the Amlogic U-Boot script. The Android ext4
partitions are logical MBR partitions 5-11, so old firmware can still see the
first FAT partition while Linux sees a conventional /dev/block/sdaN USB disk.
Run as root on Linux; the script writes only the image file it creates.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

SECTOR = 512
ALIGN_SECTORS = 2048  # 1 MiB
BOOT_MIB = 256
SYSTEM_SLACK_MIB = 16
DATA_MIB = 1024
METADATA_MIB = 32
CACHE_MIB = 128


def align_up(value: int, multiple: int) -> int:
    return ((value + multiple - 1) // multiple) * multiple


def part_entry(status: int, ptype: int, start: int, sectors: int) -> bytes:
    if start < 0 or sectors <= 0 or start > 0xFFFFFFFF or sectors > 0xFFFFFFFF:
        raise ValueError("partition is outside legacy MBR limits")
    # Saturated CHS values are customary when LBA is authoritative.
    return bytes((status, 0xFE, 0xFF, 0xFF, ptype, 0xFE, 0xFF, 0xFF)) + start.to_bytes(4, "little") + sectors.to_bytes(4, "little")


def raw_ext4_size(path: Path) -> int:
    size = path.stat().st_size
    if size < 2048 + 0x3A:
        raise ValueError(f"partition image too small: {path}")
    with path.open("rb") as stream:
        stream.seek(1024 + 0x38)
        magic = stream.read(2)
    if magic != b"\x53\xef":
        raise ValueError(f"{path} is not a raw ext4 image (magic={magic.hex()})")
    return size


def create_mbr(path: Path, raw: dict[str, Path]) -> dict[str, object]:
    sizes = {name: raw_ext4_size(source) for name, source in raw.items()}
    boot_start = ALIGN_SECTORS
    boot_sectors = BOOT_MIB * 1024 * 1024 // SECTOR
    boot_end = boot_start + boot_sectors
    extended_start = align_up(boot_end, ALIGN_SECTORS)

    logical_specs = [
        ("system", max(sizes["system"] + SYSTEM_SLACK_MIB * 1024 * 1024, sizes["system"])),
        ("vendor", sizes["vendor"] + 8 * 1024 * 1024),
        ("product", sizes["product"] + 8 * 1024 * 1024),
        ("odm", sizes["odm"] + 8 * 1024 * 1024),
        ("data", DATA_MIB * 1024 * 1024),
        ("metadata", METADATA_MIB * 1024 * 1024),
        ("cache", CACHE_MIB * 1024 * 1024),
    ]
    ebrs: list[dict[str, int | str]] = []
    ebr = extended_start
    for index, (name, minimum_bytes) in enumerate(logical_specs):
        start = align_up(ebr + 1, ALIGN_SECTORS)
        sectors = align_up(math.ceil(minimum_bytes / SECTOR), ALIGN_SECTORS)
        end = start + sectors
        ebrs.append({"number": index + 5, "name": name, "ebr": ebr, "start": start, "sectors": sectors, "end": end})
        ebr = align_up(end, ALIGN_SECTORS)

    total_sectors = align_up(ebr + ALIGN_SECTORS, ALIGN_SECTORS)
    if total_sectors >= 0xFFFFFFFF:
        raise ValueError("image exceeds 2 TiB MBR limit")
    extended_sectors = total_sectors - extended_start
    image_bytes = total_sectors * SECTOR
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as image:
        image.truncate(image_bytes)
        mbr = bytearray(SECTOR)
        mbr[446:462] = part_entry(0x80, 0x0C, boot_start, boot_sectors)
        mbr[462:478] = part_entry(0, 0x0F, extended_start, extended_sectors)
        mbr[510:512] = b"\x55\xaa"
        image.seek(0)
        image.write(mbr)

        for index, entry in enumerate(ebrs):
            sector = bytearray(SECTOR)
            relative_data_start = int(entry["start"]) - int(entry["ebr"])
            sector[446:462] = part_entry(0, 0x83, relative_data_start, int(entry["sectors"]))
            if index + 1 < len(ebrs):
                next_ebr = int(ebrs[index + 1]["ebr"])
                sector[462:478] = part_entry(0, 0x0F, next_ebr - extended_start, total_sectors - next_ebr)
            sector[510:512] = b"\x55\xaa"
            image.seek(int(entry["ebr"]) * SECTOR)
            image.write(sector)
        image.flush()
        os.fsync(image.fileno())

    return {
        "image_bytes": image_bytes,
        "sector_size": SECTOR,
        "partition_table": "MBR with one FAT32 primary and chained extended logical partitions",
        "partitions": [
            {"number": 1, "name": "boot", "start_sector": boot_start, "sectors": boot_sectors, "filesystem": "FAT32"},
            {"number": 2, "name": "extended", "start_sector": extended_start, "sectors": extended_sectors, "filesystem": "container"},
            *[{"number": int(p["number"]), "name": str(p["name"]), "start_sector": int(p["start"]), "sectors": int(p["sectors"]), "filesystem": "ext4", **({"source_bytes": sizes[str(p["name"])]} if str(p["name"]) in sizes else {})} for p in ebrs],
        ],
    }


def run(command: list[str]) -> str:
    print("+", " ".join(command), flush=True)
    result = subprocess.run(command, check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.stdout:
        print(result.stdout.rstrip(), flush=True)
    return result.stdout.strip()


def wait_for_partitions(loop: str, numbers: list[int]) -> None:
    deadline = time.monotonic() + 15
    missing: list[str] = []
    while time.monotonic() < deadline:
        missing = [f"{loop}p{number}" for number in numbers if not Path(f"{loop}p{number}").exists()]
        if not missing:
            return
        time.sleep(0.2)
    raise RuntimeError("loop partition devices did not appear: " + ", ".join(missing))


def copy_to_block(source: Path, device: str) -> None:
    run(["dd", f"if={source}", f"of={device}", "bs=4M", "conv=fsync", "status=progress"])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--system", type=Path, required=True)
    parser.add_argument("--vendor", type=Path, required=True)
    parser.add_argument("--product", type=Path, required=True)
    parser.add_argument("--odm", type=Path, required=True)
    parser.add_argument("--boot-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--layout-json", type=Path, required=True)
    args = parser.parse_args()

    if os.geteuid() != 0:
        raise SystemExit("run this script as root (the GitHub Actions job uses sudo)")
    raw = {"system": args.system, "vendor": args.vendor, "product": args.product, "odm": args.odm}
    required_boot = ("aml_autoscript", "kernel.uimg", "ramdisk.uimg", "dtb.img")
    for name in required_boot:
        if not (args.boot_dir / name).is_file():
            raise SystemExit(f"missing boot file: {args.boot_dir / name}")

    layout = create_mbr(args.output, raw)
    loop = run(["losetup", "--find", "--show", "--partscan", str(args.output)])
    mounted_boot: Path | None = None
    try:
        subprocess.run(["udevadm", "settle"], check=False)
        numbers = [1] + list(range(5, 12))
        wait_for_partitions(loop, numbers)
        boot_dev = f"{loop}p1"
        run(["mkfs.vfat", "-F", "32", "-n", "P291BOOT", boot_dev])

        number_by_name = {str(item["name"]): int(item["number"]) for item in layout["partitions"] if item["name"] not in ("boot", "extended")}
        for name, source in raw.items():
            copy_to_block(source, f"{loop}p{number_by_name[name]}")

        for name, label in (("data", "P291DATA"), ("metadata", "P291META"), ("cache", "P291CACHE")):
            run(["mkfs.ext4", "-F", "-q", "-m", "0", "-L", label,
                 "-E", "lazy_itable_init=0,lazy_journal_init=0",
                 f"{loop}p{number_by_name[name]}"])

        with tempfile.TemporaryDirectory(prefix="p291-usb-boot-") as temp:
            mounted_boot = Path(temp) / "boot"
            mounted_boot.mkdir()
            run(["mount", "-t", "vfat", boot_dev, str(mounted_boot)])
            for child in args.boot_dir.iterdir():
                dest = mounted_boot / child.name
                if child.is_file():
                    shutil.copy2(child, dest)
            run(["sync"])
            run(["umount", str(mounted_boot)])
            mounted_boot = None

        run(["sync"])
    finally:
        if mounted_boot is not None and mounted_boot.exists():
            subprocess.run(["umount", str(mounted_boot)], check=False)
        subprocess.run(["losetup", "-d", loop], check=False)

    args.layout_json.parent.mkdir(parents=True, exist_ok=True)
    args.layout_json.write_text(json.dumps(layout, indent=2) + "\n", encoding="utf-8")
    print(f"Created {args.output} ({args.output.stat().st_size} bytes)", flush=True)
    print(f"Layout: {args.layout_json}", flush=True)


if __name__ == "__main__":
    main()
