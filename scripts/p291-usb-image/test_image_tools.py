#!/usr/bin/env python3
from __future__ import annotations

import importlib.util
import struct
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load_module(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, HERE / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


bootmod = load_module("extract_android_boot", "extract_android_boot.py")
sparsemod = load_module("sparse_to_raw", "sparse_to_raw.py")
patchmod = load_module("patch_fstab", "patch_fstab.py")
image_mod = load_module("make_usb_image", "make_usb_image.py")


class UImageTests(unittest.TestCase):
    def test_uimage_crc_and_arch(self):
        content = b"\x1f\x8b" + b"ramdisk-test" * 100
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "ramdisk.uimg"
            path.write_bytes(bootmod.make_uimage(content, "test ramdisk"))
            bootmod.verify_uimage(path, bootmod.IH_TYPE_RAMDISK)
            bad = bytearray(path.read_bytes())
            bad[-1] ^= 1
            path.write_bytes(bad)
            with self.assertRaisesRegex(ValueError, "payload CRC"):
                bootmod.verify_uimage(path, bootmod.IH_TYPE_RAMDISK)

    def test_extract_android_v0_ramdisk(self):
        payload = b"070701" + b"test-ramdisk"
        compressed = __import__("gzip").compress(payload)
        page = 2048
        kernel = b"K" * 3000
        kernel_size = len(kernel)
        ramdisk_offset = page + ((kernel_size + page - 1) // page) * page
        header = bytearray(page)
        header[:8] = b"ANDROID!"
        struct.pack_into("<10I", header, 8,
                         kernel_size, 0x1080000, len(compressed), 0x2000000,
                         0, 0, 0, page, 0, 0)
        data = bytes(header) + kernel + b"\0" * (ramdisk_offset - page - len(kernel)) + compressed
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "boot.img"
            path.write_bytes(data)
            self.assertEqual(bootmod.extract_ramdisk(path), compressed)


class SparseTests(unittest.TestCase):
    def test_sparse_raw_fill_and_dontcare_chunks(self):
        block = 4096
        raw = b"A" * block
        fill = b"\x11\x22\x33\x44"
        chunks = []

        def chunk(kind: int, blocks: int, data: bytes = b"") -> bytes:
            total = 12 + len(data)
            return struct.pack("<HHII", kind, 0, blocks, total) + data

        chunks.append(chunk(sparsemod.CHUNK_RAW, 1, raw))
        chunks.append(chunk(sparsemod.CHUNK_FILL, 1, fill))
        chunks.append(chunk(sparsemod.CHUNK_DONT_CARE, 1))
        chunks.append(chunk(sparsemod.CHUNK_CRC32, 0, b"\0\0\0\0"))
        header = struct.pack("<IHHHHIIII", sparsemod.ANDROID_SPARSE_MAGIC,
                             1, 0, 28, 12, block, 3, len(chunks), 0)
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "sparse.img"
            output = Path(temp) / "raw.img"
            source.write_bytes(header + b"".join(chunks))
            self.assertEqual(sparsemod.convert(source, output), 3 * block)
            data = output.read_bytes()
            self.assertEqual(data[:block], raw)
            self.assertEqual(data[block:2 * block], fill * (block // 4))
            self.assertEqual(data[2 * block:], b"\0" * block)


class FstabTests(unittest.TestCase):
    def test_redirect_data_and_remove_encryption_flags(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fstab = root / "fstab.gxl"
            fstab.write_text(
                "/dev/block/data /data ext4 rw,nosuid,nodev wait,check,forceencrypt=footer\n"
                "/dev/block/system /system ext4 ro wait\n",
                encoding="utf-8",
            )
            changed, output = patchmod.patch_file(fstab)
            text = fstab.read_text(encoding="utf-8")
            self.assertIn("/dev/block/sda9 /data ext4", text)
            self.assertNotIn("forceencrypt", text)
            self.assertIn("/dev/block/sda5 /system ext4", text)
            self.assertIn("/data", changed)
            self.assertIn("/system", changed)
            entries = patchmod.inspect_data_entries(output)
            self.assertEqual(entries[0]["device"], "/dev/block/sda9")
            self.assertTrue(patchmod.data_entries_are_usb(entries))

    def test_fstab_data_guard_rejects_missing_or_unsafe_entries(self):
        self.assertFalse(patchmod.data_entries_are_usb([]))
        unsafe = patchmod.inspect_data_entries([
            "/dev/block/sda9 /data ext4 rw wait\n",
            "/dev/block/mmcblk0p12 /data ext4 rw wait\n",
        ])
        self.assertFalse(patchmod.data_entries_are_usb(unsafe))
        unknown = patchmod.inspect_data_entries(["/data unsupported-format\n"])
        self.assertFalse(patchmod.data_entries_are_usb(unknown))

    def test_create_mbr_layout_for_ext4_inputs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sources = {}
            for name in ("system", "vendor", "product", "odm"):
                image = root / f"{name}.img"
                data = bytearray(4096)
                data[1024 + 0x38 : 1024 + 0x3A] = b"\x53\xef"
                image.write_bytes(data)
                sources[name] = image
            output = root / "usb.img"
            layout = image_mod.create_mbr(output, sources)
            with output.open("rb") as stream:
                mbr = stream.read(512)
            self.assertEqual(mbr[510:512], b"\x55\xaa")
            self.assertEqual(mbr[450], 0x0C)  # first partition: FAT32 LBA
            self.assertEqual(mbr[466], 0x0F)  # second partition: extended LBA
            self.assertEqual([p["number"] for p in layout["partitions"] if p["name"] not in ("boot", "extended")], list(range(5, 12)))
            for part in layout["partitions"]:
                if part["number"] == 5:
                    ebr_offset = (part["start_sector"] - 2048) * 512
                    with output.open("rb") as stream:
                        stream.seek(ebr_offset)
                        ebr = stream.read(512)
                    self.assertEqual(ebr[510:512], b"\x55\xaa")


if __name__ == "__main__":
    unittest.main()
