#!/usr/bin/env python3
"""Safely stream the Android .img file from the pinned upstream tar.xz archive."""
from __future__ import annotations

import argparse
import hashlib
import tarfile
from pathlib import Path

EXPECTED_SIZE = 1_323_007_268
EXPECTED_SHA256 = "bd8a8d9c02f6aa1119e5ea7708f2b49a1e4c7fef6169d30bbd1604981eb042e5"
MAX_IMAGE_SIZE = 2 * 1024 * 1024 * 1024
CHUNK = 4 *  1024 * 1024


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)

    matches = []
    with tarfile.open(args.archive, mode="r:xz") as archive:
        for member in archive:
            if member.isfile() and member.name.lower().endswith(".img"):
                if member.size > MAX_IMAGE_SIZE:
                    raise SystemExit(f"refusing oversized archive member: {member.name} ({member.size})")
                matches.append(member)
        if len(matches) != 1:
            raise SystemExit(f"expected exactly one .img in firmware archive, found {len(matches)}")
        member = matches[0]
        if member.size != EXPECTED_SIZE:
            raise SystemExit(f"unexpected firmware image size: {member.size} (expected {EXPECTED_SIZE})")
        stream = archive.extractfile(member)
        if stream is None:
            raise SystemExit("could not read firmware image member")
        digest = hashlib.sha256()
        copied = 0
        with args.output.open("wb") as out:
            while True:
                block = stream.read(CHUNK)
                if not block:
                    break
                copied += len(block)
                if copied > EXPECTED_SIZE:
                    raise SystemExit("firmware image exceeds expected size")
                out.write(block)
                digest.update(block)

    actual = digest.hexdigest()
    if copied != EXPECTED_SIZE or actual != EXPECTED_SHA256:
        args.output.unlink(missing_ok=True)
        raise SystemExit(f"firmware .img integrity mismatch: size={copied}, sha256={actual}")
    print(f"Extracted {member.name}: {copied} bytes, sha256={actual}")


if __name__ == "__main__":
    main()
