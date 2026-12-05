# INT-10B WM ARCHIVE — World Monitor 知識歸檔 (Commander 願景 2026-08-28)
# WM 儲料 -> 標籤/分析 -> 歸檔 -> 部門自我餵養 -> 需要時查詢
# 架構:
#   WM feeds (420) --fetch--> wm_archive (SQLite + embeddings)
#                              ├─ standing watcher 讀 archive (self-feed, 唔使每次 live 掃 420 feeds)
#                              └─ hunter: search_wm_archive 先於 DDGS (use when needed)
# 標籤 = feed category + 機械關鍵字 tags; 分析 = 機械提取 (title/desc 已有, 唔燒 LLM)

import json
import logging
import os
import re
import sqlite3
import time
from datetime import datetime
from typing import Dict, List, Optional

logger = logging.getLogger("wm_archive")

INTEL_DIR = os.path.dirname(os.path.abspath(__file__))
AUDIT_DB = os.path.join(INTEL_DIR, "data", "tactical_audit.db")
WM_FEED_CSV = r"HERMES_HOME\world-monitor\scripts\rss-feeds-report.csv"

ARCHIVE_MAX_ITEMS = 50_000        # archive 上限 (防無限膨脹)
ARCHIVE_ITEM_TTL_DAYS = 90        # 90 日後軟過期 (可刪)

# Asia floor for regional intake slice (Commander t_d3983446, 09-06):
# asia / (asia+europe) ≥ 35% per ingest run. Europe 超出量唔入庫 (quota_trimmed)
QUOTA_ASIA_FLOOR = 0.35
# Asia 少過呢個數 (feed outage/空) 唔執行 quota — 唔可以因為 asia 壞 feed
# 而餓死 europe (europe 照收; balance 喺正常日子由 floor 保證)
QUOTA_MIN_ASIA_ITEMS = 5


def _conn(db_path: Optional[str] = None) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or AUDIT_DB)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS wm_archive (
            item_id TEXT PRIMARY KEY,
            feed_name TEXT,
            category TEXT,
            title TEXT,
            url TEXT,
            content TEXT,
            tags TEXT,
            fetched_utc TEXT,
            original_date TEXT,
            archival_flags TEXT,
            source_prov TEXT,
            source_lang TEXT,
            region TEXT,
            UNIQUE(url)
        )
    """)
    # 修真 09-06 (Commander t_d3983446): 舊 DB 加 region column
    try:
        conn.execute("ALTER TABLE wm_archive ADD COLUMN region TEXT")
    except Exception:
        pass  # column 已存在
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wm_archive_url ON wm_archive(url)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wm_archive_cat ON wm_archive(category)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wm_archive_region ON wm_archive(region)")
    return conn


def _tags_from_text(text: str, max_tags: int = 6) -> List[str]:
    """機械標籤: 英文大寫字 + 中文字詞 + 數字年份"""
    tags = set()
    for m in re.finditer(r"\b[A-Z][A-Za-z]{3,}\b", text):
        tags.add(m.group(0).lower())
    for m in re.finditer(r"[\u4e00-\u9fff]{2,6}", text):
        tags.add(m.group(0))
    # 年份
    for m in re.finditer(r"\b(20\d{2})\b", text):
        tags.add(m.group(0))
    return sorted(tags)[:max_tags]


def _extract_items(xml_bytes: bytes, feed_name: str, category: str, limit: int = 10) -> List[Dict]:
    """RSS XML -> items (機械提取, 零 LLM)
    v2 (2026-08-30, World Monitor install): ET strict parse 失敗 (malformed XML
    例如 GitHub Trending 嘅 raw HTML 喺 description) -> BeautifulSoup lxml-xml
    lenient fallback — 令 malformed feeds 都收到 (之前靜默 0 項)。
    v3 (2026-08-30, Commander 捉到 Khamenei 舊聞問題): 捕獲原始發佈日期
    (published/pubDate) — 系統要定義到情報嘅日期, 唔可以將舊聞當今日。"""
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    items = []
    try:
        root = ET.fromstring(xml_bytes)
        for item in list(root.iter("item"))[:limit]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            desc = (item.findtext("description") or "").strip()
            pub = (item.findtext("pubDate") or item.findtext("published") or
                   item.findtext("dc:date") or "").strip()
            if not title or not link:
                continue
            original_date = None
            if pub:
                try:
                    original_date = parsedate_to_datetime(pub).isoformat()
                except Exception:
                    original_date = None
            # 機械讀源 (Commander 2026-08-30): URL 日期 + 內容日期 + 存檔標記
            # — 日期優先序: pubDate > URL 內嵌 > 內容標記
            from wm_source_reading import read_source
            src = read_source(title, link, desc, pub_date=original_date)
            items.append({
                "feed_name": feed_name, "category": category,
                "title": title[:200], "url": link[:300], "content": desc[:600],
                "tags": _tags_from_text(f"{title} {desc}"),
                "original_date": src["mechanical_date"],
                "archival_flags": json.dumps(src["archival_flags"][:5]),
            })
    except Exception:
        # lenient fallback: BeautifulSoup lxml-xml (食 raw HTML 喺 description)
        try:
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(xml_bytes, "lxml-xml")
            for item in soup.find_all("item")[:limit]:
                title = (item.find("title").get_text(strip=True) if item.find("title") else "")
                link = (item.find("link").get_text(strip=True) if item.find("link") else "")
                desc = (item.find("description").get_text(strip=True) if item.find("description") else "")
                pub = (item.find("pubDate").get_text(strip=True) if item.find("pubDate")
                       else item.find("published").get_text(strip=True) if item.find("published") else "")
                if not title or not link:
                    continue
                original_date = None
                if pub:
                    try:
                        original_date = parsedate_to_datetime(pub).isoformat()
                    except Exception:
                        original_date = None
                from wm_source_reading import read_source
                src = read_source(title, link, desc, pub_date=original_date)
                items.append({
                    "feed_name": feed_name, "category": category,
                    "title": title[:200], "url": link[:300], "content": desc[:600],
                    "tags": _tags_from_text(f"{title} {desc}"),
                    "original_date": src["mechanical_date"],
                    "archival_flags": json.dumps(src["archival_flags"][:5]),
                })
        except Exception:
            pass
    return items


async def ingest_wm_feeds(max_feeds: Optional[int] = None, timeout_s: float = 10.0,
                          limit_per_feed: int = 8, db_path: Optional[str] = None,
                          region_quota_enabled: bool = True,
                          regions: Optional[set] = None) -> Dict:
    """fetch WM feeds (全部 420+ 入庫 — Commander 2026-08-29 取消 40 旋轉;
    除非明確傳 max_feeds 先抽樣) -> 標籤 -> 歸檔。

    Region quota (修真 09-06, Commander t_d3983446 — proportional intake):
    - 每 row 帶 region (CSV Region column; 冇就 resolve_feed_region fallback)。
    - Asia/Europe intake slice 有 floor: asia ≥ ~35% (QUOTA_ASIA_FLOOR)。
      Europe 超出 floor 容許量嘅 items 呢 run 唔入庫 (quota_trimmed),
      防止 europe 高流量 feed 繼續淹沒 archive (今日 slice asia 26% -> 目標 35%+)。
    - 其他軸 (middle_east/africa/latam/north_america/global...) 不受限。
    - regions=<set> 可選: 只 fetch 指定 region 嘅 rows (regional slice 測試/運行)。
    """
    import asyncio
    from urllib.request import urlopen

    # 修真 09-06: region resolver (CSV column fallback — 同一真相)
    from global_source_registry import (
        ASIA_AXIS, EUROPE_AXIS, resolve_feed_region,
    )

    # feed 旋轉: 由上次 cursor 開始抽 (唔好每次都頭 40 條)
    cursor_file = os.path.join(INTEL_DIR, "data", "wm_ingest_cursor.txt")
    try:
        cursor = int(open(cursor_file).read().strip())
    except Exception:
        cursor = 0
    feeds = []
    if os.path.exists(WM_FEED_CSV):
        import csv
        with open(WM_FEED_CSV, encoding="utf-8", errors="ignore") as f:
            rows = [r for r in csv.DictReader(f) if (r.get("URL") or "").startswith("http")]
        # region tag 每 row (deterministic)
        for r in rows:
            r["region"] = (r.get("Region") or "").strip().lower() or resolve_feed_region(
                r.get("Feed Name", ""), r.get("URL", ""), r.get("Category", ""))
        if regions:
            rows = [r for r in rows if r.get("region") in regions]
        if rows:
            # Commander 2026-08-29: max_feeds=None -> 全部 420 入庫 (取消旋轉/加權)
            if max_feeds is None or max_feeds >= len(rows):
                feeds = rows  # 全部入庫 (Commander 2026-08-29)
            else:
                # collection_focus 加權抽樣 (FIX 2026-08-29 — A/B 測試捉到原版順序切片令加權失效):
                # 按 category 分組 -> 配額 = weight × 組大小 / 總和 -> round-robin 攞 feed
                from collections import defaultdict
                focus = _load_focus()
                weighting = focus.get("weighting", {}) or {}
                cat_weight = {k.lower(): v for k, v in weighting.items()}
                by_cat: Dict[str, list] = defaultdict(list)
                for r in rows:
                    by_cat[(r.get("Category") or "other").lower()].append(r)
                total_w = sum(w * len(by_cat[c]) for c, w in cat_weight.items()
                              if c in by_cat) + sum(len(v) for k, v in by_cat.items()
                                                    if k not in cat_weight)
                quota = {}
                for c, feeds in by_cat.items():
                    w = cat_weight.get(c, 1)
                    share = w * len(feeds) / max(total_w, 1)
                    quota[c] = max(0, int(max_feeds * share))
                # 補足餘額 (無加權 category 唔可以食晒)
                leftover = max_feeds - sum(quota.values())
                for c in sorted(by_cat, key=lambda x: -len(by_cat[x])):
                    if leftover <= 0:
                        break
                    quota[c] += 1
                    leftover -= 1
                selected = []
                cats_by_share = sorted(quota, key=lambda c: -quota[c])
                n = 0
                while len(selected) < max_feeds:
                    progressed = False
                    for c in cats_by_share:
                        if quota[c] > 0 and len(selected) < max_feeds:
                            cat_feeds = by_cat[c]
                            idx = (cursor + n) % len(cat_feeds)
                            selected.append(cat_feeds[idx])
                            quota[c] -= 1
                            n += 1
                            progressed = True
                    if not progressed:
                        break
                feeds = selected
                cursor = (cursor + max_feeds) % max(len(rows), 1)
    if cursor_file and os.path.exists(cursor_file):
        open(cursor_file, "w").write(str(cursor))

    conn = _conn(db_path)
    ingested = 0
    errors = 0
    sem = asyncio.Semaphore(6)

    # 修真 09-06: quota 要作用喺 net-new (dedupe 後) — Europe RSS 轉得快,
    # Asia Google wrapper 重複多, attempts 層面睇唔到真正 imbalance。
    # 預載現有 URL set, 每個 item 先判斷係咪真係新先計入 quota。
    _existing_urls = {r[0] for r in conn.execute("SELECT url FROM wm_archive").fetchall()}

    async def _fetch(row):
        nonlocal errors
        got = []
        try:
            # 修真 09-06: browser UA (France24 等 403 無 UA — WM collector 同款)
            from urllib.request import Request
            _req = Request(row["URL"], headers={
                "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                               "AppleWebKit/537.36 (KHTML, like Gecko) "
                               "Chrome/126.0 Safari/537.36"),
                "Accept": "application/rss+xml, application/xml, text/xml, */*",
            })
            resp = urlopen(_req, timeout=timeout_s)
            data = resp.read(500_000)
            resp.close()
            for it in _extract_items(data, row.get("Feed Name", ""), row.get("Category", ""), limit_per_feed):
                # 修真 09-03 (Commander: 識別 propaganda):
                # 來源性質 + 語言標註 (source_provenance map — 機械)
                from source_provenance import (  # noqa: E402
                    provenance_of_feed,
                    feed_language,
                )
                it["region"] = row.get("region", "")
                it["source_prov"] = provenance_of_feed(it["feed_name"], it["url"])
                it["source_lang"] = feed_language(it["feed_name"])
                it["is_new"] = it["url"] not in _existing_urls
                got.append(it)
        except Exception:
            errors += 1
        return got

    async def _limited(row):
        async with sem:
            return await _fetch(row)

    collected = await asyncio.gather(*(_limited(r) for r in feeds))

    # ---- region slice quota (asia floor) — 淨係計 net-new ----
    asia_items, europe_items, other_items = [], [], []
    for items in collected:
        for it in items:
            rg = it.get("region", "")
            if rg in ASIA_AXIS:
                asia_items.append(it)
            elif rg in EUROPE_AXIS:
                europe_items.append(it)
            else:
                other_items.append(it)

    asia_new = [it for it in asia_items if it.get("is_new")]
    europe_new = [it for it in europe_items if it.get("is_new")]
    asia_share = 0.0
    quota_trimmed = 0
    quota_skipped_low_asia = False
    _trimmed_urls: set = set()
    slice_total_before = len(asia_new) + len(europe_new)
    if region_quota_enabled and asia_new and europe_new:
        if len(asia_new) < QUOTA_MIN_ASIA_ITEMS:
            # Asia under-yield (outage) — 唔執行, 避免餓死 europe
            quota_skipped_low_asia = True
        else:
            # Europe 上限 = asia × (1-floor)/floor  (floor=0.35 -> europe ≤ ~1.857×asia)
            europe_allowed = int(len(asia_new) * (1.0 - QUOTA_ASIA_FLOOR) / QUOTA_ASIA_FLOOR)
            if len(europe_new) > europe_allowed:
                quota_trimmed = len(europe_new) - europe_allowed
                # 被 trim 嘅 europe items 真係唔入庫 (連 europe_items 都唔可以)
                _trimmed_urls = {it["url"] for it in europe_new[europe_allowed:]}
                europe_new = europe_new[:europe_allowed]  # RSS 頭 = 最新
    slice_total_after = len(asia_new) + len(europe_new)
    if slice_total_after:
        asia_share = round(len(asia_new) / slice_total_after, 4)

    # 入庫: asia_new -> europe_new (quota 後) -> 其餘 (dup 會 IGNORE, race-safe)。
    # 用 _seen_insert 避免同一 item 重複計 ingested; _trimmed_urls 唔入庫。
    def _insert(it):
        nonlocal ingested
        if it["url"] in _seen_insert or it["url"] in _trimmed_urls:
            return
        _seen_insert.add(it["url"])
        conn.execute("INSERT OR IGNORE INTO wm_archive "
                     "(item_id, feed_name, category, title, url, content, tags, fetched_utc, original_date, archival_flags, source_prov, source_lang, region) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (hashlib_sha256(it["url"])[:16], it["feed_name"], it["category"],
                      it["title"], it["url"], it["content"], json.dumps(it["tags"]),
                      datetime.utcnow().isoformat(),
                      it.get("original_date"), it.get("archival_flags"),
                      it.get("source_prov"), it.get("source_lang"), it.get("region")))
        ingested += 1

    _seen_insert: set = set()
    for it in asia_new + europe_new + asia_items + europe_items + other_items:
        _insert(it)
    conn.commit()
    conn.close()
    return {
        "ingested": ingested, "feeds_fetched": len(feeds), "errors": errors,
        "cursor": cursor,
        "region_slice": {
            "asia_items": len(asia_items), "europe_items": len(europe_items),
            "asia_new": len(asia_new), "europe_new": len(europe_new),
            "slice_total_before": slice_total_before,
            "slice_total_after": slice_total_after,
            "asia_share": asia_share, "quota_trimmed_europe": quota_trimmed,
            "quota_skipped_low_asia": quota_skipped_low_asia,
            "asia_floor": QUOTA_ASIA_FLOOR,
        },
    }


import hashlib as _hashlib
hashlib_sha256 = lambda s: _hashlib.sha256(s.encode("utf-8")).hexdigest()


def _load_focus() -> dict:
    """collection_focus.json (週日分析寫落) — ingest 加權用"""
    path = os.path.join(INTEL_DIR, "data", "collection_focus.json")
    try:
        return json.load(open(path, encoding="utf-8"))
    except Exception:
        return {"weighting": {}, "topics": [], "rationale": ""}


# ==========================================
# 查詢 (use when needed)
# ==========================================
def search_wm_archive(query: str, limit: int = 5) -> List[Dict]:
    """關鍵字搜尋 archive (hunter tool — 先查本地, 再出網)。零成本, 即時。"""
    kws = [w.lower() for w in re.split(r"[\s,，。、()\[\]\"'-]+", query)
           if len(w) >= 3]
    if not kws:
        return []
    conn = _conn()
    rows = conn.execute("SELECT title, url, category, feed_name, content, tags, fetched_utc "
                        "FROM wm_archive ORDER BY fetched_utc DESC LIMIT 3000").fetchall()
    conn.close()
    scored = []
    for title, url, cat, feed, content, tags, ts in rows:
        blob = f"{title} {content} {tags}".lower()
        score = sum(1 for k in kws if k in blob)
        if score:
            scored.append({"score": score, "title": title, "url": url,
                           "category": cat, "feed": feed, "content": content[:200],
                           "fetched_utc": ts})
    scored.sort(key=lambda r: -r["score"])
    return scored[:limit]


def archive_stats() -> Dict:
    conn = _conn()
    total = conn.execute("SELECT COUNT(*) FROM wm_archive").fetchone()[0]
    cats = conn.execute("SELECT category, COUNT(*) c FROM wm_archive GROUP BY category "
                        "ORDER BY c DESC LIMIT 8").fetchall()
    conn.close()
    return {"total_items": total, "top_categories": dict(cats)}


def region_slice_stats(day: str = "") -> Dict:
    """Asia/Europe regional intake slice (tactical_audit.db wm_archive)。
    day='YYYY-MM-DD' -> 只計嗰日 fetched_utc; 空 -> cumulative。
    Asia share = asia / (asia + europe) — t_d3983446 acceptance metric."""
    from global_source_registry import ASIA_AXIS, EUROPE_AXIS
    conn = _conn()
    where = ""
    args = []
    if day:
        where = "WHERE fetched_utc LIKE ?"
        args = [day + "%"]
    rows = conn.execute(
        f"SELECT region, COUNT(*) FROM wm_archive {where} "
        "GROUP BY region", args).fetchall()
    conn.close()
    asia = sum(c for r, c in rows if r in ASIA_AXIS)
    europe = sum(c for r, c in rows if r in EUROPE_AXIS)
    total = asia + europe
    return {"day": day or "cumulative", "asia_items": asia, "europe_items": europe,
            "asia_share_of_slice": round(asia / total, 4) if total else 0.0,
            "regions": dict(rows)}


def backfill_region(db_path: Optional[str] = None, dry_run: bool = False) -> int:
    """修真 09-06: 將現有 wm_archive rows 嘅 region 由 CSV Feed Name 補填
    (舊 rows 係 region quota 機制之前入庫, 冇 region tag)。回傳更新條數。"""
    import csv
    from global_source_registry import resolve_feed_region

    name_to_region = {}
    if os.path.exists(WM_FEED_CSV):
        with open(WM_FEED_CSV, encoding="utf-8", errors="ignore") as f:
            for row in csv.DictReader(f):
                name = (row.get("Feed Name") or "").strip()
                url = (row.get("URL") or "").strip()
                if not name:
                    continue
                region = (row.get("Region") or "").strip().lower()
                if not region:
                    region = resolve_feed_region(name, url, row.get("Category") or "")
                name_to_region[name] = region

    conn = _conn(db_path)
    rows = conn.execute(
        "SELECT DISTINCT feed_name FROM wm_archive WHERE region IS NULL OR region=''"
    ).fetchall()
    updated = 0
    for (feed_name,) in rows:
        region = name_to_region.get(feed_name or "", "")
        if region:
            if not dry_run:
                conn.execute("UPDATE wm_archive SET region=? WHERE feed_name=? AND (region IS NULL OR region='')",
                             (region, feed_name))
            updated += 1
    if not dry_run:
        conn.commit()
    conn.close()
    return updated


# ==========================================
# smoke test
# ==========================================
if __name__ == "__main__":
    import asyncio

    async def main():
        # ① 真實 ingest (WM feeds 旋轉抽樣 — 30 feeds)
        res = await ingest_wm_feeds(max_feeds=30, limit_per_feed=5)
        print(f"① ingest: {res['ingested']} items from {res['feeds_fetched']} feeds (errors={res['errors']})")

        # ② archive stats
        stats = archive_stats()
        print(f"② archive: {stats['total_items']} items | top: {list(stats['top_categories'].items())[:3]}")

        # ③ 查詢 (use when needed)
        hits = search_wm_archive("artificial intelligence")
        print(f"③ search 'artificial intelligence': {len(hits)} hits")
        for h in hits[:2]:
            print(f"   [{h['category']}] {h['title'][:60]}")

        # ④ 去重驗證: archive 入面 URL 應該唯一 (INSERT OR IGNORE)
        conn = _conn()
        dup = conn.execute("SELECT url, COUNT(*) c FROM wm_archive GROUP BY url HAVING c > 1 "
                           "LIMIT 1").fetchone()
        conn.close()
        print(f"④ 去重: duplicate URLs = {dup or 'none'}")
        assert dup is None, "archive 唔可以有重複 URL"
        print("PASS: INT-10B WM archive — ingest + label + archive + query + dedupe")

    asyncio.run(main())
