#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
WORK=${WORK_DIR:-/tmp/p291-android9-usb-build}
OUT=${OUTPUT_DIR:-${TMPDIR:-/tmp}/p291-android9-usb-output}
FW_IMAGE=${FIRMWARE_IMAGE:?set FIRMWARE_IMAGE to the verified Amlogic Android 9 .img}
AMPACK=${AMPACK_BIN:?set AMPACK_BIN to the built ampack executable}
KERNEL_ZIP="$ROOT/artifacts/p291_lineage_arm64_usb_test.zip"
SCRIPTS="$ROOT/scripts/p291-usb-image"

[[ -f "$FW_IMAGE" ]] || { echo "firmware image missing: $FW_IMAGE" >&2; exit 2; }
[[ -x "$AMPACK" ]] || { echo "ampack executable missing: $AMPACK" >&2; exit 2; }
[[ -f "$KERNEL_ZIP" ]] || { echo "kernel bundle missing: $KERNEL_ZIP" >&2; exit 2; }
[[ "$(id -u)" -eq 0 ]] || { echo "run this script with sudo; it creates loop-backed filesystems only in the output image" >&2; exit 2; }

case "$WORK" in */p291-android9-usb-build|*/p291-android9-usb-work) ;; *) echo "refusing unexpected WORK_DIR: $WORK" >&2; exit 2 ;; esac
case "$OUT" in */p291-android9-usb-output) ;; *) echo "refusing unexpected OUTPUT_DIR: $OUT" >&2; exit 2 ;; esac
rm -rf -- "$WORK" "$OUT"
mkdir -p "$WORK/partitions" "$WORK/raw" "$WORK/kernel" "$WORK/boot" "$WORK/reports" "$OUT"

"$AMPACK" verify "$FW_IMAGE"
"$AMPACK" unpack "$FW_IMAGE" "$WORK/partitions"

for file in system.PARTITION vendor.PARTITION product.PARTITION odm.PARTITION; do
  [[ -s "$WORK/partitions/$file" ]] || { echo "missing expected firmware partition: $file" >&2; exit 1; }
done
[[ -s "$WORK/partitions/_aml_dtb.PARTITION" ]] || { echo "firmware is missing _aml_dtb.PARTITION" >&2; exit 1; }
python3 - "$WORK/partitions/_aml_dtb.PARTITION" <<'PY'
import sys, zlib
from pathlib import Path
path = Path(sys.argv[1])
raw = path.read_bytes()
if raw.startswith(b"\x1f\x8b"):
    decoder = zlib.decompressobj(16 + zlib.MAX_WBITS)
    decoded = decoder.decompress(raw, 32 * 1024 * 1024)
else:
    decoded = raw
if len(decoded) >= 32 * 1024 * 1024 or b"gxlx2_p291_2g" not in decoded:
    raise SystemExit("pinned Android 9 firmware does not contain the target P291 2 GB DTB marker")
print(f"Verified P291 2 GB marker in {path.name} ({len(decoded)} decompressed bytes)")
PY

unzip -q "$KERNEL_ZIP" -d "$WORK/kernel"
(cd "$WORK/kernel" && sha256sum --check SHA256SUMS.txt)
PYTHONPATH="$SCRIPTS" python3 - "$WORK/kernel/kernel.uimg" <<'PY'
import sys
from pathlib import Path
from extract_android_boot import verify_uimage, IH_TYPE_KERNEL
verify_uimage(Path(sys.argv[1]), IH_TYPE_KERNEL)
print("LineageOS-source kernel uImage CRCs verified; header architecture=ARM64")
PY

cp "$WORK/kernel/kernel.uimg" "$WORK/boot/kernel.uimg"
cp "$WORK/kernel/ramdisk.uimg" "$WORK/boot/ramdisk.uimg"
cp "$WORK/kernel/dtb.img" "$WORK/boot/dtb.img"
cp "$WORK/kernel/aml_autoscript" "$WORK/boot/aml_autoscript"
cp "$WORK/kernel/aml_autoscript.txt" "$WORK/boot/aml_autoscript.txt"
cp "$WORK/kernel/P291_ARM64.config" "$WORK/boot/P291_ARM64.config"

"$SCRIPTS/patch_dtb_fstab.sh" "$WORK/boot/dtb.img"

for partition in system vendor product odm; do
  python3 "$SCRIPTS/sparse_to_raw.py" \
    "$WORK/partitions/$partition.PARTITION" \
    "$WORK/raw/$partition.ext4"
done

# Redirect Android's writable data/cache metadata fstab entries to the USB disk
# when they are present in the firmware. System/vendor/product/odm are also
# redirected in the DTB fstab above. This only edits extracted ext4 filesystems.
for partition in system vendor product odm; do
  mountpoint="$WORK/mnt-$partition"
  mkdir -p "$mountpoint"
  mount -t ext4 -o loop,rw "$WORK/raw/$partition.ext4" "$mountpoint"
  python3 "$SCRIPTS/patch_fstab.py" "$mountpoint" --report "$WORK/reports/$partition-fstab.json"
  sync
  umount "$mountpoint"
done

python3 - "$WORK/reports" "$OUT" <<'PY'
import json, sys
from pathlib import Path
root=Path(sys.argv[1])
out=Path(sys.argv[2])
redirected=set()
files={}
data_entries=[]
data_reports=[]
for path in sorted(root.glob("*-fstab.json")):
    report=json.loads(path.read_text())
    redirected.update(report.get("mounts_redirected", []))
    entries=report.get("data_fstab_entries", [])
    data_entries.extend(entries)
    if entries:
        data_reports.append(report.get("data_redirected", False))
    files[path.name]=report
safe_data=bool(data_entries) and all(
    entry.get("device") == "/dev/block/sda9" for entry in data_entries
) and all(data_reports)
result={
    "android_firmware": "HG680-LC/MGV2000/P291 Android 9 public candidate",
    "system_fstab_from_dtb": {
        "system":"/dev/block/sda5", "vendor":"/dev/block/sda6",
        "product":"/dev/block/sda7", "odm":"/dev/block/sda8"
    },
    "partition_fstab_reports": files,
    "mounts_redirected_in_partition_fstabs": sorted(redirected),
    "data_fstab_entries": data_entries,
    "data_redirected_to_usb": safe_data,
    "physical_boot_tested": False
}
serialized=json.dumps(result, indent=2)+"\n"
(root/"P291-USB-BUILD-REPORT.json").write_text(serialized, encoding="utf-8")
out.mkdir(parents=True, exist_ok=True)
(out/"P291-USB-BUILD-REPORT.json").write_text(serialized, encoding="utf-8")
print("Redirected fstab mount points:", ", ".join(sorted(redirected)) or "none")
print("data_redirected_to_usb:", safe_data)
if not safe_data:
    raise SystemExit("FAIL-CLOSED: every discovered /data fstab entry must target USB /dev/block/sda9; refusing to create an image that could mount eMMC userdata.")
PY
cp "$WORK/reports/P291-USB-BUILD-REPORT.json" "$WORK/boot/P291-USB-BUILD-REPORT.json"
cp "$WORK/reports/P291-USB-BUILD-REPORT.json" "$OUT/P291-USB-BUILD-REPORT.json"

cat > "$WORK/boot/README.fa.txt" <<'EOF'
P291 / S905L3 / 2GB — تصویر آزمایشی بوت USB با Android 9 و کرنل ARM64

این تصویر برای نوشتن روی یک USB جداگانه است، نه روی حافظهٔ داخلی دستگاه. با balenaEtcher یا ابزار مشابه، فایل P291-Android9-ARM64-USB.img.xz را روی USB بنویس؛ ظرفیت USB باید دست‌کم برابر مقدار image_bytes در P291-USB-partition-layout.json باشد و این کار USB را کامل پاک می‌کند. هنگام تست، فقط همین USB را به دستگاه وصل کن. تصویر دارای پارتیشن FAT32 بوت و پارتیشن‌های ext4 سیستم Android است؛ فایل‌کپی ساده جایگزین نوشتن image نیست.

بوت فقط باید از مسیر recovery_from_udisk که در محیط بوت‌لودر شاخهٔ 22 دیده شده انجام شود؛ این مسیر روی سخت‌افزار آزمایش نشده است. دستگاه را با USB وصل و با روش معمول دکمهٔ Reset/Update وارد USB recovery کن. گزینهٔ Update، Amlogic USB Burning Tool، فایل aml_sdc_burn.ini یا هر ابزار نصب/فلش را اجرا نکن. اسکریپت AML داخل تصویر فقط از USB فایل می‌خواند و bootm را صدا می‌زند؛ فرمان نوشتن eMMC یا تغییر bootloader/env ندارد.

پارتیشن‌های system/vendor/product/odm داخل تصویر از firmware عمومی Android 9 برای خانوادهٔ HG680-LC / MGV2000 / P291 هستند؛ این firmware ABI اندروید ۳۲بیتی armeabi-v7a اعلام می‌کند. ramdisk از boot.img اصلی P291 شاخهٔ 22 گرفته شده و کرنل AArch64 از سورس LineageOS Amlogic 4.9 با CONFIG_COMPAT ساخته شده است. این یک بیلد کامل LineageOS نیست. بیلد فقط زمانی ادامه می‌یابد که fstab پارتیشن /data با موفقیت به /dev/block/sda9 روی USB redirect شده باشد؛ در غیر این صورت ساخت تصویر با خطای fail-closed متوقف می‌شود و image تولید نمی‌شود.

مهم: سازگاری این firmware عمومی با همین نمونهٔ P291، پشتیبانی U-Boot دستگاه از کرنل ARM64، و راه‌اندازی واقعی Android روی سخت‌افزار هنوز تأیید نشده است. احتمال بوت‌لوپ یا نبودن Wi-Fi/صدا/ویدئو وجود دارد. در صورت خطا، USB را جدا و دستگاه را خاموش/روشن کن؛ هیچ تضمینی برای بوت موفق داده نمی‌شود. برای لاگ اولیه از UART با 115200 8N1 استفاده کن.

اگر سیستم بالا آمد، برای توقف امن از منوی Android خاموشش کن؛ قطع برق هنگام نوشتن userdata روی USB می‌تواند فایل‌سیستم USB را خراب کند.
EOF

cat > "$WORK/boot/P291-USB-IMAGE-INFO.txt" <<EOF
Target: Amlogic S905L3 / P291 / 2 GB (unverified physical compatibility)
Android userland: public Android 9 HG680-LC/MGV2000/P291 firmware candidate
Ramdisk: original P291 Android 9 boot image from branch 22
Kernel: ARM64, LineageOS/android_kernel_amlogic_linux-4.9
Kernel source commit: d693aba34c8485106a2eab21dabed4c74494ee2f
Upstream firmware archive SHA-256: d5854687c8241e57769019497745b38019b7a6d3cab2be7cf06d918474cbda8e
The package is experimental and has not been tested on physical hardware.
No eMMC install/flash command is present in aml_autoscript.
EOF

(cd "$WORK/boot" && sha256sum aml_autoscript kernel.uimg ramdisk.uimg dtb.img P291_ARM64.config > SHA256SUMS.txt)

python3 "$SCRIPTS/make_usb_image.py" \
  --system "$WORK/raw/system.ext4" \
  --vendor "$WORK/raw/vendor.ext4" \
  --product "$WORK/raw/product.ext4" \
  --odm "$WORK/raw/odm.ext4" \
  --boot-dir "$WORK/boot" \
  --output "$OUT/P291-Android9-ARM64-USB.img" \
  --layout-json "$OUT/P291-USB-partition-layout.json"

cp "$WORK/boot/README.fa.txt" "$OUT/README.fa.txt"
cp "$WORK/boot/P291-USB-IMAGE-INFO.txt" "$OUT/P291-USB-IMAGE-INFO.txt"
cp "$WORK/boot/SHA256SUMS.txt" "$OUT/USB-BOOT-FILES-SHA256SUMS.txt"
cp "$WORK/reports/P291-USB-BUILD-REPORT.json" "$OUT/P291-USB-BUILD-REPORT.json"
mkdir -p "$OUT/fstab-reports"
cp -a "$WORK/reports/." "$OUT/fstab-reports/"
(cd "$OUT" && sha256sum P291-Android9-ARM64-USB.img > P291-Android9-ARM64-USB.img.sha256)

echo "USB image build finished: $OUT/P291-Android9-ARM64-USB.img"
