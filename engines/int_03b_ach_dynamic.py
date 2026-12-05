# int_03b_ach_dynamic.py — TimeDomainQUBO (v2, Commander spec 2026-08-30)
# P1 修真: 抽走所有 synthetic 常數 (pressure_factor/inertia_lambda/time_steps)
# -> 直接食 Neo4j 真實狀態:
#   節點緊迫度 (Node Bias): GDELT/Archive 命中次數 + 時間新鮮度 -> 對角
#   邊權重 (Coupling): CO_OCCURS.weight -> 非對角 Q[i,j]
#   t* = 系統衡量「實體爆發張力 vs 結構綁定慣性」後嘅真實圖譜斷裂點
# 修真 09-01 (Commander CPU 優化): thread 限 2 — 8 進程 × 8 thread 搶 8 核
# -> 2×8 = 16; 計算結果一樣 (thread 只影響速度)
import os
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("TORCH_NUM_THREADS", "2")


import os

import numpy as np

from int_archive import get_db_connection, get_neo4j_driver


def _load_env():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        for line in open(env_path, encoding="utf-8"):
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())
    except Exception:
        pass


class TimeDomainQUBO:
    """真實圖譜時域 QUBO — 冇 synthetic 常數, 全部由 Neo4j 實況建 Q。"""

    def __init__(self):
        _load_env()
        self.nodes = []   # [{uid, name, weight, age_days, hits}]
        self.edges = []   # [(i, j, co_weight)]

    # ---------- 真實狀態載入 ----------
    def load_graph_state(self) -> dict:
        """Neo4j 實況: 節點 (weight/last_seen) + CO_OCCURS 邊 + GDELT/Archive 命中數。"""
        import datetime
        from int_archive import get_neo4j_driver
        driver = get_neo4j_driver()
        try:
            with driver.session() as s:
                node_rows = s.run(
                    "MATCH (n:Entity) "
                    "WHERE coalesce(n.rejected_override, false) <> true "
                    "RETURN n.uid AS uid, n.name AS name, "
                    "n.weight AS w, n.last_seen AS last_seen").data()
                edge_rows = s.run(
                    "MATCH (a:Entity)-[r:CO_OCCURS]->(b:Entity) "
                    "RETURN coalesce(a.name, a.uid) AS a, coalesce(b.name, b.uid) AS b, "
                    "r.weight AS w").data()
        finally:
            driver.close()

        now = datetime.datetime.utcnow()
        self.nodes = []
        for r in node_rows:
            uid = r.get("uid") or ""
            name = r.get("name") or uid or "?"
            w = float(r.get("w") or 0.5)
            last_seen = r.get("last_seen")
            age_days = 30.0  # 冇 last_seen -> 中性 (真實缺數據, 唔係常數)
            if last_seen:
                try:
                    ls = last_seen.to_native() if hasattr(last_seen, "to_native") else last_seen
                    ls_dt = ls if isinstance(ls, datetime.datetime) else \
                        datetime.datetime.strptime(str(ls)[:19], "%Y-%m-%dT%H:%M:%S")
                    age_days = max(0.0, (now - ls_dt).total_seconds() / 86400.0)
                except Exception:
                    pass
            self.nodes.append({"uid": uid, "name": name, "weight": w,
                               "age_days": age_days, "hits": 0})

        # GDELT/Archive 命中次數 (真數)
        try:
            conn = get_db_connection()
            for nd in self.nodes:
                nm = nd["name"]
                if len(nm) < 3 or nm == "?":
                    continue
                try:
                    nd["hits"] = conn.execute(
                        "SELECT COUNT(*) FROM wm_archive WHERE category='GDELT' "
                        "AND (title LIKE ? OR content LIKE ?)",
                        (f"%{nm}%", f"%{nm}%")).fetchone()[0]
                except Exception:
                    nd["hits"] = 0
            conn.close()
        except Exception:
            pass

        # 邊 (CO_OCCURS.weight -> 真實綁定)
        name2idx = {nd["name"]: i for i, nd in enumerate(self.nodes)}
        self.edges = []
        for r in edge_rows:
            a, b = r.get("a"), r.get("b")
            w = float(r.get("w") or 1.0)
            if a in name2idx and b in name2idx and a != b:
                self.edges.append((name2idx[a], name2idx[b], w))
        return {"nodes": len(self.nodes), "edges": len(self.edges)}

    # ---------- 真實 Q ----------
    def generate_dynamic_qubo(self, te_weighted: bool = False) -> np.ndarray:
        """Q 由真實狀態建:
        對角 Q[i,i] = -(burst_i × freshness_i)   — 命中越多+越新鮮 = 能量懲罰越大
           burst_i    = weight_i × (1 + log1p(hits_i))   (實體爆發張力)
           freshness_i = 1/(1 + age_days_i)              (時間新鮮度)
        非對角 Q[i,j] = Q[j,i] = -CO_OCCURS.weight      (結構綁定 — 同生共死)
        te_weighted (Router Phase 2, Commander 2026-08-30): 有 te_delta 嘅邊
        用 te_delta×weight 調制 — 因果時滯加強綁定 (暖機後先有)。"""
        n = len(self.nodes)
        Q = np.zeros((n, n), dtype=np.float64)
        for i, nd in enumerate(self.nodes):
            burst = nd["weight"] * (1.0 + np.log1p(nd["hits"]))
            freshness = 1.0 / (1.0 + nd["age_days"])
            Q[i, i] = -(burst * freshness)
        for (i, j, w) in self.edges:
            w_eff = w
            if te_weighted:
                # 邊嘅 te_delta 由 self.te_map 攞 (冇就 1.0 — 唔改)
                te = self.te_map.get((i, j), 1.0) or 1.0
                w_eff = w * te
            Q[i, j] = -w_eff
            Q[j, i] = -w_eff
        return Q

    # ---------- 求解 + 斷裂點 ----------
    def solve_sb(self, q_dynamic: np.ndarray) -> dict:
        """雙軌求解 (TC+SB) — 重用部門真求解器。"""
        import torch
        from int_03b_ach import solve_qubo_best_of_both
        n = q_dynamic.shape[0]
        Q_t = torch.tensor(q_dynamic, dtype=torch.float32)
        try:
            sample = solve_qubo_best_of_both(Q_t)
            method = "TC+SB"
        except Exception:
            import dimod
            q_dict = {}
            for i in range(n):
                for j in range(i, n):
                    val = float(q_dynamic[i, j])
                    if abs(val) > 1e-12:
                        q_dict[(i, j)] = val
            resp = dimod.SimulatedAnnealingSampler().sample_qubo(q_dict, num_reads=200)
            best = resp.first
            sample = torch.tensor([best.sample.get(k, 0) for k in range(n)])
            method = "dimod SA"
        xs = [1 if v > 0.5 else 0 for v in sample.tolist()]
        energy = float(sample.float() @ Q_t.float() @ sample.float())
        return {"sample": xs, "energy": energy, "method": method}

    def extract_bifurcation_point(self, solution: dict) -> dict:
        """真實圖譜斷裂點 t*:
        按爆發張力 (burst × freshness) 排序節點, 第一個「綁定斷裂」(解為 0)
        嘅位置 = t* (排名次序 = 斷裂順序)。
        全部存活 -> Stable (冇斷裂)。"""
        if not solution.get("sample"):
            return {"bifurcation_time_step": None, "note": "no sample"}
        xs = solution["sample"]
        # 張力排序 (burst 越高 = 排越前)
        def burst(i):
            nd = self.nodes[i]
            return nd["weight"] * (1.0 + np.log1p(nd["hits"])) / (1.0 + nd["age_days"])
        order = sorted(range(len(xs)), key=lambda i: -burst(i))
        active = [order[i] for i in range(len(order)) if xs[order[i]] == 1]
        broke = [order[i] for i in range(len(order)) if xs[order[i]] == 0]
        if not broke:
            return {"bifurcation_time_step": len(xs),
                    "note": "Stable — 全部實體存活 (冇斷裂)"}
        if not active:
            return {"bifurcation_time_step": 0,
                    "note": "Collapse — 全部實體斷裂 (t=0)"}
        # 第一個斷裂嘅張力排名 (0-based 位置)
        first_break_rank = min(order.index(b) for b in broke)
        t_star = first_break_rank + 1  # 1-based: 第 t* 個節點開始斷
        # 斷裂節點名
        broke_names = [self.nodes[b]["name"] for b in sorted(broke,
                       key=lambda b: order.index(b))][:8]
        return {"bifurcation_time_step": t_star,
                "note": "fracture detected",
                "active": len(active), "broken": len(broke),
                "broke_nodes": broke_names}

    def run_full(self, te_weighted: bool = False) -> dict:
        """一條龍: 載入實況 -> 建 Q -> 求解 -> 斷裂點。
        te_weighted (Router Phase 2): 用 te_delta 調制邊權。"""
        st = self.load_graph_state()
        if st["nodes"] < 2:
            return {"error": f"graph too small ({st['nodes']} nodes)"}
        self.te_map = {}
        if te_weighted:
            # 由 Neo4j 攞邊嘅 te_delta (因果引擎暖機後寫入)
            try:
                env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
                for line in open(env_path, encoding="utf-8"):
                    line = line.strip()
                    if "=" in line and not line.startswith("#"):
                        k, v = line.split("=", 1)
                        os.environ.setdefault(k.strip(), v.strip())
                from int_archive import get_neo4j_driver
                drv = get_neo4j_driver()
                try:
                    with drv.session() as s:
                        for r in s.run(
                                "MATCH (a)-[r:CO_OCCURS]->(b) "
                                "WHERE coalesce(r.te_delta, 0.0) > 0 "
                                "RETURN a.name AS s, b.name AS t, r.te_delta AS td").data():
                            self.te_map[(r["s"], r["t"])] = float(r["td"])
                finally:
                    drv.close()
            except Exception:
                pass
        q = self.generate_dynamic_qubo(te_weighted=te_weighted)
        sol = self.solve_sb(q)
        bif = self.extract_bifurcation_point(sol)
        bif["graph_nodes"] = st["nodes"]
        bif["graph_edges"] = st["edges"]
        bif["method"] = sol.get("method")
        bif["energy"] = round(float(sol.get("energy", 0)), 4)
        return bif


if __name__ == "__main__":
    out = TimeDomainQUBO().run_full()
    print(out)
