# shadow_sentinel.py — ShadowSentinel (Commander draft 2026-08-30)
# 影子圖譜 (ShadowNode/SHADOW_CO_OCCURS) 完全隔離主圖譜:
# GDELT 高衝擊實體 -> Shadow 圖 -> Louvain (>=3) -> SNIPER 鑑定
# -> verified -> 升格主圖 (Entity + tasks); 雜訊 -> 攔截 (主圖零污染)
import json
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

logging.basicConfig(level=logging.INFO,
                    format="%(asctime)s - [SENTINEL] - %(message)s")


class ShadowSentinel:
    """全球影子哨兵 — 零 token 掃描, 發現異常先花 token (狙擊)。"""

    def __init__(self, neo4j_uri=None, neo4j_user=None, neo4j_pass=None,
                 llm_client=None):
        # 唔傳參數 -> 讀部門 .env (真 driver)
        if not (neo4j_uri and neo4j_user and neo4j_pass):
            env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
            for line in open(env_path, encoding="utf-8"):
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip())
        from int_archive import get_neo4j_driver
        self.driver = get_neo4j_driver()
        self.llm = llm_client
        self.bq_client = None
        try:
            from google.cloud import bigquery
            self.bq_client = bigquery.Client()  # 自動讀取 GCP Credentials
        except Exception as e:
            logging.info(f"BigQuery client 起唔到 ({type(e).__name__}) — 用 GKG export fallback")

    # ---------- 步驟 1a: BigQuery 無源數據管道 (Commander BQ 規格 2026-08-30) ----------
    def _fetch_from_bigquery(self, limit: int = 500):
        """GCP BigQuery GDELT 2.0 — 過去 24h 高危機 GKG (V2Themes) -> entity_pairs + news_map。
        0 Token。冇 credentials -> 誠實回 [], {}。"""
        if self.bq_client is None:
            return [], {}
        query = """
        SELECT
            DocumentIdentifier AS url,
            V2Themes AS themes
        FROM gdelt-bq.gdeltv2.gkg_partitioned
        WHERE _PARTITIONTIME >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL 1 DAY)
          AND V2Themes IS NOT NULL
          AND (V2Tone LIKE '%,-%' OR V2Themes LIKE '%CRISIS%' OR V2Themes LIKE '%MILITARY%')
        LIMIT @limit
        """
        try:
            job = self.bq_client.query(query, job_config=__import__(
                "google.cloud.bigquery", fromlist=["QueryJobConfig"]).QueryJobConfig(
                query_parameters=[__import__(
                    "google.cloud.bigquery", fromlist=["ScalarQueryParameter"]).ScalarQueryParameter(
                    "limit", "INT64", limit)]))
            entity_pairs, news_map = [], {}
            for row in job.result():
                url = row.url
                raw_themes = [t.split(",")[0] for t in row.themes.split(";") if t]
                # 剔走寬泛廢詞 + TAX_ 前綴 (Commander 原裝 filter)
                filtered = [t for t in raw_themes if len(t) > 4 and not t.startswith("TAX_")]
                top = filtered[:5]
                for i in range(len(top)):
                    for j in range(i + 1, len(top)):
                        entity_pairs.append((top[i], top[j]))
                        news_map.setdefault(top[i], []).append(url)
            logging.info(f"BigQuery 成功提取 {len(entity_pairs)} 組影子關係邊")
            return entity_pairs, news_map
        except Exception as e:
            logging.error(f"BigQuery 查詢失敗: {e} (fallback GKG export)")
            return [], {}

    # ---------- 步驟 1: 哨兵循環 ----------
    def run_sentinel_cycle(self, entity_pairs: list = None, news_map: dict = None):
        """BigQuery 優先 (Commander BQ 規格) — BQ 冇數據/冇憑證就 GKG/收網 pairs。"""
        logging.info("啟動全球影子哨兵掃描 (BigQuery 無源數據管道)...")
        if entity_pairs is None:
            entity_pairs, news_map = self._fetch_from_bigquery()
        if not entity_pairs:
            logging.warning("BigQuery 未回傳有效數據，結束本輪循環。")
            return {"shadow_pairs": 0, "clusters": 0, "source": "bq-empty"}
        self._ingest_shadow_graph(entity_pairs)
        anomalous_clusters = self._detect_topological_anomalies()
        if anomalous_clusters:
            for cluster in anomalous_clusters:
                self._trigger_sniper(cluster, news_map or {})
        else:
            logging.info("未偵測到異常拓撲聚落。本輪 0 Token 消耗完成。")
        return {"shadow_pairs": len(entity_pairs),
                "clusters": len(anomalous_clusters), "source": "bq"}

    # ---------- 步驟 2: 影子圖譜 (完全隔離) ----------
    def _ingest_shadow_graph(self, entity_pairs):
        """GDELT 實體 -> ShadowNode + SHADOW_CO_OCCURS (唔掂主圖)。
        C 方案 (Commander 2026-08-30): weight cap 100 — 到頂唔再加 (防壟斷)。"""
        query = """
        UNWIND $pairs AS pair
        MERGE (a:ShadowNode {name: pair[0]})
        MERGE (b:ShadowNode {name: pair[1]})
        MERGE (a)-[r:SHADOW_CO_OCCURS]->(b)
        ON CREATE SET r.weight = 1, r.created_at = datetime()
        ON MATCH SET r.weight = CASE WHEN r.weight >= 100 THEN 100
                                     ELSE r.weight + 1 END,
                     r.last_seen = datetime()
        """
        with self.driver.session() as session:
            session.run(query, pairs=entity_pairs)
        logging.info(f"影子圖譜更新完畢: {len(entity_pairs)} pairs")

    # ---------- 步驟 3: 數學雷達 (Louvain) ----------
    def _detect_topological_anomalies(self, min_size: int = 3):
        """Shadow 圖 Louvain — GDS 有就用, 冇就 python-louvain fallback。
        閾值: >=3 節點 (Commander draft 原值)。"""
        try:
            # GDS 路徑 (如果 plugin 裝咗)
            with self.driver.session() as session:
                session.run(
                    "CALL gds.graph.project('shadowGraph', 'ShadowNode', "
                    "'SHADOW_CO_OCCURS', {relationshipProperties: 'weight'}) "
                    "YIELD graphName, nodeCount, relationshipCount")
                result = session.run(
                    "CALL gds.louvain.stream('shadowGraph', "
                    "{relationshipWeightProperty: 'weight'}) "
                    "YIELD nodeId, communityId "
                    "WITH communityId, collect(gds.util.asNode(nodeId).name) AS members, "
                    "count(nodeId) AS size WHERE size >= $min RETURN communityId, members, size",
                    {"min": min_size}).data()
                session.run("CALL gds.graph.drop('shadowGraph') YIELD graphName")
                return [{"communityId": r["communityId"], "members": r["members"],
                         "size": r["size"]} for r in result]
        except Exception as e:
            logging.info(f"GDS 唔掂 ({type(e).__name__}) — python fallback")
        # Fallback: networkx 連通組件/Louvain (稀疏圖 -> 連通組件, 同 Phase B 修真一致)
        try:
            import networkx as nx
            G = nx.Graph()
            with self.driver.session() as session:
                for rec in session.run("MATCH (n:ShadowNode) RETURN n.name AS name"):
                    G.add_node(rec["name"])
                for rec in session.run(
                    "MATCH (a:ShadowNode)-[r:SHADOW_CO_OCCURS]->(b:ShadowNode) "
                    "RETURN a.name AS a, b.name AS b, r.weight AS w"):
                    G.add_edge(rec["a"], rec["b"], weight=float(rec["w"] or 1.0))
            if G.number_of_edges() == 0:
                return []
            avg_degree = 2.0 * G.number_of_edges() / max(G.number_of_nodes(), 1)
            if avg_degree < 2.0:
                comms = [c for c in nx.connected_components(G)]
            else:
                comms = nx.community.louvain_communities(G, weight="weight", seed=7)
            return [{"communityId": i, "members": sorted(c), "size": len(c)}
                    for i, c in enumerate(comms) if len(c) >= min_size]
        except Exception as e:
            logging.error(f"shadow 偵測失敗: {e}")
            return []

    def run_shadow_maintenance(self, decay_factor: float = 0.9,
                               floor: float = 0.2, ttl_days: int = 30,
                               weight_cap: int = 100, node_cap: int = 50000) -> dict:
        """Shadow 圖回收 (Commander A+B+C+D 2026-08-30):
        A. 時間衰減: 所有邊 weight ×0.9 — weight = 近期活動度 (爆發語義修正)
        B. TTL 驅逐: last_seen > ttl_days 邊刪 + 孤立 shadow 節點刪
        C. Weight cap: 超過 cap 嘅邊 weight 封頂 (保險, ingest 已有 CASE)
        D. 尺寸警衞: Shadow 節點 > node_cap (50k) → 逐舊驅逐到 cap 以下
        """
        out = {"decayed": 0, "edges_evicted": 0, "nodes_evicted": 0, "capped": 0}
        with self.driver.session() as s:
            # A. 衰減 (weight × factor, floor 以下刪)
            r1 = s.run(
                "MATCH ()-[r:SHADOW_CO_OCCURS]->() "
                "WHERE r.weight * $f >= $floor "
                "SET r.weight = r.weight * $f",
                {"f": decay_factor, "floor": floor})
            out["decayed"] = r1.consume().counters.properties_set or 0
            # 衰減到 floor 以下嘅邊刪除
            r2 = s.run(
                "MATCH ()-[r:SHADOW_CO_OCCURS]->() "
                "WHERE r.weight < $floor DETACH DELETE r",
                {"floor": floor})
            out["edges_evicted"] = r2.consume().counters.relationships_deleted or 0
            # B. TTL: 舊邊刪除
            r3 = s.run(
                "MATCH ()-[r:SHADOW_CO_OCCURS]->() "
                "WHERE r.last_seen < datetime() - duration({days: $d}) "
                "DETACH DELETE r",
                {"d": ttl_days})
            out["edges_evicted"] += r3.consume().counters.relationships_deleted or 0
            # B. 孤立 shadow 節點刪除 (冇邊 = 死實體)
            r4 = s.run(
                "MATCH (n:ShadowNode) WHERE NOT (n)--() DETACH DELETE n")
            out["nodes_evicted"] = r4.consume().counters.nodes_deleted or 0
            # C. Weight cap 保險 (衰減後 cap 上限)
            r5 = s.run(
                "MATCH ()-[r:SHADOW_CO_OCCURS]->() "
                "WHERE r.weight > $cap SET r.weight = $cap",
                {"cap": weight_cap})
            out["capped"] = r5.consume().counters.properties_set or 0
            # D. 尺寸警衞: 節點 > node_cap -> 逐舊驅逐 (batch 直到 cap 以下)
            total = s.run("MATCH (n:ShadowNode) RETURN count(n) AS c").data()[0]["c"]
            if total > node_cap:
                while True:
                    n_left = s.run(
                        "MATCH (n:ShadowNode) RETURN count(n) AS c").data()[0]["c"]
                    if n_left <= node_cap:
                        break
                    r6 = s.run(
                        "MATCH (n:ShadowNode)-[r]-() "
                        "WITH n, max(r.last_seen) AS ls ORDER BY ls LIMIT 500 "
                        "DETACH DELETE n")
                    out["nodes_evicted"] += r6.consume().counters.nodes_deleted or 0
                logging.warning(f"尺寸警衞觸發: {total} > {node_cap} — 驅逐到 cap")
        logging.info(f"Shadow maintenance: decayed={out['decayed']} "
                     f"capped={out['capped']} edges_evicted={out['edges_evicted']} "
                     f"nodes_evicted={out['nodes_evicted']}")
        return out

    # ---------- 步驟 4: LLM 精準狙擊 (SNIPER-V1) ----------
    def _trigger_sniper(self, cluster, news_map: dict = None):
        """Agent 05 SNIPER 鑑定 — news_map 溯源 URL (最多 3 條, 防 token 爆表)。
        通過就升格主圖。"""
        members = cluster["members"]
        logging.warning(f"🎯 [SNIPER TARGET] 發現異常高密度聚落: {members}")
        related_urls = []
        if news_map:
            for m in members:
                related_urls.extend(news_map.get(m, []))
        related_urls = list(dict.fromkeys(related_urls))[:3]
        from sentinel_sniper import snipe
        result = snipe({"members": members, "size": len(members)},
                       extra_news=related_urls)
        if result.get("is_verified"):
            task_id = result.get("auto_task_id") or f"OP-AUTO-{members[0][:12].upper()}"
            logging.error(f"🚨 [CRITICAL ALERT] 成功偵測到『未知之未知』實體危機! "
                          f"Auto Task: {task_id}")
            self._promote_to_main_graph(members, task_id,
                                        keywords=result.get("recommended_keywords"),
                                        reasoning=result.get("reasoning"))
            return {"task_id": task_id, "verified": True, "cluster": members,
                    "keywords": result.get("recommended_keywords")}
        logging.info(f"聚落 {members} 被 Agent 05 判定為噪音/公關話術，攔截完成。")
        return {"verified": False, "cluster": members}

    # ---------- 步驟 5: 拓撲升格 (Shadow -> Entity) ----------
    def _promote_to_main_graph(self, members, task_id, keywords=None, reasoning=None):
        """升格: ShadowNode -> Entity + tasks (Commander Cypher)。
        修真 09-03: members canonical 歸一 (USA/US 升格前合併)"""
        from entity_canonical import normalize_entity_name
        members = [normalize_entity_name(m) for m in members]
        members = [m for m in members if m]  # artifacts 唔升格
        if not members:
            return
        query = """
        MATCH (n:ShadowNode)
        WHERE n.name IN $members
        REMOVE n:ShadowNode
        SET n:Entity, n.tasks = CASE WHEN $task_id IN n.tasks THEN n.tasks
                                     ELSE coalesce(n.tasks, []) + [$task_id] END
        """
        with self.driver.session() as session:
            session.run(query, members=members, task_id=task_id)
        # 立案記錄 (等 Commander Y/N 授權 QUBO)
        from auto_task_generation import register_pending
        register_pending({"members": members, "size": len(members)},
                         task_name=task_id, keywords=keywords, reasoning=reasoning)
        logging.info(f"[{task_id}] 節點已升格為正規情報。下一輪 6h Cron 展開深度 QUBO 計算。")

    def close(self):
        try:
            self.driver.close()
        except Exception:
            pass


if __name__ == "__main__":
    # 演示: 鋰/港口罷工聚落 (Commander draft 例子)
    sentinel = ShadowSentinel()
    pairs = [("Lithium", "Port_Strike"), ("Export_Halt", "Lithium"),
             ("Company_A", "Port_Strike"), ("Lithium", "Smelter"),
             ("Smelter", "Export_Halt")]
    out = sentinel.run_sentinel_cycle(pairs)
    print(json.dumps(out, ensure_ascii=False))
    sentinel.close()
