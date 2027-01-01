# iptv-subs

面向**广东联通**家庭网络的 IPTV 订阅：由 GitHub Actions 每 6 小时从上游重建并提交。

## 订阅地址

```
https://raw.githubusercontent.com/evtest-hash/iptv-subs/main/tv/iptv.m3u
```

（播放器：mytv-android / LiteTV 等，订阅链接填上面这个即可）

## 上游源（`config/sources.json`，顺序 = 线路优先级）

| 优先级 | 源 | 作用 |
|---|---|---|
| 1 | ShaoWentao `gd-unicom-simple.m3u` | 广东联通单播简化版，每台一条最优线（主源） |
| 2 | ShaoWentao `gd-unicom.m3u` | 广东联通单播主源，补备用线 |
| 3 | Patrick-cpx `gz-iptv` `gz.m3u` | 广州联通实测清单：补港澳台 / 广东本地 / 4K，兼做备用线 |
| 4 | allvinhsw `verified/全量.m3u` | 全国源，垫底 |
| 5–12 | o5fei 8 个分类文件（央视/卫视/地方/港澳台/电影/体育/音乐/少儿） | 垫底（不含浙江移动 CDN 线路） |
| 13 | vbskycn `iptv4.m3u` | 垫底 |

## 组装规则（`scripts/build.py`）

- 分类固定顺序：央视 → 卫视 → 地方 → 电影 → 4K → 纪录 → 港澳台 → 少儿 → 体育 → 音乐 → 特色
- 台名清洗/归一（`CCTV-1 综合 1080P` → `CCTV1`），跨源合并同名台，跨分类去重（4K 组保留独立入口）
- 每台最多 4 条线路；排序：**实测 16:9 → 其他**
- **只收录 `config/aspect.json` 里 `tv=good` 且非 4:3 的线路**（电视所在网络实测 HTTP 可通、ffprobe 实测不是 4:3）；
  未探测 / 取不到流 / 4:3 的线路不进成品；没有任何可用线路的频道整台删掉
- 剔除浙江移动 CDN（`*.zj.chinamobile.com`，广东联通必超时）

## 文件

| 文件 | 说明 |
|---|---|
| `config/sources.json` | 上游源列表（顺序=优先级）+ `max_urls_per_channel` |
| `config/aspect.json` | 线路探测快照（键为联通资源 ID `rid:xxx` 或完整 URL）：`tv` = `good`/`bad`（电视所在网络 HTTP 实测）；`kind` = `169` 16:9 / `other` / `43` 4:3 / `fail` 取不到视频流 |
| `scripts/build.py` | 组装脚本（CI 调用） |
| `scripts/probe_aspect.py` | **本地**探测脚本（需要 ffprobe）：刷新 `config/aspect.json` |
| `tv/iptv.m3u` | 唯一产物 |

## 本地

```bash
# 组装（联网拉上游）
python3 scripts/build.py
# 离线用缓存重建
python3 scripts/build.py --offline
# 刷新线路宽高比/存活（本机跑，需 ffprobe）：更新 aspect.json 的 kind 字段
python3 scripts/probe_aspect.py --in tv/iptv.m3u
```

## 说明

- GitHub Actions（`.github/workflows/update.yml`）每 6 小时运行 `scripts/build.py`，`tv/iptv.m3u` 有变化才提交；境外 Runner 不做网络探测，可用性/4:3 规则全部来自仓库里的 `config/aspect.json`。上游新增的线路/频道在 `aspect.json` 里没有 `tv=good` 记录前不会进入成品。
- 广东联通单播的 `accountinfo` 令牌会过期（数天~数周），失效时靠上游更新 + 本仓库自动重建恢复；若上游长时间没更新，在本地跑一次 `probe_aspect.py` 刷新数据也可。
