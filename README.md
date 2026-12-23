# iptv-live · TVBox 综合直播合集（中文分组）

公开网络 IPTV 直播源整理，仅供学习与技术测试；版权归原播出方所有。

## 订阅地址（仓库：https://github.com/kyminkuang/iptv-live ）

### 推荐：TVBox JSON 订阅（内嵌 548 条频道，7 个中文分组）
- 直连：https://raw.githubusercontent.com/kyminkuang/iptv-live/main/tvbox.json
- 代理：https://gh-proxy.com/https://raw.githubusercontent.com/kyminkuang/iptv-live/main/tvbox.json

### M3U 播放列表
- 直连：https://raw.githubusercontent.com/kyminkuang/iptv-live/main/live.m3u
- 代理：https://gh-proxy.com/https://raw.githubusercontent.com/kyminkuang/iptv-live/main/live.m3u

### TXT 直播源
- 直连：https://raw.githubusercontent.com/kyminkuang/iptv-live/main/live.txt
- 代理：https://gh-proxy.com/https://raw.githubusercontent.com/kyminkuang/iptv-live/main/live.txt

### GitHub Pages（在仓库 Settings → Pages 开启后生效）
- https://kyminkuang.github.io/iptv-live/tvbox.json
- https://kyminkuang.github.io/iptv-live/live.m3u
- https://kyminkuang.github.io/iptv-live/live.txt

## 聚合的公开上游

1. 央视/卫视多线路（每日 Jenkins 自动构建，含多线路备份）：`best-fan/iptv-sources` cn_all.m3u8
2. 地方/电影合集（央视、卫视、地方、电影分组）：`peterhchina/iptv` CNTV-V4.m3u

- 抽样可达率约 70%~84%；同一频道有多条线路，某条打不开时可切换同频道其他线路。
- EPG 节目单：http://epg.51zmt.top:8000/e.xml
- 运行 `merge_sources.py` 可把两个上游重新合并、去重、归一分组，生成内嵌合并版清单（txt/m3u/json）。

## 说明

- 频道随上游更新；公开源可能失效、限速或限地域，个别频道打不开属正常现象。
- 含 `10.x` / `100.x` 等内网组播地址的频道，仅对应运营商宽带可播放。
- 请优先使用电视台官方 App、广电 IPTV 等合法渠道收看。
