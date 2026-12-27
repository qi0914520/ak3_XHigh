#!/usr/bin/env bash
set -euo pipefail
cd kernel_workspace/common
defconfig=arch/arm64/configs/gki_defconfig
if [[ $KERNEL_VERSION == 6.6 && $SUB_VERSION == 144_gki ]]; then
  # 完整 uname 由 make 的 KERNELRELEASE 指定，不再追加本地版本。
  version=${KERNEL_UNAME:?缺少完整 uname}
  sed -i 's/-4k//g' "$defconfig"
else
  suffix=${KERNEL_SUFFIX_INPUT:-$KERNEL_NAME}
  version="${KERNEL_VERSION}.${SUB_VERSION}-$suffix"
  # 保留 ZIP 注释中的 _gki 标记，实际内核只写入后缀。
  escaped=$(printf '%s' "$suffix" | sed 's/[\\&|]/\\&/g')
  sed -i "\$s|echo \"\\\$res\"|echo \"-$escaped\"|" scripts/setlocalversion
  sed -i "s|-4k|-$escaped|g" "$defconfig"
fi
sed -i 's/[$]{scm_version}//' scripts/setlocalversion
echo "CONFIG_LOCALVERSION_AUTO=n" >> "$defconfig"
echo "AK3_VERSION=$version" >> "$GITHUB_ENV"
