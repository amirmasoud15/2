#!/usr/bin/env python3
"""Extract a gzip ramdisk from an Android boot image and wrap it as a U-Boot uImage.

The script only parses image headers and checks the ramdisk compression stream. It
never executes content from the firmware image.
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import zlib
from pathlib import Path

ANDROID_MAGIC = b"ANDROID!"
UIMAGE_MAGIC = 0x27051956
IH_OS_LINUX = 5
IH_ARCH_ARM64 = 22
IH_TYPE_KERNEL = 2
IH_TYPE_RAMDISK = 3
IH_COMP_NONE = 0
MAX_RAMDISK_UNPACKED = 128 * 1024 * 1024


def extract_ramdisk(boot: Path) -> bytes:
    data = boot.read_bytes()
    if len(data) < 48 or data[:8] != ANDROID_MAGIC:
        raise ValueError(f"{boot} is not an Android boot image")

    # Android boot header v0-v2 share the first ten 32-bit fields.
    fields = struct.unpack_from("<10I", data, 8)
    kernel_size, _kernel_addr, ramdisk_size, _ramdisk_addr, _second_size, _second_addr, _tags_addr, page_size, header_version, _os_version = fields
    if header_version > 2:
        raise ValueError(f"unsupported Android boot header version {header_version}")
    if page_size < 512 or page_size > 65536 or page_size & (page_size - 1):
        raise ValueError(f"invalid Android boot page size {page_size}")
    if not kernel_size or not ramdisk_size:
        raise ValueError("boot image has an empty kernel or ramdisk")

    kernel_offset = page_size
    ramdisk_offset = kernel_offset + ((kernel_size + page_size - 1) // page_size) * page_size
    ramdisk_end = ramdisk_offset + ramdisk_size
    if ramdisk_end > len(data):
        raise ValueError("ramdisk range exceeds boot image size")

    ramdisk = data[ramdisk_offset:ramdisk_end]
    if not ramdisk.startswith(b"\x1f\x8b"):
        raise ValueError("Android boot ramdisk is not gzip-compressed")

    # Bound expansion while still validating gzip integrity before repackaging.
    inflater = zlib.decompressobj(16 + zlib.MAX_WBITS)
    unpacked = bytearray()
    for pos in range(0, len(ramdisk), 64 * 1024):
        chunk = ramdisk[pos : pos + 64 * 1024]
        unpacked.extend(inflater.decompress(chunk, MAX_RAMDISK_UNPACKED + 1 - len(unpacked)))
        if len(unpacked) > MAX_RAMDISK_UNPACKED:
            raise ValueError("ramdisk expands beyond the 128 MiB safety limit")
    unpacked.extend(inflater.flush(MAX_RAMDISK_UNPACKED + 1 - len(unpacked)))
    if len(unpacked) > MAX_RAMDISK_UNPACKED:
        raise ValueError("ramdisk expands beyond the 128 MiB safety limit")
    if not inflater.eof:
        raise ValueError("truncated gzip stream in Android ramdisk")
    if not (unpacked.startswith(b"070701") or unpacked.startswith(b"070702")):
        raise ValueError("gzip ramdisk payload is not a newc CPIO archive")
    return ramdisk


def make_uimage(payload: bytes, name: str, load: int = 0x08000000) -> bytes:
    if len(name.encode("ascii")) > 31:
        raise ValueError("uImage name must be at most 31 ASCII bytes")
    header = bytearray(64)
    struct.pack_into(">7I", header, 0,
                     UIMAGE_MAGIC, 0, 0, len(payload), load, 0,
                     zlib.crc32(payload) & 0xFFFFFFFF)
    header[28:32] = bytes((IH_OS_LINUX, IH_ARCH_ARM64, IH_TYPE_RAMDISK, IH_COMP_NONE))
    header[32:64] = name.encode("ascii").ljust(32, b"\0")
    struct.pack_into(">I", header, 4, zlib.crc32(header) & 0xFFFFFFFF)
    return bytes(header) + payload


def verify_uimage(path: Path, expected_type: int | None = None) -> None:
    image = path.read_bytes()
    if len(image) < 64:
        raise ValueError(f"{path}: truncated uImage")
    magic, header_crc, _stamp, size, _load, _entry, data_crc = struct.unpack_from(">7I", image, 0)
    if magic != UIMAGE_MAGIC or len(image) != 64 + size:
        raise ValueError(f"{path}: invalid uImage magic/length")
    header = bytearray(image[:64])
    struct.pack_into(">I", header, 4, 0)
    if (zlib.crc32(header) & 0xFFFFFFFF) != header_crc:
        raise ValueError(f"{path}: header CRC mismatch")
    if (zlib.crc32(image[64:]) & 0xFFFFFFFF) != data_crc:
        raise ValueError(f"{path}: payload CRC mismatch")
    if image[29] != IH_ARCH_ARM64:
        raise ValueError(f"{path}: expected ARM64 uImage arch=22, got {image[29]}")
    if expected_type is not None and image[30] != expected_type:
        raise ValueError(f"{path}: expected type {expected_type}, got {image[30]}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("boot_image", type=Path)
    parser.add_argument("ramdisk_gz", type=Path)
    parser.add_argument("ramdisk_uimage", type=Path)
    args = parser.parse_args()

    payload = extract_ramdisk(args.boot_image)
    args.ramdisk_gz.parent.mkdir(parents=True, exist_ok=True)
    args.ramdisk_gz.write_bytes(payload)
    args.ramdisk_uimage.write_bytes(make_uimage(payload, "P291 Android 9 USB ramdisk"))
    verify_uimage(args.ramdisk_uimage, IH_TYPE_RAMDISK)
    print(f"Android boot image: {args.boot_image.stat().st_size} bytes")
    print(f"gzip ramdisk: {len(payload)} bytes, sha256={hashlib.sha256(payload).hexdigest()}")
    print(f"uImage: {args.ramdisk_uimage.stat().st_size} bytes; CRCs verified; arch=ARM64")


if __name__ == "__main__":
    main()
