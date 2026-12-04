# M302A mainline Android build infrastructure

**Status: build infrastructure only. No working board port or bootable Android image is included.**

Target: Amlogic Meson GXL S905L3b / MBH-M302A, Android 13 (LineageOS 20),
using the known-working `6.18.63-ophub` kernel and
`meson-gxl-s905l3b-m302a.dtb`. Native Android, not Waydroid.

## Known hardware evidence

The user's running Armbian kernel has built-in Binder/binderfs, memfd,
DMA-BUF heaps and sync support. `meson-drm` and `lima` are bound.
GPU/video decoding work under Linux according to the user; Android HAL
compatibility is **not** established. PSI is disabled. USB boot is available,
UART is not. Existing eMMC must remain untouched.

## What is still missing

A real, tested board port is needed before this workflow can build the target:

- device/product definitions, BoardConfig and a matching vendor configuration;
- Android init/ramdisk, fstab, ueventd permissions and SELinux policies;
- matching prebuilt kernel, DTB and modules obtained from the actual device;
- Android-built Mesa/Lima, a compatible allocator/gralloc and DRM composer;
- audio/network integration and a Codec2 component for the actual decoder API;
- USB boot packaging, persistent diagnostics and local-network debug access;
- verification that the selected Android userspace works with this kernel,
  including memory management without PSI or a justified kernel rebuild.

An ordinary phone GSI does not supply this missing board support. Copying a
Debian root filesystem or renaming an Android image will not implement it.
LineageOS does not provide app root by default; userdebug ADB root is distinct.

## GitHub Actions build

`.github/workflows/lineage-mainline.yml` is manual-only. It deliberately does
not invent a board port or silently fall back to a generic phone target.

1. Provision a **dedicated disposable Ubuntu x86_64 self-hosted runner** with
   labels `self-hosted`, `linux`, `x64`, `android-build`. Use at least 32 GB RAM
   and 400 GiB free disk (more may be needed), and Android 13 build dependencies,
   Java 11, and Google's `repo` utility. Standard GitHub-hosted runners are not
   a suitable default for a complete source build.
2. Supply a trusted GitHub manifest repository and its full commit SHA. Its
   root-level XML manifests must supply the complete M302A board port and its
   dependencies, preferably pinned to commits. Android's build executes code
   from these sources: never use untrusted manifests on a persistent runner.
3. Run the workflow on this branch with that manifest and the board port's
   `lineage_<device>-userdebug` lunch target.
4. Download the images, target-files ZIP and resolved source manifest. These
   are **not** a ready-to-flash USB disk image and are not boot-tested.

Full source fetch/build needs access to GitHub, android.googlesource.com and
other dependency hosts. The current Arena sandbox cannot perform this build:
its measured resources were approximately 20 GiB free disk and 4 GiB RAM,
and its network allowlist excludes Android's source host.

The workflow is defined on the working branch. GitHub may require a workflow
on the default branch before offering manual dispatch in the Actions UI.
No automated eMMC flashing, bootloader installation or network-open ADB is
included. Do not expose a build runner or debug ADB to the public internet.

## Local validation

```sh
bash -n scripts/build-lineage.sh
```

This checks shell syntax only, not Android build correctness or hardware boot.
