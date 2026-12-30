# -*- coding: utf-8 -*-
"""直播清单定时刷新脚本。

分组：
- 体育：常驻 CCTV5 基线 + NBA TV 基线 + 篮球在播场次（说球帝系体育站 /prod-api/match/list/new，type=2 篮球，
  cid=1 NBA）；接口参数补全 cid / ishot / zhuboType 等，兼容 gzip；
  在播判据兼容数字状态码与中文文案，排除图文动画流；无在播时只留常驻基线。
- 酷狗颜值/舞蹈：繁星各分类在线房按实时观看人数降序取 TOP 200；列表/流地址接口匿名
  可用，流为短时签名 FLV，每次刷新重新取最新签名流，下播/无流房间自然剔除，跨组同一主播不重复。
- 虎牙：按官方分区抓取在线房，每分区人气 TOP 30，拼第三方代理地址；代理实时签名转发 FLV，
  列表页只含在线房，不逐房间跟跳探活（下播房由播放器侧表现）。
探活：读到真实媒体字节（FLV 头 / TS 0x47）才算可用；超时等不可判定保守保留，
仅 404 / 空流 / 非媒体头剔除。其余分组与条目原样保留，输出 live.txt / live.m3u。
仅标准库，供 GitHub Actions 运行。
"""
import collections
import datetime
import gzip
import json
import os
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

OUT = os.path.dirname(os.path.abspath(__file__))
EPG = "http://epg.51zmt.top:8000/e.xml"

# 主备接口域名（主站不通时轮换）
API_HOSTS = [
    "https://sqd3333pp.hefeiyizhu.com",
    "https://jzbv6d9m.tjpanshan.com",
]
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
}
ORDER = ["央视频道", "湖南频道", "体育", "慢直播", "卫视频道", "地方频道", "电影频道",
         "虎牙", "斗鱼", "酷狗颜值", "酷狗舞蹈", "少儿频道", "日韩电视台", "其他频道"]

# 进行中 / 节间：数字码 2,3,4,5,6,7,8,9；中文文案同集
LIVE_NUM = {2, 3, 4, 5, 6, 7, 8, 9}
LIVE_CN = {"第一节", "第二节", "第三节", "第四节", "第一节完",
           "第二节完", "第三节完", "加时", "加时赛"}
ANIM_DOMAINS = ("namitiyu.com", "nami.com", "widgets-livetracker")

# 常驻篮球基线：NBA TV 两条，无论是否抓到在播场次都保留，不随快照清理被删
BASKETBALL_BASELINE = [
    {"name": "NBA TV（美国）", "url": "http://23.237.104.106:8080/USA_NBA/index.m3u8", "logo": ""},
    {"name": "NBA TV（加拿大）", "url": "http://edge02.cdn.omxx.net/live/en/us/unit/nba_tv/index.m3u8", "logo": ""},
]

# 常驻体育台基线：CCTV5 公开可播源，每次刷新都注入「体育」分组，不依赖继承清单（避免二次刷新被覆盖丢失）
SPORT_BASELINE = [
    {"name": "CCTV5", "url": "http://112.123.243.37:50085/tsfile/live/0005_1.m3u8?key=txiptv&playlive=0&authid=0",
     "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV5.png"},
    {"name": "CCTV5（备）", "url": "http://124.90.45.52:9901/tsfile/live/1016_1.m3u8?key=txiptv&playlive=1&authid=0",
     "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV5.png"},
]

# 常驻日韩电视台分组：公开可播、分片探活通过的日本/韩国综合电视台，随清单常驻保留
# referer 为播放器发起请求时需带的 Referer 头（mov3 镜像 / TV朝鲜需要），空串表示不需要
JP_KR_BASELINE = [
    # 日本（mov3 镜像，需 Referer）
    {"name": "NHK総合（日）", "url": "https://nhk4.mov3.co/hls/nhk.m3u8", "logo": "", "referer": "https://mov3.co/"},
    {"name": "TBS（日）", "url": "https://tbs5.mov3.co/hls/tbs.m3u8", "logo": "", "referer": "https://mov3.co/"},
    {"name": "富士电视台（日）", "url": "https://fujitv4.mov3.co/hls/fujitv.m3u8", "logo": "", "referer": "https://mov3.co/"},
    {"name": "日本电视台（日）", "url": "https://ntv5.mov3.co/hls/ntv.m3u8", "logo": "", "referer": "https://mov3.co/"},
    {"name": "朝日电视台（日）", "url": "https://tvasahi.mov3.co/hls/tvasahi.m3u8", "logo": "", "referer": "https://mov3.co/"},
    {"name": "东京电视台（日）", "url": "https://tvtokyo.mov3.co/hls/tvtokyo.m3u8", "logo": "", "referer": "https://mov3.co/"},
    # 韩国
    {"name": "Arirang TV（韩）", "url": "https://amdlive-ch04-ctnd-com.akamaized.net/arirang_4ch/smil:arirang_4ch.smil/playlist.m3u8", "logo": "", "referer": ""},
    {"name": "TV朝鲜（韩）", "url": "http://onair.cdn.tvchosun.com/origin1/_definst_/tvchosun_s1/playlist.m3u8", "logo": "", "referer": "http://broadcast.tvchosun.com/onair/on.cstv"},
    {"name": "TBS首尔（韩）", "url": "https://cdntv.tbs.seoul.kr/tbs/tbs_tv_web.smil/playlist.m3u8", "logo": "", "referer": ""},
    {"name": "ABN（韩·庆南）", "url": "https://vod2.abn.co.kr/IPHONE/abn.m3u8", "logo": "", "referer": ""},
    {"name": "济州MBC（韩·地方台）", "url": "https://wowza.jejumbc.com/live/tv_jejumbc/playlist.m3u8", "logo": "", "referer": ""},
    {"name": "BTN 佛教放送（韩）", "url": "https://btn.nowcdn.co.kr/btn/btnlive2m/playlist.m3u8", "logo": "", "referer": ""},
]

# 已撤下：央视官网 myalicdn.com CDN 直链不可用，旧清单残留条目在 write_files 中按域名剔除

# 常驻直播中国慢直播：livechina.cctv.com 公开 HLS，分片探活通过；独立分组，无 Referer
ML_BASELINE = [
    {"name": "吉林市朱雀山", "url": "https://hlslive1-bd-21.a.bdydns.com/livechina/hsxksqj/index.m3u8", "logo": ""},
    {"name": "云南普洱景迈山", "url": "https://hlslive1-bd-21.a.bdydns.com/livechina/tms05/index.m3u8", "logo": ""},
    {"name": "浙江舟山嵊泗渔港", "url": "https://hlslive1-bd-21.a.bdydns.com/livechina/emsyh/index.m3u8", "logo": ""},
    {"name": "河北邯郸京娘湖", "url": "https://hlslive1-bd-21.a.bdydns.com/livechina/zjjsrsm/index.m3u8", "logo": ""},
]

CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

# 酷狗繁星分类分组：各分类在线房按实时观看人数降序取 TOP N，定时刷新。
# 列表接口匿名可用；流地址由 streamaddr 接口按房间号签发（FLV，短时签名），
# 每次刷新重新取最新签名流，下播/无流的房间自然剔除。
# groups: 分组名；cid: 分类 id；top: 最多收录条数；跨组同一主播只在首个分组保留。
KUGOU_CATEGORIES = [
    {"cid": "1009", "group": "酷狗颜值", "top": 200},
    {"cid": "7024", "group": "酷狗舞蹈", "top": 200},
]
KUGOU_DEVICE = "f5cca2321cc84147e51e099fd325a998"
KUGOU_LIST_HOST = "https://fx1.service.kugou.com/mfanxing-home/h5/cdn/room/index/list_v4"
KUGOU_STREAM_HOST = "https://fx1.service.kugou.com/video/pc/live/pull/mutiline/streamaddr"

# 虎牙分区：按官方分区抓取在线房，每分区人气 TOP N，拼第三方代理地址（代理实时签名转发）。
# gid: 分区 ID；name: 分组后缀（最终分组名 = 虎牙·<name>）。无在线房的分区自动跳过。
HUYA_CATEGORIES = [
    {"gid": "862", "name": "CS2"},
    {"gid": "5937", "name": "无畏契约"},
    {"gid": "9449", "name": "三角洲行动"},
    {"gid": "4", "name": "穿越火线"},
    {"gid": "5485", "name": "LOL云顶之弈"},
    {"gid": "393", "name": "炉石传说"},
    {"gid": "7", "name": "DOTA2"},
    {"gid": "6079", "name": "CFHD"},
    {"gid": "8", "name": "魔兽世界"},
    {"gid": "9", "name": "QQ飞车"},
    {"gid": "6", "name": "DOTA1"},
    {"gid": "2793", "name": "天天吃鸡"},
    {"gid": "1732", "name": "我的世界"},
    {"gid": "70953", "name": "失控进化-RUST"},
    {"gid": "1236", "name": "台球国度"},
    {"gid": "6219", "name": "永劫无间"},
    {"gid": "5907", "name": "互动点播"},
    {"gid": "9453", "name": "恐怖游戏"},
    {"gid": "485", "name": "植物大战僵尸"},
    {"gid": "2356", "name": "体育"},
    {"gid": "2165", "name": "户外"},
    {"gid": "1663", "name": "星秀"},
    {"gid": "6861", "name": "原创"},
    {"gid": "2135", "name": "一起看"},
    {"gid": "4079", "name": "交友"},
    {"gid": "2633", "name": "二次元"},
    {"gid": "2752", "name": "美食"},
    {"gid": "5367", "name": "上分"},
    {"gid": "2336", "name": "王者荣耀"},
    {"gid": "3203", "name": "和平精英"},
    {"gid": "7185", "name": "金铲铲之战"},
    {"gid": "3115", "name": "第五人格"},
    {"gid": "8127", "name": "王者万象棋"},
    {"gid": "1700", "name": "台球大师"},
    {"gid": "2429", "name": "火影忍者手游"},
    {"gid": "2413", "name": "CF手游"},
    {"gid": "6203", "name": "LOL手游"},
    {"gid": "6909", "name": "蛋仔派对"},
    {"gid": "4921", "name": "DNF手游"},
    {"gid": "2598", "name": "阴阳师"},
    {"gid": "2439", "name": "皇室战争"},
]
HUYA_TOP = 30
HUYA_PROXY = "https://live.metshop.top/huya/{room}"


def clean_name(n):
    n = (n or "").strip().replace(",", "，")
    return re.sub(r"\s+", " ", n)


def fmt_viewers(n):
    return f"{n/10000:.1f}万" if n >= 10000 else str(n)


# ---------- 现有清单 ----------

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

def is_live(m):
    raw = m.get("status_up_name")
    s = str(raw).strip() if raw is not None else ""
    if s.isdigit():
        return int(s) in LIVE_NUM
    if s in LIVE_CN:
        return True
    return False


def is_anim(v):
    u = v.get("url") or ""
    if (v.get("name") or "").strip() == "动画":
        return True
    return any(d in u for d in ANIM_DOMAINS)


def http_get(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    return raw


def fetch_matches():
    today = datetime.datetime.now().strftime("%Y-%m-%d")
    for host in API_HOSTS:
        items = []
        try:
            for pn in range(1, 11):
                url = (f"{host}/prod-api/match/list/new?isfanye=1&type=2&cid=1&ishot=-1"
                       f"&pn={pn}&ps=20&langtype=zh&starttime={today}"
                       f"&pid=4&zoneId=Asia/Shanghai&zhuboType=0")
                raw = http_get(url)
                dl = (json.loads(raw.decode("utf-8")).get("data") or {}).get("dataList") or []
                if not dl:
                    break
                items.extend(dl)
                if len(dl) < 20:
                    break
            if items:
                return items
        except Exception as e:
            print(f"[warn] {host} 拉取失败: {type(e).__name__} {e}")
    return []


def probe_stream(u, timeout=8):
    """返回 (是否可用, 说明)。True=媒体头确认；False=剔除；None=不可判定，保守保留。"""
    try:
        req = urllib.request.Request(u, headers=HEADERS)
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            body = r.read(1024)
        if not body:
            return False, "空流0B"
        if body[:3] == b"FLV":
            return True, "FLV"
        if body[0] == 0x47:
            return True, "TS"
        return False, f"非媒体头{body[:4].hex()}"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except Exception as e:
        return None, f"不可判定 {type(e).__name__}"


def build_basketball():
    matches = fetch_matches()
    print(f"拉取篮球场次: {len(matches)}")
    groups = []
    for m in matches:
        if not is_live(m):
            continue
        home = clean_name(m.get("hteam_name"))
        away = clean_name(m.get("ateam_name"))
        if not home or not away:
            continue
        league = clean_name(m.get("name")) or "NBA"
        for v in (m.get("live_urls") or []):
            u = v.get("url") or ""
            if not u or is_anim(v):
                continue
            if not (u.endswith(".flv") or u.endswith(".m3u8")):
                continue
            ok, note = probe_stream(u)
            if ok is False:
                print(f"[剔除] {league} {home} vs {away} {v.get('name')} {note}")
                continue
            zhubo = clean_name(v.get("name"))
            label = f"{league} {home} vs {away}" + (f" - {zhubo}" if zhubo else "")
            groups.append({"name": label, "url": u, "logo": ""})
            print(f"[保留] {note} {label}")
    return groups


def gidx(g):
    # 虎牙各子分组（虎牙·分区名）排在原「虎牙」锚点位置
    if g.startswith("虎牙·"):
        g = "虎牙"
    return ORDER.index(g) if g in ORDER else 99


# ---------- 酷狗繁星颜值 ----------

def kugou_get(url, timeout=15):
    headers = {"User-Agent": HEADERS["User-Agent"], "Referer": "https://fanxing.kugou.com/"}
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        raw = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    return raw


def kugou_list_page(page, cid):
    q = {"pid": 0, "kugouId": 0, "doubleLiveFirst": 1, "sysVersion": 0,
         "platform": 7, "device": KUGOU_DEVICE, "channel": 0, "version": 99999,
         "longitude": 0, "latitude": 0, "appid": 1010, "liveTypeFilter": 0,
         "isNew": 0, "entranceType": 0, "uiMode": 0, "page": page,
         "cid": cid, "_": int(time.time() * 1000)}
    url = KUGOU_LIST_HOST + "?" + urllib.parse.urlencode(q)
    j = json.loads(kugou_get(url).decode("utf-8"))
    return j.get("code"), j.get("data") or {}


def fetch_kugou_rooms(cid, top):
    rooms = []
    for page in range(1, 31):
        try:
            code, data = kugou_list_page(page, cid)
        except Exception as e:
            print(f"[warn] 酷狗列表第{page}页失败: {type(e).__name__} {e}")
            break
        if code != 0:
            break
        for it in (data.get("list") or []):
            d = it.get("data") or {}
            try:
                viewer = int(d.get("getViewerNum") or 0)
            except (TypeError, ValueError):
                viewer = 0
            rooms.append({
                "roomId": d.get("roomId"),
                "kugouId": d.get("kugouId") or d.get("userId"),
                "nickName": clean_name(d.get("nickName")),
                "viewer": viewer,
                "logo": d.get("imgPath") or "",
            })
        if not data.get("hasNextPage"):
            break
        time.sleep(0.3)
    # 去重：同一主播（kugouId/roomId）保留观看数最高的一条
    seen = {}
    for r in rooms:
        key = r["kugouId"] or r["roomId"]
        if key not in seen or r["viewer"] > seen[key]["viewer"]:
            seen[key] = r
    rooms = sorted(seen.values(), key=lambda x: x["viewer"], reverse=True)
    return rooms[:top]


def kugou_stream(room_id):
    q = {"std_rid": room_id, "std_plat": 7, "std_imei": KUGOU_DEVICE, "std_kid": 0,
         "streamType": "1-2-4-5-8", "ua": "fx-flash", "targetLiveTypes": "1-5-6",
         "version": 1000, "supportEncryptMode": 1, "appid": 1010,
         "_": int(time.time() * 1000)}
    url = KUGOU_STREAM_HOST + "?" + urllib.parse.urlencode(q)
    j = json.loads(kugou_get(url).decode("utf-8"))
    if j.get("code") != 0:
        return None, j.get("msg")
    for ln in (j.get("data") or {}).get("lines") or []:
        for prof in ln.get("streamProfiles") or []:
            flv = prof.get("httpsFlv") or prof.get("flv") or []
            if flv:
                return flv[0], "ok"
    return None, "无流"


def _kugou_work(r):
    try:
        url, note = kugou_stream(r["roomId"])
        if not url:
            return {**r, "url": "", "ok": None, "note": note}
        ok, pnote = probe_stream(url)
        return {**r, "url": url, "ok": ok, "note": pnote}
    except Exception as e:
        return {**r, "url": "", "ok": None, "note": f"异常 {type(e).__name__}"}


def build_kugou(cid, group_name, top, exclude_keys):
    rooms = fetch_kugou_rooms(cid, top)
    print(f"拉取{group_name}房间(候选): {len(rooms)}")
    # 跨组去重：同一主播已在前面分组收录的，本组不再重复列
    rooms = [r for r in rooms if str(r["kugouId"] or r["roomId"]) not in exclude_keys]
    results = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(_kugou_work, r) for r in rooms]
        for f in as_completed(futs):
            results.append(f.result())
    results.sort(key=lambda x: x["viewer"], reverse=True)
    groups = []
    collected = set()
    for r in results:
        key = str(r["kugouId"] or r["roomId"])
        if r["ok"] is True:
            groups.append({"name": r["nickName"], "url": r["url"], "logo": r["logo"]})
            collected.add(key)
        elif r["ok"] is False:
            print(f"[剔除] {group_name} {r['nickName']} {r['note']}")
        else:
            print(f"[存疑] {group_name} {r['nickName']} {r['note']}")
    print(f"{group_name}保留: {len(groups)}")
    return groups, collected


# ---------- 虎牙分区 ----------

def huya_fetch_rooms(gid, top):
    """抓虎牙分区页在线房，按人气降序取前 top；失败返回空列表。"""
    try:
        raw = http_get(f"https://www.huya.com/g/{gid}", timeout=15)
    except Exception as e:
        print(f"[warn] 虎牙分区 {gid} 列表失败: {type(e).__name__} {e}")
        return []
    html = raw.decode("utf-8", errors="replace")
    m = re.search(r"var\s+ALL_LIST_DATA\s*=\s*(\[.*?\]);", html, re.S)
    if not m:
        return []
    rooms = []
    for r in json.loads(m.group(1)):
        room = r.get("lProfileRoom") or 0
        if not room:
            continue
        try:
            viewers = int(r.get("lTotalCount") or 0)
        except (TypeError, ValueError):
            viewers = 0
        rooms.append({
            "room": int(room),
            "nick": clean_name(r.get("sNick")),
            "title": clean_name(r.get("sRoomName")),
            "viewers": viewers,
            "logo": r.get("sScreenshot") or "",
        })
    rooms.sort(key=lambda x: x["viewers"], reverse=True)
    return rooms[:top]


def build_huya():
    """返回 {分组名: 房间条目列表}；每分区人气 TOP N，拼代理地址。"""
    huya_map = {}
    for cat in HUYA_CATEGORIES:
        rooms = huya_fetch_rooms(cat["gid"], HUYA_TOP)
        if not rooms:
            continue
        group = f"虎牙·{cat['name']}"
        items = []
        for r in rooms:
            label = f"{r['nick']}｜{r['title']}（{fmt_viewers(r['viewers'])}）" if r["title"] else r["nick"]
            items.append({"name": label, "url": HUYA_PROXY.format(room=r["room"]), "logo": r["logo"]})
        huya_map[group] = items
        print(f"{group}保留: {len(items)}")
        time.sleep(0.3)
    return huya_map


def _strip_ts(text):
    return "\n".join(l for l in text.splitlines() if not l.startswith("# 生成时间"))


def write_files(groups, basketball, kugou_map, huya_map):
    # 合并静态体育台常驻基线 + 篮球（常驻 NBA TV 基线 + 本次在播场次）为「体育」分组
    static_sport = groups.pop("体育频道", [])
    groups["体育"] = ([dict(b) for b in SPORT_BASELINE] + static_sport
                      + [dict(b) for b in BASKETBALL_BASELINE] + basketball)
    groups.pop("篮球", None)
    # 撤下的央视官网 myalicdn.com 直链：从继承清单中剔除旧残留，不再注入
    for g in groups.values():
        g[:] = [c for c in g if "myalicdn.com" not in c["url"]]
    # 直播中国慢直播：常驻独立分组
    groups["慢直播"] = [dict(b) for b in ML_BASELINE]
    # 日韩电视台组常驻保留（公开探活通过的综合台）；清理旧版"日韩体育"分组
    groups.pop("日韩体育", None)
    groups["日韩电视台"] = [dict(b) for b in JP_KR_BASELINE]
    # 酷狗各分类：本次抓到的在线 TOP N；无候选时清空，旧快照不保留
    for g, items in kugou_map.items():
        groups[g] = items
    # 虎牙：清除旧的单一「虎牙」静态组，按分区重建各子分组
    groups.pop("虎牙", None)
    for g, items in huya_map.items():
        groups[g] = items

    logo_map = read_logo_map(os.path.join(OUT, "live.m3u"))
    for glist in groups.values():
        for c in glist:
            if c["url"] in logo_map and not c["logo"]:
                c["logo"] = logo_map[c["url"]]
            c.setdefault("referer", "")

    if not basketball:
        print("[warn] 本次未抓到在播篮球场次，体育分组仅保留静态台与 NBA TV 基线")

    lines = ["# TVBox 综合直播合集（内嵌中文分组，自动整合公开源）",
             f"# 生成时间：{datetime.datetime.now():%Y-%m-%d %H:%M}",
             "# 分组,#genre#"]
    for g in sorted(groups.keys(), key=gidx):
        lines += ["", f"{g},#genre#"]
        for c in groups[g]:
            lines.append(f"{c['name']},{c['url']}")
    txt_new = "\n".join(lines) + "\n"

    m3u = [f'#EXTM3U x-tvg-url="{EPG}"']
    for g in sorted(groups.keys(), key=gidx):
        for c in groups[g]:
            ref = c.get("referer", "")
            ref_attr = f' http-referrer="{ref}"' if ref else ""
            m3u.append(f'#EXTINF:-1 tvg-logo="{c["logo"] or ""}" group-title="{g}"{ref_attr} ,{c["name"]}')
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
    kugou_stat = "，".join(f"{g}: {len(groups.get(g, []))}" for g in kugou_map)
    huya_stat = "，".join(f"{g}: {len(v)}" for g, v in huya_map.items())
    print(f"刷新完成，总条目: {total}，体育分组: {len(groups.get('体育', []))}，{kugou_stat}；虎牙: {huya_stat}")


def main():
    groups = read_txt(os.path.join(OUT, "live.txt"))
    basketball = build_basketball()
    kugou_map = {}
    exclude_keys = set()
    for cat in KUGOU_CATEGORIES:
        items, collected = build_kugou(cat["cid"], cat["group"], cat["top"], exclude_keys)
        kugou_map[cat["group"]] = items
        exclude_keys |= collected
    huya_map = build_huya()
    write_files(groups, basketball, kugou_map, huya_map)


if __name__ == "__main__":
    main()
