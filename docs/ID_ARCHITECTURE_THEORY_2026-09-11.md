# INTEL DEPARTMENT (ID) — 結構 · 理論 · 運作

日期: 2026-09-11
來源: 實測 — 147 個模組 + 6 個 SQLite DB + Neo4j + 13 個 cron 嘅實際 code 同 data
原則: 呢份文件只寫「code 真係做嘅嘢」,唔寫「應該做嘅嘢」。設計意圖 vs 實際狀態會分開標明。

---

# 第 1 部分:呢個部門係咩

## 1.1 一句話

ID 係一個**冇 LLM 都可以行**嘅情報處理系統:由 11 個公開免費數據源採集 → 機械驗證 → 拓撲/因果分析 → 認知分層輸出。

## 1.2 三層架構

```
┌─────────────────────────────────────────────────────────┐
│  LAYER 3: 認知層 (Final Spark)                          │
│  FACT / INFERENCE / ASSESSMENT / UNKNOWN 分離            │
│  Commander 報告 (唔混寫事實同推論)                       │
├─────────────────────────────────────────────────────────┤
│  LAYER 2: 分析層 (6 個引擎)                             │
│  QUBO (假說排序) · TE (因果) · 拓撲 (異常)               │
│  Evidence Gate (驗證) · Calibration (斷路器) · SNIPER    │
├─────────────────────────────────────────────────────────┤
│  LAYER 1: 採集層 (11 源,全免費)                         │
│  GDELT · WM 440 feeds · 價格 · FRED · UCDP · OFAC        │
│  電纜 · GSCPI · Playwright 獵人 · X sensor · 社交        │
└─────────────────────────────────────────────────────────┘
```

## 1.3 組織 (誠實版)

```
Commander
   │  (Telegram DM)
   ▼
ID manager  (部門經理 — <redacted>)
   │  · 唯一對外窗口
   │  · 只可以開 kanban board task,唔可以直接控制部門
   │  · 唔可以自己落手分析 (定義上係經理唔係分析員)
   ▼
部門 agents 00A-08 (經 board task 派單)
```

**重要事實 (2026-08-30 handover 確認):**
```
部門系統唔喺 ID manager profile — 全部喺operator profile:
  scripts/intel_dept/          147 個模組
  主 cron 系統                 13 個 job
  Neo4j (bolt://localhost:7687)
  data/*.db                    6 個 SQLite

ID manager profile 只有報告腳本。所以 ID manager scan 唔到 = 正常。
```

---

# 第 2 部分:六個分析引擎 — 理論 + 實際實現

## 2.1 QIA / QUBO — 假說排序

**理論基礎:** QUBO (Quadratic Unconstrained Binary Optimization)

```
目標:  min  E(x) = Σ_i Q_ii·x_i  +  Σ_{i<j} Q_ij·x_i·x_j
       x ∈ {0,1}^n

呢個係 NP-hard 組合優化。量子啟發 (quantum-inspired) 嘅解法係用
量子物理概念嘅古典近似:
  · Simulated Bifurcation (SB) — 由量子絕熱定理啟發
  · Simulated Annealing (SA) — 由量子退火概念啟發
兩者都行喺 GPU/CPU 上,唔需要真 QPU。
```

**ID 嘅實際實現 (int_03b_ach.py — ACH = Analysis of Competing Hypotheses):**

```
Step 1: NLI 兼容矩陣 (build_compatibility_matrix)
        對每對 (evidence, hypothesis) 用 NLI model 判斷:
          entailment >= 0.75     → +1.0
          contradiction >= 0.75  → -1.0
          其餘 (neutral)         →  0.0
        NLI 失敗 → 全 0 (fail-open,唔會因為 model 死而阻斷分析)

Step 2: 建 QUBO 矩陣 (build_qubo_matrix)

Step 3: 求解 — 三條路 (solve_qubo_*):
        ① SB-CUDA:         1500 steps × 64 並行 trials → 取最低能量
        ② TC-FP16:         Tensor Core FP16 並行
        ③ best_of_both():  兩者並行跑,取最佳 (≈400ms)

Step 4: 排序信心 (solve_ach_qubo_vectorized)

Step 5: 雙軌信心錨定 (evaluate_dual_track_confidence)
        final = min(llm_confidence, qubo_score)
        drift = |llm − qubo| > 0.20 → 觸發紅隊審查 (幻覺訊號)
```

**為何要 QUBO 而唔係直接排序:**
```
假說之間唔係獨立 — 佢哋互相競爭同一批證據。
線性評分會當「證據 A 支持假說 1」同「證據 A 支持假說 2」係兩件獨立事。
QUBO 嘅二次項捕捉「同一證據唔可能同時支持兩個互斥假說」呢種約束。
```

**實測限制 (skill 記錄,RTX 5060):**
```
· 大 Q 值 (±500) → SB 積分 overflow → NaN → 全零解 (靜默垃圾)
  → 必須 Q = Q / max|Q| 正規化
· 細矩陣 smoke test 證明唔到嘢 (「跑得快」唔等於「解得好」)
· 必須做 hard-instance A/B 對比 dimod 參考值
```

---

## 2.2 Transfer Entropy (TE) — 因果方向

**理論基礎:**

```
Transfer Entropy T(X→Y) 量度「知道 X 嘅過去,對預測 Y 有幾多額外資訊」:

  T(X→Y) = Σ p(y_{t+1}, y_t^{(k)}, x_t^{(l)}) · log₂ [ p(y_{t+1} | y_t^{(k)}, x_t^{(l)})
                                                    ─────────────────────────────────
                                                          p(y_{t+1} | y_t^{(k)}) ]

意義:
  · 唔係 correlation (相關) — 係 directed information flow (有向資訊流)
  · X→Y 唔等於 Y→X (有方向)
  · 可以分辨「根源」同「症狀」
```

**ID 嘅實際實現 (te_estimator_v1_ironclad.py):**

```
流程:
  1. build_grid()        — 建統一時間格 (step_hours)
  2. align_pair()        — 對齊兩個 series
  3. quantile_edges()    — 分位數分箱 (自適應)
  4. discretize()        — 連續值 → 離散狀態
  5. build_embedding()   — 建 lag + history 嵌入
  6. discrete_te()       — plug-in 估計 (numpy 向量化 counting)
  7. matrix_det()        — Gaussian TE 版本 (協方差行列式)
                           用 ridge 正則化對角線

兩種估計方法:
  · Discrete TE: 直方圖/plug-in (非參數)
    修真 09-03 (Commander Optimise): dict-of-tuples loop → np.unique bincount
    (O(n) numpy) — 同一公式,同一 grouping,結果 bit-identical
  · Gaussian TE: 1/2·log(det(Σ)/...) — 假設聯合高斯,解析解
```

**用途:** te_delta 調制 QUBO 邊權重 (int_03b_ach_dynamic.py TeRouter Phase 2)。

**輸出位置:** `te_temporal_observations` (5,355 rows) + `te_series_registry` (31 series)。

---

## 2.3 拓撲 / Sentinel — 結構異常偵測

**理論基礎:**

```
將事件實體當做圖論節點,共現當做邊:

  χ(r) = V − E        (Euler characteristic — 圖嘅「形狀」)
  
  拓撲變化 = 結構變化:
    · 新連線暴增 → 局面重組 (危機前兆)
    · 聚落出現/消失 → 聯盟形成/瓦解
    · hub 節點 (高 degree) → 關鍵實體

  Louvain 演算法 = 社群偵測 (community detection)
    最大化 modularity Q = (1/2m)·Σ[A_ij − k_i·k_j/2m]·δ(c_i, c_j)
```

**ID 嘅實際實現 (daemon_sentinel.py + int_00s_shadow_sentinel.py + sentinel_sniper.py):**

```
1. 吞噬 (每 60s 檢查 lastupdate.txt — MD5 變更 = 新 15 分鐘封包)
   → GDELT events + GKG

2. 織網: ShadowNode 節點 + SHADOW_CO_OCCURS 邊 (Neo4j)
   Cypher: MATCH (a:ShadowNode)-[r:SHADOW_CO_OCCURS]->(b:ShadowNode)
           WHERE r.weight >= $th AND r.last_seen >= ...

3. 爆發偵測: EDGE_BURST_THRESHOLD = 50
   (24 小時內連線數暴增 50 → 觸發)

4. 聚落掃描: Louvain — 每 4 個新檔 (約 1 小時) 掃一次
   (唔係每次都跑 — 省 CPU,Commander 09-01 優化)

5. SNIPER-V1 鑑定 (sentinel_sniper.py):
   聚落 → 機械前置 → LLM JSON 判詞 → 真危機 → 升格 Entity
   (有 6 小時 verdict cache,避免重複判斷同一聚落)

6. 自動立案 → pending_tasks.json → 經 ID manager bot 送警報俾 Commander
   格式: 🚨【全局拓撲異動警告】+ OP-AUTO-XXX + [Y/N]
```

**關鍵設計原則 (evidence_integrity_gate.py 明文):**
```
「high topology weight、high degree、community、burst、TE、QUBO score
  都不能單獨作為 truth evidence。」

即係:拓撲異常 ≠ 事實。佢係「值得調查嘅訊號」,要另外驗證。
```

---

## 2.4 Evidence Integrity Gate — 證據驗證

**理論基礎:** 每條證據要有:
```
· 可追溯來源 (source_url + domain)
· 內容雜湊 (content hash — 防篡改)
· 生命周期狀態 (PENDING → VERIFIED / REJECTED)
· 觀察期 (MIN_OBSERVATION_HOURS — 防即時誤判)
· 實體正規化 (normalize_entity / action / url)
```

**實際實現 (evidence_integrity_gate.py, 35K):**

```
正規化層:
  normalize_text()     — 統一文字
  normalize_entity()   — 實體名標準化
  normalize_action()   — 動作標準化
  normalize_url()      — URL 標準化
  source_domain()      — 抽 domain (真源判斷)

雜湊層:
  sha256_hex() / make_content_hash()  — 內容指紋
  sha256_short(value, length=32)

狀態機:
  validation_state: VERIFIED / REJECTED / PENDING
  MIN_OBSERVATION_HOURS — 未夠觀察期唔可以升格

升格:
  promote_event_to_neo4j() — 通過驗證先可以入 Neo4j 圖
```

**DB:** `evidence_integrity.db` (36.4 MB)
**證據數:** evidence_registry 9,824 VERIFIED + 10,271 PENDING

---

## 2.5 Calibration — 動態斷路器

**理論基礎:** 系統要知道「自己幾時唔可靠」。

```
3σ 斷路器 (統計過程控制):
  expected_p = 平均預測信心
  actual_p   = 實際命中率
  偏差 > 3σ → 系統唔可靠 → 隔離

隔離狀態 (QUARANTINED):
  · 所有新信心封頂 0.30
  · 加標籤 (唔可以當正常輸出)
  · 唔係「淨係 log」— 係真隔離 (Commander 明確要求)
```

**實際實現 (int_09_calibration.py):**

```python
self.quarantined = False    # 3σ 斷路器狀態 (QIA 能量狀態機)
# QUARANTINED 期間所有信心封頂 0.30 + 標籤
# 等數據:有效裁決 N < 10 → 未夠樣本,唔觸發
```

**相關:** `intel_calibration_registry.py` (25K), `watcher_canary` (8 rows — 金絲雀測試), `watcher_adjudications` (19 rows)。

---

## 2.6 Final Spark — 認知分層

**理論基礎:** 唔可以將「事實」同「推論」混寫。

```
四層輸出:
  FACT        — 有 VERIFIED 證據支持,可溯源
  INFERENCE   — 由事實推導,標明推理鏈
  ASSESSMENT  — 主觀判斷,標明信心
  UNKNOWN     — 唔知 (誠實講唔知,唔填補)

原則: 「唔知 = 誠實講唔知。證據 > 信心。」
```

**實際實現:**

```
fs10_final_spark.py (13K):
  build_prefinal()              — 建 pre-final 狀態
  prefinal_to_final()           — 升格
  fact_inference_separation()   — 分離事實同推論
  render_commander_brief()      — 出 Commander 簡報

3 個階段 (phase3/4 + 10_1/10_2):
  phase3_engine_fusion.py       — 引擎融合 (53K)
  phase4_redteam_upgrade.py     — 紅隊升級 (29K)
  10_1_commander_view.py        — Commander 視圖 (32K)
  10_2_judgment_consolidation   — 判斷整合 (27K)

Final Spark P10 實測:
  evidence=8 hypotheses=11 red_team=16 judgments=5
  conf_changes=3 provenance=19
  valid=True · errors=0 · warnings=0
  Kill-switch: 3 obs + 8 NONE_IDENTIFIED
```

---

# 第 3 部分:數據層

## 3.1 SQLite (6 個 DB)

```
id_nextgen.db (198 MB) ← 核心
  id_ng_contradiction      92,851  矛盾對 (QUBO 選出)
  id_ng_world_state         1,081  世界狀態
  id_ng_development           864  發展事件
  id_ng_hypothesis            275  假說
  id_ng_information_target    164  資訊目標
  id_ng_run                    91  執行記錄

tactical_audit.db (118 MB)
  wm_archive               85,108  World Monitor 檔案
  token_budget_reservations 50,838  預算預留
  audit_events             49,999  審計事件
  te_temporal_observations  5,355  TE 時序觀測
  red_team_attacks            325  紅隊攻擊
  indicator_registry          239  指標註冊
  intel_archive               126  情報檔案
  pipeline_execution           36  執行記錄
  te_series_registry           31  TE series
  watcher_adjudications        19  裁決
  watcher_canary                8  金絲雀
  pipeline_failures             6  失敗記錄
  sensor_health                 3  感應器健康

evidence_integrity.db (36 MB) 證據完整性
state.db (327 MB)             session/messages (唔係情報數據)
intel_mgr_qia.db (5.2 MB)      QIA memory
```

## 3.2 Neo4j (圖資料庫)

```
bolt://localhost:7687
用途: Entity + Shadow 圖
節點: Entity (已驗證實體) + ShadowNode (未驗證共現)
關係: SHADOW_CO_OCCURS (帶 weight + last_seen)
實測: ~2,173 nodes
查詢語言: Cypher
特殊: Neo4j 5 用 COUNT{(n)--()} 計 degree (舊 syntax 唔 work)
```

---

# 第 4 部分:實際運作流程

## 4.1 採集 → 分析 → 輸出

```
① 採集 (每 15 分鐘 - 每週,視源而定)
   GDELT export · GDELT GKG · WM 440 feeds · 價格 · FRED
   UCDP · OFAC · 電纜 · GSCPI · Playwright 獵人 · X sensor
   ↓
② 機械讀源 (wm_source_reading.py)
   日期優先序: pubDate (RSS) > URL 內嵌 > 內容日期
   標記: archival material / stale
   ↓
③ 織網 (ShadowNode + edges) → Neo4j
   ↓
④ 爆發偵測 (edge weight >= 50 於 24h) → Louvain 聚落
   ↓
⑤ SNIPER 鑑定 → 真危機 → 升格 Entity
   ↓
⑥ 自動立案 → pending_tasks.json → 警報
   ↓
⑦ 證據驗證 (Evidence Gate) → VERIFIED / REJECTED / PENDING
   ↓
⑧ 假說排序 (QUBO / ACH) + 因果 (TE)
   ↓
⑨ 紅隊攻擊 (int_05_red_team + NLI falsifier)
   ↓
⑩ Final Spark 認知分層 → 報告
```

## 4.2 Cron 時間表 (13 個,實測狀態)

```
啟用中:
  ID manager 3h ingest           dept_ingest_3h.py
  ID manager 06:00 合併           dept_0600.py
  ID manager 哨兵 watchdog        dept_sentinel_watchdog.py
  ID manager 預算 watchdog        dept_budget_watchdog.py
  ID manager 校準                 dept_calibration.py
  ID manager 每日世界情報報告       dept_daily_report.py
  ID manager 每日部門報告          manager_status_report.py
  ID manager review priority 09:05 dept_review.py
  ID manager watcher 06:00        intel_dept/wm_watcher_cron.py

已停用 (0-LLM lock):
  ID manager 6h 主線              dept_main_6h.py
  ID manager 30min 合併           dept_30m.py
  ID manager 信號收斂 07:30        dept_signal.py
  ID manager 每日情報分析          (world daily report)
```

## 4.3 operator profile cron (部門實際系統所在)

```
常駐   SentinelDaemon 15min 吞噬+心跳     */5  sentinel-watchdog 重啟
*/30   gdelt-monitor · markets-30m        0 */3 wm-ingest-3h
1,7,13,19  wm-ingest-6h
06:00  watcher-daily · 08:00 daily-report · 08:30 manager+拓撲圖
週日 08:00 weekly · 週日 09:00 ucdp-sync
```

---

# 第 5 部分:關鍵設計原則 (來自 code 明文)

```
1. 機械 vs LLM 分離
   LLM 只處理已結構化 state;採集/驗證/計算全部機械
   → 0-LLM lock: INTEL_LLM_ENABLED=0 → 系統仍然運作

2. 分數 ≠ 事實
   「high topology weight、high degree、community、burst、TE、QUBO score
    都不能單獨作為 truth evidence」(evidence_integrity_gate.py 明文)

3. Fail-open (分析層)
   NLI 失敗 → 全 neutral (0),唔阻斷流程
   但 fail-open 唔可以變成「靜默」— 要 log

4. 斷路器要真隔離
   QUARANTINED = 信心封頂 0.30 + 標籤 = 真隔離,唔係淨 log

5. 每次改動要可追溯
   script_url + mechanism + content hash

6. 唔靠記憶報數
   部門狀態要引實證 (audit.log / DB / cron 狀態)
```

---

# 第 6 部分:現況數字 (實測 2026-09-11)

```
模組:        147 個 .py
DB:          6 個 SQLite (最大 id_nextgen.db 198 MB)
圖:          Neo4j ~2,173 nodes
證據:        9,824 VERIFIED + 10,271 PENDING
矛盾對:      92,851
世界檔案:    85,108 (wm_archive)
審計事件:    49,999
TE 觀測:     5,355
紅隊攻擊:    325
指標註冊:    238-239 PENDING
執行記錄:    91 runs
```

---

# 第 7 部分:已知限制 (誠實)

```
1. 0-LLM lock 生效中 (2026-09-07 起)
   → LLM 依賴嘅 cron 已停 (4 個)
   → 純機械層仍在運作 (採集/驗證/拓撲)

2. 部門系統位置混亂
   → 全部喺operator profile,唔喺 ID manager profile
   → ID manager scan 唔到係正常 (已喺 handover 記錄)

3. Budget 限制
   → token_budget_reservations 50,838 條記錄
   → ¥50/月,DSE 前 0 LLM 預算

4. 部分源等憑證
   → UCDP API (待 key) · BigQuery (待憑證) → 目前用 CSV fallback

5. 拓撲異常唔等於事實
   → 只係「值得調查」訊號,要另外驗證

6. TF 版本警告
   → 有 TensorFlow/oneDNN 相容性 warning (唔影響機械層)
```

---

# 附錄:模組分類 (147 個)

```
int_0X 核心引擎 (22):
  int_00a_autonomous_hunter      自動獵人 (search→read→submit)
  int_00a_sensor_matrix          感應器矩陣 (每探針前置檢查 + circuit breaker)
  int_00c_social_sensors         社交感應器
  int_00h_milstd_collector       MIL_STD_V5 查詢擴展
  int_00s_shadow_sentinel        Shadow 織網
  int_03_fusion_engine           聚類融合
  int_03_label_fusion            標籤融合
  int_03b_ach                    ACH + QUBO  ★
  int_03b_ach_dynamic            動態 ACH (TE 調制)
  int_05_red_team                紅隊 (反向查詢→實體採集→扣分)
  int_05_nli_onnx                NLI ONNX (fp32,實證 INT8 破壞判決)
  int_05b_nli_falsifier          反證探測
  int_08_analyst                 分析師 (機械分 + 來源支持)
  int_09_calibration             動態 3σ 斷路器  ★

wm_ World Monitor (25):
  wm_gdelt_monitor / collector / gkg / sentinel
  wm_ingest_with_guard · wm_signal_convergence · wm_review_priority
  wm_feed_priority · wm_markets_collector · wm_fred_collector
  wm_ucdp_sync / api · wm_mixed_media_collector · wm_source_reading

sentinel (4):
  daemon_sentinel · sentinel_sniper · sentinel_watchdog · run_sentinel

final_spark (18):
  phase3_engine_fusion · phase4_redteam_upgrade
  10_1_commander_view · 10_2_judgment_consolidation
  fs9_regression · fs10_final_spark · 多個 realdata_dryrun

id_ nextgen (10):
  id_nextgen_intelligence_pipeline (104K — 主線)
  id_final_spark_v2 · id_00_to_08_integration_master
  id_optimization_pass01-04

基礎設施:
  qia_core.py (QIA governance kernel) · qia_memory_v1
  te_estimator_v1_ironclad · intel_te_engine_domain_agnostic
  evidence_integrity_gate · evidence_gate_main_path_adapter
  a1_priority_scheduler · token_budget_gate · orchestrator
  int_archive · int_10_watcher · global_source_registry
```

★ = 核心引擎
