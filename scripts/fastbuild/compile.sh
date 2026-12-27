#!/usr/bin/env bash
# 6.6 和 6.12 使用同一套 make 参数。6.12 还需要 Rust 和 libclang。
set -eo pipefail

workspace="$GITHUB_WORKSPACE/kernel_workspace"
case "$KERNEL_VERSION" in
  6.6) clang=clang18 ;;
  6.12) clang=clang19 ;;
  *) echo "::error::未知内核版本 $KERNEL_VERSION"; exit 1 ;;
esac
export CLANG_DIR="$workspace/$clang/bin"
export PATH="$workspace/build-tools/bin:$CLANG_DIR:/usr/lib/ccache:$PATH"
if [[ $KERNEL_VERSION == 6.12 ]]; then
  export PATH="$workspace/rust/bin:$PATH"
  export RUSTC=rustc BINDGEN=bindgen LIBCLANG_PATH="$workspace/$clang/lib"
  rustc -V
  bindgen --version
fi
"$CLANG_DIR/clang" --version
"$CLANG_DIR/ld.lld" --version
pahole --version || echo "未安装 pahole"

export CCACHE_COMPILERCHECK=none CCACHE_BASEDIR="$GITHUB_WORKSPACE"
export CCACHE_NOHASHDIR=true CCACHE_NOHARDLINK=true CCACHE_IS_KERNEL_COMPILING=true
export CCACHE_SLOPPINESS=file_stat_matches,include_file_ctime,include_file_mtime,pch_defines,file_macro,time_macros
mkdir -p "$CCACHE_DIR"
ccache -M "$CCACHE_MAXSIZE" -o compression=true
ccache -s

cd "$workspace/common"
cp "$GITHUB_WORKSPACE/lib/"{libfakestat,libfaketimeMT}.so ./
chmod 755 libfakestat.so libfaketimeMT.so
export FAKESTAT="${FAKESTAT:-2026-07-20 12:00:00}" FAKETIME="${FAKETIME:-@2026-07-20 13:00:00}"
export PRELOAD_LIBS="$PWD/libfakestat.so $PWD/libfaketimeMT.so"
export REAL_CLANG_PATH="$CLANG_DIR/clang"
# 只在编译器和链接器进程加载时间库，ccache 与编译器共用相同的时间环境。
cat >cc-wrapper <<'WRAPPER'
#!/bin/bash
export LD_PRELOAD="$PRELOAD_LIBS"
exec ccache "$REAL_CLANG_PATH" "$@"
WRAPPER
cat >ld-wrapper <<'WRAPPER'
#!/bin/bash
export LD_PRELOAD="$PRELOAD_LIBS"
exec ld.lld "$@"
WRAPPER
chmod +x cc-wrapper ld-wrapper
LD_PRELOAD="$PRELOAD_LIBS" date
LD_PRELOAD="$PRELOAD_LIBS" stat ./Makefile

# 6.12 的 gendwarfksyms 需要相对路径。统一源路径也有助于复用编译缓存。
root=$(dirname "$(pwd -P)")
KCFLAGS+=" -fdebug-prefix-map=$root=. -fmacro-prefix-map=$root=. -ffile-prefix-map=$root=."
KCFLAGS+=" -no-canonical-prefixes -O2 -pipe -Wno-error -fno-stack-protector -D__ANDROID_COMMON_KERNEL__"
export KCFLAGS
export CC=clang HOSTCC=clang LLVM=1 LLVM_IAS=1 ARCH=arm64 SUBARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu-
export LD=ld.lld HOSTLD=ld.lld AR=llvm-ar NM=llvm-nm AS=clang READELF=llvm-readelf
export OBJCOPY=llvm-objcopy OBJDUMP=llvm-objdump OBJSIZE=llvm-size STRIP=llvm-strip
if [[ $KERNEL_VERSION == 6.12 && -f ./_setup_env.sh ]]; then
  # shellcheck disable=SC1091
  source ./_setup_env.sh || true
fi

if [[ ${RUNNER_ENVIRONMENT:-} == github-hosted ]]; then
  sudo rm -rf /usr/share/dotnet /usr/local/lib/android /opt/ghc /opt/hostedtoolcache/CodeQL &
fi

make_args=(-j"$(nproc --all)" LLVM=1 ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- OBJCOPY=llvm-objcopy O=out)
# O=out 下 FinaSU 推导的相对路径多一层 ..，显式传入绝对路径。
image_args=(CC="$PWD/cc-wrapper" LD="$PWD/ld-wrapper" KSU_KERNEL_DIR="$workspace/KernelSU/kernel")
if [[ $KERNEL_VERSION == 6.6 && $SUB_VERSION == 144_gki ]]; then
  image_args+=("KERNELRELEASE=${KERNEL_UNAME:?缺少完整 uname}")
fi

configure() {
  make "${make_args[@]}" CC=clang LD=ld.lld gki_defconfig
  if [[ $KERNEL_VERSION == 6.6 ]] && ! grep -qx 'CONFIG_MEMFD_ASHMEM_SHIM=y' out/.config; then
    echo "::error::out/.config 未启用 CONFIG_MEMFD_ASHMEM_SHIM=y"
    exit 1
  fi
}

configure
export CC="$PWD/cc-wrapper" LD="$PWD/ld-wrapper"
if ! make "${make_args[@]}" "${image_args[@]}" Image; then
  defconfig=arch/arm64/configs/gki_defconfig
  if ! grep -Eqx 'CONFIG_KSU_(HOOK_SUSFS_INLINE|SUSFS_INLINE_HOOK)=y' "$defconfig"; then
    exit 1
  fi
  echo "::warning::Inline 编译失败，回退到默认 Tracepoint 后端重新编译"
  sed -i '/^CONFIG_KSU_HOOK_SUSFS_INLINE=y$/d;/^CONFIG_KSU_SUSFS_INLINE_HOOK=y$/d' "$defconfig"
  configure
  make "${make_args[@]}" "${image_args[@]}" Image
fi
ccache -s
df -h .
