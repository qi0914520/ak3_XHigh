#!/usr/bin/env bash
# 从工作区根目录运行。6.6 使用本仓库的刷机模板，6.12 使用上游模板。
set -e

write_zip_comment() {
  echo "Author: $GITHUB_ACTOR"
  echo "Repo: $GITHUB_REPOSITORY"
  echo "Branch: $GITHUB_REF_NAME"
  echo "Run ID: $GITHUB_RUN_ID"
  echo "Commit: $GITHUB_SHA"
  echo "Time: $TIME_NOW"
  echo "Kernel Ver: $AK3_VERSION"
  if [[ $KERNEL_VERSION == 6.6 ]]; then
    echo "Kernel build version: $BUILD_VERSION"
  fi
  echo "KSU Branch: $KSU_TYPENAME"
  echo "KSU Ver: ${KSUVER:-}"
  echo "susfs: $ENABLE_SUSFS"
  echo "KPM: $ENABLE_KPM"
  if [[ $KERNEL_VERSION == 6.12 ]]; then
    echo "LZ4: $LZ4_ENABLE"
    echo "LZ4KD: $LZ4KD_ENABLE"
  fi
  echo "IPset: $BETTER_NET"
  echo "BBR&Brutal: $BBR_ENABLE"
  if [[ $KERNEL_VERSION == 6.12 ]]; then
    echo "Droidspaces: $DROIDSPACES_ENABLE"
    echo "ADIOS: $ADIOS_ENABLE"
    echo "Re-Kernel: $REKERNEL_ENABLE"
  fi
  echo "BBG: $BASEBAND_GUARD"
  echo "NoMount: $USE_NOMOUNT"
}

cd kernel_workspace
case "$KERNEL_VERSION" in
  6.6) git clone https://github.com/WildKernels/AnyKernel3.git -b gki-2.0 --depth=1 ;;
  6.12) git clone https://github.com/cctv18/AnyKernel3 --depth=1 ;;
  *) echo "::error::未知内核版本 $KERNEL_VERSION"; exit 1 ;;
esac
rm -rf ./AnyKernel3/.git
cd AnyKernel3
if [[ $KERNEL_VERSION == 6.6 ]]; then
  cat "$GITHUB_WORKSPACE/ak3-template/fastbuild-6.6.sh" > anykernel.sh
fi

label=$KSU_TYPENAME
if [[ $ENABLE_SUSFS == true ]]; then
  label+=" + SUSFS"
fi
sed -i "s/^kernel.string=.*/kernel.string=GKI Kernel ($label)/" anykernel.sh
bash "$GITHUB_WORKSPACE/scripts/ksu_post_setup.sh" --finalize anykernel.sh
cp ../common/out/arch/arm64/boot/Image ./Image
python3 "$GITHUB_WORKSPACE/scripts/ak3_pkg_check.py" ./Image ./anykernel.sh \
  --check-manifest --with-ksu --susfs "$ENABLE_SUSFS" --config ../common/out/.config
if [[ $KERNEL_VERSION == 6.12 && $LZ4KD_ENABLE == true ]]; then
  cp "$GITHUB_WORKSPACE/zram.zip" ./zram.zip
fi

# 创建压缩包时写入注释，避免 zip -z 再次重写整个文件。
TIME_NOW="${BUILD_TIME_LOG:-$(TZ='Asia/Shanghai' date +'%Y-%m-%d %H:%M:%S')}"
write_zip_comment | zip -qrz "../${AK3_NAME}-AnyKernel3.zip" ./*
