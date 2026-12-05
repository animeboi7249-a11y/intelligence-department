# entity_canonical.py — 實體歸一 (Commander 2026-09-03 GO #5 根治)
# 織網建 node 前 normalize — USA/US/UNITED STATES 唔會再分開生
import re

# ISO 3166 alpha-2/3 -> 英文全名 (主權國, 部門用主要國家)
_ISO_MAP = {
    # alpha-3
    "USA": "UNITED STATES", "US": "UNITED STATES", "U.S.": "UNITED STATES",
    "CAN": "CANADA", "CA": "CANADA",
    "GBR": "UNITED KINGDOM", "UK": "UNITED KINGDOM", "GB": "UNITED KINGDOM",
    "IRN": "IRAN", "IRQ": "IRAQ", "ISR": "ISRAEL", "JOR": "JORDAN",
    "SYR": "SYRIA", "LBN": "LEBANON", "ARE": "UNITED ARAB EMIRATES",
    "SAU": "SAUDI ARABIA", "TUR": "TURKEY", "RUS": "RUSSIA",
    "CHN": "CHINA", "IND": "INDIA", "PAK": "PAKISTAN", "AFG": "AFGHANISTAN",
    "UKR": "UKRAINE", "DEU": "GERMANY", "FRA": "FRANCE",
    "ITA": "ITALY", "ESP": "SPAIN", "JPN": "JAPAN", "KOR": "SOUTH KOREA",
    "PRK": "NORTH KOREA", "AUS": "AUSTRALIA", "NGA": "NIGERIA",
    "EGY": "EGYPT", "ZAF": "SOUTH AFRICA", "BRA": "BRAZIL",
    "MEX": "MEXICO", "ARG": "ARGENTINA", "NLD": "NETHERLANDS",
    "POL": "POLAND", "SWE": "SWEDEN", "NOR": "NORWAY", "DNK": "DENMARK",
    "GRC": "GREECE", "PRT": "PORTUGAL", "IRL": "IRELAND", "BEL": "BELGIUM",
    "CHE": "SWITZERLAND", "AUT": "AUSTRIA", "CZE": "CZECHIA",
    "HUN": "HUNGARY", "ROU": "ROMANIA", "BGR": "BULGARIA", "FIN": "FINLAND",
    "NZL": "NEW ZEALAND", "VNM": "VIETNAM", "THA": "THAILAND",
    "IDN": "INDONESIA", "MYS": "MALAYSIA", "SGP": "SINGAPORE",
    "PHL": "PHILIPPINES", "MMR": "MYANMAR", "KHM": "CAMBODIA",
    "LAO": "LAOS", "BGD": "BANGLADESH", "NPL": "NEPAL", "LKA": "SRI LANKA",
    "TWN": "TAIWAN", "HKG": "HONG KONG", "KAZ": "KAZAKHSTAN",
    "ISL": "ICELAND", "MLT": "MALTA", "CYP": "CYPRUS", "EST": "ESTONIA",
    "LVA": "LATVIA", "LTU": "LITHUANIA", "SVK": "SLOVAKIA",
    "SVN": "SLOVENIA", "HRV": "CROATIA", "BIH": "BOSNIA AND HERZEGOVINA",
    "SRB": "SERBIA", "ALB": "ALBANIA", "MKD": "NORTH MACEDONIA",
    "MNE": "MONTENEGRO", "GEO": "GEORGIA", "ARM": "ARMENIA",
    "AZE": "AZERBAIJAN", "TJK": "TAJIKISTAN", "UZB": "UZBEKISTAN",
    "TKM": "TURKMENISTAN", "KGZ": "KYRGYZSTAN", "MNG": "MONGOLIA",
    "LBY": "LIBYA", "DZA": "ALGERIA", "MAR": "MOROCCO", "TUN": "TUNISIA",
    "SDN": "SUDAN", "ETH": "ETHIOPIA", "KEN": "KENYA", "UGA": "UGANDA",
    "TZA": "TANZANIA", "AGO": "ANGOLA", "MOZ": "MOZAMBIQUE",
    "GHA": "GHANA", "CIV": "IVORY COAST", "SEN": "SENEGAL", "CMR": "CAMEROON",
    "MLI": "MALI", "NER": "NIGER", "BFA": "BURKINA FASO", "TCD": "CHAD",
    "SOM": "SOMALIA", "YEM": "YEMEN", "OMN": "OMAN", "QAT": "QATAR",
    "KWT": "KUWAIT", "BHR": "BAHRAIN", "CUB": "CUBA", "VEN": "VENEZUELA",
    "COL": "COLOMBIA", "PER": "PERU", "CHL": "CHILE", "ECU": "ECUADOR",
    "BOL": "BOLIVIA", "PRY": "PARAGUAY", "URY": "URUGUAY", "GTM": "GUATEMALA",
    # 常見 GDELT 形態
    "SYRIAN": "SYRIA", "IRANIAN": "IRAN", "ISRAELI": "ISRAEL",
    "PALESTINIAN": "PALESTINE", "RUSSIAN": "RUSSIA", "CHINESE": "CHINA",
    "AMERICAN": "UNITED STATES", "IRAQI": "IRAQ", "AFGHAN": "AFGHANISTAN",
    "PAKISTANI": "PAKISTAN", "UKRAINIAN": "UKRAINE", "TURKISH": "TURKEY",
    "SAUDI": "SAUDI ARABIA", "EGYPTIAN": "EGYPT", "JORDANIAN": "JORDAN",
    "LEBANESE": "LEBANON", "YEMENI": "YEMEN", "LIBYAN": "LIBYA",
    "SUDANESE": "SUDAN", "ETHIOPIAN": "ETHIOPIA", "SOMALI": "SOMALIA",
    "NIGERIAN": "NIGERIA", "KENYAN": "KENYA", "SOUTH KOREAN": "SOUTH KOREA",
    "NORTH KOREAN": "NORTH KOREA", "JAPANESE": "JAPAN", "GERMAN": "GERMANY",
    "FRENCH": "FRANCE", "SPANISH": "SPAIN", "ITALIAN": "ITALY",
    "CANADIAN": "CANADA", "BRITISH": "UNITED KINGDOM", "AUSTRALIAN": "AUSTRALIA",
    "INDIAN": "INDIA", "VIETNAMESE": "VIETNAM", "THAI": "THAILAND",
    "INDONESIAN": "INDONESIA", "MALAYSIAN": "MALAYSIA",
}

# GDELT 機器 artifact — 唔應該入圖 (feed 標籤等)
_ARTIFACTS = {"GDELT-Q", "GDELT-Q4", "Q4", "N/A", "NA", "UNKNOWN", "NONE"}


def normalize_entity_name(name: str) -> str:
    """織網前 normalize: strip GDELT 前綴 -> trim -> 查 ISO/形態 map -> 大寫。
    (修真 09-03 #2: [GDELT-Q4] 前綴係 QuadClass 標籤 — strip 唔係 blank —
    Q4 係真衝突事件 (有 url), 唔係 artifact!)"""
    if not name:
        return name
    n = re.sub(r"\s+", " ", str(name).strip())
    # strip 標題前綴 ([GDELT-Q4] / [GDELT] 喺最前)
    n = re.sub(r"^\[GDELT(?:-Q\d)?\]\s*", "", n, flags=re.I).strip()
    if not n:
        return ""  # 前綴-only — caller skip
    upper = n.upper()
    if upper in _ARTIFACTS:
        return ""
    canon = _ISO_MAP.get(upper) or _ISO_MAP.get(n)
    if canon:
        return canon
    # 一般主體 (總統/政府/公司等) — 大寫統一 (case 變體合併)
    return n.upper()


def is_artifact(name: str) -> bool:
    """淨前綴 (無 actor) 先係 artifact — [GDELT-Q4] PRISON 唔係 (有 actor)。"""
    n = (name or "").strip()
    if not n:
        return True
    stripped = re.sub(r"^\[GDELT(?:-Q\d)?\]\s*", "", n, flags=re.I).strip()
    if not stripped:  # 前綴-only
        return True
    return stripped.upper() in _ARTIFACTS


if __name__ == "__main__":
    for t in ["USA", "US", "U.S.", "IRN", "CAN", "syrian army", "Samsung",
              "GDELT-Q4", "UNITED STATES", "NIGERIA"]:
        r = normalize_entity_name(t)
        print(f"  '{t}' -> '{r}'")
