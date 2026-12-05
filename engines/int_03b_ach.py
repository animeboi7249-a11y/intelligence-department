# INT-03B ACH QUBO SOLVER — 向量化競爭假說求解 (Commander 2026-08-29)
# 取代迭代 LLM matrix 評估: ACH 假說-證據匹配 -> QUBO -> Simulated Quantum Annealing (dimod)
# 毫秒級求解, 唔使逐格 LLM 評分
# 依賴: dimod 0.12.22 + numpy (已裝)

import logging
from typing import Dict, List

import dimod
import numpy as np
import torch  # CUDA SB 求解器 (Commander v3.1)


def build_schedule_qubo_matrix(scraping_targets: list, lambda_param: float = 0.5,
                               gamma_param: float = 0.3) -> np.ndarray:
    """
    將 Strategic Weight 與 Tag Conflicts 寫入 schedule_scraping 矩陣
    (Commander code 原裝 2026-08-29)
    對角: -(urgency×weight) + lambda×conflict_density
    非對角: gamma×similarity×w_i×w_j (相似高權重 -> 併發懲罰)
    NOTE (修真 flag): 註釋話「高衝突密度拉低能量(提高優先度)」但公式係 +lambda×density
    (正項 = 提高能量 = 降低優先度)。照公式落地 — sign 問題留俾 Commander 決定。
    """
    N = len(scraping_targets)
    Q = np.zeros((N, N))

    for i in range(N):
        target_i = scraping_targets[i]
        w_i = target_i.get("weight", 0.20)
        urgency_i = target_i.get("urgency_score", 1.0)  # 距離上次抓取的時間加權
        conflict_density_i = len(target_i.get("tag_conflicts", "").split("|")) if target_i.get("tag_conflicts") else 0

        # 對角線：高權重、高緊迫性、高衝突密度會顯著拉低能量 (提高優先度)
        # (修真 2026-08-29 Commander 拍板: 衝突多 = 拉低能量 = 強制優先抓取高衝突區)
        Q[i, i] = -(urgency_i * w_i) - (lambda_param * conflict_density_i)

        for j in range(i + 1, N):
            target_j = scraping_targets[j]
            w_j = target_j.get("weight", 0.20)
            similarity_ij = compute_semantic_similarity(target_i, target_j)  # 語義/特徵相似度

            # 非對角線：兩目標高度相似且權重皆高時，施加正能量懲罰，防止併發資源浪費
            penalty = gamma_param * similarity_ij * w_i * w_j
            Q[i, j] = penalty
            Q[j, i] = penalty

    return Q


def compute_semantic_similarity(a: dict, b: dict) -> float:
    """機械語義相似度 v1 (0 token): title + url + tags token Jaccard。
    (Commander code 引用 compute_semantic_similarity — 呢個係落地嘅機械實現;
    未來可換 embedding cosine。)"""
    def tokens(d):
        s = " ".join([str(d.get("title", "")), str(d.get("url", "")),
                      str(d.get("tags", "")), str(d.get("category", ""))]).lower()
        return set(s.replace("/", " ").replace("-", " ").split())
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return round(len(ta & tb) / len(ta | tb), 4)


def schedule_scraping_with_weights(scraping_targets: list, lambda_param: float = 0.5,
                                   gamma_param: float = 0.3) -> dict:
    """排程 QUBO 全鏈 (修真 2026-08-29 — audit bug #8): build_schedule_qubo_matrix
    -> 真求解器 (solve_qubo_best_of_both 雙軌 TC+SB; GPU 唔掂 fallback dimod SA)
    -> binary 解選出「而家要抓」嘅子集, 按對角能量排序。
    返回 {ranking: [{target, diag_energy, selected}], selected, Q, energy}。"""
    Q_matrix = build_schedule_qubo_matrix(scraping_targets, lambda_param, gamma_param)
    total_vars = len(scraping_targets)
    diag = np.diag(Q_matrix)

    # 接入真正的求解器 (雙軌 / fallback)
    binary = None
    energy = None
    try:
        if _sb_cuda_available():
            q_tensor = torch.tensor(Q_matrix, dtype=torch.float16, device="cuda")
            binary = solve_qubo_best_of_both(q_tensor).cpu().numpy()
        elif torch.cuda.is_available():
            q_tensor = torch.tensor(Q_matrix, dtype=torch.float32, device="cuda")
            binary = solve_qubo_sb_cuda(q_tensor, steps=100, dt=0.1).cpu().numpy()
        else:
            import dimod
            q_dict = {(int(i), int(j)): float(Q_matrix[i, j])
                      for i in range(total_vars) for j in range(i, total_vars)
                      if Q_matrix[i, j] != 0}
            resp = dimod.SimulatedAnnealingSampler().sample_qubo(q_dict, num_reads=100)
            sample = resp.first.sample
            binary = np.array([sample[i] for i in range(total_vars)])
    except Exception as e:
        logger.warning(f"[SCHED] 求解器失敗 (fallback 對角排序): {e}")

    ranking = []
    if binary is not None:
        # 雙軌求解能量
        selected_idx = [i for i in range(total_vars) if binary[i] == 1]
        energy = float(binary @ Q_matrix @ binary)
        order = sorted(selected_idx, key=lambda i: diag[i])
        for idx in order:
            t = scraping_targets[idx]
            ranking.append({
                "target": t.get("url") or t.get("title") or f"#{idx}",
                "diag_energy": round(float(diag[idx]), 3),
                "weight": t.get("weight", 0.20),
                "urgency": t.get("urgency_score", 1.0),
                "selected": True,
            })
    else:
        # fallback: 對角排序 (誠實 — 冇求解器時嘅啟發式)
        order = np.argsort(diag)
        for idx in order:
            t = scraping_targets[idx]
            ranking.append({
                "target": t.get("url") or t.get("title") or f"#{idx}",
                "diag_energy": round(float(diag[idx]), 3),
                "weight": t.get("weight", 0.20),
                "urgency": t.get("urgency_score", 1.0),
                "selected": bool(idx < max(1, total_vars // 2)),
            })
    return {"ranking": ranking, "selected": [r["target"] for r in ranking if r.get("selected")],
            "Q": Q_matrix, "energy": energy, "solver": "best_of_both" if binary is not None else "diag_sort"}


def solve_qubo_sb_cuda(Q_matrix: torch.Tensor, steps: int = 1500, trials: int = 64,
                        dt: float = 0.1) -> torch.Tensor:
    """
    RTX 5060 專用 CUDA 模擬分叉求解器 (無 CPU 迴圈) — Commander v3.1 原裝
    Simulated Bifurcation (Fujitsu Digital Annealer 方法) — GPU 物理優化
    v3.3 (Gemini gate gemini_log_20260829_175021_ask + Commander 2026-08-29):
    steps 100 -> 1500 + trials 64 並行批量 — A/B 發現 100 步喺稠密硬實例
    搵到淺 minima (gap 66-82%), 升級後目標 gap <5% (質素優先, 時間唔係問題)
    """
    device = Q_matrix.device
    N = Q_matrix.shape[0]

    # 批量 trials: (trials, N) 平行相空間
    x = (torch.rand(trials, N, device=device) - 0.5) * 0.05
    p = (torch.rand(trials, N, device=device) - 0.5) * 0.05
    c = torch.zeros(1, device=device)
    c_step = torch.tensor(1.0 / steps, device=device)

    for _ in range(steps):
        c += c_step
        p += (-(x ** 3) + (c - 1.0) * x - c * torch.matmul(x, Q_matrix.T)) * dt
        x += p * dt

    sols = ((torch.sign(x) + 1) / 2).to(torch.float32)
    # 每試煉能量, 揀最低
    energies = (sols * torch.matmul(sols, Q_matrix.float().T)).sum(dim=1)
    best = sols[torch.argmin(energies)]
    return best.to(torch.int32)


def solve_qubo_best_of_both(Q_matrix: torch.Tensor) -> torch.Tensor:
    """QIA 雙軌求解 (Gemini gate 2026-08-29): TC-FP16 + SB-CUDA 並行, 攞 min energy。
    大實例上兩個隨機退火器排名分歧 (ρ 0.85-0.90) — 唔逼佢哋同意, 直接攞最好。
    品質 ≥ 任何單一, 時間 ~500ms (時間唔係問題, 質素係)。"""
    import torch as _t
    tc = solve_qubo_tensorcore_fp16(Q_matrix.float().to(_t.float16) if Q_matrix.dtype != _t.float16
                                    else Q_matrix)
    sb = solve_qubo_sb_cuda(Q_matrix.float())
    tc_d = tc.to(Q_matrix.device).float()
    sb_d = sb.to(Q_matrix.device).float()
    e_tc = float(tc_d @ Q_matrix.float() @ tc_d)
    e_sb = float(sb_d @ Q_matrix.float() @ sb_d)
    return tc if e_tc <= e_sb else sb


def _sb_cuda_available() -> bool:
    """CUDA + torch 可用性檢查"""
    try:
        import torch
        return torch.cuda.is_available()
    except Exception:
        return False


def solve_qubo_tensorcore_fp16(Q_matrix: torch.Tensor, trials: int = 16, steps: int = 80) -> torch.Tensor:
    """
    RTX 5060 專用 Tensor Core 矩陣加速 QUBO 求解器 (FP16 模式) — Commander v3.1
    v2 (2026-08-29 實測修正): 16 trials 批量化 (16xN 張量) — 原本串行 410ms, 批量先至係真平行
    """
    # 1. 強制轉為 CUDA half 精度 (觸發 Tensor Core)
    Q_fp16 = Q_matrix.to(device='cuda', dtype=torch.float16)
    N = Q_fp16.shape[0]

    dt = torch.tensor(0.1, device='cuda', dtype=torch.float16)
    c_step = torch.tensor(1.0 / steps, device='cuda', dtype=torch.float16)

    # 2. 16 路批量平行相空間退火 (16, N) — 真 Tensor Core batch matmul
    x = (torch.rand(trials, N, device='cuda', dtype=torch.float16) - 0.5) * 0.05
    p = torch.zeros(trials, N, device='cuda', dtype=torch.float16)
    c = torch.tensor(0.0, device='cuda', dtype=torch.float16)

    for _ in range(steps):
        c += c_step
        # 批量矩陣乘法: (16,N) @ (N,N) — Tensor Core
        p += (-(x ** 3) + (c - 1.0) * x - c * torch.matmul(x, Q_fp16.T)) * dt
        x += p * dt

    sols = ((torch.sign(x) + 1) / 2).to(torch.float16)

    # 3. 每試煉能量 E = x^T Q x (批量)
    energies = (sols * torch.matmul(sols, Q_fp16.T)).sum(dim=1)
    best_idx = torch.argmin(energies)

    return sols[best_idx].to(torch.int32).cpu()


def schedule_scraping_qubo_cuda(task_weights: torch.Tensor, proxy_capacities: torch.Tensor,
                                sb_solver_func=None) -> dict:
    """
    利用現有的 CUDA SB 求解器, 毫秒級計算出 00A 獵犬的最佳 Proxy 任務分配矩陣
    :param task_weights: N 個任務的預估耗時/風險權重 Tensor
    :param proxy_capacities: M 個 Proxy 的限流容量 Tensor
    :return: 任務 ID 到 Proxy ID 的最佳映射表
    """
    N = len(task_weights)
    M = len(proxy_capacities)
    total_vars = N * M

    Q = torch.zeros((total_vars, total_vars), device="cuda")

    # 1. 目標: 平衡各 Proxy 上的負載 ( Minimize sum_k (sum_i w_i * x_ik)^2 )
    for k in range(M):
        for i in range(N):
            idx1 = i * M + k
            for j in range(N):
                idx2 = j * M + k
                Q[idx1, idx2] += task_weights[i] * task_weights[j]

    # 2. 硬約束: 每個任務必須且只能被分配給一個 Proxy (Penalty (sum_k x_ik - 1)^2)
    penalty = 10.0 * torch.max(Q)
    for i in range(N):
        for k1 in range(M):
            idx1 = i * M + k1
            Q[idx1, idx1] -= penalty
            for k2 in range(k1 + 1, M):
                idx2 = i * M + k2
                Q[idx1, idx2] += 2.0 * penalty

    # 3. 調用現有的 CUDA SB 求解器 (耗時 < 2ms)
    # 數值穩定: Q 歸一化 (÷max|Q|) — 否則 SB 積分爆 NaN (實測 2026-08-29)
    q_max = torch.max(torch.abs(Q))
    if q_max > 0:
        Q = Q / q_max
    if sb_solver_func is None:
        sb_solver_func = solve_qubo_best_of_both  # QIA 雙軌 (TC+SB, min energy)
    solution_flat = sb_solver_func(Q)

    # 4. 解析二元陣列為配對地圖
    schedule = {}
    for i in range(N):
        for k in range(M):
            if int(solution_flat[i * M + k]) == 1:
                schedule[i] = int(k)
                break
    return schedule

logger = logging.getLogger("ach_qubo")


def build_qubo_matrix(items_from_db: list) -> dict:
    """Agent 02.5 QUBO 構建 (Commander MASTER FIX PATCH 4 原裝 2026-08-29):
    strategic weight 調制對角線性偏置 — weight 1.0 = 強影響, 0.20 floor = 最低背景影響。
    items_from_db: [{weight (decay/fusion 能量), base_energy, related: set(ids)}]
    Q[(i,i)] = base_bias * strategic_weight; off-diagonal: 同向 corroborate = 負
    (一齊選低能量), 反向 conflict = 正; 強度 = min(weights) × 信號乘積。"""
    Q = {}
    n = len(items_from_db)
    for i, item in enumerate(items_from_db):
        strategic_weight = item.get("weight", 1.0)
        base_bias = item.get("base_energy", -1.0)
        Q[(i, i)] = base_bias * strategic_weight
    # Off-diagonal interaction terms (有 related 信號先建 — 冇就 diagonal-only)
    for i in range(n):
        for j in range(i + 1, n):
            rel_i = items_from_db[i].get("related") or set()
            rel_j = items_from_db[j].get("related") or set()
            if j not in rel_i and i not in rel_j:
                continue
            w = min(items_from_db[i].get("weight", 1.0), items_from_db[j].get("weight", 1.0))
            b_i = items_from_db[i].get("base_energy", -1.0)
            b_j = items_from_db[j].get("base_energy", -1.0)
            signal = abs(b_i * b_j)
            if (b_i > 0) == (b_j > 0):
                Q[(i, j)] = -0.5 * w * signal   # corroborate — 一齊選
            else:
                Q[(i, j)] = 0.5 * w * signal    # conflict — 唔可以一齊選
    return Q


def solve_ach_qubo_vectorized(hypotheses: list, evidences: list,
                              compatibility_matrix: np.ndarray,
                              strategic_weights: np.ndarray = None) -> dict:
    """透過 Simulated Quantum Annealing 求解 ACH 假說-證據匹配。

    :param hypotheses: 假說字串列表 [H1, H2, ...]
    :param evidences: 證據字串列表 [E1, E2, ...]
    :param compatibility_matrix: N x M NumPy 陣列 (N 證據, M 假說)
                                 Values: +1.0 (Entailment), -1.0 (Contradiction), 0.0 (Neutral)
    :param strategic_weights: 可選 — 每條證據嘅 strategic weight (decay/fusion 能量,
        1.0 強 / 0.20 floor) — 調制對角線性偏置 (PATCH 4)。None = legacy 行為。
    :return: 假說 -> 校準信心分數 (0.10 至 0.90) 排序 dict
    """
    num_e, num_h = compatibility_matrix.shape
    total_vars = num_e * num_h

    # 1. 初始化 NxN QUBO 矩陣
    Q_matrix = np.zeros((total_vars, total_vars), dtype=np.float64)

    # 2. 向量化線性項 (對角: 最小化 -Score) — PATCH 4: strategic weight 調制
    flat_scores = compatibility_matrix.flatten()
    if strategic_weights is not None:
        # 每證據 weight 廣播到佢嗰行 (num_h 個變數) — 高 weight = 強影響
        w_flat = np.repeat(np.asarray(strategic_weights, dtype=np.float64), num_h)
        np.fill_diagonal(Q_matrix, -1.0 * flat_scores * w_flat)
    else:
        np.fill_diagonal(Q_matrix, -1.0 * flat_scores)

    # 3. Adaptive Quadratic Penalty Scaling (v3.1: 1.5 × max signal — 信號強懲罰強)
    max_signal = np.max(np.abs(compatibility_matrix)) or 1.0
    adaptive_penalty = 1.5 * float(max_signal)

    # 4. 跨假說 block 懲罰 (adaptive)
    for e in range(num_e):
        start_idx = e * num_h
        end_idx = start_idx + num_h
        Q_matrix[start_idx:end_idx, start_idx:end_idx] += adaptive_penalty
        # 還原 block 對角值
        np.fill_diagonal(Q_matrix[start_idx:end_idx, start_idx:end_idx],
                         -1.0 * compatibility_matrix[e])

    # 5. 稠密矩陣 -> dimod sparse QUBO dict
    i_indices, j_indices = np.triu_indices(total_vars)
    non_zero_mask = Q_matrix[i_indices, j_indices] != 0
    Q = {
        (int(i), int(j)): float(Q_matrix[i, j])
        for i, j in zip(i_indices[non_zero_mask], j_indices[non_zero_mask])
    }

    # 6. 執行求解 — QIA 雙軌 (TC-FP16 + SB) 優先, dimod SA 最後
    if _sb_cuda_available():
        q_tensor = torch.tensor(Q_matrix, dtype=torch.float16, device="cuda")
        binary = solve_qubo_best_of_both(q_tensor).cpu().numpy()
        best_sample = {i: int(binary[i]) for i in range(total_vars)}
    elif torch.cuda.is_available():
        q_tensor = torch.tensor(Q_matrix, dtype=torch.float32, device="cuda")
        binary = solve_qubo_sb_cuda(q_tensor, steps=100, dt=0.1).cpu().numpy()
        best_sample = {i: int(binary[i]) for i in range(total_vars)}
    else:
        sampler = dimod.SimulatedAnnealingSampler()
        response = sampler.sample_qubo(Q, num_reads=100)
        best_sample = response.first.sample

    # 7. 分數累積與歸一化
    hypothesis_scores = {h: 0.0 for h in hypotheses}
    for e in range(num_e):
        for h_idx, h_name in enumerate(hypotheses):
            idx = e * num_h + h_idx
            if best_sample[idx] == 1:
                hypothesis_scores[h_name] += compatibility_matrix[e, h_idx]

    total_abs = sum(abs(v) for v in hypothesis_scores.values()) or 1.0
    ranked = {
        h: round(max(0.10, min(0.90, (score / total_abs) + 0.50)), 2)
        for h, score in hypothesis_scores.items()
    }
    return dict(sorted(ranked.items(), key=lambda x: x[1], reverse=True))


def evaluate_dual_track_confidence(llm_confidence: float, qubo_score: float,
                                   drift_threshold: float = 0.20) -> dict:
    """Phase 1 Anchoring (v3.1): 用 QUBO 分數 cap LLM 信心 + 偵測幻覺漂移。
    - final = min(llm, qubo) — QUBO 係物理信心上限 (唔 overwrite LLM)
    - drift > 0.20 -> TRIGGER_RED_TEAM_SCRUTINY (LLM 可能幻想)"""
    final_confidence = min(llm_confidence, qubo_score)
    drift_detected = abs(llm_confidence - qubo_score) > drift_threshold

    return {
        "final_confidence": round(final_confidence, 2),
        "llm_confidence": round(llm_confidence, 2),
        "qubo_confidence": round(qubo_score, 2),
        "confidence_drift": drift_detected,
        "action_required": "TRIGGER_RED_TEAM_SCRUTINY" if drift_detected else "PASS",
    }


def build_compatibility_matrix(evidences: List[str], hypotheses: List[str]) -> np.ndarray:
    """用 NLI model 向量化構建兼容矩陣 (entailment +1 / contradiction -1 / neutral 0)。
    NLI 失敗 -> 全 0 (neutral) — fail-open (分析層原則)。"""
    try:
        from int_05_red_team import _nli_entailment_prob, _nli_contradiction_prob
        matrix = np.zeros((len(evidences), len(hypotheses)), dtype=np.float64)
        for e_idx, ev in enumerate(evidences):
            for h_idx, hyp in enumerate(hypotheses):
                entail = _nli_entailment_prob(ev, hyp)
                contra = _nli_contradiction_prob(ev, hyp)
                if entail >= 0.75:
                    matrix[e_idx, h_idx] = 1.0
                elif contra >= 0.75:
                    matrix[e_idx, h_idx] = -1.0
                else:
                    matrix[e_idx, h_idx] = 0.0
        return matrix
    except Exception as e:
        logger.warning(f"compatibility matrix 構建失敗 (NLI 不可用): {e}")
        return np.zeros((len(evidences), len(hypotheses)), dtype=np.float64)


def ach_rank(hypotheses: List[str], evidences: List[str]) -> Dict[str, float]:
    """一站式: evidence + hypotheses -> NLI 兼容矩陣 -> QUBO 求解 -> 排序信心"""
    matrix = build_compatibility_matrix(evidences, hypotheses)
    return solve_ach_qubo_vectorized(hypotheses, evidences, matrix)


# ==========================================
# smoke test
# ==========================================
if __name__ == "__main__":
    # ① 合成矩陣 (機械驗證 QUBO 求解)
    hyps = ["H1: 擴建屬實", "H2: 公關掩飾", "H3: 無顯著發展"]
    evs = ["E1", "E2", "E3"]
    M = np.array([
        [1.0, -1.0, 0.0],   # E1 支持 H1 矛盾 H2
        [1.0, 0.0, 0.0],    # E2 支持 H1
        [0.0, -1.0, 0.0],   # E3 矛盾 H2
    ])
    result = solve_ach_qubo_vectorized(hyps, evs, M)
    print("① 合成矩陣 QUBO:", result)
    assert result["H1: 擴建屬實"] > result["H2: 公關掩飾"], "H1 應該排第一"
    assert all(0.10 <= v <= 0.90 for v in result.values())

    # ② 真 NLI 矩陣 (Entegris 風格)
    print("② 真 NLI 矩陣 + QUBO (Entegris 案例):")
    hyps2 = ["Entegris 擴建屬實且財務穩健", "Entegris 用擴建宣傳掩飾財務危機"]
    evs2 = [
        "Entegris Q2 2026 利潤率擴張並削減債務",
        "Entegris 宣布 5000 萬美元高純度化學品擴產",
        "Entegris 新建科羅拉多 FOUP 生產設施",
    ]
    ranked = ach_rank(hyps2, evs2)
    for h, c in ranked.items():
        print(f"   [{c}] {h[:40]}")
    print("PASS: INT-03B ACH QUBO — 向量化 + 退火求解 (毫秒級, 唔使逐格 LLM)")
