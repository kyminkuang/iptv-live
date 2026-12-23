# -*- coding: utf-8 -*-
"""
仓库端同步脚本：以 live.txt 为准重建 live.m3u。
- 旧 live.m3u（checkout 自带、覆盖前）提取 台名->tvg-logo 映射，保留央视/卫视等台标；
- 新 txt 里的地方/省份分组台名若无台标则留空；
- 仅标准库，供 GitHub Actions 调用。
"""
import re, os, collections

BASE = os.path.dirname(os.path.abspath(__file__))
TXT = os.path.join(BASE, "live.txt")
M3U = os.path.join(BASE, "live.m3u")

# 1. 读旧 m3u 提取台名 -> logo
logo_map = {}
if os.path.exists(M3U):
    for ln in open(M3U, encoding="utf-8"):
        m = re.search(r'tvg-logo="([^"]*)"', ln)
        if m:
            lm = re.search(r',([^,]+)$', ln)
            if lm:
                logo_map[lm.group(1).strip()] = m.group(1)

# 2. 解析新 txt 分组
groups = collections.OrderedDict()
cur = None
for ln in open(TXT, encoding="utf-8"):
    ln = ln.rstrip("\n")
    if ln.endswith("#genre#"):
        cur = ln.split(",")[0].strip()
        groups.setdefault(cur, [])
        continue
    if "," in ln and cur:
        n, u = ln.split(",", 1)
        groups[cur].append((n.strip(), u.strip()))

# 3. 生成 m3u
out = ['#EXTM3U x-tvg-url="http://epg.51zmt.top:8000/e.xml"']
for g, items in groups.items():
    if g == "# 分组":
        continue
    for n, u in items:
        logo = logo_map.get(n, "")
        out.append(f'#EXTINF:-1 tvg-logo="{logo}" group-title="{g}" ,{n}')
        out.append(u)

open(M3U, "w", encoding="utf-8").write("\n".join(out) + "\n")
print(f"m3u 重建完成: 分组 {len(groups)}，URL {sum(len(v) for v in groups.values())}")
