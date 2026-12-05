# P291 ARM64 USB kernel test kit

`p291_lineage_arm64_usb_test.zip` is an experimental, USB-only boot test kit for the Amlogic S905L3 / P291 2 GB device. It was created from the LineageOS Amlogic 4.9 kernel source and uses the stock Android 9 ramdisk plus the P291 2 GB DTB extracted from branch `22`.

**This is not a LineageOS ROM and not a recovery-flashable/update ZIP.** Extract the contents to the root of a FAT32 USB drive. The included `aml_autoscript` is designed for the existing U-Boot `recovery_from_udisk` path; it only loads the kernel, ramdisk and DTB from USB, then runs `bootm`. It contains no eMMC write, `saveenv`, USB-burning or bootloader-flash command. Do not add `aml_sdc_burn.ini` or use USB Burning Tool.

The stock Android 9 ramdisk may mount and write to the existing eMMC `userdata` during normal Android startup, even though this package does not install the kernel or ROM to eMMC. The system/vendor partitions and proprietary modules remain the stock ones. Wi-Fi, Bluetooth, GPU, HDMI, audio and video decoding are not validated.

The supplied 2021 bootloader's ability to boot an ARM64 legacy U-Boot image is unverified. If it rejects the ARM64 image or bootloops, remove the USB and power-cycle; the kernel image is not written to eMMC. Use UART at 115200 8N1 if you need early boot logs. This package has not been tested on the physical device.