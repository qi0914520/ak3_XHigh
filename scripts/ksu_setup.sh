#!/usr/bin/env bash
# 常规与快速构建共用驱动检出及版本计算。在包含 common/ 的内核根目录执行。
set -euo pipefail
cert_token=${CERT_TOKEN:-}
unset CERT_TOKEN
pin=${KSU_PIN:-}
scripts="$GITHUB_WORKSPACE/scripts"

# FinaSU 和 BakaSU 的版本号由管理器提交的祖先数量决定。
checkout_version() {
  local base=$1 count
  if [[ -n $pin ]]; then
    if ! git -C KernelSU checkout -q --detach "$pin" 2>/dev/null; then
      git -C KernelSU fetch -q origin "$pin"
      git -C KernelSU checkout -q --detach "$pin"
    fi
    [[ $(git -C KernelSU rev-parse HEAD) == "$pin" ]] || {
      echo "::error::未能对齐管理器提交 $pin"
      exit 1
    }
  fi
  count=$(git -C KernelSU rev-list --count HEAD)
  echo "KSUVER=$((base + count))" >> "$GITHUB_ENV"
  echo "$variant 版本 $((base + count))，提交 $(git -C KernelSU rev-parse --short HEAD)"
}

setup_sukisu() {
  local branch=main config=${KSU_CONFIG:-} custom="" file="" candidate version count
  if [[ $ENABLE_SUSFS == true ]]; then branch=builtin; fi
  # 常规构建允许 config/config 指定检出提交。快速构建仍跟随选定分支。
  if [[ -f $config ]] && grep -qx 'custom=true' "$config"; then
    custom=$(awk -F= '$1 == "sukisu-nova" {print $2; exit}' "$config")
    if [[ -n $custom ]]; then branch=$custom; fi
  fi
  bash "$scripts/ksu_clone_setup.sh" KernelSU "$branch"

  # builtin 与管理器的 main 分支不同，只对齐版本来源，保留自定义检出。
  if [[ -n $pin && ( $branch == main || $branch == builtin ) ]]; then
    if ! git -C KernelSU cat-file -e "$pin^{commit}" 2>/dev/null; then
      git -C KernelSU fetch -q origin "$pin" 2>/dev/null ||
        git -C KernelSU fetch -q origin '+refs/heads/*:refs/remotes/origin/*' '+refs/tags/*:refs/tags/*'
      git -C KernelSU cat-file -e "$pin^{commit}" || { echo "::error::缺少管理器提交 $pin"; exit 1; }
    fi
    for candidate in kernel/kbuild-config/version.mk kernel/Kbuild kernel/Makefile; do
      if [[ -f KernelSU/$candidate ]] && grep -qE '^REPO_BRANCH[[:space:]]*[:?+]?=' "KernelSU/$candidate"; then
        file=$candidate
        break
      fi
    done
    [[ -n $file ]] || { echo "::error::无法定位 SukiSU-Nova 的 REPO_BRANCH"; exit 1; }
    sed -i -E "s|^(REPO_BRANCH[[:space:]]*[:?+]?=).*$|\1 $pin|" "KernelSU/$file"
    grep -qE "^REPO_BRANCH[[:space:]]*[:?+]?=[[:space:]]*${pin}[[:space:]]*\$" "KernelSU/$file" ||
      { echo "::error::未能在 $file 中对齐管理器版本"; exit 1; }
  fi
  # 未取得管理器提交时，常规构建沿用不带版本号的包名，快速构建读取 main 版本。
  if [[ -n $pin || -z $config ]]; then
    if ! version=$(bash "$GITHUB_WORKSPACE/.github/scripts/ksu-version.sh" KernelSU "${pin:-main}" "${file:-kernel/Kbuild}"); then
      if [[ -z $config ]]; then
        version=未知
      elif count=$(git -C KernelSU rev-list --count "$pin" 2>/dev/null); then
        version=$((30000 + count + 996))
      else
        version=
      fi
    fi
    echo "KSUVER=$version" >> "$GITHUB_ENV"
  fi
  bash "$scripts/ksu_post_setup.sh" KernelSU sukisu-nova
}

case "${KSU_TYPE,,}" in
  kernelsu|kernelsu-next|ksunext)
    variant=KernelSU
    if [[ ${KSU_TYPE,,} != kernelsu ]]; then variant=KernelSU-Next; fi
    bash "$scripts/ksu_upstream.sh" "$variant" "$pin"
    ;;
  finasu)
    variant=FinaSU
    git clone --filter=blob:none --no-checkout https://github.com/LyraVoid/FinaSU.git KernelSU
    if [[ -z $pin ]]; then git -C KernelSU checkout -q HEAD; fi
    checkout_version 30000
    drivers=common/drivers
    ln -sfn "$(realpath --relative-to="$drivers" KernelSU/kernel)" "$drivers/kernelsu"
    if ! grep -q 'obj-.*CONFIG_KSU.*kernelsu/' "$drivers/Makefile"; then
      echo "obj-\$(CONFIG_KSU) += kernelsu/" >> "$drivers/Makefile"
    fi
    if ! grep -q 'source "drivers/kernelsu/Kconfig"' "$drivers/Kconfig"; then
      sed -i '/endmenu/i source "drivers/kernelsu/Kconfig"' "$drivers/Kconfig"
    fi
    GH_TOKEN="$cert_token" bash "$scripts/finasu_compat/inject_cert.sh" KernelSU/kernel/Kbuild
    bash "$scripts/ksu_post_setup.sh" KernelSU finasu
    ;;
  bakasu)
    variant=BakaSU
    curl -fsSL --retry 3 https://raw.githubusercontent.com/Baka-SU/BakaSU/refs/heads/main/kernel/setup.sh | bash -s main
    checkout_version 30700
    bash "$scripts/ksu_post_setup.sh" KernelSU bakasu
    ;;
  sukisu-nova)
    variant=SukiSU-Nova
    setup_sukisu
    ;;
  *) echo "::error::未知变体 $KSU_TYPE"; exit 1 ;;
esac
echo "KSU_TYPENAME=$variant" >> "$GITHUB_ENV"
