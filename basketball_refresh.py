# -*- coding: utf-8 -*-
"""直播清单定时刷新脚本。

分组：
- 篮球：说球帝系体育站 /prod-api/match/list/new，type=2 篮球，cid=1 NBA。
  接口参数补全 cid / ishot / zhuboType 等，兼容 gzip；在播判据兼容数字状态码与
  中文文案，排除图文动画流；篮球组 = 常驻 NBA TV 基线 + 本次在播场次，无在播只留基线。
- 酷狗颜值/舞蹈：繁星各分类在线房按实时观看人数降序取 TOP 200；列表/流地址接口匿名
  可用，流为短时签名 FLV，每次刷新重新取最新签名流，下播/无流房间自然剔除，跨组同一主播不重复。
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
ORDER = ["央视频道", "湖南频道", "慢直播", "卫视频道", "地方频道", "电影频道",
         "虎牙", "斗鱼", "酷狗颜值", "酷狗舞蹈", "少儿频道", "体育频道", "日韩电视台", "篮球", "其他频道"]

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

# 常驻央视官网直链：tv.cctv.com 公开 CDN 镜像，分片探活通过；并入央视频道最前，同台名多线路
# logo 沿用既有台标；url 为静态直链，无 Referer
CCTV_OFFICIAL_BASELINE = [
    {"name": "CCTV1", "url": "https://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv1_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV1.png"},
    {"name": "CCTV2", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv2_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV2.png"},
    {"name": "CCTV3", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv3_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV3.png"},
    {"name": "CCTV4", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv4_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV4.png"},
    {"name": "CCTV5", "url": "https://ldcctvwbcdali.v.myalicdn.com/ldcctvwbcd/cdrmldcctv5_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV5.png"},
    {"name": "CCTV5+", "url": "https://ldcctvwbcdali.v.myalicdn.com/ldcctvwbcd/cdrmldcctv5plus_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV5.png"},
    {"name": "CCTV6", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv6_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV6.png"},
    {"name": "CCTV7", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv7_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV7.png"},
    {"name": "CCTV8", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv8_1/index.m3u8", "logo": "https://gcore.jsdelivr.net/gh/yuanzl77/TVlogo@master/png/CCTV8.png"},
    {"name": "CCTV9", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv9_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV9.png"},
    {"name": "CCTV10", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv10_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV10.png"},
    {"name": "CCTV11", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv11_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV11.png"},
    {"name": "CCTV12", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv12_1/index.m3u8", "logo": "https://tb.zbds.top/logo/CCTV12.png"},
    {"name": "CCTV13", "url": "https://ldncctvwbcdali.v.myalicdn.com/ldncctvwbcd/cdrmldcctv13_1/index.m3u8", "logo": "https://tb.zbds.top/logo/CCTV13.png"},
    {"name": "CCTV14", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv14_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV14.png"},
    {"name": "CCTV15", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv15_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV15.png"},
    {"name": "CCTV16", "url": "https://ldcctvwbcdali.v.myalicdn.com/ldcctvwbcd/cdrmldcctv16_1/index.m3u8", "logo": "https://gitee.com/mytv-android/myTVlogo/raw/main/img/CCTV16.png"},
    {"name": "CCTV17", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctv17_1/index.m3u8", "logo": "https://www.xn--rgv465a.top/tvlogo/CCTV-17.png"},
    {"name": "CCTV4欧洲", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctveurope_1/index.m3u8", "logo": ""},
    {"name": "CCTV4美洲", "url": "https://ldocctvwbcdali.v.myalicdn.com/ldocctvwbcd/cdrmldcctvamerica_1/index.m3u8", "logo": ""},
]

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


def clean_name(n):
    n = (n or "").strip().replace(",", "，")
    return re.sub(r"\s+", " ", n)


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


def _strip_ts(text):
    return "\n".join(l for l in text.splitlines() if not l.startswith("# 生成时间"))


def write_files(groups, basketball, kugou_map):
    # 篮球组 = 常驻基线 + 本次在播场次；无在播时只留基线，旧完场快照不保留
    groups["篮球"] = [dict(b) for b in BASKETBALL_BASELINE] + basketball
    # 央视官网直链常驻，排在央视频道最前；同台名多线路，URL 去重
    existing_cctv = groups.get("央视频道", [])
    existed_cctv = {c["url"] for c in existing_cctv}
    official = [dict(b) for b in CCTV_OFFICIAL_BASELINE if b["url"] not in existed_cctv]
    groups["央视频道"] = official + existing_cctv
    # 直播中国慢直播：常驻独立分组
    groups["慢直播"] = [dict(b) for b in ML_BASELINE]
    # 日韩电视台组常驻保留（公开探活通过的综合台）；清理旧版"日韩体育"分组
    groups.pop("日韩体育", None)
    groups["日韩电视台"] = [dict(b) for b in JP_KR_BASELINE]
    # 酷狗各分类：本次抓到的在线 TOP N；无候选时清空，旧快照不保留
    for g, items in kugou_map.items():
        groups[g] = items

    logo_map = read_logo_map(os.path.join(OUT, "live.m3u"))
    for glist in groups.values():
        for c in glist:
            if c["url"] in logo_map and not c["logo"]:
                c["logo"] = logo_map[c["url"]]
            c.setdefault("referer", "")

    if not basketball:
        print("[warn] 本次未抓到在播篮球场次，仅保留 NBA TV 基线")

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
    print(f"刷新完成，总条目: {total}，篮球分组: {len(groups.get('篮球', []))}，{kugou_stat}")


def main():
    groups = read_txt(os.path.join(OUT, "live.txt"))
    basketball = build_basketball()
    kugou_map = {}
    exclude_keys = set()
    for cat in KUGOU_CATEGORIES:
        items, collected = build_kugou(cat["cid"], cat["group"], cat["top"], exclude_keys)
        kugou_map[cat["group"]] = items
        exclude_keys |= collected
    write_files(groups, basketball, kugou_map)


if __name__ == "__main__":
    main()
