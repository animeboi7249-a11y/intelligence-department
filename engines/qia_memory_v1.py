
from __future__ import annotations
import json, math, sqlite3, time, uuid, re
from dataclasses import dataclass, asdict
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

SCHEMA_VERSION = 1

class MemoryType(str, Enum):
    FACT="FACT"; EXPERIENCE="EXPERIENCE"; EPISODE="EPISODE"
    PROCEDURE="PROCEDURE"; CAPABILITY="CAPABILITY"; DECISION="DECISION"
    PREFERENCE="PREFERENCE"; POLICY="POLICY"

class MemoryState(str, Enum):
    RAW="RAW"; CANDIDATE="CANDIDATE"; VALIDATING="VALIDATING"
    ACTIVE="ACTIVE"; CONFIRMED="CONFIRMED"; STALE="STALE"; ARCHIVED="ARCHIVED"

class MemoryScope(str, Enum):
    GLOBAL="GLOBAL"; AGENT="AGENT"; PRIVATE="PRIVATE"

class RelationType(str, Enum):
    SUPPORTS="SUPPORTS"; CONTRADICTS="CONTRADICTS"; DERIVED_FROM="DERIVED_FROM"
    RELATED_TO="RELATED_TO"; DEPENDS_ON="DEPENDS_ON"; REFINES="REFINES"
    REPLACES="REPLACES"; VALIDATES="VALIDATES"; INVALIDATES="INVALIDATES"
    USED_BY="USED_BY"; PRODUCES="PRODUCES"

def clamp(x, lo=0.0, hi=1.0): return max(lo, min(hi, float(x)))
def now(): return time.time()
def tokens(s): return set(re.findall(r"[A-Za-z0-9_\u4e00-\u9fff]+", s.lower()))

@dataclass
class Provenance:
    source_type: str="agent"; source_id: str=""; source_uri: str=""; author: str=""
    observed_at: float=0.0; captured_at: float=0.0; evidence_ids: tuple[str,...]=()
    def __post_init__(self):
        t=now()
        if not self.observed_at: self.observed_at=t
        if not self.captured_at: self.captured_at=t

@dataclass
class Memory:
    id: str; memory_type: MemoryType; state: MemoryState; scope: MemoryScope
    owner_id: str; title: str; content: str
    confidence: float; utility: float; reliability: float; freshness: float
    usage_count: int; created_at: float; updated_at: float; last_used_at: float
    provenance: Provenance; tags: tuple[str,...]=(); version: int=1

@dataclass
class RetrievalResult:
    memory: Memory; score: float; reasons: tuple[str,...]

class SQLiteMemoryStore:
    """Persistence layer. QIA intelligence stays above this layer."""
    def __init__(self, path="qia_memory.db"):
        self.path=Path(path); self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn=sqlite3.connect(str(self.path)); self.conn.row_factory=sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self.conn.execute("PRAGMA foreign_keys=ON"); self._schema()
    def _schema(self):
        self.conn.executescript("""
        CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS memories(
          id TEXT PRIMARY KEY,memory_type TEXT NOT NULL,state TEXT NOT NULL,
          scope TEXT NOT NULL,owner_id TEXT NOT NULL,title TEXT NOT NULL,content TEXT NOT NULL,
          confidence REAL NOT NULL,utility REAL NOT NULL,reliability REAL NOT NULL,
          freshness REAL NOT NULL,usage_count INTEGER NOT NULL DEFAULT 0,
          created_at REAL NOT NULL,updated_at REAL NOT NULL,last_used_at REAL NOT NULL DEFAULT 0,
          provenance_json TEXT NOT NULL,tags_json TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS relations(
          id TEXT PRIMARY KEY,from_id TEXT NOT NULL,to_id TEXT NOT NULL,
          relation_type TEXT NOT NULL,confidence REAL NOT NULL,created_at REAL NOT NULL,
          metadata_json TEXT NOT NULL,FOREIGN KEY(from_id) REFERENCES memories(id),
          FOREIGN KEY(to_id) REFERENCES memories(id));
        CREATE TABLE IF NOT EXISTS outcomes(
          id TEXT PRIMARY KEY,memory_id TEXT NOT NULL,task_id TEXT NOT NULL,
          success INTEGER NOT NULL,utility REAL NOT NULL,notes TEXT NOT NULL,
          created_at REAL NOT NULL,FOREIGN KEY(memory_id) REFERENCES memories(id));
        CREATE TABLE IF NOT EXISTS retrieval_events(
          id TEXT PRIMARY KEY,memory_id TEXT NOT NULL,task_id TEXT NOT NULL,
          score REAL NOT NULL,used INTEGER NOT NULL,created_at REAL NOT NULL,
          FOREIGN KEY(memory_id) REFERENCES memories(id));
        CREATE INDEX IF NOT EXISTS idx_mem_state ON memories(state);
        CREATE INDEX IF NOT EXISTS idx_mem_type ON memories(memory_type);
        CREATE INDEX IF NOT EXISTS idx_mem_owner ON memories(scope,owner_id);
        """)
        self.conn.execute("INSERT OR REPLACE INTO meta VALUES(?,?)",
                          ("schema_version",str(SCHEMA_VERSION)))
        self.conn.commit()
    def close(self): self.conn.close()
    def __enter__(self): return self
    def __exit__(self, exc_type, exc, tb): self.close(); return False
    def save(self,m):
        self.conn.execute("""
        INSERT INTO memories VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET memory_type=excluded.memory_type,state=excluded.state,
        scope=excluded.scope,owner_id=excluded.owner_id,title=excluded.title,content=excluded.content,
        confidence=excluded.confidence,utility=excluded.utility,reliability=excluded.reliability,
        freshness=excluded.freshness,usage_count=excluded.usage_count,updated_at=excluded.updated_at,
        last_used_at=excluded.last_used_at,provenance_json=excluded.provenance_json,
        tags_json=excluded.tags_json,version=excluded.version""",(
            m.id,m.memory_type.value,m.state.value,m.scope.value,m.owner_id,m.title,m.content,
            m.confidence,m.utility,m.reliability,m.freshness,m.usage_count,m.created_at,m.updated_at,
            m.last_used_at,json.dumps(asdict(m.provenance),ensure_ascii=False),
            json.dumps(list(m.tags),ensure_ascii=False),m.version))
        self.conn.commit()
    def get(self,i):
        r=self.conn.execute("SELECT * FROM memories WHERE id=?",(i,)).fetchone()
        return self._convert(r) if r else None
    def list(self, state=None, memory_type=None, scope=None, owner_id=None, limit=1000):
        c=[]; p=[]
        if state: c.append("state=?"); p.append(state.value)
        if memory_type: c.append("memory_type=?"); p.append(memory_type.value)
        if scope: c.append("scope=?"); p.append(scope.value)
        if owner_id is not None: c.append("owner_id=?"); p.append(owner_id)
        where=(" WHERE "+" AND ".join(c)) if c else ""
        rows=self.conn.execute("SELECT * FROM memories"+where+" ORDER BY updated_at DESC LIMIT ?",(*p,limit)).fetchall()
        return [self._convert(r) for r in rows]
    def add_relation(self,a,b,t,confidence=1.0,metadata=None):
        i=str(uuid.uuid4())
        self.conn.execute("INSERT INTO relations VALUES(?,?,?,?,?,?,?)",
          (i,a,b,t.value,clamp(confidence),now(),json.dumps(metadata or {},ensure_ascii=False)))
        self.conn.commit(); return i
    def relations(self,i):
        return [dict(r) for r in self.conn.execute(
          "SELECT * FROM relations WHERE from_id=? OR to_id=? ORDER BY created_at DESC",(i,i)).fetchall()]
    def outcome(self,memory_id,task_id,success,utility,notes=""):
        self.conn.execute("INSERT INTO outcomes VALUES(?,?,?,?,?,?,?)",
          (str(uuid.uuid4()),memory_id,task_id,int(success),clamp(utility),notes,now()))
        self.conn.commit()
    def retrieval(self,memory_id,task_id,score,used=False):
        self.conn.execute("INSERT INTO retrieval_events VALUES(?,?,?,?,?,?)",
          (str(uuid.uuid4()),memory_id,task_id,score,int(used),now())); self.conn.commit()
    @staticmethod
    def _convert(r):
        p=json.loads(r["provenance_json"]); p["evidence_ids"]=tuple(p.get("evidence_ids",[]))
        return Memory(r["id"],MemoryType(r["memory_type"]),MemoryState(r["state"]),
          MemoryScope(r["scope"]),r["owner_id"],r["title"],r["content"],float(r["confidence"]),
          float(r["utility"]),float(r["reliability"]),float(r["freshness"]),int(r["usage_count"]),
          float(r["created_at"]),float(r["updated_at"]),float(r["last_used_at"]),
          Provenance(**p),tuple(json.loads(r["tags_json"])),int(r["version"]))

class QIAMemory:
    """Memory intelligence layer: ingest, retrieve, validate, learn, consolidate."""
    def __init__(self,store,evaluator:Optional[Callable[[dict],dict]]=None):
        self.store=store; self.evaluator=evaluator
    def ingest(self,*,memory_type,title,content,scope=MemoryScope.AGENT,owner_id="",
               confidence=.5,utility=.5,reliability=.5,freshness=1.0,tags=(),
               provenance=None,state=MemoryState.CANDIDATE,evaluate=True):
        t=now(); m=Memory(str(uuid.uuid4()),memory_type,state,scope,owner_id,title.strip(),
          content.strip(),clamp(confidence),clamp(utility),clamp(reliability),clamp(freshness),
          0,t,t,0,provenance or Provenance(source_id=owner_id),
          tuple(sorted(set(str(x).strip() for x in tags if str(x).strip()))),1)
        if evaluate and self.evaluator:
            r=self.evaluator(asdict(m))
            for k in ("confidence","utility","reliability","freshness"):
                if k in r: setattr(m,k,clamp(r[k]))
            if "memory_type" in r: m.memory_type=MemoryType(r["memory_type"])
            if "state" in r: m.state=MemoryState(r["state"])
        if evaluate:
            score=.4*m.confidence+.3*m.reliability+.2*m.utility+.1*m.freshness
            if m.state==MemoryState.CANDIDATE:
                if score>=.75: m.state=MemoryState.ACTIVE
                elif score<.25: m.state=MemoryState.RAW
        self.store.save(m); return m
    def retrieve(self,query,*,task_id="",owner_id="",scope=None,memory_types=None,limit=8,include_stale=False):
        states={MemoryState.ACTIVE,MemoryState.CONFIRMED}
        if include_stale: states.add(MemoryState.STALE)
        qt=tokens(query); out=[]
        for m in self.store.list(scope=scope,limit=5000):
            if m.state not in states: continue
            if m.scope!=MemoryScope.GLOBAL and owner_id and m.owner_id not in ("",owner_id): continue
            if memory_types and m.memory_type not in memory_types: continue
            tt=tokens(f"{m.title} {m.content} {' '.join(m.tags)}")
            rel=len(qt&tt)/max(1,len(qt))
            quality=.35*m.confidence+.25*m.reliability+.2*m.utility+.2*m.freshness
            score=clamp(.5*rel+.3*quality+min(math.log1p(m.usage_count)/10,.15)+(.1 if m.state==MemoryState.CONFIRMED else 0))
            if score>.05: out.append(RetrievalResult(m,score,(f"relevance={rel:.2f}",f"quality={quality:.2f}")))
        out.sort(key=lambda x:x.score,reverse=True); out=out[:limit]
        for x in out: self.store.retrieval(x.memory.id,task_id or "anonymous",x.score)
        return out
    def mark_used(self,i,task_id=""):
        m=self.store.get(i)
        if not m:return None
        m.usage_count+=1;m.last_used_at=now();m.updated_at=now();self.store.save(m)
        self.store.retrieval(i,task_id or "anonymous",1.0,True);return m
    def transition(self,i,new_state,reason=""):
        m=self.store.get(i)
        if not m: raise KeyError(i)
        allowed={
          MemoryState.RAW:{MemoryState.CANDIDATE,MemoryState.ARCHIVED},
          MemoryState.CANDIDATE:{MemoryState.VALIDATING,MemoryState.ACTIVE,MemoryState.RAW,MemoryState.ARCHIVED},
          MemoryState.VALIDATING:{MemoryState.ACTIVE,MemoryState.CONFIRMED,MemoryState.CANDIDATE,MemoryState.STALE,MemoryState.ARCHIVED},
          MemoryState.ACTIVE:{MemoryState.CONFIRMED,MemoryState.STALE,MemoryState.ARCHIVED},
          MemoryState.CONFIRMED:{MemoryState.STALE,MemoryState.ARCHIVED},
          MemoryState.STALE:{MemoryState.ACTIVE,MemoryState.CONFIRMED,MemoryState.ARCHIVED},
          MemoryState.ARCHIVED:{MemoryState.CANDIDATE}}
        if new_state not in allowed[m.state]: raise ValueError(f"invalid transition {m.state}->{new_state}")
        m.state=new_state;m.updated_at=now()
        if reason:m.tags=tuple(sorted(set(m.tags)|{f"transition:{reason}"}))
        self.store.save(m);return m
    def validate(self,i,*,confidence=None,reliability=None,evidence_ids=(),confirmed=False):
        m=self.store.get(i)
        if not m: raise KeyError(i)
        if confidence is not None:m.confidence=clamp(confidence)
        if reliability is not None:m.reliability=clamp(reliability)
        ev=tuple(dict.fromkeys((*m.provenance.evidence_ids,*evidence_ids)))
        m.provenance=Provenance(m.provenance.source_type,m.provenance.source_id,m.provenance.source_uri,
          m.provenance.author,m.provenance.observed_at,m.provenance.captured_at,ev)
        m.state=MemoryState.CONFIRMED if confirmed else MemoryState.ACTIVE;m.updated_at=now();self.store.save(m);return m
    def flag_conflict(self,a,b,confidence=1.0):
        return (self.store.add_relation(a,b,RelationType.CONTRADICTS,confidence),
                self.store.add_relation(b,a,RelationType.CONTRADICTS,confidence))
    def resolve_conflict(self,a,b,preferred=None,reason=""):
        x,y=self.store.get(a),self.store.get(b)
        if not x or not y:raise KeyError("both memories required")
        if preferred==a:w,l=x,y
        elif preferred==b:w,l=y,x
        else:
            sx=.55*x.confidence+.45*x.reliability; sy=.55*y.confidence+.45*y.reliability
            if abs(sx-sy)<.1:
                x.state=y.state=MemoryState.STALE;x.updated_at=y.updated_at=now();self.store.save(x);self.store.save(y);return
            w,l=(x,y) if sx>sy else (y,x)
        l.state=MemoryState.STALE;l.updated_at=now();w.updated_at=now()
        w.tags=tuple(sorted(set(w.tags)|{"conflict-resolved"}));self.store.save(w);self.store.save(l)
        self.store.add_relation(w.id,l.id,RelationType.REPLACES,w.confidence,{"reason":reason})
    def record_outcome(self,i,*,task_id,success,utility,notes=""):
        m=self.store.get(i)
        if not m:raise KeyError(i)
        u=clamp(utility);self.store.outcome(i,task_id,success,u,notes)
        if success:
            m.reliability=clamp(.85*m.reliability+.15);m.utility=clamp(.8*m.utility+.2*u)
        else:
            m.reliability=clamp(.9*m.reliability);m.utility=clamp(.85*m.utility+.15*u)
        m.updated_at=now();self.store.save(m);return m
    def consolidate(self,*,owner_id="",min_items=3,limit=100):
        xs=self.store.list(memory_type=MemoryType.EXPERIENCE,state=MemoryState.ACTIVE,
                           owner_id=owner_id if owner_id else None,limit=limit)
        groups=[]
        for x in xs:
            tx=tokens(f"{x.title} {x.content}"); placed=False
            for g in groups:
                gt=set()
                for y in g:gt|=tokens(f"{y.title} {y.content}")
                if len(tx&gt)/max(1,len(tx))>=.3:g.append(x);placed=True;break
            if not placed:groups.append([x])
        candidates=[]
        for g in groups:
            if len(g)<min_items:continue
            common=None
            for x in g:
                t=tokens(f"{x.title} {x.content}");common=t if common is None else common&t
            title="Procedure candidate: "+" ".join(sorted(common or [])[:6])
            content="Repeated pattern from %d experiences:\n%s"%(len(g),"\n".join(f"- {x.title}: {x.content[:300]}" for x in g))
            conf=sum(x.confidence for x in g)/len(g)
            candidates.append((tuple(x.id for x in g),title,content,clamp(conf*min(1,.5+.1*len(g)))))
        return candidates
    def materialize_procedure(self,candidate,*,owner_id="",scope=MemoryScope.AGENT):
        ids,title,content,conf=candidate
        m=self.ingest(memory_type=MemoryType.PROCEDURE,title=title,content=content,scope=scope,owner_id=owner_id,
                     confidence=conf,reliability=conf,utility=.6,tags=("consolidated",))
        for i in ids:self.store.add_relation(m.id,i,RelationType.DERIVED_FROM,conf)
        return m
    def capability_candidates(self,*,owner_id="",min_successes=3):
        ps=self.store.list(memory_type=MemoryType.PROCEDURE,owner_id=owner_id if owner_id else None,limit=1000);out=[]
        for p in ps:
            if p.state not in (MemoryState.ACTIVE,MemoryState.CONFIRMED):continue
            n=self.store.conn.execute("SELECT COUNT(*) n FROM outcomes WHERE memory_id=? AND success=1",(p.id,)).fetchone()["n"]
            if n>=min_successes:out.append((p.id,p.title,p.content,p.reliability,int(n)))
        return out
    def materialize_capability(self,candidate,*,owner_id="",scope=MemoryScope.AGENT):
        pid,name,desc,conf,n=candidate
        m=self.ingest(memory_type=MemoryType.CAPABILITY,title=name,content=desc,scope=scope,owner_id=owner_id,
                     confidence=conf,reliability=conf,utility=.8,tags=("derived-capability",))
        self.store.add_relation(m.id,pid,RelationType.DERIVED_FROM,conf);return m
    def decay(self,half_life_days=30):
        changed=0
        for m in self.store.list(limit=100000):
            age=max(0,(now()-m.updated_at)/86400)
            m.freshness=clamp(.5**(age/half_life_days))
            if m.state in (MemoryState.ACTIVE,MemoryState.CONFIRMED) and m.freshness<.15:m.state=MemoryState.STALE
            m.updated_at=now();self.store.save(m);changed+=1
        return changed
    def export_json(self):
        ms=self.store.list(limit=100000);rels=[]
        for m in ms:rels.extend(self.store.relations(m.id))
        return json.dumps({"schema_version":SCHEMA_VERSION,"exported_at":now(),
                           "memories":[self._dict(m) for m in ms],"relations":rels},
                          ensure_ascii=False,indent=2)
    @staticmethod
    def _dict(m):
        d=asdict(m);d["memory_type"]=m.memory_type.value;d["state"]=m.state.value;d["scope"]=m.scope.value
        d["tags"]=list(m.tags);d["provenance"]["evidence_ids"]=list(m.provenance.evidence_ids);return d

def health_check():
    s=SQLiteMemoryStore(":memory:");q=QIAMemory(s);checks=[]
    try:
        m=q.ingest(memory_type=MemoryType.FACT,title="healthcheck",content="QIA memory test",
                   scope=MemoryScope.GLOBAL,confidence=.9,reliability=.9,utility=.8,tags=("healthcheck",))
        checks.append(("write",True))
        checks.append(("retrieve",any(r.memory.id==m.id for r in q.retrieve("QIA memory healthcheck"))))
        q.validate(m.id,confidence=.95,reliability=.95,confirmed=True)
        checks.append(("lifecycle",s.get(m.id).state==MemoryState.CONFIRMED))
        e=q.ingest(memory_type=MemoryType.EXPERIENCE,title="experience",content="test succeeded",
                   owner_id="healthcheck",confidence=.8,reliability=.8,utility=.8)
        s.add_relation(e.id,m.id,RelationType.SUPPORTS,.9)
        checks.append(("relation",bool(s.relations(m.id))))
        q.record_outcome(m.id,task_id="health",success=True,utility=.9)
        checks.append(("learning",s.get(m.id).reliability>=.9))
        checks.append(("export",'"memories"' in q.export_json()))
        return {"ok":all(x[1] for x in checks),"checks":checks}
    finally:s.close()

if __name__=="__main__":
    import argparse
    p=argparse.ArgumentParser()
    p.add_argument("--db",default="qia_memory.db")
    p.add_argument("--health",action="store_true")
    p.add_argument("--export")
    a=p.parse_args()
    if a.health:
        r=health_check()
        for n,ok in r["checks"]:print(f"[{'OK' if ok else 'FAIL':4}] {n}")
        print("RESULT:", "PASS" if r["ok"] else "FAIL")
        raise SystemExit(0 if r["ok"] else 1)
    s=SQLiteMemoryStore(a.db);q=QIAMemory(s)
    try:
        if a.export:
            Path(a.export).write_text(q.export_json(),encoding="utf-8");print("Exported:",a.export)
        else: print("QIA Memory v1 initialized:",Path(a.db).resolve())
    finally:s.close()
