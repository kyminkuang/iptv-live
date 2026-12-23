# iptv-live · TVBox 综合直播合集（中文分组）

公开网络 IPTV 直播源整理，仅供学习与技术测试；版权归原播出方所有。

## 订阅地址（仓库：https://github.com/kyminkuang/iptv-live ）

清单共 **700 条线路、9 个中文分组**（央视 / 卫视 / 地方 / 电影 / 虎牙 / 斗鱼 / 少儿 / 体育 / 其他），频道与分组实际写在下方 M3U / TXT 列表里。

### 推荐一：TVBox JSON 配置入口（内部引用 M3U / TXT，兼容主流 TVBox 壳）
- 直连：https://raw.githubusercontent.com/kyminkuang/iptv-live/main/tvbox.json
- 代理：https://gh-proxy.com/https://raw.githubusercontent.com/kyminkuang/iptv-live/main/tvbox.json

### 推荐二：M3U 播放列表（标准格式，直接订阅最通用）
- 直连：https://raw.githubusercontent.com/kyminkuang/iptv-live/main/live.m3u
- 代理：https://gh-proxy.com/https://raw.githubusercontent.com/kyminkuang/iptv-live/main/live.m3u

### 兜底：TXT 纯文本直播源
- 直连：https://raw.githubusercontent.com/kyminkuang/iptv-live/main/live.txt
- 代理：https://gh-proxy.com/https://raw.githubusercontent.com/kyminkuang/iptv-live/main/live.txt

> 若 JSON 在你的 TVBox 里不显示频道，直接改用上面的 M3U 或 TXT 链接订阅即可。

### GitHub Pages
- https://kyminkuang.github.io/iptv-live/tvbox.json
- https://kyminkuang.github.io/iptv-live/live.m3u
- https://kyminkuang.github.io/iptv-live/live.txt

## 聚合的公开上游

1. 央视/卫视多线路（每日 Jenkins 自动构建，含多线路备份）：`best-fan/iptv-sources` cn_all.m3u8
2. 地方/电影合集（央视、卫视、地方、电影分组）：`peterhchina/iptv` CNTV-V4.m3u
3. 直播平台房间（虎牙、斗鱼分组）：经代理转发的房间 FLV 流（`live.metshop.top/huya/<房间号>`、`live.metshop.top/douyu/<房间号>`）

- 抽样可达率约 70%~84%；同一频道有多条线路，某条打不开时可切换同频道其他线路。
- EPG 节目单：http://epg.51zmt.top:8000/e.xml
- 运行 `merge_sources.py` 可把两个上游重新合并、去重、归一分组，生成内嵌合并版清单（txt/m3u/json）。

## 说明

- 频道随上游更新；公开源可能失效、限速或限地域，个别频道打不开属正常现象。
- 含 `10.x` / `100.x` 等内网组播地址的频道，仅对应运营商宽带可播放。
- 直播平台房间随主播开播状态上下线，主播未开播时该房间会打不开，属正常现象。
- 请优先使用电视台官方 App、广电 IPTV 等合法渠道收看。
