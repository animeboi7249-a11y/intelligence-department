# auto_task_generation.py — Phase C (Commander 2026-08-30): AI 自動立案
# 新聚落 (Phase B 偵測) -> LLM 命名 (OP-XXX) + 關聯分析
# -> 警報俾 Commander [Y/N] -> Y = 升一級監控 + QUBO 點火 (authorize_task)
import asyncio
import json
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PENDING = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "data", "pending_tasks.json")

NAME_PROMPT = """[OP-GLOBAL-SENTINEL 自動立案]
圖譜中自動生成了一個高密度異常聚落, 請分析佢哋嘅關聯, 並為其命名。
MEMBERS: {members}
輸出 JSON only: {{"task_name": "OP-XXX-CRISIS", "description": "<=40字, 佢哋之間嘅物理關聯"}}"""


def _llm_name(members: list) -> dict:
    from intel_llm import IntelLLMClient
    client = IntelLLMClient(api_key=IntelLLMClient.resolve_api_key())

    async def _go():
        raw = await client._raw_generate(NAME_PROMPT.format(members=", ".join(members)),
                                         max_tokens=120)
        s = raw[raw.find("{"): raw.rfind("}") + 1]
        return json.loads(s)

    try:
        return asyncio.run(_go())
    except Exception:
        return {"task_name": f"OP-CLUSTER-{len(members)}N", "description": "LLM 命名失敗, 自動編號"}


def register_pending(cluster: dict, task_name: str = None,
                     keywords: list = None, reasoning: str = None) -> dict:
    """立案: 寫 pending_tasks.json (等 Commander Y/N)。
    task_name 俾 SNIPER 鑑定出嘅 auto_task_id (冇就 LLM 命名 fallback)。"""
    if not task_name:
        named = _llm_name(cluster["members"])
        task_name = named.get("task_name", f"OP-CLUSTER-{cluster['size']}N")[:40]
        reasoning = reasoning or named.get("description", "")[:80]
    task = {
        "task_name": task_name[:40],
        "description": reasoning or ""[:80],
        "members": cluster["members"],
        "size": cluster["size"],
        "keywords": keywords or [],
        "status": "PENDING_AUTHORIZATION",
        "detected_at": datetime.now().isoformat(),
    }
    pending = []
    if os.path.exists(PENDING):
        try:
            pending = json.load(open(PENDING, encoding="utf-8"))
        except Exception:
            pending = []
    pending.append(task)
    with open(PENDING, "w", encoding="utf-8") as f:
        json.dump(pending, f, ensure_ascii=False, indent=1)
    return task


def process_new_clusters(new_clusters: list) -> list:
    """新聚落 -> 立案 (每個未重複嘅聚落)。回傳立案咗嘅任務。"""
    existing = set()
    if os.path.exists(PENDING):
        try:
            for t in json.load(open(PENDING, encoding="utf-8")):
                existing.add(frozenset(t.get("members", [])))
        except Exception:
            pass
    created = []
    for c in new_clusters:
        if frozenset(c["members"]) in existing:
            continue
        created.append(register_pending(c))
    return created


if __name__ == "__main__":
    # 測試: 直接俾一個聚落
    t = register_pending({"members": ["Antimony", "DLA", "Export License", "Prices", "Smelter"],
                          "size": 5})
    print(json.dumps(t, ensure_ascii=False, indent=1)[:400])
