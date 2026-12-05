#!/usr/bin/env python3
"""Convert Android sparse images to raw ext4 images without external SDK tools."""
from __future__ import annotations

import argparse
import shutil
import struct
from pathlib import Path

ANDROID_SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW = 0xCAC1
CHUNK_FILL = 0xCAC2
CHUNK_DONT_CARE = 0xCAC3
CHUNK_CRC32 = 0xCAC4
MAX_RAW_SIZE = 16 * 1024 * 1024 * 1024
COPY_CHUNK = 4 * 1024 * 1024


def copy_exact(src, dst, count: int) -> None:
    left = count
    while left:
        block = src.read(min(left, COPY_CHUNK))
        if not block:
            raise ValueError("unexpected end of sparse image")
        dst.write(block)
        left -= len(block)


def convert(source: Path, output: Path) -> int:
    with source.open("rb") as src:
        header = src.read(28)
        if len(header) < 4:
            raise ValueError(f"{source} is empty or truncated")
        magic = struct.unpack_from("<I", header)[0]
        output.parent.mkdir(parents=True, exist_ok=True)
        if magic != ANDROID_SPARSE_MAGIC:
            # Raw ext4 partition image. Copy rather than silently interpreting it.
            src.seek(0)
            with output.open("wb") as dst:
                shutil.copyfileobj(src, dst, COPY_CHUNK)
            return output.stat().st_size

        if len(header) != 28:
            raise ValueError("truncated Android sparse image header")
        (_magic, major, minor, file_header_size, chunk_header_size, block_size,
         total_blocks, total_chunks, _checksum) = struct.unpack("<IHHHHIIII", header)
        if major != 1 or minor > 0:
            raise ValueError(f"unsupported Android sparse version {major}.{minor}")
        if file_header_size < 28 or chunk_header_size < 12:
            raise ValueError("invalid sparse header sizes")
        if block_size < 512 or block_size > 1024 * 1024 or block_size & (block_size - 1):
            raise ValueError(f"invalid sparse block size {block_size}")
        expected_size = total_blocks * block_size
        if expected_size > MAX_RAW_SIZE:
            raise ValueError(f"raw image too large ({expected_size} bytes)")
        src.seek(file_header_size)
        cursor = 0
        with output.open("wb") as dst:
            for index in range(total_chunks):
                chunk_header = src.read(chunk_header_size)
                if len(chunk_header) != chunk_header_size:
                    raise ValueError(f"truncated header for sparse chunk {index}")
                chunk_type, _reserved, chunk_blocks, total_size = struct.unpack_from("<HHII", chunk_header)
                data_size = total_size - chunk_header_size
                if total_size < chunk_header_size:
                    raise ValueError(f"invalid size for sparse chunk {index}")
                chunk_bytes = chunk_blocks * block_size
                if cursor + chunk_bytes > expected_size:
                    raise ValueError(f"sparse chunk {index} exceeds declared image size")
                if chunk_type == CHUNK_RAW:
                    if data_size != chunk_bytes:
                        raise ValueError(f"raw chunk {index} has inconsistent size")
                    copy_exact(src, dst, data_size)
                elif chunk_type == CHUNK_FILL:
                    if data_size != 4:
                        raise ValueError(f"fill chunk {index} must contain one 4-byte pattern")
                    pattern = src.read(4)
                    if len(pattern) != 4:
                        raise ValueError(f"truncated fill pattern in chunk {index}")
                    buffer = pattern * (min(COPY_CHUNK, max(4, chunk_bytes)) // 4)
                    left = chunk_bytes
                    while left:
                        part = buffer[: min(left, len(buffer))]
                        dst.write(part)
                        left -= len(part)
                elif chunk_type == CHUNK_DONT_CARE:
                    if data_size != 0:
                        raise ValueError(f"don't-care chunk {index} unexpectedly contains data")
                    dst.seek(chunk_bytes, 1)
                elif chunk_type == CHUNK_CRC32:
                    if chunk_bytes != 0 or data_size != 4:
                        raise ValueError(f"invalid CRC chunk {index}")
                    if len(src.read(4)) != 4:
                        raise ValueError(f"truncated CRC chunk {index}")
                else:
                    raise ValueError(f"unknown sparse chunk type 0x{chunk_type:04x}")
                cursor += chunk_bytes
            if cursor != expected_size:
                raise ValueError(f"sparse image expands to {cursor}, expected {expected_size}")
            dst.truncate(expected_size)
        while trailing := src.read(COPY_CHUNK):
            if any(trailing):
                raise ValueError("nonzero trailing data after Android sparse image")
        return expected_size


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    size = convert(args.input, args.output)
    with args.output.open("rb") as image:
        image.seek(1024 + 0x38)
        ext4_magic = image.read(2)
    if ext4_magic != b"\x53\xef":
        raise ValueError(f"{args.input} did not convert to an ext4 image (magic={ext4_magic.hex()})")
    print(f"{args.input.name}: {args.input.stat().st_size} -> {size} bytes raw ext4")


if __name__ == "__main__":
    main()
