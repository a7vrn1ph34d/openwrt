# Xiaomi WR30U · 112M UBI layout · official OpenWrt

This branch builds **official OpenWrt** for a Xiaomi WR30U whose FIP carries a third-party U-Boot with a fixed `112m(ubi)` mtdparts. On such units the stock layout (separate `ubi_kernel` + `ubi`) does not boot, so this branch adds a device variant `xiaomi,mi-router-wr30u-112m` with a single 112 MiB UBI.

- Base: signed official tag `v25.12.6` (commit `64900e756efa`), feeds pinned by that tag.
- Changes on top: 4 commits under `target/linux/mediatek/` (DTS, image definition, board.d, preinit). Drivers, kernel and packages are unchanged.
- `wr30u/`: build config, pinned versions, official OpenWrt public keys, and checks:
  - `fetch-official.sh` verifies the tag signature, that only the expected files differ from the tag, and fetches the signed official stock image for comparison.
  - `verify_image.py` checks the produced image (tar layout, supported devices, FIT, device tree vs. official stock, UBI volumes, vermagic, package list).
- CI: `.github/workflows/build-wr30u.yml` (manual dispatch or push) builds on GitHub Actions and publishes a **draft** release with the images and their sha256.

Not affiliated with OpenWrt. Use at your own risk; keep a full flash backup before flashing.
