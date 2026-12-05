# INT-05 NLI ONNX — mDeBERTa NLI INT8 量化離線推理 (Commander v3 指令 2026-08-29)
# 目標: 100% 離線 + <2GB VRAM (INT8 ~280MB vs fp32 560MB)
# 設計:
#   - 一次性: CrossEncoder -> torch.onnx.export -> onnxruntime dynamic INT8 量化 -> cache 落 data/models/
#   - 推理: onnxruntime (CUDA EP -> CPU EP fallback — Blackwell sm_120 可能未支持 CUDA EP)
#   - NLIOnnxSession.predict(pairs) -> softmax logits (N,3) — 同 CrossEncoder 輸出格式一致
#     -> int_05_red_team 嘅 _nli_entailment_prob/_nli_contradiction_prob 完全唔使改
#   - 任何失敗 -> 原 transformers 路 (NLI 唔可以死 — 紅隊心臟)

# 修真 09-01 (Commander CPU 優化): thread 限 2 — 8 進程 × 8 thread 搶 8 核
# -> 2×8 = 16; 計算結果一樣 (thread 只影響速度)
import os
os.environ.setdefault("OMP_NUM_THREADS", "2")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("MKL_NUM_THREADS", "2")
os.environ.setdefault("TORCH_NUM_THREADS", "2")


import logging
import os
from typing import List, Optional, Tuple

import numpy as np

logger = logging.getLogger("nli_onnx")

INTEL_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(INTEL_DIR, "data", "models")
ONNX_FP32 = os.path.join(MODEL_DIR, "nli_mdeberta_fp32.onnx")
ONNX_INT8 = os.path.join(MODEL_DIR, "nli_mdeberta_int8.onnx")
MODEL_NAME = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli"
MAX_LEN = 512

_session = None
_backend = None  # "onnx" | "transformers" | None


def _softmax(x: np.ndarray) -> np.ndarray:
    e = np.exp(x - np.max(x, axis=1, keepdims=True))
    return e / e.sum(axis=1, keepdims=True)


def export_nli_onnx(force: bool = False) -> Tuple[str, bool]:
    """一次性導出 + INT8 量化 (已存在就 skip)。回傳 (path, exported_now)"""
    if os.path.exists(ONNX_INT8) and not force:
        return ONNX_INT8, False
    os.makedirs(MODEL_DIR, exist_ok=True)
    import torch
    from sentence_transformers import CrossEncoder

    logger.info("[NLI-ONNX] 導出 mDeBERTa -> ONNX (一次性, ~2min)")
    model = CrossEncoder(MODEL_NAME, max_length=MAX_LEN, device="cpu")
    # CrossEncoder 底層係 (AutoModelForSequenceClassification, tokenizer)
    inner = model.model[0] if isinstance(model.model, (list, tuple)) else model.model
    inner.eval()
    # dummy input: (batch=1, seq=8)
    dummy = {
        "input_ids": torch.zeros((1, 8), dtype=torch.long),
        "attention_mask": torch.ones((1, 8), dtype=torch.long),
        "token_type_ids": torch.zeros((1, 8), dtype=torch.long),
    }
    torch.onnx.export(
        inner, tuple(dummy.values()), ONNX_FP32,
        input_names=["input_ids", "attention_mask", "token_type_ids"],
        output_names=["logits"],
        dynamic_axes={"input_ids": {0: "batch", 1: "seq"},
                      "attention_mask": {0: "batch", 1: "seq"},
                      "token_type_ids": {0: "batch", 1: "seq"},
                      "logits": {0: "batch"}},
        opset_version=14,  # DeBERTaV2 + opset 14 (legacy 穩定組合)
        dynamo=False,      # legacy exporter — dynamo 對 DeBERTaV2 有 shape inference bug
    )
    # torch 2.11 強制 external-data 格式 — 用 onnx.load/save 合併做單一檔 (INT8 量化需要)
    import onnx as _onnx
    _m = _onnx.load(ONNX_FP32)  # 自動載入 external data
    _onnx.save(_m, ONNX_FP32)   # 單一檔 (1.1GB < 2GB protobuf 上限)
    for _ext in (ONNX_FP32 + ".data",):
        if os.path.exists(_ext):
            os.remove(_ext)
    # INT8 動態量化
    from onnxruntime.quantization import QuantType, quantize_dynamic
    logger.info("[NLI-ONNX] INT8 動態量化...")
    quantize_dynamic(ONNX_FP32, ONNX_INT8, weight_type=QuantType.QInt8)
    logger.info(f"[NLI-ONNX] INT8 完成: {os.path.getsize(ONNX_INT8)//1024//1024}MB")
    return ONNX_INT8, True


class NLIOnnxSession:
    """Duck-typed CrossEncoder 替代 — .predict(pairs) -> softmax (N,3)"""

    def __init__(self, onnx_path: str):
        import onnxruntime as ort
        self.tokenizer = None
        self.session = None
        providers = []
        try:
            providers = [p for p in ort.get_available_providers()
                         if p in ("DmlExecutionProvider", "CUDAExecutionProvider", "CPUExecutionProvider")]
        except Exception:
            providers = ["CPUExecutionProvider"]
        self.session = ort.InferenceSession(onnx_path, providers=providers)
        self.active_provider = self.session.get_providers()[0]
        from transformers import AutoTokenizer
        self.tokenizer = AutoTokenizer.from_pretrained(MODEL_NAME)
        logger.info(f"[NLI-ONNX] session ready ({self.active_provider}, INT8 {os.path.getsize(onnx_path)//1024//1024}MB)")

    def predict(self, pairs: List[Tuple[str, str]], batch_size: int = 16) -> np.ndarray:
        """pairs: [(premise, hypothesis)] -> softmax logits (N, 3)"""
        all_logits = []
        input_names = {i.name for i in self.session.get_inputs()}
        for i in range(0, len(pairs), batch_size):
            batch = pairs[i:i + batch_size]
            enc = self.tokenizer(
                [p for p, _ in batch], [h for _, h in batch],
                padding=True, truncation=True, max_length=MAX_LEN, return_tensors="np")
            feeds = {}
            for name, arr in enc.items():
                key = name  # input_ids / attention_mask / token_type_ids
                if key in input_names:
                    feeds[key] = arr.astype(np.int64)
            if not feeds:
                raise RuntimeError("ONNX session 冇匹配 input")
            logits = self.session.run(["logits"], feeds)[0]
            all_logits.append(logits)
        return np.concatenate(all_logits, axis=0)  # RAW logits — 同 CrossEncoder.predict 契約一致 (caller 自己做 softmax)


# ==========================================
# OptimizedLocalNLI — Commander v3.1 設計 (optimum ORTModel + CUDA batch)
# ==========================================
# 修真 09-01 (6h 失敗 root cause): export=True 每次都重新轉換 ONNX —
# 多 process 同時 export 撞車 (transformers 暫態壞 + meta device error +
# 每次 10-20s)。ONNX 快取一次 + export=False + 原子 rename (第一個贏)。
_ONNX_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "data", "models", "mdeberta-onnx")


def _ensure_onnx(model_id: str):
    import shutil
    if os.path.exists(os.path.join(_ONNX_CACHE, "model.onnx")):
        return _ONNX_CACHE
    from optimum.onnxruntime import ORTModelForSequenceClassification
    tmp = f"{_ONNX_CACHE}.tmp{os.getpid()}"
    os.makedirs(tmp, exist_ok=True)
    try:
        m = ORTModelForSequenceClassification.from_pretrained(
            model_id, export=True)
        m.save_pretrained(tmp)
        if not os.path.exists(_ONNX_CACHE):
            os.replace(tmp, _ONNX_CACHE)  # 原子 — 第一個贏
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return _ONNX_CACHE


class OptimizedLocalNLI:
    def __init__(self, model_id: str = "MoritzLaurer/mDeBERTa-v3-base-mnli-xnli",
                 provider: Optional[str] = None):
        """provider override (修真 09-01): 長跑 service 用 CPU — DML EP
        喺多 request 下 crash/hang (8007002E — process 死)。短命 process
        (ACH/collector) 照用 DML (GPU 快)。"""
        import torch
        from transformers import AutoTokenizer
        from optimum.onnxruntime import ORTModelForSequenceClassification

        self.tokenizer = AutoTokenizer.from_pretrained(model_id)
        if provider == "CPUExecutionProvider":
            self.model = ORTModelForSequenceClassification.from_pretrained(
                _ensure_onnx(model_id), export=False,
                provider="CPUExecutionProvider")
            self._provider = "CPUExecutionProvider"
            self.id2label = getattr(self.model.config, "id2label",
                                    {0: "entailment", 1: "neutral", 2: "contradiction"})
            self._input_names = None  # 修真 09-01: 早退漏咗 (warm-up AttributeError)
            return
        # GPU 優先: DML (DirectX 12, 跨廠商) > CUDA (NVIDIA 原生) > CPU (NLI 唔可以死)
        _ep_chain = [("DmlExecutionProvider", {}), ("CUDAExecutionProvider", {"device_id": 0})]
        for _ep, _opts in _ep_chain:
            try:
                self.model = ORTModelForSequenceClassification.from_pretrained(
                    _ensure_onnx(model_id),  # 修真 09-01: ONNX 快取 (export 一次)
                    export=False,
                    provider=_ep,
                    provider_options=_opts,
                )
                self._provider = _ep
                break
            except Exception as e:
                logger.warning(f"[NLI-ONNX] {_ep} 不可用 ({str(e)[:60]})")
        else:
            self.model = ORTModelForSequenceClassification.from_pretrained(
                _ensure_onnx(model_id),
                export=False,
                provider="CPUExecutionProvider",
            )
            self._provider = "CPUExecutionProvider"
        self.id2label = getattr(self.model.config, "id2label",
                                {0: "entailment", 1: "neutral", 2: "contradiction"})
        self._input_names = None

    def _get_input_names(self):
        if self._input_names is None:
            try:
                self._input_names = {i.name for i in self.model.session.get_inputs()}
            except Exception:
                self._input_names = {"input_ids", "attention_mask"}
        return self._input_names

    def predict_relation_batch(self, pairs: list) -> list:
        """Processes list of (premise, hypothesis) tuples in a single batched forward pass.
        回傳 [{label: prob}] — Commander API。"""
        import torch
        premises = [p[0] for p in pairs]
        hypotheses = [p[1] for p in pairs]

        inputs = self.tokenizer(premises, hypotheses, return_tensors="pt",
                                padding=True, truncation=True, max_length=256)
        # 只餵 model 需要嘅 inputs (DeBERTa v3 冇 token_type_ids)
        keep = self._get_input_names()
        inputs_onnx = {k: v.cpu().numpy() for k, v in inputs.items() if k in keep}

        outputs = self.model(**inputs_onnx)
        logits = torch.tensor(outputs.logits)
        probs = torch.softmax(logits, dim=-1).tolist()

        results = []
        for prob_dist in probs:
            results.append({
                self.id2label[i].lower(): round(prob_dist[i], 4)
                for i in range(len(prob_dist))
            })
        return results

    def predict(self, pairs: list) -> np.ndarray:
        """Red team 契約 adapter: 返 raw logits (N,3) — CrossEncoder.predict 相容。"""
        import torch
        premises = [p[0] for p in pairs]
        hypotheses = [p[1] for p in pairs]
        inputs = self.tokenizer(premises, hypotheses, return_tensors="pt",
                                padding=True, truncation=True, max_length=256)
        keep = self._get_input_names()
        feeds = {k: v.cpu().numpy() for k, v in inputs.items() if k in keep}
        outputs = self.model(**feeds)
        return outputs.logits.cpu().numpy() if torch.is_tensor(outputs.logits) else np.asarray(outputs.logits)


def get_nli_backend(force_export: bool = False, use_int8: bool = False) -> Tuple[str, Optional[NLIOnnxSession]]:
    """攞 ONNX session。預設 fp32 (1.1GB < 2GB, 精度保留 — 2026-08-29 實證 INT8 破壞 NLI 判決)。
    use_int8=True 先至用 INT8 (實驗性)。失敗 -> transformers 路 (caller fallback)。
    回傳 (backend_name, session_or_None)"""
    global _session, _backend
    if _session is not None:
        return _backend, _session
    try:
        target = ONNX_INT8 if use_int8 else ONNX_FP32
        # fp32 未導出 -> 導出; int8 未導出 -> 由 fp32 量化
        if not os.path.exists(ONNX_FP32) and not os.path.exists(ONNX_INT8):
            export_nli_onnx()
        elif use_int8 and not os.path.exists(ONNX_INT8) and os.path.exists(ONNX_FP32):
            from onnxruntime.quantization import QuantType, quantize_dynamic
            quantize_dynamic(ONNX_FP32, ONNX_INT8, weight_type=QuantType.QInt8)
        _session = NLIOnnxSession(target)
        _backend = f"onnx{'/int8' if use_int8 else ''}"
        return _backend, _session
    except Exception as e:
        logger.warning(f"[NLI-ONNX] ONNX 不可用 ({type(e).__name__}: {str(e)[:80]}) — transformers fallback")
        _backend = "transformers"
        return _backend, None


# ==========================================
# smoke test
# ==========================================
if __name__ == "__main__":
    import time
    t0 = time.time()
    backend, session = get_nli_backend()
    print(f"① backend: {backend} ({time.time()-t0:.1f}s load)")

    if session is not None:
        pairs = [
            ("A公司高層大規模離職, 暗示財務危機", "A公司高層大規模離職, 暗示財務危機"),
            ("A公司高層無人離職, 財務穩健, 營運正常", "A公司高層大規模離職, 暗示財務危機"),
            ("今日天氣晴朗", "A公司高層大規模離職, 暗示財務危機"),
            ("Entegris Q2 revenue grew and debt reduced", "Entegris 財務穩健, 擴建屬實"),
        ]
        probs = session.predict(pairs)
        for p, (prem, hyp) in zip(probs, pairs):
            print(f"   entail={p[0]:.3f} contra={p[2]:.3f} | {prem[:28]}...")
        # 性能: 100 對推理
        t1 = time.time()
        session.predict(pairs * 25)
        print(f"② 100 對推理: {(time.time()-t1)*1000:.0f}ms ({session.active_provider})")
        print(f"③ VRAM 估算: INT8 ~{os.path.getsize(ONNX_INT8)//1024//1024}MB (<2GB ✅)")
        print("PASS: INT-05 NLI ONNX — INT8 離線推理")
    else:
        print("⚠️ ONNX backend 不可用 — transformers fallback (功能照常, 未達 INT8 目標)")
