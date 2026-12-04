#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
GFS 逐小时取数 + 二进制打包（Windy App 的云端数据源）

产出（dist/）:
  manifest.json   —— 轮次时间 / 网格 / 每帧偏移，前端秒读
  frames.bin.gz   —— 所有帧的 int16 数据块，gzip 压缩
  frames.bin      —— 未压缩版本（调试用，可选）

帧计划（默认 full）:
  A 段  1..48 小时，步长 1h，0.25° 风场 + 0.5° 温度/阵风/湿度/气压
  B 段 51..120 小时，步长 3h，仅 0.25° 风场 + 0.5° 温度/阵风（体积考虑）

用法:
  python fetch_hourly.py --plan test      # 4 帧，验证链路
  python fetch_hourly.py                  # 全量（默认 full）
  python fetch_hourly.py --out dist
"""
import argparse, gzip, json, os, struct, sys, time, urllib.request

import eccodes
import numpy as np

BASE = "https://nomads.ncep.noaa.gov/cgi-bin/filter_gfs_0p25.pl"
UA = "windy-clone/2.0 (personal use)"

# 请求变量 → (GRID shortName, NOMADS var_ 名, 缩放)
ASK = {
    "u":     ("10u",   "UGRD", 10),
    "v":     ("10v",   "VGRD", 10),
    "t":     ("2t",    "TMP",  10),
    "gust":  ("gust",  "GUST", 10),
    "rh":    ("2r",    "RH",    1),
    "prmsl": ("prmsl", "PRMSL", 10),
    "apcp":  ("tp",    "APCP",  10),   # 降水 mm（GFS 是 6 小时块内累计，需差分）
    "tcc":   ("tcc",   "TCDC",  1),    # 云量 %
}
LEVS = ("&lev_10_m_above_ground=on&lev_2_m_above_ground=on&lev_surface=on"
        "&lev_mean_sea_level=on&lev_entire_atmosphere=on")

# 每段保留哪些要素
A_DET = ["t", "gust", "rh", "prmsl", "apcp", "tcc"]
B_DET = ["t", "gust"]

PLANS = {
    "test": [(1, 1, 3)] + [(25, 25, 25)],
    "full": [(1, 120, 1)],
    "ten":  [(1, 120, 1), (123, 240, 3)],   # 10 天：前 5 天逐小时，后 5 天 3 小时
    "quick": [(1, 24, 1)],
}


def hours_of(plan):
    out = []
    for a, b, s in plan:
        h = a
        while h <= b:
            out.append(h)
            h += s
    return out


def latest_run():
    """找最新一个已经发布的轮次（06/12/18 可能还没写完，往前退）。"""
    # 逐个小时往回找轮次起点（原写法用 (hour-5)//6，深夜会算成负数直接跳过 18Z）
    now = time.time()
    cands = []
    for back in range(0, 30):
        t = time.gmtime(now - back * 3600)
        run = (t.tm_hour // 6) * 6
        key = (t.tm_year, t.tm_mon, t.tm_mday, run)
        if key not in cands:
            cands.append(key)
        if len(cands) >= 6:
            break
    seen = set()
    for c in cands:
        if c in seen:
            continue
        seen.add(c)
        y, m, d, run = c
        url = ("%s?dir=/gfs.%04d%02d%02d/%02d/atmos&file=gfs.t%02dz.pgrb2.0p25.f000"
               "&leftlon=120&rightlon=121&toplat=29&bottomlat=28&subregion="
               "&var_UGRD=on&lev_10_m_above_ground=on") % (BASE, y, m, d, run, run)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            data = urllib.request.urlopen(req, timeout=60).read()
            if data[:4] == b"GRIB":
                return y, m, d, run
        except Exception as e:
            print("  轮次探测失败 %s: %s" % (c, e), flush=True)
        time.sleep(2)
    raise RuntimeError("找不到可用轮次")


def fetch_grib(y, m, d, run, fhour, region, out):
    lon0, lat0, lon1, lat1 = region
    v = "".join("&var_%s=on" % n for _, n, _ in ASK.values())
    q = ("?dir=/gfs.%04d%02d%02d/%02d/atmos&file=gfs.t%02dz.pgrb2.0p25.f%03d"
         "&leftlon=%s&rightlon=%s&toplat=%s&bottomlat=%s&subregion=") % (
        y, m, d, run, run, fhour, lon0, lon1, lat1, lat0)
    url = BASE + q + v + LEVS
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            data = urllib.request.urlopen(req, timeout=180).read()
            if data[:4] != b"GRIB":
                raise RuntimeError("not grib: %s" % data[:160].decode("utf-8", "ignore"))
            open(out, "wb").write(data)
            return
        except Exception as e:
            last = e
            time.sleep(5 * (attempt + 1))
    raise last


def read_fields(path):
    out = {}
    with open(path, "rb") as f:
        while True:
            gid = eccodes.codes_grib_new_from_file(f)
            if gid is None:
                break
            try:
                name = eccodes.codes_get(gid, "shortName")
                ni = eccodes.codes_get(gid, "Ni")
                nj = eccodes.codes_get(gid, "Nj")
                la1 = eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees")
                la2 = eccodes.codes_get(gid, "latitudeOfLastGridPointInDegrees")
                grid = np.array(eccodes.codes_get_values(gid), dtype=np.float32).reshape(nj, ni)
                if la1 < la2:                      # 自南向北 → 北在上
                    grid = np.flipud(grid)
                out[name] = grid
            finally:
                eccodes.codes_release(gid)
    return out


def to_int16(key, g, scale):
    if key in ("t",):
        x = g - 273.15
    elif key == "prmsl":
        x = g / 100.0
    else:
        x = g
    return np.clip(np.round(x * scale), -32768, 32767).astype(np.int16)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--region", default="95,10,145,48")
    p.add_argument("--plan", default="full", choices=list(PLANS))
    p.add_argument("--out", default="dist")
    p.add_argument("--cachedir", default="grb_cache")
    p.add_argument("--sleep", type=float, default=1.2, help="每帧间隔秒，避免触发 NOMADS 限流")
    p.add_argument("--keep-bin", action="store_true")
    a = p.parse_args()

    region = [float(x) for x in a.region.split(",")]
    plan = PLANS[a.plan]
    hours = hours_of(plan)
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.cachedir, exist_ok=True)

    y, m, d, run = latest_run()
    print("GFS 轮次 %04d-%02d-%02d %02dz | 区域 %s | %d 帧" % (y, m, d, run, region, len(hours)), flush=True)

    fine_meta = det_meta = None
    frames_meta = []
    blobs = []
    prev_tp, prev_fh = None, None
    offset = 0
    failed = []

    for fh in hours:
        tier = "A"
        det_keys = A_DET
        cache = os.path.join(a.cachedir, "%04d%02d%02d%02dz_f%03d.grb2" % (y, m, d, run, fh))
        try:
            if not os.path.exists(cache) or os.path.getsize(cache) < 20000:
                t0 = time.time()
                fetch_grib(y, m, d, run, fh, region, cache)
                print("  下载 f%03d %0.2fMB %.1fs" % (fh, os.path.getsize(cache) / 1e6, time.time() - t0), flush=True)
                time.sleep(a.sleep)
            fl = read_fields(cache)
        except Exception as e:
            print("  !! 跳过 f%03d: %s" % (fh, e), flush=True)
            failed.append(fh)
            continue
        if "10u" not in fl or "10v" not in fl:
            print("  !! 跳过 f%03d: 缺风场" % fh, flush=True)
            failed.append(fh)
            continue

        # 降水：GFS 的 APCP 在每个 6 小时块内是从块首累计的，逐小时要差分
        if "tp" in fl:
            tp = fl["tp"]
            if prev_tp is not None and prev_fh is not None and (fh - 1 == prev_fh) and (fh % 6 != 1):
                tp = np.clip(tp - prev_tp, 0, None)
            fl["tp_hourly"] = tp
            prev_tp, prev_fh = fl["tp"], fh

        u = to_int16("u", fl["10u"], 10)
        v = to_int16("v", fl["10v"], 10)
        if fine_meta is None:
            fine_meta = [int(u.shape[1]), int(u.shape[0])]
        det_arrays = []
        for k, (sn, _, sc) in ASK.items():
            if k in ("u", "v") or k not in det_keys:
                continue
            src = fl.get("tp_hourly") if k == "apcp" else fl.get(sn)
            if src is None:
                continue
            arr = to_int16(k, src, sc)[::2, ::2]
            if det_meta is None:
                det_meta = [int(arr.shape[1]), int(arr.shape[0])]
            det_arrays.append((k, arr))

        order = ["u", "v"] + [k for k, _ in det_arrays]
        blocks = [u.ravel(), v.ravel()] + [arr.ravel() for _, arr in det_arrays]
        raw = b"".join(b.tobytes() for b in blocks)
        blobs.append(raw)
        frames_meta.append(dict(h=fh, tier=tier, off=offset, len=len(raw), keys=order))
        offset += len(raw)
        print("  解算 f%03d 风最大 %.1f m/s 温度 %.1f~%.1f°C | %.0fKB"
              % (fh, float(np.max(np.hypot(fl['10u'], fl['10v']))), float(np.min(fl['2t']) - 273.15),
                 float(np.max(fl['2t']) - 273.15), len(raw) / 1024), flush=True)

    if not frames_meta:
        print("没有任何帧成功，退出", flush=True)
        sys.exit(1)

    blob = b"".join(blobs)
    bin_path = os.path.join(a.out, "frames.bin")
    open(bin_path, "wb").write(blob)
    with gzip.open(bin_path + ".gz", "wb", compresslevel=9) as g:
        g.write(blob)

    manifest = dict(
        run="%04d-%02d-%02dT%02d:00Z" % (y, m, d, run),
        generated=int(time.time()),
        region=region,
        grids=dict(fine=fine_meta, det=det_meta),
        scales=dict(u=10, v=10, t=10, gust=10, rh=1, prmsl=10),
        frames=frames_meta,
        bytes=len(blob),
        failed=failed,
    )
    json.dump(manifest, open(os.path.join(a.out, "manifest.json"), "w", encoding="utf-8"),
              ensure_ascii=False, separators=(",", ":"))
    print("完成: %d 帧 | 原始 %.2f MB | gz %.2f MB | 失败 %s"
          % (len(frames_meta), len(blob) / 1e6, os.path.getsize(bin_path + ".gz") / 1e6, failed), flush=True)
    if not a.keep_bin:
        os.remove(bin_path)


if __name__ == "__main__":
    main()
