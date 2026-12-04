#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
preflight() {
  [[ "${MANIFEST_REPOSITORY:-}" =~ ^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$ ]] || { echo 'Invalid manifest repository'; exit 1; }
  [[ "${MANIFEST_COMMIT:-}" =~ ^[0-9a-f]{40}$ ]] || { echo 'A pinned manifest commit is required'; exit 1; }
  [[ "${LUNCH_TARGET:-}" =~ ^lineage_[a-zA-Z0-9_]+-userdebug$ ]] || { echo 'Expected lineage_<device>-userdebug'; exit 1; }
  for tool in git repo python3 java make curl unzip zip rsync sha256sum; do
    command -v "$tool" >/dev/null || { echo "Missing tool: $tool"; exit 1; }
  done
  local disk ram
  disk=$(df -Pk "$ROOT" | awk 'END {print $4}')
  ram=$(awk '/MemTotal/ {print $2}' /proc/meminfo)
  (( disk >= 400*1024*1024 )) || { echo 'At least 400 GiB free disk required for a clean build'; exit 1; }
  (( ram >= 30*1024*1024 )) || { echo 'Use a runner with at least 32 GB RAM'; exit 1; }
}
case "${1:-}" in
  preflight) preflight; exit 0 ;;
  build) preflight ;;
  *) echo "Usage: $0 preflight|build"; exit 2 ;;
esac
# Manifests, Android.mk and Soong definitions execute code: trusted owner input only.
mkdir -p "$ROOT/.sources"
cd "$ROOT/.sources"
[[ ! -e android ]] || { echo 'Use a clean disposable workspace; android already exists'; exit 1; }
mkdir android
cd android
repo init -u https://github.com/LineageOS/android.git -b lineage-20.0 --depth=1 --no-clone-bundle
git init "$ROOT/.sources/board-manifest"
git -C "$ROOT/.sources/board-manifest" remote add origin "https://github.com/$MANIFEST_REPOSITORY.git"
git -C "$ROOT/.sources/board-manifest" fetch --depth=1 origin "$MANIFEST_COMMIT"
git -C "$ROOT/.sources/board-manifest" checkout --detach FETCH_HEAD
mkdir -p .repo/local_manifests
found=0
for xml in "$ROOT"/.sources/board-manifest/*.xml; do
  [[ -f "$xml" ]] || continue
  cp "$xml" .repo/local_manifests/
  found=1
done
(( found == 1 )) || { echo 'Manifest repository has no root-level XML files'; exit 1; }
repo sync -c -j4 --no-clone-bundle --no-tags
repo manifest -r -o "$ROOT/.sources/resolved-manifest.xml"
# Android's environment scripts are not compatible with nounset.
set +u
source build/envsetup.sh
lunch "$LUNCH_TARGET"
mka target-files-package
set -u
PRODUCT_OUT="$(get_build_var PRODUCT_OUT)"
mkdir -p "$ROOT/artifacts"
cp "$ROOT/.sources/resolved-manifest.xml" "$ROOT/artifacts/"
find "$PRODUCT_OUT" -maxdepth 1 -type f -name '*.img' -exec cp '{}' "$ROOT/artifacts/" \;
find "$PRODUCT_OUT/obj/PACKAGING/target_files_intermediates" -maxdepth 1 -type f -name '*.zip' -exec cp '{}' "$ROOT/artifacts/" \;
cat > "$ROOT/artifacts/NOT-FLASHABLE.txt" <<'NOTICE'
Experimental build outputs, NOT a boot-tested M302A USB disk image.
Do not write these to eMMC or overwrite the existing bootloader.
Board-specific USB partitioning/boot integration and hardware testing are required.
NOTICE
(cd "$ROOT/artifacts"; sha256sum ./*.img ./*.zip > SHA256SUMS)
