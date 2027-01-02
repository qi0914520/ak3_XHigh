#!/usr/bin/env bash
# 快速构建的包名保留版本号，去掉源码标记 _gki。
set -e

config="$ANDROID_VERSION-$KERNEL_VERSION.${SUB_VERSION%_gki}"
if [[ $USE_NOMOUNT == true ]]; then
  config+=NoMount
fi

# 管理器提交不可用时不留空的版本段。
if [[ -n ${KSUVER:-} ]]; then
  name="$KSU_TYPENAME-$KSUVER-$config"
else
  name="${KSU_TYPENAME}_kernel-$config"
fi
echo "AK3_NAME=$name" >> "$GITHUB_ENV"
echo "AnyKernel3 命名: $name"
