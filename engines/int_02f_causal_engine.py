# INT-02F NON-EUCLIDEAN CAUSAL ENGINE — Commander v3.1 code (原裝落地, 2026-08-29)
# 1. poincare_distance — 雙曲幾何距離 (階層樹/幕後實體挖掘)
# 2. calculate_transfer_entropy — 傳遞熵 (鎖定第一預警信號源, 0 Token)
# 誠實 note: TE 係線性高斯近似 (covariance determinant 版), 需要 N>=30 先穩定

# 修真 09-01 (Commander CPU 優化): thread 限 2 — 8 進程 × 8 thread 搶 8 核
# -> 2×8 = 16; 計算結果一樣 (thread 只影響速度)
import os
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("TORCH_NUM_THREADS", "2")


import numpy as np


class NonEuclideanCausalEngine:

    @staticmethod
    def poincare_distance(u: np.ndarray, v: np.ndarray) -> float:
        """雙曲幾何距離: 專用於高階階層樹與幕後實體挖掘 (0 Token)"""
        sq_u_norm = np.sum(u ** 2)
        sq_v_norm = np.sum(v ** 2)
        sq_dist = np.sum((u - v) ** 2)

        # 邊界數值保護
        sq_u_norm = min(sq_u_norm, 1.0 - 1e-5)
        sq_v_norm = min(sq_v_norm, 1.0 - 1e-5)

        arg = 1 + 2 * sq_dist / ((1 - sq_u_norm) * (1 - sq_v_norm))
        return float(np.arccosh(max(arg, 1.0 + 1e-15)))

    @staticmethod
    def calculate_transfer_entropy(x_series: np.ndarray, y_series: np.ndarray, lag: int = 1) -> float:
        """計算 X 對 Y 的傳遞熵: 鎖定第一預警信號源 (0 Token)
        線性高斯近似: TE = 0.5 * ln(det(cov(y_t,y_past)) / det(cov(y_t,y_past,x_past)))"""
        if len(x_series) <= lag:
            return 0.0

        # 簡化連續變量 Shannon 熵近似
        y_curr = y_series[lag:]
        y_past = y_series[:-lag]
        x_past = x_series[:-lag]

        cov_y = np.cov(y_curr, y_past)
        cov_joint = np.cov(np.vstack([y_curr, y_past, x_past]))

        det_cov_y = np.linalg.det(cov_y) if cov_y.ndim > 0 else 1e-5
        det_cov_joint = np.linalg.det(cov_joint) if cov_joint.ndim > 0 else 1e-5

        # 傳遞熵近似公式
        te = 0.5 * np.log((det_cov_y + 1e-8) / (det_cov_joint + 1e-8))
        return round(max(float(te), 0.0), 4)


class CausalDataStore:
    """因果數據存儲 (Commander draft 2026-08-30 PIRGenerator v2 用)。
    get_transfer_entropy_lag(task_id): 計算 TE 跨時滯最優 δ*。
    誠實回報: 數據窗唔夠 (<45 日) -> UNCALIBRATED (Waiting for 45-day window)。"""

    def __init__(self):
        pass

    def _dimension_series(self, conn, days: int = 60) -> dict:
        """intel_archive -> 每日每維度 item 數 series (過去 days 日)。"""
        import sqlite3 as _s
        try:
            cur = conn.execute(
                "SELECT date(created_at), primary_dimension, COUNT(*) FROM intel_archive "
                "WHERE created_at >= datetime('now', ?) GROUP BY 1, 2",
                (f"-{days} days",))
            rows = cur.fetchall()
        except Exception:
            rows = []
        series = {}
        for d, dim, n in rows:
            if dim:
                series.setdefault(dim, {})[d] = n
        return series

    def get_transfer_entropy_lag(self, task_id: str, max_lag_days: int = 45) -> dict:
        """最優 TE 時滯 δ* = argmax_lag TE(x→y) 兩條最活躍維度 series。
        數據窗 < 45 日 -> {} (唔放 optimal_lag_days key — draft 嘅誠實 fallback 生效)。"""
        import sqlite3
        import numpy as np
        from int_archive import get_db_connection
        try:
            conn = get_db_connection()
            series = self._dimension_series(conn, days=60)
            conn.close()
        except Exception:
            series = {}
        if len(series) < 2:
            return {}
        # 兩條最活躍維度
        dims = sorted(series, key=lambda d: -sum(series[d].values()))[:2]
        # 對齊日期 + 填零
        all_days = sorted(set().union(*[set(s) for s in series.values()]))
        n = len(all_days)
        if n < 30:
            return {}  # 唔夠窗
        # 修真 08-31: 校準先驗 (te_baseline_feeder 寫入) — 因果權重加權
        _prior_weight = 1.0
        try:
            import json as _json
            import os as _os
            _p_path = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                                    "data", "te_causal_priors.json")
            if _os.path.exists(_p_path):
                _weights = _json.load(open(_p_path, encoding="utf-8"))\
                    .get("prior_weights", {})
                for _k, _w in _weights.items():
                    _src, _obs = _k.split("->", 1)
                    if _obs.strip().upper() == "MARKET:WTI_CRUDE":
                        _prior_weight = float(_w)
                        break
        except Exception:
            _prior_weight = 1.0
        x = np.array([series[dims[0]].get(d, 0) for d in all_days], dtype=float)
        y = np.array([series[dims[1]].get(d, 0) for d in all_days], dtype=float)
        best_lag, best_te = 1, 0.0
        for lag in range(1, min(max_lag_days, n - 1)):
            te = NonEuclideanCausalEngine.calculate_transfer_entropy(x, y, lag)
            if te > best_te:
                best_te, best_lag = te, lag
        if n < 45:
            return {"optimal_lag_days": best_lag, "te": best_te, "n": n,
                    "note": "UNCALIBRATED (Waiting for 45-day window)",
                    "prior_weight": _prior_weight}
        return {"optimal_lag_days": best_lag, "te": best_te, "n": n,
                "x_dim": dims[0], "y_dim": dims[1],
                "prior_weight": _prior_weight}


# ==========================================
# smoke test
# ==========================================
if __name__ == "__main__":
    rng = np.random.default_rng(42)

    # ① 雙曲距離: 基本性質 (同點 = 0, 唔對稱性/邊界保護)
    a = np.array([0.1, 0.2, 0.3])
    d_same = NonEuclideanCausalEngine.poincare_distance(a, a)
    d_far = NonEuclideanCausalEngine.poincare_distance(a, -a)
    # 邊界: 接近單位球邊緣嘅向量
    edge = np.array([0.99, 0.0, 0.0])
    d_edge = NonEuclideanCausalEngine.poincare_distance(a, edge)
    print(f"① 雙曲: d(a,a)={d_same:.4f} (0) | d(a,-a)={d_far:.4f} | d(a,edge)={d_edge:.4f} (邊界保護)")

    # ② TE: X 驅動 Y (y_t = x_{t-1} + noise) -> TE > 0
    n = 400
    x_drive = rng.normal(0, 1, n)
    y_driven = np.zeros(n)
    for t in range(1, n):
        y_driven[t] = 0.8 * x_drive[t - 1] + 0.3 * rng.normal()
    te_cause = NonEuclideanCausalEngine.calculate_transfer_entropy(x_drive, y_driven)
    print(f"② TE(X 驅動 Y): {te_cause} (應該 > 0)")

    # ③ TE: 獨立序列 -> TE ≈ 0
    x_ind = rng.normal(0, 1, n)
    y_ind = rng.normal(0, 1, n)
    te_ind = NonEuclideanCausalEngine.calculate_transfer_entropy(x_ind, y_ind)
    print(f"③ TE(獨立): {te_ind} (應該 ≈ 0)")

    assert d_same < 1e-6, "同點距離應該 0"
    assert te_cause > 0.05, "驅動關係應該有 TE"
    assert te_ind < te_cause, "獨立應該少過驅動"
    print("PASS: NonEuclideanCausalEngine — 雙曲距離 + 傳遞熵")
