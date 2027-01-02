#!/usr/bin/env bash
# 应用网络增强（BBRv3 / IPSet / Qdisc / CIFS）。在内核 common/ 目录下执行。
set -euo pipefail

net_fail() {
  echo "::error::$1"
  exit 1
}

echo "=== 应用网络增强（BBRv3 / IPSet / Qdisc / CIFS）==="
BBR3_DIR="$KERNEL_PATCHES/common/bbrv3"

# ---------- BBRv3 补丁：按版本分派（来自 WildKernels/kernel_patches） ----------
target="$ANDROID_VERSION-$KERNEL_VERSION"
case "$target" in
  android12-5.10|android13-5.15|android14-6.1|android15-6.6)
    BBR3_PATCH="$BBR3_DIR/0001-net-tcp-backport-BBRv3-to-${target}.patch" ;;
  *) BBR3_PATCH="" ;;
esac

# LTS 分支的 stable 回移会使补丁上下文漂移，优先使用同名 LTS 补丁。
if [ -n "$BBR3_PATCH" ] && [ "$OS_PATCH_LEVEL" = "lts" ] && [ -f "${BBR3_PATCH%.patch}-lts.patch" ]; then
  BBR3_PATCH="${BBR3_PATCH%.patch}-lts.patch"
fi

if [ -n "$BBR3_PATCH" ]; then
  [ -f "$BBR3_PATCH" ] || net_fail "BBRv3 补丁不存在：${BBR3_PATCH#"$KERNEL_PATCHES"/}"
  echo "[*] 使用 BBRv3 补丁: $(basename "$BBR3_PATCH")"

  # 6.1.192 起的 LTS 在 obsolete 块前新增 tcp_min_rcvbuf，暂无对应 LTS 补丁时
  # 临时移开该行，应用后原样恢复，避免放宽上下文匹配引入错误。
  SYSCTL_C="net/ipv4/sysctl_net_ipv4.c"
  MINRCV_LINE=""
  MINRCV_REMOVED=false
  restore_minrcv() {
    if [ "$MINRCV_REMOVED" = true ] && ! grep -qF "$MINRCV_LINE" "$SYSCTL_C"; then
      sed -i "0,/^\/\* obsolete \*\/$/s||${MINRCV_LINE}\n/* obsolete */|" "$SYSCTL_C"
      grep -qF "$MINRCV_LINE" "$SYSCTL_C" || net_fail "还原 tcp_min_rcvbuf 失败"
    fi
  }
  if ! patch -p1 --dry-run --forward < "$BBR3_PATCH" >/dev/null 2>&1 \
    && grep -A1 '^static int tcp_min_rcvbuf = [0-9]*;$' "$SYSCTL_C" 2>/dev/null | sed -n 2p | grep -q '^$'; then
    MINRCV_LINE=$(grep -m1 '^static int tcp_min_rcvbuf = [0-9]*;$' "$SYSCTL_C")
    sed -i '/^static int tcp_min_rcvbuf = [0-9]*;$/{N;d}' "$SYSCTL_C"
    MINRCV_REMOVED=true
    echo "[*] 临时移走 tcp_min_rcvbuf 以匹配月度补丁上下文"
  fi

  if patch -p1 --dry-run --forward < "$BBR3_PATCH" >/dev/null 2>&1; then
    patch -p1 --no-backup-if-mismatch < "$BBR3_PATCH"
    restore_minrcv
    echo "[+] BBRv3 补丁已应用"
  elif grep -q '^config TCP_CONG_BBR3' net/ipv4/Kconfig && [ -f net/ipv4/tcp_bbr3.c ]; then
    restore_minrcv
    echo "[*] BBRv3 补丁此前已应用，跳过"
  elif [ "$OS_PATCH_LEVEL" = "lts" ]; then
    # LTS 补丁上下文失配时不写入部分内容，回退到基线 BBR v1 继续构建。
    restore_minrcv
    echo "::warning title=BBRv3::LTS 分支上下文已漂移，$(basename "$BBR3_PATCH") 无法应用，本次构建回退到 BBR v1"
    BBR3_PATCH=""
  else
    restore_minrcv
    net_fail "BBRv3 补丁应用失败（$target）"
  fi
  if [ -n "$BBR3_PATCH" ]; then
    [ -f net/ipv4/tcp_bbr3.c ] || net_fail "BBRv3 补丁应用后缺少 net/ipv4/tcp_bbr3.c"
    grep -q '^config TCP_CONG_BBR3' net/ipv4/Kconfig || net_fail "BBRv3 补丁应用后缺少 TCP_CONG_BBR3 配置项"
  fi
else
  echo "[*] $target 无 BBRv3 backport，使用 BBR v1"
fi

# 5.10 缺少 proc_dou8vec_minmax（BBRv3 依赖的 5.15+ sysctl API），补两个前置补丁
if [ -n "$BBR3_PATCH" ] && [ "$KERNEL_VERSION" = "5.10" ] && ! grep -qF 'int proc_dou8vec_minmax(' include/linux/sysctl.h 2>/dev/null; then
  for prepatch in sysctl_add_proc_dou8vec_minmax sysctl_fix_data-races_in_proc_dou8vec_minmax; do
    if patch -p1 --dry-run < "$BBR3_DIR/$prepatch.patch" >/dev/null 2>&1; then
      patch -p1 --no-backup-if-mismatch < "$BBR3_DIR/$prepatch.patch"
    else
      net_fail "5.10 sysctl 前置补丁应用失败：$prepatch"
    fi
  done
  echo "[+] 5.10 sysctl 前置补丁已应用"
fi

set_config() {
  local key="$1" value="$2"
  if grep -q "^$key=" "$DEFCONFIG"; then
    sed -i "s|^$key=.*|$key=$value|g" "$DEFCONFIG"
  elif grep -q "^# $key is not set" "$DEFCONFIG"; then
    sed -i "s|^# $key is not set|$key=$value|g" "$DEFCONFIG"
  else
    echo "$key=$value" >> "$DEFCONFIG"
  fi
}

# IPSet 全家桶 + netfilter 联动（各版本 Kconfig 均已验证存在）
for cfg in IP_SET IP_SET_BITMAP_IP IP_SET_BITMAP_IPMAC IP_SET_BITMAP_PORT \
  IP_SET_HASH_IP IP_SET_HASH_IPMARK IP_SET_HASH_IPPORT IP_SET_HASH_IPPORTIP \
  IP_SET_HASH_IPPORTNET IP_SET_HASH_IPMAC IP_SET_HASH_MAC \
  IP_SET_HASH_NETPORTNET IP_SET_HASH_NET IP_SET_HASH_NETNET \
  IP_SET_HASH_NETPORT IP_SET_HASH_NETIFACE IP_SET_LIST_SET \
  NETFILTER_XT_MATCH_ADDRTYPE NETFILTER_XT_SET NETFILTER_XT_TARGET_LOG \
  NETFILTER_XT_MATCH_RECENT IP6_NF_NAT IP6_NF_TARGET_MASQUERADE \
  IP_NF_TARGET_REJECT IP6_NF_TARGET_REJECT; do
  set_config "CONFIG_$cfg" y
done
set_config CONFIG_IP_SET_MAX 65534
# 5.10 直接使用 defconfig 值可能未生效，在源码中补上相同上限。
if [ "$KERNEL_VERSION" = "5.10" ]; then
  sed -i 's/CONFIG_IP_SET_MAX/65534/g' net/netfilter/ipset/ip_set_core.c
fi

# TCP 拥塞控制算法：已打 BBRv3 补丁的版本默认 bbr3，其余默认 bbr
for cfg in TCP_CONG_ADVANCED TCP_CONG_BBR TCP_CONG_CUBIC \
  TCP_CONG_BIC TCP_CONG_WESTWOOD TCP_CONG_HTCP; do
  set_config "CONFIG_$cfg" y
done
if [ -n "$BBR3_PATCH" ]; then
  set_config CONFIG_TCP_CONG_BBR3 y
  set_config CONFIG_DEFAULT_BBR3 y
  set_config CONFIG_DEFAULT_TCP_CONG '"bbr3"'
else
  set_config CONFIG_DEFAULT_BBR y
  set_config CONFIG_DEFAULT_TCP_CONG '"bbr"'
fi

# 流量整形 Qdisc + 连接标记 + TTL/HopLimit + WireGuard
for cfg in NET_SCH_FQ NET_SCH_FQ_CODEL NET_SCH_CAKE NET_ACT_CONNMARK \
  IP_NF_TARGET_TTL IP6_NF_TARGET_HL IP6_NF_MATCH_HL WIREGUARD; do
  set_config "CONFIG_$cfg" y
done

# CIFS 网络文件系统（NETFS_SUPPORT 为隐藏符号，由 Kconfig 按需选中）
for cfg in CIFS NETWORK_FILESYSTEMS KEYS CIFS_XATTR CIFS_POSIX; do
  set_config "CONFIG_$cfg" y
done

# 写后校验：关键符号必须落盘
grep -q '^CONFIG_IP_SET=y$' "$DEFCONFIG" || net_fail "IPSet 配置写入校验失败"
grep -q '^CONFIG_IP_SET_MAX=65534$' "$DEFCONFIG" || net_fail "IPSet 集合数上限配置写入校验失败"
grep -q '^CONFIG_NET_SCH_FQ=y$' "$DEFCONFIG" || net_fail "FQ qdisc 配置写入校验失败"
grep -q '^CONFIG_CIFS=y$' "$DEFCONFIG" || net_fail "CIFS 配置写入校验失败"
if [ -n "$BBR3_PATCH" ]; then
  grep -q '^CONFIG_DEFAULT_TCP_CONG="bbr3"$' "$DEFCONFIG" || net_fail "BBRv3 默认拥塞控制配置写入校验失败"
else
  grep -q '^CONFIG_DEFAULT_TCP_CONG="bbr"$' "$DEFCONFIG" || net_fail "BBR 默认拥塞控制配置写入校验失败"
fi
echo "[+] 网络增强配置完成"
