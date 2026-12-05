#!/usr/bin/env python3
"""
A/B test: DeepSeek (現有) vs Qwen2.5-7B local — Agent 05 falsifier 一致率
READ-ONLY: 攞 40 個真實 untagged GDELT items, 同一個 AGENT_05 prompt 各自判,
compare VERIFIED/FALSIFIED 一致率。>90% agreement 先考慮切 local。
"""
import json
import re
import sqlite3
import sys
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from int_05b_nli_falsifier import AGENT_05_FALSIFIER_PROMPT

OLLAMA = "http://localhost:11434/api/chat"
MODEL = "qwen2.5:7b-instruct-q4_K_M"

def pick_items(n=40):
    conn = sqlite3.connect("data/tactical_audit.db")
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        "SELECT item_id, title, url, content FROM wm_archive "
        "WHERE category='GDELT' AND (tags IS NULL OR tags='') "
        "ORDER BY fetched_utc DESC LIMIT ?", (n,)).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def domain_of(url):
    m = re.search(r"https?://([^/]+)", url or "")
    return m.group(1) if m else ""

def build_prompt(item):
    # 修真 09-07: prompt 含 JSON braces — .format() 會 KeyError, 用 .replace()
    return (AGENT_05_FALSIFIER_PROMPT
            .replace("{source_domain}", domain_of(item["url"]))
            .replace("{tag_conflicts}", "none")
            .replace("{raw_feed_content}", f"TITLE: {item['title']}\n{item['content']}"))

def ask_deepseek(prompt):
    from intel_llm import IntelLLMClient
    import asyncio
    client = IntelLLMClient(api_key=IntelLLMClient.resolve_api_key())
    raw = asyncio.run(client._raw_generate(prompt, max_tokens=400))
    return raw

def ask_qwen(prompt):
    body = json.dumps({
        "model": MODEL,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
        "options": {"temperature": 0.0, "num_predict": 400},
    }).encode()
    req = urllib.request.Request(OLLAMA, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        d = json.loads(r.read())
    return d.get("message", {}).get("content", "")

def parse_status(raw):
    if not raw:
        return None, None
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None, None
    try:
        d = json.loads(m.group(0))
        st = d.get("status")
        # 修真 09-07: Qwen 有時輸出 "status": "'VERIFIED'" (多餘單引號)
        if isinstance(st, str):
            st = st.strip().strip("'\"")
        return st, d.get("contradiction")
    except Exception:
        return None, None

def main():
    items = pick_items(40)
    print(f"A/B test: {len(items)} items | {MODEL} vs DeepSeek\n")
    agree = disagree = ds_only = qw_only = 0
    details = []
    for i, it in enumerate(items, 1):
        prompt = build_prompt(it)
        try:
            ds_raw = ask_deepseek(prompt)
        except Exception as e:
            ds_raw = f"ERROR {e}"
        try:
            qw_raw = ask_qwen(prompt)
        except Exception as e:
            qw_raw = f"ERROR {e}"
        ds_st, _ = parse_status(ds_raw)
        qw_st, _ = parse_status(qw_raw)
        ds_v = ds_st == "VERIFIED"
        qw_v = qw_st == "VERIFIED"
        if ds_st and qw_st:
            if ds_v == qw_v:
                agree += 1
                mark = "AGREE"
            else:
                disagree += 1
                mark = "DIFF "
        elif ds_st and not qw_st:
            ds_only += 1
            mark = "QW-NOPARSE"
        elif qw_st and not ds_st:
            qw_only += 1
            mark = "DS-NOPARSE"
        else:
            mark = "BOTH-NOPARSE"
        details.append((i, it["title"][:60], mark, ds_st, qw_st))
        print(f"[{mark}] #{i} DS={ds_st} QW={qw_st} | {it['title'][:55]}")

    judged = agree + disagree
    print("\n=== 結果 ===")
    print(f"雙方 parse 到: {judged}/{len(items)}")
    if judged:
        print(f"一致率: {agree}/{judged} = {100.0*agree/judged:.1f}%")
        print(f"分歧: {disagree}")
    print(f"Qwen parse 失敗: {ds_only} | DeepSeek parse 失敗: {qw_only}")
    with open("data/ab_test_falsifier.json", "w", encoding="utf-8") as f:
        json.dump({"items": len(items), "agree": agree, "disagree": disagree,
                   "ds_parse_fail": qw_only, "qw_parse_fail": ds_only, "details": details},
                  f, ensure_ascii=False, indent=2)
    print("details -> data/ab_test_falsifier.json")

if __name__ == "__main__":
    main()
