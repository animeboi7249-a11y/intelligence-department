# wm_source_reading.py — 機械讀源層 (Commander 2026-08-30)
# 唔靠 LLM 記憶 — 直接讀源頭嘅證據:
# ① URL 內嵌日期 (/2026/08/30/ 或 /2026-08-30/) ② 內容日期標記
# ③ 存檔/回顧標記 (obituary/recap/liveblog/anniversary...) -> 非當下
# 產出: item 嘅 mechanical_date + archival flags (俾報告/A1 用)
import re
from datetime import datetime

# 存檔/非當下標記 (標題+內容出現 = 呢條唔係「今日發生」)
ARCHIVAL_MARKERS = [
    r"\bobituary\b", r"\bobituaries\b", r"\bin memoriam\b", r"\brecap\b",
    r"\brecapitulation\b", r"\banniversary\b", r"\bretrospective\b",
    r"\bflashback\b", r"\bx years ago\b", r"\bin remembrance\b",
    r"\bhistoric(al)?\b", r"\bthen[- ]?(?:minister|president|leader)\b",
    r"\bformer (?:minister|president|leader|PM|CEO)\b", r"\blate \w+\b",
    r"\bupdated:?\s*\d{4}", r"\blast updated\b",
]
_ARCHIVAL_RE = re.compile("|".join(ARCHIVAL_MARKERS), re.IGNORECASE)

# URL 日期 pattern: /2026/08/30/ | /2026-08-30/ | /20260830/
_URL_DATE_RE = re.compile(
    r"/(20\d{2})[-/]?(\d{2})[-/]?(\d{2})/")


def url_date(url: str):
    """URL 內嵌日期 -> 'YYYY-MM-DD' (冇就 None)。"""
    if not url:
        return None
    m = _URL_DATE_RE.search(url)
    if not m:
        return None
    y, mo, d = m.group(1), m.group(2), m.group(3)
    if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31):
        return None
    return f"{y}-{mo}-{d}"


def content_date(title: str, content: str):
    """內容日期標記: 'Updated 2026-08-30' / 'on August 30, 2026' /
    '2026-08-30T10:00' -> 'YYYY-MM-DD'。"""
    text = f"{title or ''} {content or ''}"
    for pat in [
        r"(20\d{2})[-/](\d{2})[-/](\d{2})",
        r"(\d{2})[-/](\d{2})[-/](20\d{2})",
    ]:
        m = re.search(pat, text)
        if m:
            try:
                if m.lastindex == 3:
                    return datetime(int(m.group(1)), int(m.group(2)),
                                    int(m.group(3))).strftime("%Y-%m-%d")
                return datetime(int(m.group(3)), int(m.group(1)),
                                int(m.group(2))).strftime("%Y-%m-%d")
            except ValueError:
                continue
    # 英文月份: "August 30, 2026" / "30 August 2026"
    m = re.search(r"([A-Z][a-z]{2,8})\s+(\d{1,2}),?\s+(20\d{2})", text)
    if m:
        try:
            return datetime.strptime(
                f"{m.group(1)} {m.group(2)} {m.group(3)}",
                "%B %d %Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
    m = re.search(r"(\d{1,2})\s+([A-Z][a-z]{2,8})\s+(20\d{2})", text)
    if m:
        try:
            return datetime.strptime(
                f"{m.group(2)} {m.group(1)} {m.group(3)}",
                "%B %d %Y").strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def archival_flags(title: str, content: str) -> list:
    """存檔/回顧標記 -> flag 列表 (非當下證據)。"""
    text = f"{title or ''} {content or ''}"
    return sorted(set(m.lower() for m in _ARCHIVAL_RE.findall(text)))


def read_source(title: str, url: str, content: str,
                pub_date: str = None) -> dict:
    """一條 item 嘅機械讀源結果:
    date 優先序: pubDate (RSS) > URL 內嵌 > 內容日期
    flags: archival markers (obituary/recap...)"""
    u_d = url_date(url)
    c_d = content_date(title, content)
    best = pub_date or u_d or c_d
    return {
        "mechanical_date": best,
        "url_date": u_d,
        "content_date": c_d,
        "pub_date": pub_date,
        "archival_flags": archival_flags(title, content),
        "is_archival": bool(archival_flags(title, content)),
    }


if __name__ == "__main__":
    # 測試: Khamenei 案例
    r = read_source(
        "LIVE | Iraanse opperleider Khamenei roept op tot front",
        "https://www.telegraaf.nl/nieuws/2024/06/15/iran-khamenei",
        "Updated 2024-06-15 14:00 — liveblog van de gebeurtenissen",
        pub_date=None)
    import json
    print(json.dumps(r, ensure_ascii=False, indent=1))
