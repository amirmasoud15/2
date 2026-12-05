#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 1 ]]; then
  echo "usage: $0 DTB" >&2
  exit 2
fi
dtb=$1
[[ -f "$dtb" ]] || { echo "DTB not found: $dtb" >&2; exit 2; }

# This DTB contains Amlogic's Android fstab nodes. Redirect the immutable OS
# partitions to the logical partitions on the USB disk (MBR partition numbers
# 5-8); do not change eMMC partition tables or bootloader environment.
declare -A devices=(
  [system]="/dev/block/sda5"
  [vendor]="/dev/block/sda6"
  [product]="/dev/block/sda7"
  [odm]="/dev/block/sda8"
)
for partition in system vendor product odm; do
  node="/firmware/android/fstab/$partition"
  current=$(fdtget -t s "$dtb" "$node" dev)
  if [[ "$current" != "/dev/block/$partition" ]]; then
    echo "unexpected $partition fstab source in DTB: $current" >&2
    exit 1
  fi
  fdtput -t s "$dtb" "$node" dev "${devices[$partition]}"
done

for partition in system vendor product odm; do
  node="/firmware/android/fstab/$partition"
  actual=$(fdtget -t s "$dtb" "$node" dev)
  [[ "$actual" == "${devices[$partition]}" ]] || {
    echo "failed to redirect $partition fstab: $actual" >&2
    exit 1
  }
done

# A full FDT parse after edits catches malformed headers and structure blocks.
dtc -I dtb -O dts -o /dev/null "$dtb"
sha256sum "$dtb"
