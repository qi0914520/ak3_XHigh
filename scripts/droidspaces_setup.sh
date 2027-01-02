#!/usr/bin/env bash
# 集成 Droidspaces 支持。在内核 common/ 目录下执行。
set -e

# 678 -> 6_7_8, 123 -> 1_2_3, 345 -> 3_4_5
SLOT_NAME=$(echo "$DROIDSPACES" | sed 's/\(.\)/\1_/g; s/_$//')
echo "应用 Droidspaces SYSVIPC kABI 修复补丁 (槽位: $DROIDSPACES / $SLOT_NAME)..."
case "$KERNEL_VERSION" in
  5.10|5.15|6.1|6.6)
    PATCH_FILE="$DROIDSPACES_PATCHES/below-kernel-6.12/001.GKI-below-6.12-fix_sysvipc_kabi_${SLOT_NAME}.patch"
    ;;
  *)
    echo "::warning::Droidspaces: 未适配的内核版本 $KERNEL_VERSION，跳过补丁"
    exit 0
    ;;
esac
if [ ! -f "$PATCH_FILE" ]; then
  echo "::error::未找到 Droidspaces 补丁文件: $PATCH_FILE"
  exit 1
fi
if ! patch -p1 --forward < "$PATCH_FILE"; then
  echo "::warning::SYSVIPC kABI 补丁应用失败，可能已应用或上下文不匹配"
fi

# 5.10 及以下还需要 POSIX_MQUEUE 的 kABI 修复
if [ "$KERNEL_VERSION" = "5.10" ]; then
  echo "应用 Droidspaces POSIX_MQUEUE kABI 修复补丁 (5.10)..."
  POSIX_PATCH="$DROIDSPACES_PATCHES/below-kernel-6.12/002.5.10_or_lower_use_android_abi_padding_for_posix_mqueue.patch"
  if ! patch -p1 --forward < "$POSIX_PATCH"; then
    echo "::warning::POSIX_MQUEUE kABI 补丁应用失败，可能已应用或上下文不匹配"
  fi
fi

echo "添加 Droidspaces 内核配置..."
# 按文档规则逐个处理: 已启用则跳过, "# not set" 则替换, 不存在则追加
enable_config() {
  local cfg="$1"
  if grep -q "^${cfg}=y" "$DEFCONFIG"; then
    echo "  已启用: $cfg"
  elif grep -q "^# ${cfg} is not set" "$DEFCONFIG"; then
    sed -i "s/^# ${cfg} is not set$/${cfg}=y/" "$DEFCONFIG"
    echo "  已切换: $cfg"
  else
    echo "${cfg}=y" >> "$DEFCONFIG"
    echo "  已添加: $cfg"
  fi
}

# 一次读取 Kconfig，避免为每个可选网络配置重复遍历整棵内核树。
network_symbols=$(LC_ALL=C grep -RhsE --exclude-dir=.git --include='Kconfig*' \
  '^[[:space:]]*(menuconfig|config)[[:space:]]+(NETFILTER_XT_|IP_SET|IP_NF_TARGET_)[[:alnum:]_]*$' . \
  | awk '{print "CONFIG_" $2}' || true)
enable_config_if_defined() {
  local cfg="$1"
  if grep -qxF "$cfg" <<< "$network_symbols"; then
    enable_config "$cfg"
  else
    echo "  当前内核未定义: $cfg，跳过"
  fi
}

# 必要配置按原顺序写入。网络选项只启用当前内核声明的符号。
for cfg in SYSVIPC POSIX_MQUEUE IPC_NS PID_NS DEVTMPFS; do
  enable_config "CONFIG_$cfg"
done

# REJECT 在不同版本上有两种符号名。
for cfg in NETFILTER_XT_MATCH_ADDRTYPE NETFILTER_XT_TARGET_LOG NETFILTER_XT_MATCH_RECENT \
  IP_SET IP_SET_HASH_IP IP_SET_HASH_NET NETFILTER_XT_SET NETFILTER_XT_TARGET_REJECT IP_NF_TARGET_REJECT; do
  enable_config_if_defined "CONFIG_$cfg"
done

echo "Droidspaces 集成完成"

echo "GKI6.6 普通用户联网专用配置 (Droidspaces)"
# 专门处理 =n 类型的配置（安卓网络权限必须关闭）
disable_config() {
  local cfg="$1"
  if grep -q "^${cfg}=n" "$DEFCONFIG"; then
    echo "  已禁用: $cfg"
  elif grep -q "^${cfg}=y" "$DEFCONFIG"; then
    sed -i "s/^${cfg}=y$/${cfg}=n/" "$DEFCONFIG"
    echo "  已关闭: $cfg"
  else
    echo "# ${cfg} is not set" >> "$DEFCONFIG"
    echo "  已添加并禁用: $cfg"
  fi
}

if [[ "$ANDROID_VERSION" == "android15" && "$KERNEL_VERSION" == "6.6" ]]; then
  disable_config CONFIG_ANDROID_PARANOID_NETWORK
fi
