#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Global Source Registry — Commander spec (靜態分析用 — 未修真)。"""
from __future__ import annotations  # noqa: F401  (測試 spec 原樣)

from dataclasses import dataclass, asdict
from typing import Literal
import json
from pathlib import Path


SourceType = Literal[
    "primary", "government", "national_media", "international_media",
    "business_media", "industry", "academic", "institutional",
]

AccessType = Literal["rss", "web", "api"]


@dataclass(frozen=True)
class Source:
    source_id: str
    name: str
    region: str
    country: str
    languages: tuple[str, ...]
    source_type: SourceType
    access: AccessType
    url: str
    priority: float = 0.5
    primary_evidence: bool = False
    topics: tuple[str, ...] = ()
    enabled: bool = True

    def to_dict(self) -> dict:
        data = asdict(self)
        data["languages"] = list(self.languages)
        data["topics"] = list(self.topics)
        return data


SOURCES: tuple[Source, ...] = (
    # JP
    Source(source_id="jp_digital_government", name="Digital Agency Japan",
           region="east_asia", country="Japan", languages=("ja", "en"),
           source_type="government", access="rss",
           url="https://www.digital.go.jp/rss/news.xml", priority=0.95,
           primary_evidence=True, topics=("technology", "digital-government", "AI", "policy")),
    Source(source_id="jp_kantei", name="Prime Minister's Office of Japan",
           region="east_asia", country="Japan", languages=("ja", "en"),
           source_type="government", access="rss",
           url="https://www.kantei.go.jp/", priority=0.98,
           primary_evidence=True, topics=("politics", "government", "foreign-policy", "security", "economy")),
    Source(source_id="jp_nhk", name="NHK", region="east_asia", country="Japan",
           languages=("ja",), source_type="national_media", access="rss",
           url="https://www.nhk.or.jp/", priority=0.90,
           topics=("japan", "politics", "economy", "society", "international")),
    Source(source_id="jp_nikkei", name="Nikkei", region="east_asia", country="Japan",
           languages=("ja",), source_type="business_media", access="web",
           url="https://www.nikkei.com/", priority=0.90,
           topics=("business", "economy", "technology", "markets")),
    # CN
    Source(source_id="cn_xinhua", name="Xinhua / Xinhuanet", region="east_asia",
           country="China", languages=("zh", "en"), source_type="national_media",
           access="rss", url="https://www.xinhuanet.com/english2010/rss/index.htm",
           priority=0.85, topics=("china", "politics", "economy", "technology", "international")),
    Source(source_id="cn_gov", name="Chinese Government", region="east_asia",
           country="China", languages=("zh", "en"), source_type="government",
           access="web", url="https://www.gov.cn/", priority=0.98,
           primary_evidence=True, topics=("government", "policy", "economy", "technology", "regulation")),
    # KR
    Source(source_id="kr_yonhap", name="Yonhap News Agency", region="east_asia",
           country="South Korea", languages=("ko", "en"), source_type="national_media",
           access="rss", url="https://en.yna.co.kr/", priority=0.88,
           topics=("korea", "politics", "economy", "technology", "international")),
    Source(source_id="kr_government", name="Government of South Korea", region="east_asia",
           country="South Korea", languages=("ko", "en"), source_type="government",
           access="web", url="https://www.korea.kr/", priority=0.95,
           primary_evidence=True, topics=("government", "policy", "economy", "technology")),
    # IN
    Source(source_id="in_government", name="Government of India", region="south_asia",
           country="India", languages=("en", "hi"), source_type="government",
           access="web", url="https://www.india.gov.in/", priority=0.95,
           primary_evidence=True, topics=("government", "policy", "economy", "technology", "defence")),
    Source(source_id="in_rbi", name="Reserve Bank of India", region="south_asia",
           country="India", languages=("en",), source_type="government",
           access="web", url="https://www.rbi.org.in/", priority=0.98,
           primary_evidence=True, topics=("economy", "finance", "banking", "monetary-policy")),
    Source(source_id="in_isro", name="ISRO", region="south_asia", country="India",
           languages=("en",), source_type="government", access="web",
           url="https://www.isro.gov.in/", priority=0.98,
           primary_evidence=True, topics=("space", "technology", "science")),
    # SG
    Source(source_id="sg_government", name="Government of Singapore",
           region="southeast_asia", country="Singapore", languages=("en",),
           source_type="government", access="web",
           url="https://www.gov.sg/", priority=0.95,
           primary_evidence=True, topics=("government", "policy", "economy", "technology", "security")),
    Source(source_id="sg_mas", name="Monetary Authority of Singapore",
           region="southeast_asia", country="Singapore", languages=("en",),
           source_type="government", access="web",
           url="https://www.mas.gov.sg/", priority=0.98,
           primary_evidence=True, topics=("finance", "banking", "monetary-policy", "fintech")),
    # EU
    Source(source_id="eu_commission", name="European Commission", region="europe",
           country="EU", languages=("en",), source_type="government",
           access="web", url="https://commission.europa.eu/", priority=0.98,
           primary_evidence=True, topics=("eu", "policy", "regulation", "economy", "technology", "AI")),
    Source(source_id="eu_ecb", name="European Central Bank", region="europe",
           country="EU", languages=("en",), source_type="institutional",
           access="web", url="https://www.ecb.europa.eu/", priority=0.98,
           primary_evidence=True, topics=("finance", "economy", "monetary-policy")),
    Source(source_id="eu_eurostat", name="Eurostat", region="europe",
           country="EU", languages=("en",), source_type="institutional",
           access="web", url="https://ec.europa.eu/eurostat/", priority=0.98,
           primary_evidence=True, topics=("statistics", "economy", "population", "trade")),
    # DE
    Source(source_id="de_dw", name="Deutsche Welle", region="europe",
           country="Germany", languages=("de", "en"), source_type="international_media",
           access="rss", url="https://www.dw.com/", priority=0.80,
           topics=("germany", "europe", "international", "technology", "politics")),
    # GLOBAL
    Source(source_id="global_reuters", name="Reuters", region="global",
           country="UK", languages=("en",), source_type="international_media",
           access="api", url="https://www.reuters.com/", priority=0.95,
           topics=("global", "business", "politics", "technology", "markets")),
    Source(source_id="global_ap", name="Associated Press", region="global",
           country="US", languages=("en",), source_type="international_media",
           access="api", url="https://apnews.com/", priority=0.90,
           topics=("global", "politics", "world", "business")),
)


# ---------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------
WM_FEED_CSV = r"HERMES_HOME\world-monitor\scripts\rss-feeds-report.csv"

# CSV Category -> region (修真 09-04: 全量 488 feed 路由用)
_CATEGORY_REGION = {
    "asia": "east_asia", "us": "north_america", "europe": "europe",
    "middleeast": "middle_east", "africa": "africa", "latam": "latin_america",
    "gccnews": "middle_east", "gov": "global", "policy": "global",
    "centralbanks": "global", "defense": "global", "semis": "global",
}

# =====================================================================
# Region-aware registry (修真 09-06 — Commander t_d3983446):
# CSV Category 太粗 (asia 一個 category 包含 east/southeast/south + 澳洲),
# 而 gov/centralbanks/regionalStartups 等 topical category 其實逐條有國家。
# -> per-row Region 先靠 override 表 (逐 feed 精準), 再 fallback 去
#    Google-News gl= 參數 / TLD / category default。CSV 有 Region column
#    時 from_wm_csv 直接用 column 值 (單一真相), override 表只係
#    generator 同舊 CSV 嘅 fallback。
# =====================================================================
# Region 詞彙 (registry 共用):
REGION_EAST_ASIA = "east_asia"
REGION_SE_ASIA = "southeast_asia"
REGION_SOUTH_ASIA = "south_asia"
REGION_ASIA_PAN = "asia"            # pan-asia coverage feed (BBC Asia 等)
REGION_OCEANIA = "oceania"
REGION_EUROPE = "europe"
REGION_NA = "north_america"
REGION_LATAM = "latin_america"
REGION_ME = "middle_east"
REGION_AFRICA = "africa"
REGION_CENTRAL_ASIA = "central_asia"
REGION_GLOBAL = "global"

# Asia intake axis (quota / balance) — pan-asia + 3 個 subregion
ASIA_AXIS = {REGION_EAST_ASIA, REGION_SE_ASIA, REGION_SOUTH_ASIA, REGION_ASIA_PAN}
EUROPE_AXIS = {REGION_EUROPE}

# 逐 feed override: Feed Name (exact) -> region
# 收錄: asia category 各國 / gov / centralbanks / regionalStartups 等
# topical category 內有明確國家嘅 rows (來源: rss-feeds-report.csv 09-06)
_FEED_REGION_OVERRIDE = {
    # ---- asia category: east ----
    "South China Morning Post": REGION_EAST_ASIA,
    "Xinhua": REGION_EAST_ASIA,
    "Japan Today": REGION_EAST_ASIA,
    "Nikkei Asia": REGION_EAST_ASIA,
    "Asahi Shimbun": REGION_EAST_ASIA,
    "MIIT (China)": REGION_EAST_ASIA,
    "MOFCOM (China)": REGION_EAST_ASIA,
    "People's Daily 人民網 [zh]": REGION_EAST_ASIA,
    "Nikkei Chinese 日經中文 [zh]": REGION_EAST_ASIA,
    "CNA Taiwan 中央社 [zh-TW]": REGION_EAST_ASIA,
    "Global Times 環球時報 [zh]": REGION_EAST_ASIA,
    "NHK [ja]": REGION_EAST_ASIA,
    "Yomiuri 讀賣 [ja]": REGION_EAST_ASIA,
    "Sankei 產經 [ja]": REGION_EAST_ASIA,
    "Yonhap 韓聯社 [ko]": REGION_EAST_ASIA,
    "Chosun 朝鮮日報 [ko]": REGION_EAST_ASIA,
    "Donga 東亞日報 [ko]": REGION_EAST_ASIA,
    "Initium 端傳媒 [zh]": REGION_EAST_ASIA,
    "Kyodo News 共同社 [ja]": REGION_EAST_ASIA,
    "NHK World [en]": REGION_EAST_ASIA,
    "Korea Herald [en]": REGION_EAST_ASIA,
    "Focus Taiwan 中央社英文 [en]": REGION_EAST_ASIA,
    # ---- asia category: southeast ----
    "CNA": REGION_SE_ASIA,
    "Bangkok Post [en]": REGION_SE_ASIA,
    "Thai PBS": REGION_SE_ASIA,
    "VnExpress English [en]": REGION_SE_ASIA,
    "Tuoi Tre News": REGION_SE_ASIA,
    "Lianhe Zaobao 聯合早報 [zh]": REGION_SE_ASIA,
    "The Straits Times [en]": REGION_SE_ASIA,
    "VnExpress [vi]": REGION_SE_ASIA,
    "Kompas [id]": REGION_SE_ASIA,
    "Jakarta Post [en]": REGION_SE_ASIA,
    "ABS-CBN News [en]": REGION_SE_ASIA,
    "The Star Malaysia [en]": REGION_SE_ASIA,
    # ---- asia category: south ----
    "The Hindu": REGION_SOUTH_ASIA,
    "Indian Express": REGION_SOUTH_ASIA,
    "India News Network": REGION_SOUTH_ASIA,
    "BBC Hindi [hi]": REGION_SOUTH_ASIA,
    "Times of India [en]": REGION_SOUTH_ASIA,
    "Hindustan Times [en]": REGION_SOUTH_ASIA,
    # ---- asia category: pan-asia / oceania ----
    "Asia News": REGION_ASIA_PAN,
    "BBC Asia": REGION_ASIA_PAN,
    "The Diplomat": REGION_ASIA_PAN,
    "Reuters Asia": REGION_ASIA_PAN,
    "ABC News Australia": REGION_OCEANIA,
    "Guardian Australia": REGION_OCEANIA,
    "Island Times (Palau)": REGION_OCEANIA,
    # ---- gov (per-country primary) ----
    "White House": REGION_NA,
    "State Dept": REGION_NA,
    "Pentagon": REGION_NA,
    "Treasury": REGION_NA,
    "DOJ": REGION_NA,
    "Federal Reserve": REGION_NA,
    "SEC": REGION_NA,
    "CDC": REGION_NA,
    "FEMA": REGION_NA,
    "DHS": REGION_NA,
    "CISA": REGION_NA,
    "Digital Agency Japan デジタル庁 [ja]": REGION_EAST_ASIA,
    "Kantei 首相官邸 [ja]": REGION_EAST_ASIA,
    "中国政府网 gov.cn [zh]": REGION_EAST_ASIA,
    "Korea.net 大韓民國政府 [ko]": REGION_EAST_ASIA,
    "Government of India [en]": REGION_SOUTH_ASIA,
    "ISRO 印度太空組織 [en]": REGION_SOUTH_ASIA,
    "Gov.sg 新加坡政府 [en]": REGION_SE_ASIA,
    "European Commission 歐盟委員會 [en]": REGION_EUROPE,
    "以色列政府 [en]": REGION_ME,
    "UAE 政府 [en]": REGION_ME,
    # ---- centralbanks / institutional ----
    "ECB Watch": REGION_EUROPE,
    "BoE Watch": REGION_EUROPE,
    "ECB 歐洲央行 [en]": REGION_EUROPE,
    "Eurostat 歐盟統計局 [en]": REGION_EUROPE,
    "BoJ Watch": REGION_EAST_ASIA,
    "PBoC Watch": REGION_EAST_ASIA,
    "RBI 印度儲備銀行 [en]": REGION_SOUTH_ASIA,
    "MAS 新加坡金管局 [en]": REGION_SE_ASIA,
    # topical-in-org-category rows: 全球主題 (唔好被 gl=US 誤導做 north_america)
    "Global Central Banks": REGION_GLOBAL,
    "Hedge Fund News": REGION_GLOBAL,
    "Private Equity": REGION_GLOBAL,
    "Sovereign Wealth": REGION_GLOBAL,
    # ---- regionalStartups: europe ----
    "EU Startups": REGION_EUROPE,
    "Tech.eu": REGION_EUROPE,
    "Sifted (Europe)": REGION_EUROPE,
    "The Next Web": REGION_EUROPE,
    # ---- regionalStartups: east asia ----
    "China Startups": REGION_EAST_ASIA,
    "36Kr English": REGION_EAST_ASIA,
    "China Tech Giants": REGION_EAST_ASIA,
    "Japan Startups": REGION_EAST_ASIA,
    "Japan Tech News": REGION_EAST_ASIA,
    "Nikkei Tech": REGION_EAST_ASIA,
    "Korea Tech News": REGION_EAST_ASIA,
    "Korea Startups": REGION_EAST_ASIA,
    "Taiwan Tech": REGION_EAST_ASIA,
    # ---- regionalStartups: southeast asia ----
    "Tech in Asia": REGION_SE_ASIA,
    "KrASIA": REGION_SE_ASIA,
    "SEA Startups": REGION_SE_ASIA,
    "Asia VC News": REGION_SE_ASIA,
    "SEA Tech News": REGION_SE_ASIA,
    "Vietnam Tech": REGION_SE_ASIA,
    "Indonesia Tech": REGION_SE_ASIA,
    # ---- regionalStartups: south asia ----
    "Inc42 (India)": REGION_SOUTH_ASIA,
    "YourStory": REGION_SOUTH_ASIA,
    "India Startups": REGION_SOUTH_ASIA,
    "India Tech News": REGION_SOUTH_ASIA,
    # ---- regionalStartups: latam / africa / mena ----
    "LAVCA (LATAM)": REGION_LATAM,
    "LATAM Startups": REGION_LATAM,
    "Startups LATAM": REGION_LATAM,
    "Brazil Tech": REGION_LATAM,
    "FinTech LATAM": REGION_LATAM,
    "TechCabal (Africa)": REGION_AFRICA,
    "Disrupt Africa": REGION_AFRICA,
    "Africa Startups": REGION_AFRICA,
    "Africa Tech News": REGION_AFRICA,
    "MENA Startups": REGION_ME,
    "MENA Tech News": REGION_ME,
    # ---- middleeast / latam 內明顯屬其他軸嘅 rows ----
    "BBC Persian": REGION_ME,
    "Anadolu [tr] 安納杜魯": REGION_ME,
}

# Google News wrapper country code -> (country, region)
_GL_REGION = {
    "JP": (REGION_EAST_ASIA,), "CN": (REGION_EAST_ASIA,), "KR": (REGION_EAST_ASIA,),
    "TW": (REGION_EAST_ASIA,), "HK": (REGION_EAST_ASIA,),
    "SG": (REGION_SE_ASIA,), "MY": (REGION_SE_ASIA,), "TH": (REGION_SE_ASIA,),
    "VN": (REGION_SE_ASIA,), "ID": (REGION_SE_ASIA,), "PH": (REGION_SE_ASIA,),
    "IN": (REGION_SOUTH_ASIA,), "PK": (REGION_SOUTH_ASIA,), "BD": (REGION_SOUTH_ASIA,),
    "LK": (REGION_SOUTH_ASIA,), "NP": (REGION_SOUTH_ASIA,),
    "AU": (REGION_OCEANIA,), "NZ": (REGION_OCEANIA,),
    "DE": (REGION_EUROPE,), "FR": (REGION_EUROPE,), "GB": (REGION_EUROPE,),
    "EU": (REGION_EUROPE,), "ES": (REGION_EUROPE,), "IT": (REGION_EUROPE,),
    "NL": (REGION_EUROPE,), "BE": (REGION_EUROPE,), "CH": (REGION_EUROPE,),
    "SE": (REGION_EUROPE,), "NO": (REGION_EUROPE,), "FI": (REGION_EUROPE,),
    "DK": (REGION_EUROPE,), "PL": (REGION_EUROPE,), "CZ": (REGION_EUROPE,),
    "AT": (REGION_EUROPE,), "IE": (REGION_EUROPE,), "PT": (REGION_EUROPE,),
    "GR": (REGION_EUROPE,), "RO": (REGION_EUROPE,), "RU": (REGION_EUROPE,),
    "US": (REGION_NA,), "CA": (REGION_NA,),
    "MX": (REGION_LATAM,), "BR": (REGION_LATAM,), "AR": (REGION_LATAM,),
    "CL": (REGION_LATAM,), "CO": (REGION_LATAM,), "PE": (REGION_LATAM,),
    "VE": (REGION_LATAM,),
    "AE": (REGION_ME,), "SA": (REGION_ME,), "QA": (REGION_ME,),
    "IL": (REGION_ME,), "LB": (REGION_ME,), "TR": (REGION_ME,),
    "EG": (REGION_ME,), "IR": (REGION_ME,),
    "ZA": (REGION_AFRICA,), "NG": (REGION_AFRICA,), "KE": (REGION_AFRICA,),
    "MA": (REGION_AFRICA,), "SN": (REGION_AFRICA,),
}

# country TLD -> region (direct RSS 冇 gl= 參數時 fallback)
_TLD_REGION = {
    ".jp": REGION_EAST_ASIA, ".cn": REGION_EAST_ASIA, ".kr": REGION_EAST_ASIA,
    ".tw": REGION_EAST_ASIA, ".hk": REGION_EAST_ASIA,
    ".sg": REGION_SE_ASIA, ".my": REGION_SE_ASIA, ".th": REGION_SE_ASIA,
    ".vn": REGION_SE_ASIA, ".id": REGION_SE_ASIA, ".ph": REGION_SE_ASIA,
    ".in": REGION_SOUTH_ASIA,
    ".au": REGION_OCEANIA, ".nz": REGION_OCEANIA,
    ".de": REGION_EUROPE, ".fr": REGION_EUROPE, ".uk": REGION_EUROPE,
    ".co.uk": REGION_EUROPE, ".es": REGION_EUROPE, ".it": REGION_EUROPE,
    ".nl": REGION_EUROPE, ".eu": REGION_EUROPE, ".ch": REGION_EUROPE,
    ".ru": REGION_EUROPE, ".pl": REGION_EUROPE, ".se": REGION_EUROPE,
    ".mx": REGION_LATAM, ".br": REGION_LATAM, ".ar": REGION_LATAM,
    ".cl": REGION_LATAM, ".co": REGION_LATAM,
    ".ae": REGION_ME, ".sa": REGION_ME, ".il": REGION_ME, ".tr": REGION_ME,
    ".eg": REGION_ME,
    ".za": REGION_AFRICA, ".ng": REGION_AFRICA, ".ke": REGION_AFRICA,
}


# Categories 入面 country 有實質 routing/balance 意義 (可以靠 gl=/TLD 推斷)。
# Topical categories (ai/tech/finance/semis/politics/thinktanks/...) 係全球主題,
# 就算 Google wrapper 用 gl=US 都唔應該重新分類做 north_america —
# 保持 global (唔郁無關 rows, Commander t_d3983446 "do not touch unrelated").
_REGIONAL_CATEGORIES = {
    "asia", "europe", "us", "latam", "middleeast", "africa", "gccnews",
    "gov", "centralbanks", "regionalstartups", "institutional",
}

# Coverage categories: Category 本身就係 coverage region (europe 類 = europe,
# gccNews = middle_east ...)。Google-News gl= 喺呢啲只係 delivery locale
# (gl=US wrapper 唔代表源係北美) — 唔可以靠 gl=/TLD 推翻 category default。
# asia 類例外: category default 太粗 (east_asia), 要靠 gl=/name 分 subregion。
_COVERAGE_CATEGORIES = {"europe", "us", "latam", "middleeast", "africa", "gccnews"}
_ORG_CATEGORIES = {"gov", "centralbanks", "regionalstartups", "institutional"}


def resolve_feed_region(feed_name: str, url: str, category: str = "") -> str:
    """Deterministic per-feed region (09-06, Commander t_d3983446).
    優先序: feed-name override -> org categories 先靠 gl=/TLD 推斷 ->
    category default (coverage categories 直接用; asia 用 gl= 分 subregion;
    topical -> global)。
    CSV 有 Region column 之後 from_wm_csv 直接用 column; 呢個函數係
    generator / 舊 CSV / 新加 row 嘅 fallback — 兩邊一致先得。"""
    import re as _re
    import urllib.parse as _up

    name = (feed_name or "").strip()
    url = (url or "").strip()
    cat = (category or "").lower()

    if name in _FEED_REGION_OVERRIDE:
        return _FEED_REGION_OVERRIDE[name]

    # coverage categories: category default 就係答案 (唔好畀 gl= 誤導)
    if cat in _COVERAGE_CATEGORIES:
        return _CATEGORY_REGION.get(cat, REGION_GLOBAL)

    # org categories + asia: gl= country / TLD 有實質意義
    if cat in _ORG_CATEGORIES or cat == "asia":
        # Google News wrapper: gl=XX 或 ceid=XX:xx
        m = _re.search(r"[?&]gl=([A-Z]{2})", url) or _re.search(r"ceid=([A-Z]{2}):", url)
        if m and m.group(1) in _GL_REGION:
            return _GL_REGION[m.group(1)][0]

        # direct RSS TLD fallback
        try:
            host = _up.urlparse(url).netloc.lower()
        except Exception:
            host = ""
        for tld, region in _TLD_REGION.items():
            if host.endswith(tld):
                return region

    return _CATEGORY_REGION.get(cat, REGION_GLOBAL)


class SourceRegistry:
    def __init__(self, sources: tuple[Source, ...] = SOURCES):
        self.sources = {
            source.source_id: source for source in sources if source.enabled
        }

    @classmethod
    def from_wm_csv(cls, csv_path: str = WM_FEED_CSV) -> "SourceRegistry":
        """修真 09-04 (Commander GO「Wire to the source of our system」):
        由 WM collector 嘅真源 CSV (488 feeds) 載入 — registry 唔再係
        靜態 19 條, 而係成個系統源集合嘅查詢層。
        CSV 冇 region/priority/type -> 由 Category + [xx] 標記推斷。
        """
        import csv as _csv
        import re
        import urllib.parse

        merged = list(SOURCES)  # curated 19 (優先 — 有齊 region/priority)
        seen_urls = {s.url for s in merged}
        csv_rows = []

        with open(csv_path, encoding="utf-8", errors="ignore") as f:
            for row in _csv.DictReader(f):
                url = (row.get("URL") or "").strip()
                name = (row.get("Feed Name") or "").strip()
                if not url.startswith("http"):
                    continue
                # 修真 09-06 (Commander t_d3983446): CSV Region column 係單一真相;
                # 冇 column (舊 CSV / 新加 row) -> resolve_feed_region fallback
                region = (row.get("Region") or "").strip().lower()
                if not region:
                    region = resolve_feed_region(name, url, row.get("Category") or "")
                csv_rows.append((name, url, (row.get("Category") or "other").lower(),
                                 region))

        # 修真 09-04: curated 嘅 access=rss 但 URL 係 homepage (假 RSS —
        # kantei.go.jp/ 等) — 如果 CSV 有同一 site 嘅 Google-News wrapper
        # (working RSS!), 用 CSV 嘅 URL 取代 (保留 curated 嘅 priority/region)
        # 多語言源 (DW/RT 等): 揀 [xx] tag 啱 curated.languages 嗰條!
        csv_urls_by_domain = {}
        for _n, _u, _c, _r in csv_rows:
            for _s in merged:
                if _s.access == "rss" and _u not in seen_urls:
                    dom = urllib.parse.urlparse(_s.url).netloc.replace("www.", "")
                    if dom and dom in _u:
                        lang_tag = re.search(r"\[([a-z]{2})", _n.lower())
                        lang_ok = lang_tag and lang_tag.group(1) in _s.languages
                        if lang_ok or dom not in csv_urls_by_domain:
                            csv_urls_by_domain[dom] = _u

        merged2 = []
        for s in merged:
            dom = urllib.parse.urlparse(s.url).netloc.replace("www.", "")
            if s.access == "rss" and dom in csv_urls_by_domain:
                s = Source(source_id=s.source_id, name=s.name, region=s.region,
                           country=s.country, languages=s.languages,
                           source_type=s.source_type, access="rss",
                           url=csv_urls_by_domain[dom], priority=s.priority,
                           primary_evidence=s.primary_evidence,
                           topics=s.topics, enabled=s.enabled)
            merged2.append(s)
            seen_urls.add(s.url)
        merged = merged2

        for name, url, category, region in csv_rows:
            if url in seen_urls:
                continue
            seen_urls.add(url)

            lang_m = re.search(r"\[([a-z]{2}(?:-[A-Z]{2})?)\]", name)
            languages = (lang_m.group(1).lower(),) if lang_m else ("en",)

            sid = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
            sid = f"wm_{sid[:48]}" if sid else f"wm_{len(merged) + 1}"

            source_type = "government" if category == "gov" else \
                ("institutional" if category in ("centralbanks", "institutional")
                 else "international_media")

            merged.append(Source(
                source_id=sid, name=name, region=region, country="",
                languages=languages, source_type=source_type, access="rss",
                url=url, priority=0.5, topics=(category,),
            ))
        return cls(tuple(merged))

    def get(self, source_id: str):
        return self.sources.get(source_id)

    def by_region(self, region: str) -> list[Source]:
        return [s for s in self.sources.values() if s.region.lower() == region.lower()]

    def by_country(self, country: str) -> list[Source]:
        return [s for s in self.sources.values() if s.country.lower() == country.lower()]

    def by_language(self, language: str) -> list[Source]:
        return [s for s in self.sources.values() if language.lower() in [x.lower() for x in s.languages]]

    def by_topic(self, topic: str) -> list[Source]:
        topic = topic.lower()
        return [s for s in self.sources.values() if topic in [t.lower() for t in s.topics]]

    def by_access(self, access: AccessType) -> list[Source]:
        return [s for s in self.sources.values() if s.access == access]

    def primary_sources(self) -> list[Source]:
        return [s for s in self.sources.values() if s.primary_evidence]

    def select(self, *, region=None, country=None, language=None, topic=None,
               access=None, limit: int = 10) -> list[Source]:
        candidates = list(self.sources.values())
        if region:
            candidates = [s for s in candidates if s.region.lower() == region.lower()]
        if country:
            candidates = [s for s in candidates if s.country.lower() == country.lower()]
        if language:
            candidates = [s for s in candidates if language.lower() in [x.lower() for x in s.languages]]
        if topic:
            topic = topic.lower()
            candidates = [s for s in candidates if topic in [t.lower() for t in s.topics]]
        if access:
            candidates = [s for s in candidates if s.access == access]
        candidates.sort(key=lambda s: s.priority, reverse=True)
        return candidates[:limit]

    def coverage(self) -> dict:
        result = {"total_sources": len(self.sources), "regions": {}, "countries": {},
                  "languages": {}, "access": {}, "source_types": {}}
        for source in self.sources.values():
            result["regions"][source.region] = result["regions"].get(source.region, 0) + 1
            result["countries"][source.country] = result["countries"].get(source.country, 0) + 1
            result["access"][source.access] = result["access"].get(source.access, 0) + 1
            result["source_types"][source.source_type] = result["source_types"].get(source.source_type, 0) + 1
            for lang in source.languages:
                result["languages"][lang] = result["languages"].get(lang, 0) + 1
        return result

    def export_json(self, path: str | Path) -> None:
        Path(path).write_text(
            json.dumps([s.to_dict() for s in self.sources.values()],
                       ensure_ascii=False, indent=2), encoding="utf-8")


class GlobalQueryRouter:
    # 修真 09-04 (Commander GO): keyword -> (country, region)
    # JP query 行先 country 級 (Japan), 唔夠先 region fallback (east_asia)
    REGION_KEYWORDS = {
        "japan": ("Japan", "east_asia"), "japanese": ("Japan", "east_asia"),
        "china": ("China", "east_asia"), "chinese": ("China", "east_asia"),
        "korea": ("South Korea", "east_asia"), "south korea": ("South Korea", "east_asia"),
        "korean": ("South Korea", "east_asia"),
        "taiwan": ("Taiwan", "east_asia"), "hong kong": ("Hong Kong", "east_asia"),
        "india": ("India", "south_asia"), "indian": ("India", "south_asia"),
        "pakistan": ("Pakistan", "south_asia"), "bangladesh": ("Bangladesh", "south_asia"),
        "singapore": ("Singapore", "southeast_asia"),
        "malaysia": ("Malaysia", "southeast_asia"), "thailand": ("Thailand", "southeast_asia"),
        "vietnam": ("Vietnam", "southeast_asia"), "vietnamese": ("Vietnam", "southeast_asia"),
        "indonesia": ("Indonesia", "southeast_asia"), "philippines": ("Philippines", "southeast_asia"),
        "southeast asia": (None, "southeast_asia"), "asean": (None, "southeast_asia"),
        "australia": ("Australia", "oceania"), "oceania": (None, "oceania"),
        "europe": (None, "europe"), "eu": (None, "europe"), "european": (None, "europe"),
        "germany": ("Germany", "europe"), "german": ("Germany", "europe"),
        "france": ("France", "europe"), "french": ("France", "europe"),
        "uk": ("UK", "europe"), "britain": ("UK", "europe"), "british": ("UK", "europe"),
    }
    LANGUAGE_KEYWORDS = {
        "japan": "ja", "japanese": "ja",
        "china": "zh", "chinese": "zh",
        "korea": "ko", "korean": "ko",
        "india": "en",
    }

    def __init__(self, registry: SourceRegistry):
        self.registry = registry

    def route(self, query: str) -> dict:
        q = query.lower()
        countries = set()
        regions = set()
        languages = set()
        for kw, (country, region) in self.REGION_KEYWORDS.items():
            if kw in q:
                if country:
                    countries.add(country)
                if region:
                    regions.add(region)
        for kw, lang in self.LANGUAGE_KEYWORDS.items():
            if kw in q:
                languages.add(lang)

        if not regions:
            # 全球 query: rss + primary, dedup
            selected = self.registry.select(access="rss", limit=8)
            selected += self.registry.primary_sources()[:5]
            unique = {s.source_id: s for s in selected}
            selected = list(unique.values())
            return {"query": query, "mode": "global",
                    "regions": sorted(set(s.region for s in selected)),
                    "languages": sorted(set(l for s in selected for l in s.languages)),
                    "sources": selected}

        selected = []
        seen = set()
        country_sources = []
        region_sources = []

        # 1. country 精準 sources 行先 (高 priority)
        for country in sorted(countries):
            for s in self.registry.by_country(country):
                if s.source_id not in seen:
                    country_sources.append(s)
                    seen.add(s.source_id)

        # 2. region fallback (country 唔夠先補)
        if len(country_sources) < 6:
            for region in sorted(regions):
                for s in self.registry.select(region=region, limit=8):
                    if s.source_id not in seen:
                        region_sources.append(s)
                        seen.add(s.source_id)

        # 修真 09-04: 分組 sort — country 源永遠行先 (唔可以畀
        # region fallback 嘅高 priority 撈亂), 組內先排 priority
        country_sources.sort(key=lambda s: s.priority, reverse=True)
        region_sources.sort(key=lambda s: s.priority, reverse=True)
        selected = country_sources + region_sources
        return {"query": query, "mode": "regional", "regions": sorted(regions),
                "countries": sorted(countries), "languages": sorted(languages),
                "sources": selected[:10]}


if __name__ == "__main__":
    registry = SourceRegistry()
    print("COVERAGE:", json.dumps(registry.coverage(), ensure_ascii=False))
    router = GlobalQueryRouter(registry)
    r1 = router.route("What is happening in Japanese AI robotics?")
    print("JP ROUTE:", [s.source_id for s in r1["sources"]])
    r2 = router.route("What are the latest changes in AI regulation?")
    print("GLOBAL ROUTE:", [s.source_id for s in r2["sources"]])
