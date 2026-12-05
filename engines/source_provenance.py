# source_provenance.py — 來源性質地圖 (Commander 2026-09-03: 識別 propaganda)
# 標籤「來源性質」— 唔係判每篇係咪 propaganda (嗰個係 A1/LLM 嘅工作);
# 係俾分析層知道: 呢單新聞嚟自邊類媒體。
#   state_media        — 國家直接擁有/控制 (政府喉舌級)
#   state_backed       — 政府關連但編輯部較獨立
#   public_broadcaster — 公共廣播 (政府資助但編輯獨立 — BBC/NHK 模式)
#   government         — 政府自身發佈 (修真 09-04: 官方網站/部會 —
#                        primary evidence 級 — 唔係喉舌媒體! A1 唔應該
#                        當 propaganda 降信心)
#   independent        — 獨立商業媒體
#   wire               — 通訊社
#   unknown            — 未分類

PROVENANCE = {
    # ===== 國家喉舌 (state_media) =====
    "people.com.cn": "state_media",      # 人民網
    "globaltimes.cn": "state_media",     # 環球時報
    "xinhuanet.com": "state_media",      # 新華社
    "tass.com": "state_media",           # 俄新社塔斯
    "rt.com": "state_media",             # RT (克里姆林宮國際喉舌)
    "arabic.rt.com": "state_media",
    "sputniknews": "state_media",        # 衛星社
    "aa.com.tr": "state_media",          # 土耳其 Anadolu (國營)
    "press.tv": "state_media",           # 伊朗 PressTV
    "farsnews": "state_media",           # 伊朗法爾斯
    "cgtn": "state_media",               # 央視國際
    "cctv": "state_media",
    "vnexpress.net": "state_backed",     # 越南官媒集團
    "globaltimes": "state_media",
    # ===== 政府關連 (state_backed) =====
    "zaobao.com.sg": "state_backed",     # 聯合早報 (新加坡政府控股)
    "alarabiya.net": "state_backed",     # 沙特 Al Arabiya
    "aljazeera.net": "state_backed",     # 卡塔爾半島
    "almayadeen.net": "state_media",     # 黎巴嫩真主黨關連
    "presstv": "state_media",
    # ===== 通訊社 (wire — 商業) =====
    "reuters.com": "wire",
    "apnews.com": "wire",
    "afp.com": "wire",
    "bloomberg.com": "wire",
    "dpa": "wire",
    "kyodonews": "wire",
    # ===== 官方通訊社 (state_wire — 政府控制嘅通訊社, 喉舌級 framing) =====
    "tass.com": "state_wire",            # 塔斯 (俄)
    "xinhuanet.com": "state_wire",       # 新華 (中)
    "yna.co.kr": "state_wire",           # 韓聯社 (韓 — 半官方)
    "cna.com.tw": "state_wire",          # 中央社 (台 — 半官方)
    "noticias": "wire",
    # ===== 獨立商業 (independent) =====
    "cnn.com": "independent",
    "theguardian.com": "independent",
    "nytimes.com": "independent",
    "wsj.com": "independent",
    "ft.com": "independent",
    "nikkei.com": "independent",
    "asahi.com": "independent",
    "chosun.com": "independent",
    "donga.com": "independent",
    "yomiuri.co.jp": "independent",
    "sankei.com": "independent",
    "lemonde.fr": "independent",
    "lefigaro.fr": "independent",
    "liberation.fr": "independent",
    "spiegel.de": "independent",
    "faz.net": "independent",
    "welt.de": "independent",
    "elpais.com": "independent",
    "clarin.com": "independent",
    "eluniversal.com.mx": "independent",
    "folha.uol.com.br": "independent",
    "ansa.it": "independent",
    "kommersant.ru": "independent",
    "rbc.ru": "independent",
    "vedomosti.ru": "independent",
    "vnexpress.net": "state_backed",
    "kompas.com": "independent",
    "scmp.com": "state_backed",        # 南華早報 (阿里巴巴控股)
    "thestar.com.my": "state_backed",
    # ===== 公共廣播 (public_broadcaster) — 大路 =====
    "bbc.com": "public_broadcaster",
    "bbc.co.uk": "public_broadcaster",
    "bbci.co.uk": "public_broadcaster",  # 修真 09-04: feeds.bbci.co.uk (RSS 子域)
    "nhk.or.jp": "public_broadcaster",
    "abc.net.au": "public_broadcaster",
    "rfi.fr": "public_broadcaster",
    "dw.com": "public_broadcaster",
    "france24.com": "public_broadcaster",
    "rthk.hk": "public_broadcaster",
    # ===== 政府關連 (state_backed) =====
    "zaobao.com.sg": "state_backed",
    "alarabiya.net": "state_backed",
    "aljazeera.net": "state_backed",
    "cn.nikkei.com": "state_backed",   # 日經中文 (獨立日經 — 修正: independent)
    # ===== 政府自身 (government) — 修真 09-04 — primary 級 =====
    "gov.cn": "government",            # 中國政府網
    "kantei.go.jp": "government",      # 日本首相官邸
    "digital.go.jp": "government",     # 日本數碼廳
    "korea.kr": "government",          # 韓國政府
    "india.gov.in": "government",      # 印度政府
    "rbi.org.in": "government",        # 印度儲備銀行
    "isro.gov.in": "government",       # ISRO
    "gov.sg": "government",            # 新加坡政府
    "mas.gov.sg": "government",        # MAS
    "commission.europa.eu": "government",  # 歐盟委員會
    "ecb.europa.eu": "government",     # 歐洲央行
    "europa.eu": "government",         # Eurostat 等
    "gov.il": "government",            # 以色列政府
    "u.ae": "government",              # UAE 政府
}

# 中文/日文/韓文源嘅修正 (cn.nikkei.com 係日經中文版 — 獨立)
PROVENANCE["cn.nikkei.com"] = "independent"

# 語言偵測 (feed 名 [xx] 標記 → 語言)
def feed_language(feed_name: str) -> str:
    import re
    m = re.search(r"\[([a-z]{2}(?:-[A-Z]{2})?)\]", feed_name or "")
    return m.group(1) if m else "en"


def provenance_of_url(url: str) -> str:
    """由 URL 判斷來源性質 (domain 匹配)。"""
    for domain, prov in PROVENANCE.items():
        if domain in (url or "").lower():
            return prov
    # 知名獨立媒體 → independent
    return "unknown"


def provenance_of_feed(feed_name: str, url: str) -> str:
    """Feed 級判斷 — URL domain 精確 match 優先, 再 feed 名 (全 domain)。"""
    # 修真 09-04: URL 優先 (精確!) — 之前 name-match 用單一 segment
    # ("cn") 會誤中 cn.nikkei.com 嘅 independent → gov.cn 分錯類
    from_prov = provenance_of_url(url)
    if from_prov != "unknown":
        return from_prov
    n = (feed_name or "").lower().replace(" ", "")
    for domain, prov in PROVENANCE.items():
        if domain in n:
            return prov
    return "unknown"
