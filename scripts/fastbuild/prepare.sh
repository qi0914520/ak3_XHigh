#!/usr/bin/env bash
# 只补齐缓存缺失的组件。所有后台任务均成功后，工作流才可保存源码和工具链。
set -euo pipefail

mkdir -p kernel_workspace
cd kernel_workspace
aosp=https://android.googlesource.com
release=https://github.com/cctv18/oneplus_sm8650_toolchain/releases/download/LLVM-Clang19-r536225
pids=()

start() {
  "$@" &
  pids+=("$!")
}

fetch_archive() {
  local url=$1 dir=$2
  local tmp
  tmp=$(mktemp -d .fetch.XXXXXXXX)
  if [[ $url == *.zip ]]; then
    if command -v aria2c >/dev/null; then
      aria2c -s16 -x16 -k1M --max-tries=5 --retry-wait=3 "$url" -d "$tmp" -o archive.zip
    else
      curl -fsSL --retry 5 --retry-all-errors "$url" -o "$tmp/archive.zip"
    fi
    unzip -q "$tmp/archive.zip" -d "$tmp/unpacked"
    # GitHub 源码 ZIP 和 build-tools 各自带一层顶级目录。
    case "$dir" in
      common) mv "$tmp"/unpacked/android_gki_kernel_common-* "$tmp/tree" ;;
      build-tools) mv "$tmp/unpacked/build-tools" "$tmp/tree" ;;
      *) mv "$tmp/unpacked" "$tmp/tree" ;;
    esac
  else
    curl -fsSL --retry 5 --retry-all-errors "$url" -o "$tmp/archive.tar.gz"
    mkdir "$tmp/tree"
    tar -xzf "$tmp/archive.tar.gz" -C "$tmp/tree"
  fi
  rm -rf "$dir"
  mv "$tmp/tree" "$dir"
  rm -rf "$tmp"
}

start bash "$GITHUB_WORKSPACE/scripts/install_build_deps.sh" binutils python-is-python3 libssl-dev libelf-dev libdw-dev
sudo install -m 755 "$GITHUB_WORKSPACE/lib/ccache-x86-64" /usr/bin/ccache

if [[ $KERNEL_VERSION == 6.6 ]]; then
  clang=clang18
  source_url="$aosp/kernel/common/+archive/$KERNEL_SRC_COMMIT.tar.gz"
  clang_url="$aosp/platform/prebuilts/clang/host/linux-x86/+archive/refs/heads/android15-release/clang-r510928.tar.gz"
  tools_url="$aosp/kernel/prebuilts/build-tools/+archive/refs/heads/main-kernel-build-2024/linux-x86.tar.gz"
else
  clang=clang19
  source_url=$KERNEL_SRC_URL
  clang_url="$release/clang-r536225.zip"
  tools_url="$release/build-tools.zip"
  if [[ ! -x rust/bin/rustc || ! -x rust/bin/bindgen ]]; then
    start fetch_archive "$release/rust.zip" rust
  fi
fi

if [[ ! -f common/Makefile || ! -f common/scripts/setlocalversion || ! -f .deps_ready ]]; then
  rm -f .deps_ready
  start fetch_archive "$source_url" common
fi
if [[ ! -x $clang/bin/clang || ! -x $clang/bin/ld.lld ]]; then
  start fetch_archive "$clang_url" "$clang"
fi
if [[ ! -x build-tools/bin/dtc ]]; then
  start fetch_archive "$tools_url" build-tools
fi

# 不带参数的 wait 始终返回 0，必须逐个检查。
status=0
for pid in "${pids[@]}"; do
  wait "$pid" || status=1
done
if (( status != 0 )); then
  echo "::error::安装构建依赖或下载、解压失败"
  exit 1
fi
for tool in "$clang/bin/clang" "$clang/bin/ld.lld" build-tools/bin/dtc; do
  [[ -x $tool ]] || { echo "::error::缺少工具 $tool"; exit 1; }
done
if [[ $KERNEL_VERSION == 6.12 ]]; then
  [[ -x rust/bin/rustc && -x rust/bin/bindgen ]] || { echo "::error::Rust 工具链不完整"; exit 1; }
fi
version=$(awk '/^VERSION = / {v=$3} /^PATCHLEVEL = / {p=$3} /^SUBLEVEL = / {print v "." p "." $3; exit}' common/Makefile)
if [[ $version != "$KERNEL_VERSION.${SUB_VERSION%_gki}" ]]; then
  echo "::error::源码版本 $version 与目标 $KERNEL_VERSION.${SUB_VERSION%_gki} 不符"
  exit 1
fi
if [[ ! -f .deps_ready ]]; then
  sed -i 's/ -dirty//g' common/scripts/setlocalversion
  sed -i '$i res=$(echo "$res" | sed '\''s/-dirty//g'\'')' common/scripts/setlocalversion
  touch .deps_ready
fi
echo "已准备 $version 源码（${KERNEL_SRC_COMMIT:-分支快照}）和 $clang 工具链"
