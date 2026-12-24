# -*- coding: utf-8 -*-
"""篮球分组定时刷新脚本。

数据源：tjpanshan 体育站 /prod-api/match/list/new，type=2（篮球）。
在播判据（收紧版）：
  1. 排除图文动画流（name=动画 / 域名 namitiyu.com）；
  2. 未开赛占位剔除（status_up_name=未开赛，或比分 0-0 且开赛时间在未来）；
  3. 探测必须读到真实媒体字节（FLV 头 / TS sync byte 0x47）；
     超时、HTTP 错误、空流、非媒体头一律判不可用，不再“不可判定即保留”。
  4. 抓取为空或网络失败时，保留清单里原有篮球快照，不删除、不写入占位流。
其余分组与条目原样保留，输出 live.txt / live.m3u。

仅用标准库，便于在 GitHub Actions 中直接运行。
"""
import collections
import datetime
import json
import os
import re
import urllib.request
import urllib.error

OUT = os.path.dirname(os.path.abspath(__file__))
EPG = "http://epg.51zmt.top:8000/e.xml"

API = "https://jzbv6d9m.tjpanshan.com/prod-api/match/list/new"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Referer": "https://jzbv6d9m.tjpanshan.com/",
    "Accept": "application/json",
}

ORDER = ["央视频道", "卫视频道", "地方频道", "电影频道",
         "虎牙", "斗鱼", "少儿频道", "体育频道", "篮球", "其他频道"]

REAL_FLV = re.compile(r"https://[^\s\"']+/live/\d+\.flv")
ANIM_DOMAIN = "namitiyu.com"


def clean_name(n):
    n = (n or "").strip().replace(",", "，")
    return re.sub(r"\s+", " ", n)


# ---------- 读取现有清单 ----------

def read_txt(path):
    groups = collections.OrderedDict()
    cur = None
    if not os.path.exists(path):
        return groups
    for line in open(path, encoding="utf-8"):
        s = line.strip()
        if not s or s.startswith("# 生成时间"):
            continue
        m = re.match(r"^(.+),#genre#$", s)
        if m:
            cur = m.group(1)
            groups.setdefault(cur, [])
            continue
        if s.startswith("#"):
            continue
        if "," in s and cur is not None:
            name, url = s.split(",", 1)
            groups[cur].append({"name": clean_name(name), "url": url.strip(), "logo": ""})
    return groups


def read_logo_map(path):
    logo = {}
    cur_logo = ""
    for line in open(path, encoding="utf-8"):
        s = line.strip()
        if s.startswith("#EXTINF"):
            lg = re.search(r'tvg-logo="([^"]*)"', s)
            cur_logo = lg.group(1) if lg else ""
        elif s and not s.startswith("#"):
            logo[s] = cur_logo
    return logo


# ---------- 拉取篮球场次 ----------

def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_basketball():
    items = []
    page = 1
    while True:
        url = f"{API}?isfanye=1&type=2&pn={page}&ps=20&langtype=zh"
        try:
            raw = http_get(url)
            data = json.loads(raw.decode("utf-8"))
            dl = (data.get("data") or {}).get("dataList") or []
        except Exception as e:  # 网络/解析异常：中断翻页，返回已拿到的部分
            print(f"[warn] 第 {page} 页拉取失败: {e}")
            break
        if not dl:
            break
        items.extend(dl)
        if len(dl) < 20:
            break
        page += 1
        if page > 10:
            break
    return items


def is_not_started(m):
    """未开赛占位：状态=未开赛，或比分 0-0 且开赛时间在未来。"""
    if (m.get("status_up_name") or "").strip() == "未开赛":
        return True
    score = (m.get("score") or "").strip()
    matchtime = (m.get("matchtime") or "").strip()
    if score in ("", "0-0") and matchtime:
        try:
            t = datetime.datetime.strptime(matchtime, "%Y-%m-%d %H:%M:%S")
            if t > datetime.datetime.now():
                return True
        except Exception:
            pass
    return False


def real_streams(m):
    out = []
    for v in (m.get("live_urls") or []):
        u = v.get("url") or ""
        if v.get("name") == "动画":
            continue
        if ANIM_DOMAIN in u:
            continue
        if REAL_FLV.search(u) or u.endswith(".m3u8"):
            out.append(v)
    return out


def probe_stream(u):
    """探测流是否真实可用。返回 (是否可用, 说明)。
    只有读到真实媒体字节才判 True；超时/HTTP 错误/空流/非媒体头均判 False。"""
    try:
        req = urllib.request.Request(u, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=8) as r:
            body = r.read(4096)
        if not body:
            return False, "空流 0B"
        if body[:3] == b"FLV":
            return True, "FLV"
        if body[0] == 0x47:
            return True, "TS"
        return False, f"非媒体头 {len(body)}B"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except Exception as e:
        return False, f"不可判定 {type(e).__name__}"


def build_basketball():
    matches = fetch_basketball()
    print(f"拉取篮球场次: {len(matches)}")
    groups = []
    seen = set()
    for m in matches:
        if is_not_started(m):
            continue
        streams = real_streams(m)
        if not streams:
            continue
        home = clean_name(m.get("hteam_name"))
        away = clean_name(m.get("ateam_name"))
        league = clean_name(m.get("name"))
        if not home or not away:
            continue
        key = f"{home}-{away}"
        if key in seen:
            continue
        # 主线路：优先高清 standardStream，否则原始 url
        primary = streams[0]
        url = primary.get("standardStream") or primary.get("url")
        ok, note = probe_stream(url)
        if not ok:
            # 主线路不可用，尝试同场其他真人流
            for alt in streams[1:]:
                u2 = alt.get("standardStream") or alt.get("url")
                ok2, note2 = probe_stream(u2)
                if ok2:
                    url, note = u2, note2
                    break
            else:
                print(f"[skip] {league} {home} vs {away} 全部流不可用: {note}")
                continue
        seen.add(key)
        logo = m.get("clogo") or m.get("hteam_logo") or ""
        label = f"{league} {home} vs {away}" if league else f"{home} vs {away}"
        groups.append({"name": label, "url": url, "logo": logo})
        print(f"[live] {label}  ({note})")
    return groups


def gidx(g):
    return ORDER.index(g) if g in ORDER else 99


def _strip_ts(text):
    """剔除生成时间行，便于内容一致性比较。"""
    return "\n".join(l for l in text.splitlines() if not l.startswith("# 生成时间"))


def write_files(groups, basketball):
    # 回填现有 logo
    logo_map = read_logo_map(os.path.join(OUT, "live.m3u"))
    for glist in groups.values():
        for c in glist:
            if c["url"] in logo_map and not c["logo"]:
                c["logo"] = logo_map[c["url"]]

    if basketball:
        groups["篮球"] = basketball
    elif groups.get("篮球"):
        # 本次抓取为空/网络失败：保留清单里原有篮球快照，不删除
        print("[warn] 本次未抓到可读篮球场次，保留原有篮球分组")

    # ---- TXT ----
    lines = ["# TVBox 综合直播合集（内嵌中文分组，自动整合公开源）",
             f"# 生成时间：{datetime.datetime.now():%Y-%m-%d %H:%M}",
             "# 分组,#genre#"]
    for g in sorted(groups.keys(), key=gidx):
        lines += ["", f"{g},#genre#"]
        for c in groups[g]:
            lines.append(f"{c['name']},{c['url']}")
    txt_new = "\n".join(lines) + "\n"

    # ---- M3U ----
    m3u = [f'#EXTM3U x-tvg-url="{EPG}"']
    for g in sorted(groups.keys(), key=gidx):
        for c in groups[g]:
            m3u.append(f'#EXTINF:-1 tvg-logo="{c["logo"] or ""}" group-title="{g}" ,{c["name"]}')
            m3u.append(c["url"])
    m3u_new = "\n".join(m3u) + "\n"

    txt_path = os.path.join(OUT, "live.txt")
    m3u_path = os.path.join(OUT, "live.m3u")
    old_txt = open(txt_path, encoding="utf-8").read() if os.path.exists(txt_path) else ""
    old_m3u = open(m3u_path, encoding="utf-8").read() if os.path.exists(m3u_path) else ""

    if _strip_ts(txt_new) == _strip_ts(old_txt) and _strip_ts(m3u_new) == _strip_ts(old_m3u):
        print("清单无实质变化，跳过写入。")
        return

    with open(txt_path, "w", encoding="utf-8") as f:
        f.write(txt_new)
    with open(m3u_path, "w", encoding="utf-8") as f:
        f.write(m3u_new)

    total = sum(len(v) for v in groups.values())
    print(f"刷新完成，总条目: {total}，篮球分组: {len(groups.get('篮球', []))}")


def main():
    groups = read_txt(os.path.join(OUT, "live.txt"))
    basketball = build_basketball()
    write_files(groups, basketball)


if __name__ == "__main__":
    main()
