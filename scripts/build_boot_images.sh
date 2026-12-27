#!/usr/bin/env bash
# 仅在上传全部产物时执行。三个变体共用一份签名密钥和 Android 12 ramdisk。
set -euo pipefail

tmp=$(mktemp -d "$RUNNER_TEMP/boot.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:2048 -out boot-key.pem

args=(--header_version 4)
if [[ $ANDROID_VERSION == android12 ]]; then
  base=https://dl.google.com/android/gki/gki-certified-boot-android12-5.10
  if ! curl -fsSL --retry 2 "$base-${OS_PATCH_LEVEL}_${REVISION}.zip" -o gki.zip; then
    echo "::warning::无法获取指定版本的 ramdisk，回退到 2023-01_r1"
    curl -fsSL --retry 2 "$base-2023-01_r1.zip" -o gki.zip
  fi
  unzip -q gki.zip boot-5.10.img
  "$GITHUB_WORKSPACE/mkbootimg/unpack_bootimg.py" --boot_img="$tmp/boot-5.10.img"
  args+=(--ramdisk out/ramdisk --os_version 12.0.0 --os_patch_level "$OS_PATCH_LEVEL")
fi

# Image 可能已完成 KPM 或 CRC 修补，压缩版本均须使用最终内容。
image="$ANYKERNEL3/Image"
gzip -n -9 -c "$image" > Image.gz
lz4_image="$IMAGE_DIR/Image.lz4"
if [[ $REPACK_LZ4 == true || ! -s $lz4_image ]]; then
  lz4 -9 --content-size "$image" Image.lz4
  lz4_image="$tmp/Image.lz4"
fi

make_boot_image() {
  local output="$GITHUB_WORKSPACE/${BOOT_PREFIX}-boot$2.img"
  "$GITHUB_WORKSPACE/mkbootimg/mkbootimg.py" "${args[@]}" --kernel "$1" --output "$output"
  "$GITHUB_WORKSPACE/kernel-build-tools/linux-x86/bin/avbtool" add_hash_footer \
    --partition_name boot --partition_size $((64 * 1024 * 1024)) --image "$output" \
    --algorithm SHA256_RSA2048 --key boot-key.pem
}

make_boot_image "$image" ""
make_boot_image Image.gz -gz
make_boot_image "$lz4_image" -lz4
