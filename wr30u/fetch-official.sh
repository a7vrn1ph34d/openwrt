#!/bin/bash
# GitHub Actions 用：核对源码来源，并取校验用的官方文件（照搬本地 firmware-build/scripts/fetch.sh 的校验逻辑）。
#   1. 当前分支必须以官方签名标签 v25.12.6（versions.env 锁定的提交）为祖先，标签签名用 keys/ 里的官方公钥验证
#   2. 相对官方标签，只允许改动 target/linux/mediatek/ 下的补丁文件、wr30u/、.github/
#   3. 下载官方 sha256sums 并验签（OpenWrt Build System 子密钥），再下载 stock sysupgrade，哈希须同时等于签名清单与 versions.env
# 用法：在源码根目录运行 bash wr30u/fetch-official.sh <下载目录>
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
source "$here/versions.env"
DL=${1:?用法：fetch-official.sh <下载目录>}
log() { echo "[fetch] $*"; }
die() { echo "[fetch] 错误: $*" >&2; exit 1; }
export GNUPGHOME=$(mktemp -d)
gpg --batch -q --import "$here"/keys/*.asc

# 1. 官方标签
git fetch -q --depth=1 "$OPENWRT_GIT" "refs/tags/$OPENWRT_TAG:refs/tags/$OPENWRT_TAG"
[ "$(git rev-parse "$OPENWRT_TAG^{commit}")" = "$OPENWRT_TAG_COMMIT" ] || die "标签 $OPENWRT_TAG 指向的提交与 versions.env 不符"
git verify-tag --raw "$OPENWRT_TAG" 2>&1 | grep -q "^\[GNUPG:\] VALIDSIG $TAG_SUBKEY_FPR " || die "标签签名校验失败"
log "标签 $OPENWRT_TAG 签名有效，提交 $OPENWRT_TAG_COMMIT"
git merge-base --is-ancestor "$OPENWRT_TAG_COMMIT" HEAD || die "当前分支不是从官方标签长出来的"

# 2. 改动范围
bad=$(git diff --name-only "$OPENWRT_TAG_COMMIT" HEAD | grep -v -E '^(target/linux/mediatek/(dts/mt7981b-xiaomi-mi-router-wr30u-112m\.dts|image/filogic\.mk|filogic/base-files/etc/board\.d/0[12]_(leds|network)|base-files/lib/preinit/05_set_preinit_iface)|wr30u/|\.github/)' || true)
[ -z "$bad" ] || die "相对官方标签有预期之外的改动：$bad"
log "相对官方标签只改了 112M 布局补丁、wr30u/、.github/"

# 3. 官方文件
mkdir -p "$DL"; cd "$DL"
curl -fsSL -o sha256sums     "$OPENWRT_DL/sha256sums"
curl -fsSL -o sha256sums.asc "$OPENWRT_DL/sha256sums.asc"
gpg --batch --status-fd 1 --verify sha256sums.asc sha256sums 2>/dev/null | grep -q "^\[GNUPG:\] VALIDSIG $SIGNING_SUBKEY_FPR " \
  || die "sha256sums 签名校验失败"
log "sha256sums 签名有效"
signed=$(awk -v f="*$STOCK_SYSUPGRADE_FILE" '$2==f{print $1}' sha256sums)
[ "$signed" = "$STOCK_SYSUPGRADE_SHA256" ] || die "versions.env 的 stock 哈希与官方签名清单不一致"
curl -fsSL -o "$STOCK_SYSUPGRADE_FILE" "$OPENWRT_DL/$STOCK_SYSUPGRADE_FILE"
echo "$STOCK_SYSUPGRADE_SHA256  $STOCK_SYSUPGRADE_FILE" | sha256sum -c - >/dev/null || die "stock sysupgrade 哈希不符"
log "stock sysupgrade 已校验"
