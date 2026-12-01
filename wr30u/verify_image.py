#!/usr/bin/env python3
"""编译产物核对（在构建容器里运行，由 ../build.sh verify 调用）。只读，不改任何文件。

对照对象：/work/dl/ 里 fetch.sh 已验签的官方 stock sysupgrade、/work/dl/sha256sums 同目录的官方 profiles.json（在线取，按 sha256sums 校验）。
检查项：
  1. sysupgrade.bin：tar 结构（CONTROL/kernel/root）、末尾元数据里 supported_devices 含新旧两个设备名
  2. 内核 FIT：默认配置 config-1；kernel-1 与官方 stock 的 kernel-1 是否逐字节相同
  3. 设备树：compatible、单个 112M ubi 分区；与官方 stock 设备树相比只差 model/compatible/分区
  4. factory.bin：UBI 卷表（kernel、rootfs 等）、总大小不超过 112M
  5. 内核 vermagic 与官方一致
  6. 包清单：有 dnsmasq-full、keepalived、tailscale、iperf3、openssh-server、sudo，没有 dnsmasq、dropbear；
     sshd 认 FIDO 硬件密钥的公钥类型；故障保护模式的 ssh 脚本在；rootfs 里 board.d / preinit 脚本含新设备名
任何一项失败退出码非 0。
"""
import glob
import io
import json
import os
import re
import struct
import subprocess
import sys
import tarfile
import tempfile

# 路径默认是本地 Docker 构建容器里的；GitHub Actions 用环境变量覆盖
DL = os.environ.get("WR30U_DL", "/work/dl")
OPENWRT = os.environ.get("WR30U_OPENWRT", "/work/openwrt")
VERSIONS = os.environ.get("WR30U_VERSIONS", "/src/versions.env")
BIN = f"{OPENWRT}/bin/targets/mediatek/filogic"
DEV = "xiaomi_mi-router-wr30u-112m"
NEW = "xiaomi,mi-router-wr30u-112m"
OLD = "xiaomi,mi-router-wr30u"
fails = []


def check(cond, msg):
    print(("  通过  " if cond else "  失败  ") + msg)
    if not cond:
        fails.append(msg)


def sh(*args, **kw):
    return subprocess.run(args, check=True, capture_output=True, text=kw.pop("text", True), **kw).stdout


def one(pattern):
    m = glob.glob(pattern)
    if len(m) != 1:
        sys.exit(f"找不到唯一文件：{pattern} -> {m}")
    return m[0]


def fit_image(fit_path, node):
    """用 fdtget 读出 FIT 里某个 image 的 data（字节）。"""
    hexs = sh("fdtget", "-t", "bx", fit_path, f"/images/{node}", "data").split()
    return bytes(int(x, 16) for x in hexs)


def dts_of(dtb_bytes, tmp, name):
    p = os.path.join(tmp, name)
    open(p + ".dtb", "wb").write(dtb_bytes)
    out = sh("dtc", "-q", "-I", "dtb", "-O", "dts", "-s", p + ".dtb")
    return re.sub(r"phandle = <0x[0-9a-f]+>;", "", out)


def sysupgrade_parts(path):
    data = open(path, "rb").read()
    tf = tarfile.open(fileobj=io.BytesIO(data))
    members = {os.path.basename(m.name): tf.extractfile(m).read() for m in tf.getmembers() if m.isfile()}
    # append-metadata 在 tar 后面追加 JSON 元数据（再加签名尾），取最后一个 "metadata_version" 所在的 JSON 对象
    meta = None
    i = data.rfind(b'"metadata_version"')
    if i >= 0:
        start = data.rfind(b"{", 0, i)
        try:
            meta, _ = json.JSONDecoder().raw_decode(data[start:].decode("utf-8", "ignore"))
        except Exception:
            meta = None
    return members, meta


def main():
    tmp = tempfile.mkdtemp()
    ours_su = one(f"{BIN}/*{DEV}-squashfs-sysupgrade.bin")
    ours_fac = one(f"{BIN}/*{DEV}-squashfs-factory.bin")
    stock_su = one(f"{DL}/*wr30u-stock-squashfs-sysupgrade.bin")

    print("[1] sysupgrade 包结构与元数据")
    om, meta = sysupgrade_parts(ours_su)
    sm, _ = sysupgrade_parts(stock_su)
    check({"CONTROL", "kernel", "root"} <= set(om), f"包内文件 {sorted(om)}")
    sd = (meta or {}).get("supported_devices", [])
    check(NEW in sd and OLD in sd, f"supported_devices = {sd}")

    print("[2] 内核 FIT")
    ok_fit = os.path.join(tmp, "ours.itb"); open(ok_fit, "wb").write(om["kernel"])
    st_fit = os.path.join(tmp, "stock.itb"); open(st_fit, "wb").write(sm["kernel"])
    check(sh("fdtget", "-t", "s", ok_fit, "/configurations", "default").strip() == "config-1", "默认配置 config-1")
    k_ours, k_stock = fit_image(ok_fit, "kernel-1"), fit_image(st_fit, "kernel-1")
    same_kernel = k_ours == k_stock
    print(f"  信息  kernel-1 {len(k_ours)} 字节；与官方 stock 逐字节相同：{same_kernel}")

    print("[3] 设备树")
    d_ours = dts_of(fit_image(ok_fit, "fdt-1"), tmp, "ours")
    d_stock = dts_of(fit_image(st_fit, "fdt-1"), tmp, "stock")
    # dtc 1.6 写成 "a\0b"，新版写成 "a", "b"
    check(re.search(r'compatible = "' + re.escape(NEW) + r'(\\0|", ")mediatek,mt7981";', d_ours) is not None,
          "compatible 为新设备名")
    ubi = re.findall(r'label = "(ubi[^"]*)";\s*reg = <(0x[0-9a-f]+) (0x[0-9a-f]+)>;', d_ours)
    check(ubi == [("ubi", "0x600000", "0x7000000")], f"ubi 分区 {ubi}")
    a, b = os.path.join(tmp, "stock.dts"), os.path.join(tmp, "ours.dts")
    open(a, "w").write(d_stock); open(b, "w").write(d_ours)
    dl = [l for l in subprocess.run(["diff", a, b], capture_output=True, text=True).stdout.splitlines() if l[:1] in "<>"]
    allowed = re.compile(r'[<>]\s*(model = |compatible = "xiaomi,mi-router-wr30u|label = "ubi|reg = <0x(600000|2800000) |partition@(600000|2800000) \{|\};$|$)')
    unexpected = [l for l in dl if not allowed.match(l)]
    check(not unexpected, f"与官方 stock 设备树的差异只在 model/compatible/分区（共 {len(dl)} 行差异）")
    for l in unexpected[:10]:
        print("        意外差异：" + l)

    print("[4] factory.bin UBI 卷")
    data = open(ours_fac, "rb").read()
    check(len(data) <= 114688 * 1024, f"大小 {len(data)} 字节 ≤ 112M")
    vols = ubi_volumes(data)
    names = [v[1] for v in vols]
    print(f"  信息  卷：{vols}")
    check("kernel" in names and "rootfs" in names, "有 kernel 与 rootfs 卷")

    print("[5] 内核 vermagic")
    prof = json.load(open(f"{BIN}/profiles.json"))
    ours_vm = prof["linux_kernel"]["vermagic"]
    official_vm = official_vermagic()
    check(ours_vm == official_vm, f"本次 {ours_vm}，官方 {official_vm}")

    print("[6] 包清单与脚本")
    check("dnsmasq-full" in INSTALLED, "rootfs 里有 dnsmasq-full")
    check("dnsmasq" not in INSTALLED, "rootfs 里没有 dnsmasq（已被 dnsmasq-full 取代）")
    check("keepalived" in INSTALLED, "rootfs 里有 keepalived")
    check("tailscale" in INSTALLED, "rootfs 里有 tailscale")
    check("iperf3" in INSTALLED, "rootfs 里有 iperf3")
    check("openssh-server" in INSTALLED and "openssh-sftp-server" in INSTALLED, "rootfs 里有 openssh-server、openssh-sftp-server")
    check("sudo" in INSTALLED, "rootfs 里有 sudo")
    check("dropbear" not in INSTALLED, "rootfs 里没有 dropbear（SSH 只由 OpenSSH 提供）")
    sk = b"sk-ssh-ed25519@openssh.com"
    check(any(sk in read_rootfs_file(om["root"], tmp, f, binary=True) for f in ("usr/sbin/sshd", "usr/lib/sshd-auth")),
          "sshd 程序里有 FIDO 公钥类型 sk-ssh-ed25519@openssh.com")
    check("failsafe_sshd" in read_rootfs_file(om["root"], tmp, "lib/preinit/99_10_failsafe_sshd"), "故障保护模式的 sshd 脚本在")
    print(f"  信息  rootfs 共装 {len(INSTALLED)} 个包")
    for f in ("etc/board.d/01_leds", "etc/board.d/02_network", "lib/preinit/05_set_preinit_iface"):
        txt = read_rootfs_file(om["root"], tmp, f)
        check(NEW in txt, f"rootfs:/{f} 含 {NEW}")

    print()
    print("结果：" + ("全部通过" if not fails else f"{len(fails)} 项失败"))
    sys.exit(1 if fails else 0)


def ubi_volumes(data, peb=131072):
    layout, seen = None, {}
    for i in range(len(data) // peb):
        blk = data[i * peb:(i + 1) * peb]
        if blk[:4] != b"UBI#":
            continue
        vid_off, data_off = struct.unpack(">II", blk[16:24])
        vid = blk[vid_off:vid_off + 64]
        if vid[:4] != b"UBI!":
            continue
        vol_id = struct.unpack(">I", vid[8:12])[0]
        if vol_id == 0x7FFFEFFF and layout is None:
            layout = blk[data_off:]
    out = []
    for n in range(128):
        rec = layout[n * 172:(n + 1) * 172]
        reserved = struct.unpack(">I", rec[:4])[0]
        nlen = struct.unpack(">H", rec[14:16])[0]
        if reserved or nlen:
            out.append((n, rec[16:16 + nlen].decode(), {1: "dynamic", 2: "static"}.get(rec[12]), reserved))
    return out


def official_vermagic():
    # 官方 profiles.json：fetch.sh 没取，这里按已验签的 sha256sums 校验后读
    p = f"{DL}/profiles.json"
    if not os.path.exists(p):
        src = open(VERSIONS).read()
        url = re.search(r"^OPENWRT_DL=(\S+)", src, re.M).group(1) + "/profiles.json"
        sh("curl", "-fsSL", "-o", p, url)
    want = [l.split()[0] for l in open(f"{DL}/sha256sums") if l.rstrip().endswith("*profiles.json")]
    got = sh("sha256sum", p).split()[0]
    if want != [got]:
        sys.exit("官方 profiles.json 的 sha256 与已验签的 sha256sums 不符")
    return json.load(open(p))["linux_kernel"]["vermagic"]


def _unsquash(root_bytes, tmp):
    img = os.path.join(tmp, "root.sqfs")
    if not os.path.exists(img):
        open(img, "wb").write(root_bytes)
    return img


UNSQ = f"{OPENWRT}/staging_dir/host/bin/unsquashfs4"


def read_rootfs_file(root_bytes, tmp, path, binary=False):
    out = os.path.join(tmp, "x-" + path.replace("/", "_"))
    subprocess.run([UNSQ, "-f", "-d", out, _unsquash(root_bytes, tmp), path], check=True, capture_output=True)
    return open(os.path.join(out, path), "rb" if binary else "r").read()


INSTALLED = set()

if __name__ == "__main__":
    # 预读 rootfs 里的 apk 已装包数据库
    tmp0 = tempfile.mkdtemp()
    su = one(f"{BIN}/*{DEV}-squashfs-sysupgrade.bin")
    members, _ = sysupgrade_parts(su)
    db = read_rootfs_file(members["root"], tmp0, "lib/apk/db/installed")
    INSTALLED = {l[2:] for l in db.splitlines() if l.startswith("P:")}
    main()
