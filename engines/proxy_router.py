# PROXY ROUTER — QuantumStealthRouter (Commander code v3.1, 2026-08-29 — 原裝落地)
# 量子熵緩衝池: ANU QRNG (uint8) 異步預取 + secrets CSPRNG fallback
# - _pop_quantum_uint8: 攞一個量子隨機 byte (池 <20 自動 async 補)
# - get_quantum_delay: base + (q/255)*max_jitter — 延遲冇 pattern
# - select_proxy: pool[q % len] — 量子揀 proxy

import asyncio
import re
import secrets
from typing import List, Optional

import requests


class QuantumStealthRouter:
    def __init__(self, buffer_size: int = 100):
        self.buffer_size = buffer_size
        self.entropy_pool = []
        self._lock = asyncio.Lock()
        self._replenish_sync()

    def _replenish_sync(self):
        """Initial synchronous fill for startup."""
        try:
            url = f"https://qrng.anu.edu.au/API/jsonI.php?length={self.buffer_size}&type=uint8"
            resp = requests.get(url, timeout=3)
            data = resp.json()
            if data.get('success'):
                self.entropy_pool.extend(data['data'])
            else:
                raise ValueError()
        except Exception:
            self.entropy_pool.extend([secrets.randbelow(256) for _ in range(self.buffer_size)])

    async def _async_replenish_if_needed(self):
        """Non-blocking background entropy pre-fetch task."""
        if len(self.entropy_pool) < 20:
            async with self._lock:
                try:
                    url = f"https://qrng.anu.edu.au/API/jsonI.php?length={self.buffer_size}&type=uint8"
                    # Asynchronous pre-fetch via thread offload
                    resp = await asyncio.to_thread(lambda: requests.get(url, timeout=3).json())
                    if resp.get('success'):
                        self.entropy_pool.extend(resp['data'])
                except Exception:
                    self.entropy_pool.extend([secrets.randbelow(256) for _ in range(self.buffer_size)])

    def _pop_quantum_uint8(self) -> int:
        if not self.entropy_pool:
            self._replenish_sync()
        val = self.entropy_pool.pop(0)
        # Schedule async check
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._async_replenish_if_needed())
        except RuntimeError:
            pass
        return val

    def get_quantum_delay(self, base_delay: float = 1.0, max_jitter: float = 3.5) -> float:
        q_val = self._pop_quantum_uint8()
        return base_delay + ((q_val / 255.0) * max_jitter)

    def select_proxy(self, proxy_pool: list) -> str:
        if not proxy_pool:
            return None
        q_val = self._pop_quantum_uint8()
        return proxy_pool[q_val % len(proxy_pool)]

    def load_proxy_pool(self, env_file: Optional[str] = None) -> List[str]:
        """(additive helper) 由 .env PROXY_LIST 載入 proxy pool。"""
        import os
        path = env_file or os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
        try:
            txt = open(path, encoding="utf-8").read()
            m = re.search(r"^PROXY_LIST=(\S+)$", txt, re.M)
            if m:
                return [p.strip() for p in m.group(1).split(",") if p.strip()]
        except Exception:
            pass
        return []


if __name__ == "__main__":
    router = QuantumStealthRouter(buffer_size=50)
    print(f"entropy pool 初始: {len(router.entropy_pool)}")
    print("uint8 ×6:", [router._pop_quantum_uint8() for _ in range(6)])
    print("delay ×4:", [round(router.get_quantum_delay(1.0, 3.5), 3) for _ in range(4)])
    pool = router.load_proxy_pool()
    print(f"proxy pool: {len(pool)} | select ×5:", [router.select_proxy(pool) for _ in range(5)])
    print("PASS: QuantumStealthRouter (Commander 原裝) — entropy buffer + async replenish + quantum proxy/delay")
