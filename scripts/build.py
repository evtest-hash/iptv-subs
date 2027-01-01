#!/usr/bin/env python3
"""组装 tv/iptv.m3u：广东联通单播为主，全国源垫底；16:9 优先，剔除 4:3。

用法:
    python scripts/build.py             # 拉取上游 → 写 tv/iptv.m3u（GitHub Actions 用这个）
    python scripts/build.py --offline   # 不联网，用 cache/sources/ 里已下载的上游重建（本地调试）

配置:
    config/sources.json  上游源列表（顺序 = 线路优先级）+ max_urls_per_channel
    config/aspect.json   本地探测快照（键: 联通资源 ID "rid:xxx" 或完整 URL）:
                         tv   = good/bad  电视所在网络里实测 HTTP 可通 / 不通
                         kind = 169 16:9 / other 其他比例 / 43 4:3 / fail 取不到视频流
规则:
    - 只收录 tv=good 且非 4:3 的线路；其余（未探测、取不到流、4:3）不进成品；
    - 没有任何可用线路的频道整个删掉；
    - 每台最多 max_urls_per_channel 条；排序: 16:9 → 其他；
      同档内 gz-iptv 标注 1080P 的资源 ID 优先，再按源优先级。
CI（境外 Runner）无法探测国内流，只读取已提交的 config/aspect.json；
本地用 `python scripts/probe_aspect.py --in tv/iptv.m3u` 刷新 kind（宽高比/存活），tv 标记为电视侧 HTTP 实测结果。
"""
import argparse
import html
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(ROOT, "cache", "sources")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

# 输出分类顺序（固定）
CATS = ["央视", "卫视", "地方", "电影", "4K", "纪录", "港澳台", "少儿", "体育", "音乐", "特色"]
PROVINCES = set(
    "北京 天津 河北 山西 内蒙古 辽宁 吉林 黑龙江 上海 江苏 浙江 安徽 福建 江西 山东 河南 "
    "湖北 湖南 广东 广西 海南 重庆 四川 贵州 云南 西藏 陕西 甘肃 青海 宁夏 新疆".split()
)
HMT = {"香港", "澳门", "台湾"}

SHAO_MAP = {"卫视": "卫视", "央视": "央视", "广东": "地方", "地方": "地方", "4K超高清": "4K",
            "少儿": "少儿", "教育": "特色", "其它": "特色", "专业": "特色"}
GZ_MAP = {"卫视": "卫视", "央视": "央视", "4K超清": "4K", "广东本地": "地方", "广东地方": "地方",
          "付费频道": "特色", "IPTV专区": "特色"}
VB_MAP = {"央视频道": "央视", "卫视频道": "卫视", "地方频道": "地方", "电影频道": "电影",
          "纪录频道": "纪录", "春晚频道": "特色", "儿童频道": "少儿", "数字频道": "特色",
          "音乐频道": "音乐", "解说频道": "特色"}


def fetch(name, url, offline):
    """下载上游到 cache/sources/<name>.m3u；失败返回 False。--offline 时用已缓存文件。"""
    os.makedirs(CACHE, exist_ok=True)
    dest = os.path.join(CACHE, name + ".m3u")
    if offline:
        return os.path.exists(dest) and os.path.getsize(dest) > 100
    for attempt in range(3):
        r = subprocess.run(
            ["curl", "-sSL", "--max-time", "45", "-A", UA, "-o", dest, url],
            capture_output=True,
        )
        if r.returncode == 0 and os.path.getsize(dest) > 100:
            return True
        time.sleep(2)
    return False


def clean_url(u):
    u = u.strip().rstrip('"')
    for _ in range(3):
        nxt = html.unescape(u)
        if nxt == u:
            break
        u = nxt
    return u


def parse_m3u(path):
    """解析 m3u：每项 {title, group, id, logo, urls}；一个 EXTINF 下的多条 URL 都收。"""
    entries = []
    cur = None
    for raw in open(path, encoding="utf-8", errors="ignore"):
        l = raw.strip()
        if l.startswith("#EXTINF"):
            attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', l))
            title = (l.rsplit(",", 1)[-1].strip() if "," in l else "") or attrs.get("tvg-name", "")
            cur = {"title": title, "group": attrs.get("group-title", "").strip(),
                   "id": attrs.get("tvg-id", ""), "logo": attrs.get("tvg-logo", ""), "urls": []}
            entries.append(cur)
        elif l.startswith("#"):
            continue
        elif l.startswith("http") and cur is not None:
            cur["urls"].append(clean_url(l))
    return entries


def clean_title(t):
    """去画质/备用后缀：'CCTV-1 综合 1080P'→'CCTV-1 综合'，'翡翠台 備用2 1080P'→'翡翠台'。"""
    s = (t or "").strip()
    s = re.sub(r"\s+(1080P|1080p|720P|720p|576P|4K|超高清|高清)\s*$", "", s)
    s = re.sub(r"\s*備用\s*\d+.*$", "", s)
    s = re.sub(r"\s*备用\s*\d+.*$", "", s)
    s = re.sub(r"\s*[（(](標清|标清)[)）]\s*$", "", s)
    return s.strip()


def norm(name):
    """台名归一化，用于跨源/跨分类去重：CCTV-1 / CCTV1 / CCTV1综合 → CCTV1。"""
    s = clean_title(name)
    s = re.sub(r"[\s\u3000]+", "", s)
    s = re.sub(r"[「」『』“”\"]", "", s).replace("＋", "+")
    s = re.sub(r"^CCTV[-_ ]?", "CCTV", s, flags=re.I)
    m = re.match(r"^(CCTV\d+\+?)(.*)$", s, flags=re.I)
    if m:
        return m.group(1).upper()
    return re.sub(r"(高清|超清|蓝光|标清|高码|HD|FHD|SD)$", "", s, flags=re.I)


def aspect_key(u):
    m = re.search(r"/224/(\d+)/", u)
    return f"rid:{m.group(1)}" if m else u


def rid(u):
    m = re.search(r"/224/(\d+)/", u)
    return m.group(1) if m else None


def category(kind, group, title, force=None):
    """按源的 kind + 分组/台名映射到统一分类。"""
    if kind == "shao":
        return SHAO_MAP.get(group)
    if kind == "gz":
        if group.startswith("港澳台"):
            return "港澳台"
        return GZ_MAP.get(group)
    if kind == "allvinhsw":
        if group == "央视频道":
            return "央视"
        if group == "卫视频道":
            return "卫视"
        if group in HMT:
            return "港澳台"
        if group in PROVINCES:
            return "地方"
        if group == "其他频道/卫视4K":
            return "4K"
        if group == "其他频道/咪咕体育":
            return "体育"
        return "特色" if group.startswith("其他频道/") else None
    if kind == "o5fei":
        return force
    if kind == "vbskycn":
        return VB_MAP.get(group)
    return None


def refine_special(title, cat):
    """「付费/其它/教育」这类归到 特色 的台，按台名再分到 电影/体育/音乐/纪录/少儿。"""
    if cat != "特色":
        return cat
    if any(k in title for k in ("剧场", "电影")):
        return "电影"
    if any(k in title for k in ("足球", "体育", "网球", "高尔夫")):
        return "体育"
    if "音乐" in title:
        return "音乐"
    if any(k in title for k in ("纪实", "纪录", "地理", "探索", "老故事")):
        return "纪录"
    if any(k in title for k in ("卡通", "动漫", "动画", "少儿")):
        return "少儿"
    return cat


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--offline", action="store_true", help="不联网，用 cache/sources/ 已下载的上游")
    ap.add_argument("--config", default=os.path.join(ROOT, "config", "sources.json"))
    ap.add_argument("--aspect", default=os.path.join(ROOT, "config", "aspect.json"))
    ap.add_argument("--out", default=os.path.join(ROOT, "tv", "iptv.m3u"))
    args = ap.parse_args()

    cfg = json.load(open(args.config, encoding="utf-8"))
    max_urls = int(cfg.get("max_urls_per_channel", 4))
    aspect = {}
    if os.path.exists(args.aspect):
        aspect = json.load(open(args.aspect, encoding="utf-8"))

    def aspect_rank(u):
        """tv=good 且非 4:3 的线路才可用：返回 0(16:9) / 1(其他) / None(不可用)。"""
        a = aspect.get(aspect_key(u))
        if not a or a.get("tv") != "good" or a.get("kind") == "43":
            return None
        return 0 if a.get("kind") == "169" else 1

    # 1) 下载上游
    files = {}
    for src in cfg["sources"]:
        name = src["name"]
        ok = fetch(name, src["url"], args.offline)
        if not ok and src.get("url_fallback"):
            ok = fetch(name, src["url_fallback"], args.offline)
        if ok:
            files[name] = os.path.join(CACHE, name + ".m3u")
            print(f"  [ok] {name}")
        else:
            print(f"  [warn] {name} 下载失败，跳过", file=sys.stderr)
    if not files:
        sys.exit("没有可用上游，中止")

    # 2) 解析 / 分类 / 去重 / 收集候选线路
    pref_rid = set()          # gz-iptv 标注 1080P/4K 的资源 ID（未知宽高比时的次级高清提示）
    for src in cfg["sources"]:
        if src["kind"] != "gz" or src["name"] not in files:
            continue
        for e in parse_m3u(files[src["name"]]):
            if "1080P" in e["title"] or "4K" in e["title"]:
                for u in e["urls"]:
                    r = rid(u)
                    if r:
                        pref_rid.add(r)

    channels = {}   # (cat, norm) -> {title, id, logo, urls:[(src_idx, seq, url)]}
    order = []
    seq = 0
    for si, src in enumerate(cfg["sources"]):
        name = src["name"]
        if name not in files:
            continue
        for e in parse_m3u(files[name]):
            title = clean_title(e["title"])
            if not title or re.match(r"^\d{4}-\d{2}-\d{2}|更新时间", title):
                continue
            cat = category(src["kind"], e["group"], title, src.get("force_category"))
            if not cat:
                continue
            cat = refine_special(title, cat)
            key = (cat, norm(title))
            c = channels.get(key)
            if c is None:
                c = {"title": title, "id": e["id"], "logo": e["logo"], "urls": []}
                channels[key] = c
                order.append(key)
            else:
                if not c["id"] and e["id"]:
                    c["id"] = e["id"]
                if not c["logo"] and e["logo"]:
                    c["logo"] = e["logo"]
            seen = {u for _, _, u in c["urls"]}
            for u in e["urls"]:
                seq += 1
                if not re.match(r"^https?://", u):
                    continue
                if "zj.chinamobile.com" in u:   # 浙江移动 CDN，广东联通必超时
                    continue
                if u in seen:
                    continue
                seen.add(u)
                c["urls"].append((si, seq, u))

    # 3) 跨分类去重：同名台只留分类顺序靠前的那组（4K 组保留独立入口）
    seen_norm = set()
    dropped_dup = set()
    for key in sorted(order, key=lambda k: CATS.index(k[0]) if k[0] in CATS else 99):
        if key[1] in seen_norm and key[0] != "4K":
            dropped_dup.add(key)
            continue
        seen_norm.add(key[1])

    # 4) 只留实测可通且非 4:3 的线路 + 排序 + 截断，输出
    lines = ["#EXTM3U"]
    stats = {c: 0 for c in CATS}
    stat_urls = stat_43_url = stat_dropped_ch = 0
    for cat in CATS:
        for key in order:
            if key[0] != cat or key in dropped_dup:
                continue
            c = channels[key]
            cands = c["urls"]
            if not cands:
                continue
            usable = []
            for si, sq, u in cands:
                r = aspect_rank(u)
                if r is None:
                    continue
                usable.append((r, 0 if rid(u) in pref_rid else 1, si, sq, u))
            if not usable:
                stat_dropped_ch += 1
                continue
            usable.sort()
            picked = [r[4] for r in usable[:max_urls]]
            stats[cat] += 1
            stat_urls += len(picked)
            attrs = ""
            if c["id"]:
                attrs += f' tvg-id="{c["id"]}"'
            attrs += f' tvg-name="{c["title"]}"'
            if c["logo"]:
                attrs += f' tvg-logo="{c["logo"]}"'
            attrs += f' group-title="{cat}",{c["title"]}'
            lines.append("#EXTINF:-1" + attrs)
            lines.extend(picked)

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    total_ch = sum(stats.values())
    print(f"wrote {os.path.relpath(args.out, ROOT)}: {total_ch} channels, {stat_urls} urls "
          f"(dropped channels without verified urls={stat_dropped_ch})")
    for c in CATS:
        print(f"  {c}: {stats[c]}")


if __name__ == "__main__":
    main()
