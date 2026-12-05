# P291 Android 9 + ARM64 kernel USB test image

This repository's earlier `p291_lineage_arm64_usb_test.zip` only contained a kernel, boot ramdisk, and DTB; it was **not** a complete Android system. The workflow in `.github/workflows/build-p291-android9-usb.yml` now assembles a separate, experimental whole-disk image for USB testing. The single file to write to a USB drive is `P291-Android9-ARM64-USB.img.xz` in the GitHub Actions artifact named **P291-Android9-ARM64-USB-test-image**.

## What it contains

- ARM64 Linux 4.9.269 kernel built from `LineageOS/android_kernel_amlogic_linux-4.9` (commit `d693aba34c8485106a2eab21dabed4c74494ee2f`).
- The original P291 Android 9 ramdisk from the stock boot image in branch `22`, plus `system`, `vendor`, `product`, and `odm` partitions from a public HG680-LC/MGV2000/P291 firmware candidate. That candidate declares the 32-bit `armeabi-v7a` Android ABI; the kernel is AArch64 and has `CONFIG_COMPAT`. This is OEM Android 9 userland, **not a full LineageOS build**.
- The P291 2 GB DTB from this repository's stock boot image, with the Android fstab sources for those four OS partitions redirected to the USB disk.
- A FAT32 boot partition and ext4 Android partitions in one MBR disk image. The workflow downloads the pinned firmware during the build and verifies its SHA-256; the firmware binary is not committed to this repository.

Upstream firmware archive: [`android_tv_mgv2000-s905l3b_and_hg680-lc-s905l3_v9.tar.xz`](https://github.com/ophub/kernel/releases/download/tools/android_tv_mgv2000-s905l3b_and_hg680-lc-s905l3_v9.tar.xz).

Pinned archive SHA-256: `d5854687c8241e57769019497745b38019b7a6d3cab2be7cf06d918474cbda8e`

## Important limits and safe use

This is a **test image**, not a recovery/update ZIP and not an eMMC installer. Write the image to a separate USB drive with capacity at least equal to `image_bytes` in `P291-USB-partition-layout.json`; writing erases the selected USB drive. Use balenaEtcher or a comparable disk-imaging tool. Do not copy the `.img.xz` file onto a formatted USB. On Windows, do not accept prompts to format the ext4 partitions. For the first test, connect only this USB storage device so its Linux name remains `/dev/block/sda`.

Use only the device's `recovery_from_udisk` USB-recovery path. Do not use Amlogic USB Burning Tool, `update`, `aml_sdc_burn.ini`, or any install/flash option. `aml_autoscript` loads files from USB and invokes `bootm`; it contains no eMMC write, `saveenv`, or bootloader-update command. The script does not install the kernel or system on eMMC. Before making the disk image, the build requires an actual `/data` fstab entry to be redirected to USB `/dev/block/sda9`; it stops and withholds the image if it cannot confirm this. A failed run may provide a `P291-Android9-build-diagnostics` artifact containing the fstab report, but that report is not a bootable image.

The supplied 2021 bootloader's ability to start an ARM64 legacy U-Boot image is still unconfirmed, and this image has not been physically boot-tested. The external Android 9 firmware candidate includes a P291 2 GB DTB marker, but that alone does not prove that its vendor binaries, DDR configuration, or peripherals match this exact box. A bootloop, black screen, or missing Wi-Fi/audio/video is possible. If boot fails, remove the USB and power-cycle; do not switch to a burning/installation path. UART console is 115200 8N1.

GitHub Actions artifacts expire after 30 days by workflow configuration; rerun the workflow to rebuild. The large Android image is deliberately kept out of Git history.
