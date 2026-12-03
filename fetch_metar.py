#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""抓附近机场的 METAR 实况报文，用于和 GFS 预报对比准确性。

来源：aviationweather.gov 公开 API（免密钥）
输出：metar.json —— { generated, reports:[{icao,lat,lon,obs,dir,spd,gust,t,td,qnh,vis,raw}] }
"""
import json, os, re, sys, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
API = "https://aviationweather.gov/api/data/metar"

# 中文名（主要机场），其余用最近城市名兜底
CN_NAME = {
    "ZSHC": "杭州萧山", "ZSNB": "宁波栎社", "ZSWZ": "温州龙湾", "ZSLQ": "台州路桥",
    "ZSYW": "义乌", "ZSZS": "舟山普陀", "ZSSS": "上海虹桥", "ZSPD": "上海浦东",
    "ZSNJ": "南京禄口", "ZSWX": "无锡硕放", "ZSCN": "常州奔牛", "ZSNT": "南通兴东",
    "ZSFZ": "福州长乐", "ZSAM": "厦门高崎", "ZSQZ": "泉州晋江", "ZSOF": "合肥新桥",
    "ZSCN2": "", "ZSHZ": "", "ZSLG": "连云港", "ZSYN": "盐城", "ZSXZ": "徐州观音",
    "ZSSH": "扬州泰州", "ZSJU": "衢州", "ZSLS": "丽水",
    "ZGGG": "广州白云", "ZGSZ": "深圳宝安", "ZGSD": "珠海金湾", "ZGOW": "揭阳潮汕",
    "ZGBH": "北海", "ZGNN": "南宁吴圩", "ZJHK": "海口美兰", "ZJSY": "三亚凤凰",
    "ZPPP": "昆明长水", "ZUCK": "重庆江北", "ZUUU": "成都双流", "ZUTF": "成都天府",
    "ZUGY": "贵阳龙洞堡", "ZUZY": "遵义", "ZLLL": "兰州中川", "ZLXY": "西安咸阳",
    "ZWWW": "乌鲁木齐", "ZBAA": "北京首都", "ZBAD": "北京大兴", "ZBTJ": "天津滨海",
    "ZBSJ": "石家庄正定", "ZBYN": "太原武宿", "ZHCC": "郑州新郑", "ZHHH": "武汉天河",
    "ZGCD": "常德", "ZGHA": "长沙黄花", "ZSCN3": "", "ZYTX": "沈阳桃仙",
    "ZYTL": "大连周水子", "ZYCC": "长春龙嘉", "ZYHB": "哈尔滨太平", "ZBHH": "呼和浩特",
    "ZLLL2": "", "ZLXN": "西宁", "ZLZW": "中卫", "ZLIC": "银川河东", "ZPZS": "拉萨贡嘎",
    "ZSQD": "青岛胶东", "ZSTN": "济南遥墙", "ZSYT": "烟台蓬莱", "ZSWH": "威海大水泊",
    "ZSLY": "临沂", "ZSDY": "东营", "ZSOF2": "",
}

WIND = re.compile(r"\b(\d{3}|VRB)(\d{2,3})(G(\d{2,3}))?(MPS|KT)\b")
TEMP = re.compile(r"\b(M?\d{2})/(M?\d{2})\b")
QNH = re.compile(r"\bQ(\d{3,4})\b")
VIS = re.compile(r"\s(\d{3,4})\s")


def num(s):
    if s is None:
        return None
    s = s.strip()
    if s.startswith("M"):
        return -float(s[1:])
    try:
        return float(s)
    except ValueError:
        return None


def parse(raw):
    m = WIND.search(raw)
    d = spd = gst = None
    if m:
        d = None if m.group(1) == "VRB" else float(m.group(1))
        spd = float(m.group(2))
        gst = float(m.group(4)) if m.group(4) else None
        if m.group(5) == "KT":          # 节 → 米/秒
            spd = round(spd * 0.5144, 1)
            gst = round(gst * 0.5144, 1) if gst is not None else None
    t = td = None
    mt = TEMP.search(raw)
    if mt:
        t, td = num(mt.group(1)), num(mt.group(2))
    q = QNH.search(raw)
    qnh = float(q.group(1)) if q else None
    return dict(dir=d, spd=spd, gust=gst, t=t, td=td, qnh=qnh)


def fetch(ids, hours=3):
    url = "%s?ids=%s&format=json&hours=%d" % (API, ",".join(ids), hours)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "windy-clone-metar/1.0"})
            data = urllib.request.urlopen(req, timeout=60).read()
            if not data:
                return []
            return json.loads(data.decode("utf-8"))
        except Exception as e:
            print("  重试 %s: %s" % (ids[0], e), flush=True)
            time.sleep(3 * (attempt + 1))
    return []


def main():
    airports = json.load(open(os.path.join(HERE, "airports.json"), encoding="utf-8"))
    by_icao = {a[0]: a for a in airports}
    ids = [a[0] for a in airports]
    latest = {}
    B = 18
    for i in range(0, len(ids), B):
        chunk = ids[i:i + B]
        for r in fetch(chunk):
            ic = r.get("icaoId")
            if not ic or ic not in by_icao:
                continue
            raw = (r.get("rawOb") or "").strip()
            if not raw:
                continue
            obs = r.get("reportTime") or ""
            if ic in latest and latest[ic]["obs"] >= obs:
                continue
            p = parse(raw)
            a = by_icao[ic]
            latest[ic] = dict(icao=ic, name=CN_NAME.get(ic) or a[2] or a[1],
                              lat=a[3], lon=a[4], obs=obs[:16], raw=raw[:160], **p)
        time.sleep(0.8)

    out = dict(generated=int(time.time()), count=len(latest),
               reports=sorted(latest.values(), key=lambda x: x["icao"]))
    json.dump(out, open(os.path.join(HERE, "metar.json"), "w", encoding="utf-8"),
              ensure_ascii=False, separators=(",", ":"))
    print("写出 metar.json：%d 个机场（请求 %d 个）" % (len(latest), len(ids)), flush=True)
    for r in out["reports"][:5]:
        print("  ", r["icao"], r["obs"], r["dir"], r["spd"], r["t"], "/", r["td"], flush=True)


if __name__ == "__main__":
    main()
