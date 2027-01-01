#!/usr/bin/env python3
"""本地探测候选流的显示宽高比(DAR)，把结果写入 config/aspect.json。

为什么在本地跑：GitHub Actions Runner 在境外，探测国内(尤其广东联通单播)流会失真；
本脚本在家庭网络/国内网络的机器上运行，需要 ffprobe（ffmpeg）。CI 构建时只读已提交的
config/aspect.json，让产物在没有本地探测的情况下仍能保持"16:9 优先、4:3 剔除"的顺序。

用法:
    python scripts/probe_aspect.py                      # 探测 tv/iptv_final.m3u 的全部候选 URL
    python scripts/probe_aspect.py --in tv/iptv_final.m3u --workers 8 --timeout 12

键(aspect_key):
    联通单播 URL 含 `/224/<资源ID>/` → `rid:<资源ID>`（鉴权 token 变了也能命中）
    其余 URL → 完整 URL
值: {"kind": "169|43|other|fail", "dar": "16:9", "sar": "1:1", "w": 1920, "h": 1080, "t": "YYYY-MM-DD"}
    fail = ffprobe 没拿到视频流（超时/防盗链/token 过期/分段拿不到）；assemble.py 不会因此删 URL，
           只把它当"宽高比未知"排在 16:9 之后、4:3 之前。
"""
import argparse
import concurrent.futures
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DEFAULT = os.path.join(ROOT, "config", "aspect.json")
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"


def aspect_key(url):
    m = re.search(r"/224/(\d+)/", url)
    return f"rid:{m.group(1)}" if m else url


def parse_urls(path):
    urls = []
    seen = set()
    for raw in open(path, encoding="utf-8", errors="ignore"):
        l = raw.strip()
        if l.startswith("http") and l not in seen:
            seen.add(l)
            urls.append(l)
    return urls


def _ratio(s):
    try:
        a, b = s.replace(" ", "").split(":")
        return float(a) / float(b)
    except Exception:
        return None


def classify(dar, sar, w, h):
    """返回 kind: 169 / 43 / other。"""
    r = _ratio(dar) if dar and ":" in dar else None
    if r is None:
        sr = _ratio(sar) if sar and ":" in sar else None
        if sr is None:
            sr = 1.0
        r = sr * (w / h) if h else None
    if not r:
        return "other"
    if abs(r - 16 / 9) <= 0.12:
        return "169"
    if abs(r - 4 / 3) <= 0.10:
        return "43"
    return "other"


def probe(url, timeout):
    cmd = [
        "ffprobe", "-v", "error",
        "-rw_timeout", str(int(timeout * 1_000_000)),
        "-select_streams", "v:0",
        "-show_entries", "stream=codec_name,width,height,sample_aspect_ratio,display_aspect_ratio",
        "-of", "default=nw=1",
        "-headers", f"User-Agent: {UA}\r\n",
        url,
    ]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 4)
    except Exception:
        return {"kind": "fail"}
    f = {}
    for line in (r.stdout or "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            f[k.strip()] = v.strip()
    if not f.get("codec_name"):
        return {"kind": "fail"}
    try:
        w = int(f.get("width") or 0)
        h = int(f.get("height") or 0)
    except ValueError:
        w = h = 0
    if not w or not h:
        return {"kind": "fail"}
    dar = f.get("display_aspect_ratio") or ""
    sar = f.get("sample_aspect_ratio") or ""
    kind = classify(dar, sar, w, h)
    return {
        "kind": kind,
        "dar": dar if (dar and dar != "N/A") else "",
        "sar": sar if (sar and sar != "N/A") else "",
        "w": w, "h": h,
        "t": time.strftime("%Y-%m-%d"),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--in", dest="infile", default=os.path.join(ROOT, "tv", "iptv_final.m3u"))
    ap.add_argument("--out", dest="outfile", default=OUT_DEFAULT)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--timeout", type=float, default=12)
    args = ap.parse_args()

    if not os.path.exists(args.infile):
        sys.exit(f"not found: {args.infile}")
    urls = parse_urls(args.infile)
    # 同一 key 只测一次
    todo = {}
    for u in urls:
        todo.setdefault(aspect_key(u), u)
    print(f"probe {len(todo)} unique keys from {len(urls)} urls (workers={args.workers}, timeout={args.timeout}s)", flush=True)

    out = {}
    if os.path.exists(args.outfile):
        try:
            out = json.load(open(args.outfile, encoding="utf-8"))
        except Exception:
            out = {}

    done = 0
    t0 = time.time()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(probe, u, args.timeout): k for k, u in todo.items()}
        for fut in concurrent.futures.as_completed(futs):
            k = futs[fut]
            try:
                out[k] = fut.result()
            except Exception:
                out[k] = {"kind": "fail"}
            done += 1
            if done % 25 == 0 or done == len(futs):
                kinds = {}
                for v in out.values():
                    kinds[v.get("kind", "?")] = kinds.get(v.get("kind", "?"), 0) + 1
                print(f"  {done}/{len(futs)}  {int(time.time() - t0)}s  {kinds}", flush=True)

    os.makedirs(os.path.dirname(args.outfile), exist_ok=True)
    with open(args.outfile, "w", encoding="utf-8") as f:
        json.dump(dict(sorted(out.items())), f, ensure_ascii=False, indent=0)
    # 本次测得的快照
    cur = {k: out.get(k, {}) for k in todo}
    kinds = {}
    for v in cur.values():
        kinds[v.get("kind", "?")] = kinds.get(v.get("kind", "?"), 0) + 1
    print(f"wrote {args.outfile} ({len(out)} keys total); this run: {kinds}")


if __name__ == "__main__":
    main()
