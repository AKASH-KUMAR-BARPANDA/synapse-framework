"""Reproducible multi-domain benchmark suite: Pure-Python Synapse vs Rust [turbo].

Runs isolated subprocess workers for ``SYNAPSE_TURBO=0`` (pure Python) and
``SYNAPSE_TURBO=1`` (Rust ``synapse_turbo``), strictly asserts 100% functional
parity across all five domains before recording any timings, saves full
telemetry to ``benchmarks/results.json``, and generates dark-theme comparison
charts in ``assets/``.
"""

from __future__ import annotations

import argparse
import gc
import json
import math
import os
import platform
import random
import statistics
import subprocess
import sys
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
BENCH_DIR = Path(__file__).resolve().parent
ASSETS_DIR = REPO_ROOT / "assets"
RESULTS_PATH = BENCH_DIR / "results.json"
OVERVIEW_PLOT_PATH = ASSETS_DIR / "turbo_benchmarks_overview.png"
SCALING_PLOT_PATH = ASSETS_DIR / "turbo_scaling_curves.png"

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Package footprint verified in isolated Python 3.13 environments (Pre-v0.2.7 Legacy Base vs v0.2.8 Lean Core)
FOOTPRINT_SUMMARY: dict[str, dict[str, Any]] = {
    "bloated_legacy": {
        "label": "Pre-v0.2.7 Legacy Base",
        "packages": 138,
        "disk_mb": 562.4,
        "direct_deps": 18,
        "base_cves": 111,
    },
    "lean_v027": {
        "label": "v0.2.8 Lean Core",
        "packages": 36,
        "disk_mb": 41.0,
        "direct_deps": 8,
        "base_cves": 0,
    },
    "turbo_wheel_kb": 815,
}


def _percentile(sorted_vals: list[float], pct: float) -> float:
    """Computes linear-interpolated percentile (0-100) matching numpy.percentile."""
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def _measure(
    fn: Callable[[], Any],
    *,
    warmup: int = 1,
    iters: int = 10,
    unit_count: float = 1.0,
    unit_label: str = "ops/s",
) -> tuple[dict[str, Any], Any]:
    """Benchmarks `fn` and returns p50, p95, mean, min, max, and throughput stats."""
    last: Any = None
    for _ in range(warmup):
        last = fn()

    gc.collect()
    samples_ms: list[float] = []
    for _ in range(iters):
        t0 = time.perf_counter()
        last = fn()
        samples_ms.append((time.perf_counter() - t0) * 1000.0)

    ordered = sorted(samples_ms)
    p50_ms = statistics.median(ordered)
    p95_ms = _percentile(ordered, 95.0)
    mean_ms = statistics.fmean(ordered)
    throughput = (unit_count * 1000.0) / max(p50_ms, 1e-9)
    stats = {
        "p50_ms": round(p50_ms, 4),
        "p95_ms": round(p95_ms, 4),
        "mean_ms": round(mean_ms, 4),
        "min_ms": round(ordered[0], 4),
        "max_ms": round(ordered[-1], 4),
        "iters": iters,
        "warmup": warmup,
        "throughput": round(throughput, 2),
        "throughput_unit": unit_label,
    }
    return stats, last


def _det_hash_vec(text: str, dim: int = 384) -> list[float]:
    """Deterministic continuous cross-process 384-d feature vector via CRC32 + Adler32 hashing."""
    vec = [0.0] * dim
    for pos, tok in enumerate(text.lower().split()):
        raw = tok.encode("utf-8")
        h = zlib.crc32(raw)
        w1 = (0.65 + ((h & 0xFFFF) / 65535.0)) / (1.0 + 0.01 * pos)
        idx1 = h % dim
        vec[idx1] += w1 if ((h >> 16) & 1) == 0 else -w1

        h2 = zlib.adler32(raw)
        idx2 = (h2 * 2654435761) % dim
        w2 = 0.35 + (((h2 >> 12) & 0xFFF) / 4095.0) * 0.45
        vec[idx2] += w2 if ((h2 >> 8) & 1) == 0 else -w2
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        inv = 1.0 / norm
        return [v * inv for v in vec]
    return vec


def _make_fintech_corpus(n: int, dim: int = 384) -> tuple[list[Any], list[list[float]], list[list[float]]]:
    """Generates deterministic FinTech embeddings, docs, and query vectors."""
    from synapse.types import Document

    rng = random.Random(20260101 + n)
    sectors = ("payments", "treasury", "equities", "fx_hedging", "credit_risk")
    tickers = ("AAPL", "MSFT", "NVDA", "JPM", "V", "MA", "GS", "STRIPE")
    docs: list[Document] = []
    vecs: list[list[float]] = []

    for i in range(n):
        vec = [rng.gauss(0.0, 1.0) for _ in range(dim)]
        norm = math.sqrt(sum(x * x for x in vec))
        inv = 1.0 / norm if norm > 0.0 else 1.0
        vec = [x * inv for x in vec]
        vecs.append(vec)
        docs.append(
            Document(
                page_content=(
                    f"FinTech ledger record #{i} ticker={tickers[i % len(tickers)]} "
                    f"sector={sectors[i % len(sectors)]} quarter=2026Q{(i % 4) + 1} "
                    f"var_99={(1.2 + (i % 40) * 0.07):.2f}M"
                ),
                metadata={
                    "chunk_id": f"ft_{n}_{i:05d}",
                    "sector": sectors[i % len(sectors)],
                    "ticker": tickers[i % len(tickers)],
                },
            )
        )

    queries: list[list[float]] = []
    for q_idx in range(6):
        q_raw = [rng.gauss(0.0, 1.0) for _ in range(dim)]
        q_norm = math.sqrt(sum(x * x for x in q_raw))
        q_inv = 1.0 / q_norm if q_norm > 0.0 else 1.0
        queries.append([x * q_inv for x in q_raw])
    return docs, vecs, queries


def _make_sre_corpus(n: int) -> tuple[list[Any], list[list[float]], list[str]]:
    """Generates realistic SRE incident runbooks with exact error codes and cluster IDs."""
    from synapse.types import Document

    clusters = (
        "prod-us-east-k8s-04",
        "prod-eu-west-k8s-02",
        "redis-primary-eu-west-2",
        "pg-ledger-us-east-1",
    )
    services = (
        "CheckoutAPI",
        "AuthGateway",
        "SessionCache",
        "LedgerIngestor",
        "BillingWorker",
    )
    error_tags = (
        "ERR_HTTP_504_UPSTREAM",
        "ERR_GRPC_DEADLINE_104",
        "ERR_TLS_HANDSHAKE_311",
        "ERR_DNS_NXDOMAIN_207",
    )

    docs: list[Document] = []
    vecs: list[list[float]] = []
    for i in range(n):
        cluster = clusters[i % len(clusters)]
        service = services[i % len(services)]
        err = error_tags[i % len(error_tags)]
        extra = ""
        if i == n // 3:
            extra = (
                " CRITICAL INCIDENT ERR_REDIS_OOM_8842 eviction storm on "
                "redis-primary-eu-west-2 impacting CheckoutAPI session failover. "
                "Runbook: increase maxmemory-policy volatile-lru and drain canary."
            )
        elif i == (2 * n) // 3:
            extra = (
                " CRITICAL INCIDENT ERR_PG_POOL_EXHAUSTED_4103 on pg-ledger-us-east-1 "
                "blocking LedgerIngestor writes; recycle pgbouncer pool."
            )
        elif i == max(1, n - 7):
            extra = (
                " ERR_K8S_CRASHLOOP_502 on prod-us-east-k8s-04 pod auth-gateway-7f9c "
                "caused by OOMKilled sidecar."
            )

        text = (
            f"[RUNBOOK #{i:05d}] cluster={cluster} service={service} "
            f"status={err} p99_latency={18 + (i % 95)}ms cpu_util={35 + (i % 55)}%."
            f"{extra}"
        )
        docs.append(
            Document(
                page_content=text,
                metadata={
                    "chunk_id": f"sre_{n}_{i:05d}",
                    "cluster": cluster,
                    "service": service,
                    "source": "sre_runbook",
                    "subject": f"{service} ({cluster})",
                },
            )
        )
        vecs.append(_det_hash_vec(text))

    queries = [
        "ERR_REDIS_OOM_8842 redis-primary-eu-west-2 CheckoutAPI eviction storm",
        "ERR_PG_POOL_EXHAUSTED_4103 pg-ledger-us-east-1 LedgerIngestor pgbouncer",
        "ERR_K8S_CRASHLOOP_502 prod-us-east-k8s-04 AuthGateway OOMKilled",
    ]
    return docs, vecs, queries


def _make_clinical_code_docs(n: int) -> tuple[list[str], str]:
    """Generates mixed Markdown, code, FHIR JSON, and multilingual Unicode docs + 1 MiB doc."""
    base_templates: list[str] = []
    for variant in range(8):
        md_block = (
            f"## Clinical & Telemetry Brief — Cohort #{variant} (HbA1c 7.{variant}% ± 0.2 μg/dL)\n"
            f"Patient monitoring at 36.{variant}°C in Zürich & 東京 Tokyo clinic — café résumé naïve façade.\n"
            "```python\n"
            "def adjust_protocol(egfr: float, weight_kg: float) -> dict[str, float | bool]:\n"
            "    dose = round(min(12.5, weight_kg * 0.14), 2)\n"
            "    return {'dose_mg': dose, 'renal_flag': egfr < 45.0}\n"
            "```\n"
        )
        json_block = json.dumps(
            {
                "resourceType": "DiagnosticReport",
                "code": f"ICD10_E11_{variant}9",
                "cluster": f"clinical-eu-central-{variant}",
                "metrics": {"a1c_pct": 6.4 + variant * 0.1, "egfr": 58.0 - variant},
                "notes": "Verify JSON schema parity & Unicode scalar boundaries αβγδ — 🚀.",
            },
            ensure_ascii=False,
        )
        base_templates.append(f"{md_block}\n{json_block}\n\n")

    docs: list[str] = []
    for i in range(n):
        body = base_templates[i % len(base_templates)] + base_templates[(i + 3) % len(base_templates)]
        docs.append(f"# Document {i:04d}\n\n{body}Status check iteration {i} complete.")

    # Construct single >= 1 MiB document (1,048,576+ UTF-8 bytes)
    parts: list[str] = []
    total_bytes = 0
    idx = 0
    while total_bytes < 1_060_000:
        piece = f"### Section {idx:04d}\n{base_templates[idx % len(base_templates)]}"
        parts.append(piece)
        total_bytes += len(piece.encode("utf-8"))
        idx += 1
    one_mb_doc = "\n".join(parts)
    assert len(one_mb_doc.encode("utf-8")) >= 1_048_576
    return docs, one_mb_doc


def _make_microservice_graph(n_nodes: int) -> tuple[Any, list[str]]:
    """Builds a directed NetworkXGraph with `n_nodes` and exactly `4 * n_nodes` unique edges."""
    from synapse.graph import NetworkXGraph

    prefixes = ("APIGateway", "AuthService", "PaymentWorker", "RedisCluster", "PostgresDB")
    types = ("Service", "Service", "Project", "Database", "Database")
    rel_names = ("CALLS", "DEPENDS_ON", "READS_FROM", "PUBLISHES_TO")

    node_names = [f"{prefixes[i % len(prefixes)]}_{i}" for i in range(n_nodes)]
    node_types = [types[i % len(types)] for i in range(n_nodes)]
    relations: list[dict[str, Any]] = []

    for i in range(n_nodes):
        src = node_names[i]
        src_t = node_types[i]
        used_targets: set[int] = {i}
        for j in range(4):
            tgt_idx = (i * 17 + j * 131 + 1) % n_nodes
            while tgt_idx in used_targets:
                tgt_idx = (tgt_idx + 1) % n_nodes
            used_targets.add(tgt_idx)
            relations.append(
                {
                    "source": src,
                    "relation": rel_names[j],
                    "target": node_names[tgt_idx],
                    "source_type": src_t,
                    "target_type": node_types[tgt_idx],
                }
            )

    graph = NetworkXGraph()
    graph.add_relations(relations)
    assert graph.count_nodes() == n_nodes
    assert graph.count_edges() == 4 * n_nodes
    assert not graph._has_multi_relations
    seeds = [node_names[(k * max(1, n_nodes // 8)) % n_nodes] for k in range(6)]
    return graph, seeds


def _make_e2e_scenarios() -> list[dict[str, Any]]:
    """Defines 4 concrete multi-domain end-to-end context assembly scenarios."""
    return [
        {
            "id": "sre_triage",
            "label": "SRE Incident Triage",
            "source": "sre_runbook",
            "query": "Investigate ERR_REDIS_OOM_8842 impacting CheckoutAPI on prod-us-east-k8s-04",
            "anchor_edges": [
                ("ERR_REDIS_OOM_8842", "AFFECTS", "SessionCache", "Topic", "Database"),
                ("CheckoutAPI", "DEPENDS_ON", "SessionCache", "Project", "Database"),
                ("SessionCache", "RUNS_ON", "prod-us-east-k8s-04", "Database", "Resource"),
                ("CheckoutAPI", "OWNED_BY", "PaymentsOnCall", "Project", "Person"),
                ("prod-us-east-k8s-04", "IN_REGION", "us-east-1", "Resource", "Topic"),
            ],
            "base_template": (
                "## SRE Runbook #{idx}\nCluster prod-us-east-k8s-{c} service CheckoutAPI telemetry nominal.\n\n"
                "{special}Verify circuit breakers, pod memory limits, and connection pool saturation."
            ),
            "special_doc": (
                "ALERT ERR_REDIS_OOM_8842 detected on SessionCache inside prod-us-east-k8s-04 causing "
                "CheckoutAPI 503 failover. Drain sentinel replica and raise volatile-lru headroom.\n\n"
            ),
            "live_template": (
                "Live Alert #{idx}: pod checkout-api-{idx} logged ERR_REDIS_OOM_8842 on prod-us-east-k8s-04.\n\n"
                "Recommended mitigation: inspect RedisCluster memory fragmentation and shift traffic."
            ),
        },
        {
            "id": "legal_clause_audit",
            "label": "Legal Clause Audit",
            "source": "legal_contract",
            "query": "Audit CLAUSE_INDEMNITY_CAP_4_2 liability ceiling and EU_SCC_2026 for AcmeCloud",
            "anchor_edges": [
                ("AcmeCloud", "GOVERNED_BY", "MSA_2026_Global", "Project", "Document"),
                ("MSA_2026_Global", "INCLUDES", "CLAUSE_INDEMNITY_CAP_4_2", "Document", "Topic"),
                ("AcmeCloud", "BOUND_BY", "EU_SCC_2026", "Project", "Framework"),
                ("EU_SCC_2026", "REQUIRES", "BreachNotice48h", "Framework", "Topic"),
                ("AcmeCloud", "AUDITED_BY", "GeneralCounsel", "Project", "Person"),
            ],
            "base_template": (
                "## Master Services Agreement Section #{idx}\nVendor schedule {c} standard commercial terms.\n\n"
                "{special}All notices shall be delivered in writing to legal operations within business days."
            ),
            "special_doc": (
                "CLAUSE_INDEMNITY_CAP_4_2 caps AcmeCloud aggregate liability at 3x annual fees except "
                "data breach under EU_SCC_2026 which triggers uncapped regulatory indemnity.\n\n"
            ),
            "live_template": (
                "Addendum Review #{idx}: AcmeCloud DPA references CLAUSE_INDEMNITY_CAP_4_2 and EU_SCC_2026.\n\n"
                "Counsel note: verify 48-hour subprocessor breach notification alignment."
            ),
        },
        {
            "id": "ecommerce_catalog_search",
            "label": "E-Commerce Catalog Search",
            "source": "catalog_sku",
            "query": "Find SKU_NVME_PRO_4TB thermal specs compatible with Thunderbolt5Dock and EnterpriseWarranty",
            "anchor_edges": [
                ("SKU_NVME_PRO_4TB", "COMPATIBLE_WITH", "Thunderbolt5Dock", "Tool", "Tool"),
                ("SKU_NVME_PRO_4TB", "COVERED_BY", "EnterpriseWarranty", "Tool", "Document"),
                ("Thunderbolt5Dock", "CERTIFIED_FOR", "WorkstationPro", "Tool", "Project"),
                ("SKU_NVME_PRO_4TB", "BUILT_BY", "SiliconStorage", "Tool", "Project"),
                ("EnterpriseWarranty", "INCLUDES", "AdvanceRMA", "Document", "Topic"),
            ],
            "base_template": (
                "## Product Spec Sheet #{idx}\nHardware SKU-{c} benchmark throughput and acoustic ratings.\n\n"
                "{special}RoHS compliant chassis engineered for continuous workstation workloads at 24°C ambient."
            ),
            "special_doc": (
                "SKU_NVME_PRO_4TB sustains 7,400 MB/s read at 62°C peak under graphene heatsink, fully "
                "compatible with Thunderbolt5Dock and covered by 5-year EnterpriseWarranty.\n\n"
            ),
            "live_template": (
                "Inventory Update #{idx}: SKU_NVME_PRO_4TB bundle with Thunderbolt5Dock and EnterpriseWarranty.\n\n"
                "Thermal telemetry confirms sustained PCIe Gen5 stability under 65°C."
            ),
        },
        {
            "id": "clinical_paper_qa",
            "label": "Clinical Paper QA",
            "source": "clinical_study",
            "query": "Summarize NCT05841920 efficacy on HbA1c and renal eGFR safety for CompoundGLP1X",
            "anchor_edges": [
                ("NCT05841920", "EVALUATES", "CompoundGLP1X", "Document", "Topic"),
                ("CompoundGLP1X", "IMPROVES", "HbA1c", "Topic", "Topic"),
                ("NCT05841920", "MONITORS", "eGFR", "Document", "Topic"),
                ("CompoundGLP1X", "INDICATED_FOR", "MetabolicSyndrome", "Topic", "Project"),
                ("NCT05841920", "LED_BY", "CardioRenalConsortium", "Document", "Person"),
            ],
            "base_template": (
                "## Clinical Trial Abstract #{idx}\nCohort arm {c} baseline demographics and biomarker follow-up.\n\n"
                "{special}Adverse events were graded via CTCAE v5.0 across 52-week multicenter observation."
            ),
            "special_doc": (
                "Phase-III trial NCT05841920 demonstrated CompoundGLP1X lowered HbA1c by -1.65% ± 0.14% "
                "while preserving renal eGFR slope (+1.8 mL/min/1.73m²) vs placebo.\n\n"
            ),
            "live_template": (
                "Subgroup Analysis #{idx}: NCT05841920 renal safety shows CompoundGLP1X stabilized eGFR and HbA1c.\n\n"
                "Biomarker delta remained statistically significant (p < 0.001)."
            ),
        },
    ]


def _run_worker(mode: str, out_path: Path) -> None:
    """Executes all 5 benchmark domains under a single isolated SYNAPSE_TURBO setting."""
    os.environ["SYNAPSE_TURBO"] = mode
    from synapse import __version__ as synapse_version
    from synapse._accel import accel_status, get_turbo
    from synapse.database import InMemoryDB
    from synapse.rag import DocumentChunker, HybridRAGEngine
    from synapse.rag.hybrid_rag import _bm25_scores, _rrf_fuse
    from synapse.types import Embeddings

    st = accel_status()
    expected_backend = "rust" if mode == "1" else "python"
    assert st["backend"] == expected_backend, f"Expected backend={expected_backend}, got {st}"
    turbo_mod = get_turbo() if mode == "1" else None
    if mode == "1":
        assert turbo_mod is not None

    class _Det384Embeddings(Embeddings):
        def embed_documents(self, texts: list[str]) -> list[list[float]]:
            return [_det_hash_vec(t) for t in texts]

        def embed_query(self, text: str) -> list[float]:
            return _det_hash_vec(text)

    emb = _Det384Embeddings()

    # ------------------------------------------------------------------
    # Domain 1: FinTech Vector Search (384d, k=10)
    # ------------------------------------------------------------------
    d1_scales = [1000, 5000, 10000, 25000]
    d1_results: dict[str, Any] = {}
    for n in d1_scales:
        docs, vecs, q_vecs = _make_fintech_corpus(n, dim=384)
        upsert_docs = docs[: min(1000, n)]
        upsert_vecs = vecs[: min(1000, n)]

        # add_documents batch latency (fresh InMemoryDB per iteration)
        add_iters = 5 if n <= 5000 else 3
        add_ids_last: list[str] = []

        def _do_add() -> list[str]:
            fresh = InMemoryDB(embedding_function=emb)
            return fresh.add_documents(docs, embeddings=vecs)

        add_stats, add_ids_last = _measure(
            _do_add, warmup=1, iters=add_iters, unit_count=float(n), unit_label="vecs/s"
        )

        # Warm InMemoryDB for search & upsert
        db = InMemoryDB(embedding_function=emb)
        db.add_documents(docs, embeddings=vecs)
        db.similarity_search("warmup", k=10, query_embedding=q_vecs[0])

        q_counter = [0]

        def _do_search() -> list[Any]:
            qi = q_counter[0] % len(q_vecs)
            q_counter[0] += 1
            return db.similarity_search("fintech risk query", k=10, query_embedding=q_vecs[qi])

        search_iters = 25 if mode == "1" else (15 if n <= 5000 else (10 if n == 10000 else 7))
        search_stats, _ = _measure(
            _do_search, warmup=2, iters=search_iters, unit_count=1.0, unit_label="queries/s"
        )

        # Deterministic parity payload across first 3 query vectors
        parity_hits: list[dict[str, Any]] = []
        for qv in q_vecs[:3]:
            hits_docs = db.similarity_search("fintech parity", k=10, query_embedding=qv)
            hit_ids = [d.metadata["chunk_id"] for d in hits_docs]
            if mode == "1":
                assert db._turbo_index is not None
                raw_scored = db._turbo_index.search(qv, 10)
                scores = [round(float(sc), 12) for _, sc in raw_scored]
            else:
                q_norm = math.sqrt(sum(x * x for x in qv))
                scores = []
                for did in hit_ids:
                    v_raw, _, v_norm = db._entries[did]
                    scores.append(round(float(db._cosine_similarity(qv, v_raw, q_norm, v_norm)), 12))
            parity_hits.append({"ids": hit_ids, "scores": scores})

        # upsert batch latency (1,000 updated docs on warm synced DB)
        def _do_upsert() -> list[str]:
            return db.upsert(upsert_docs, embeddings=upsert_vecs)

        upsert_stats, upsert_ids_last = _measure(
            _do_upsert,
            warmup=1,
            iters=6,
            unit_count=float(len(upsert_docs)),
            unit_label="vecs/s",
        )

        d1_results[str(n)] = {
            "n_vectors": n,
            "dim": 384,
            "k": 10,
            "similarity_search": search_stats,
            "add_documents": add_stats,
            "upsert_batch_1000": upsert_stats,
            "parity": {
                "queries": parity_hits,
                "add_ids_head_tail": add_ids_last[:5] + add_ids_last[-5:],
                "upsert_ids_head_tail": upsert_ids_last[:5] + upsert_ids_last[-5:],
                "count": db.count(),
            },
        }

    # ------------------------------------------------------------------
    # Domain 2: SRE & Cloud Incident Hybrid RAG
    # ------------------------------------------------------------------
    d2_scales = [500, 2000, 5000, 10000]
    d2_results: dict[str, Any] = {}
    for n in d2_scales:
        docs, vecs, queries = _make_sre_corpus(n)
        dense_candidates = docs[:20]
        db = InMemoryDB(embedding_function=emb)
        db.add_documents(docs, embeddings=vecs)
        rag = HybridRAGEngine(vector_store=db)
        # Warm caches (vector index + BM25 index)
        rag.retrieve_context(queries[0], k=10)

        q_idx = [0]

        def _do_bm25() -> list[float]:
            q_str = queries[q_idx[0] % len(queries)]
            q_idx[0] += 1
            return _bm25_scores(q_str, docs)

        def _do_rrf() -> list[Any]:
            q_str = queries[q_idx[0] % len(queries)]
            q_idx[0] += 1
            return _rrf_fuse(q_str, dense_candidates, docs, k=10)

        def _do_cached_ctx() -> dict[str, Any]:
            q_str = queries[q_idx[0] % len(queries)]
            q_idx[0] += 1
            return rag.retrieve_context(q_str, k=10)

        iters_stateless = 15 if mode == "1" else (10 if n <= 2000 else 7)
        iters_cached = 15 if mode == "1" else (10 if n <= 2000 else 7)

        bm25_stats, _ = _measure(
            _do_bm25, warmup=1, iters=iters_stateless, unit_count=float(n), unit_label="chunks/s"
        )
        rrf_stats, _ = _measure(
            _do_rrf, warmup=1, iters=iters_stateless, unit_count=1.0, unit_label="queries/s"
        )
        ctx_stats, _ = _measure(
            _do_cached_ctx, warmup=2, iters=iters_cached, unit_count=1.0, unit_label="queries/s"
        )

        # Capture full parity payloads across all 3 SRE queries
        parity_sre: list[dict[str, Any]] = []
        for q_str in queries:
            bm25_vec = [round(float(x), 12) for x in _bm25_scores(q_str, docs)]
            rrf_ids = [d.metadata["chunk_id"] for d in _rrf_fuse(q_str, dense_candidates, docs, k=10)]
            ctx = rag.retrieve_context(q_str, k=10)
            ctx_ids = [d.metadata["chunk_id"] for d in ctx["vector_documents"]]
            parity_sre.append(
                {
                    "query": q_str,
                    "bm25_scores": bm25_vec,
                    "rrf_ids": rrf_ids,
                    "ctx_ids": ctx_ids,
                    "formatted_context": ctx["formatted_context"],
                }
            )

        d2_results[str(n)] = {
            "n_chunks": n,
            "k": 10,
            "bm25_stateless": bm25_stats,
            "rrf_stateless": rrf_stats,
            "retrieve_context_cached": ctx_stats,
            "parity": parity_sre,
        }

    # ------------------------------------------------------------------
    # Domain 3: Clinical & Code Document Chunking (280/30)
    # ------------------------------------------------------------------
    d3_scales = [100, 500, 1000]
    d3_results: dict[str, Any] = {"batches": {}, "single_1mb": {}}
    chunker = DocumentChunker(chunk_size=280, chunk_overlap=30)
    chunker.chunk_text("warmup clinical text", source="warmup")
    tc = chunker._get_turbo_chunker(turbo_mod) if turbo_mod is not None else None

    for n in d3_scales:
        raw_docs, _ = _make_clinical_code_docs(n)

        def _do_chunk_loop() -> list[list[Any]]:
            return [chunker.chunk_text(t, source="clinical_code") for t in raw_docs]

        loop_iters = 10 if n == 100 else (7 if n == 500 else 5)
        loop_stats, last_loop = _measure(
            _do_chunk_loop,
            warmup=1,
            iters=loop_iters,
            unit_count=float(n),
            unit_label="docs/s",
        )

        parity_records = [
            [
                (c.page_content, c.metadata["chunk_index"], c.metadata["chunk_id"], c.metadata["parent_id"])
                for c in doc_chunks
            ]
            for doc_chunks in last_loop
        ]

        entry: dict[str, Any] = {
            "n_docs": n,
            "total_chunks": sum(len(x) for x in last_loop),
            "chunk_text_loop": loop_stats,
            "parity_digest": zlib.crc32(json.dumps(parity_records, ensure_ascii=False).encode("utf-8")),
            "parity_sample_first_last": [parity_records[0], parity_records[-1]],
            "parity_counts": [len(x) for x in parity_records],
        }

        if tc is not None:
            batch_items = [(t, "clinical_code", None) for t in raw_docs]
            batch_stats, last_batch = _measure(
                lambda: tc.chunk_batch(batch_items),
                warmup=1,
                iters=15,
                unit_count=float(n),
                unit_label="docs/s",
            )
            batch_normalized = [
                [(txt, idx, cid, pid) for txt, idx, cid in recs]
                for pid, recs in last_batch
            ]
            assert batch_normalized == parity_records, "Turbo chunk_batch parity mismatch!"
            entry["chunk_batch"] = batch_stats

        d3_results["batches"][str(n)] = entry

    _, one_mb_doc = _make_clinical_code_docs(10)
    one_mb_bytes = len(one_mb_doc.encode("utf-8"))
    one_mb_mb = one_mb_bytes / (1024.0 * 1024.0)

    one_mb_loop_stats, last_1mb = _measure(
        lambda: chunker.chunk_text(one_mb_doc, source="clinical_1mb"),
        warmup=1,
        iters=10,
        unit_count=one_mb_mb,
        unit_label="MB/s",
    )
    one_mb_records = [
        (c.page_content, c.metadata["chunk_index"], c.metadata["chunk_id"], c.metadata["parent_id"])
        for c in last_1mb
    ]
    one_mb_entry: dict[str, Any] = {
        "bytes": one_mb_bytes,
        "chars": len(one_mb_doc),
        "chunks": len(last_1mb),
        "chunk_text": one_mb_loop_stats,
        "parity_digest": zlib.crc32(json.dumps(one_mb_records, ensure_ascii=False).encode("utf-8")),
        "parity_head_tail": one_mb_records[:5] + one_mb_records[-5:],
    }
    if tc is not None:
        rec_stats, last_rec = _measure(
            lambda: tc.chunk_text_records(one_mb_doc, "clinical_1mb", None),
            warmup=1,
            iters=15,
            unit_count=one_mb_mb,
            unit_label="MB/s",
        )
        rec_pid, rec_list = last_rec
        assert [(t, i, cid, rec_pid) for t, i, cid in rec_list] == one_mb_records
        one_mb_entry["chunk_text_records"] = rec_stats
    d3_results["single_1mb"] = one_mb_entry

    # ------------------------------------------------------------------
    # Domain 4: Microservice Topology Knowledge Graph
    # ------------------------------------------------------------------
    d4_scales = [1000, 5000, 10000]
    d4_results: dict[str, Any] = {}
    for n in d4_scales:
        graph, seeds = _make_microservice_graph(n)
        if mode == "1":
            graph.find_relation_for(seeds[0])  # warm sync TurboGraph

        seed_idx = [0]

        def _next_seed() -> str:
            s = seeds[seed_idx[0] % len(seeds)]
            seed_idx[0] += 1
            return s

        rel_wrap_stats, _ = _measure(
            lambda: graph.find_relation_for(_next_seed()),
            warmup=2,
            iters=24,
            unit_count=1.0,
            unit_label="ops/s",
        )
        h3_wrap_stats, _ = _measure(
            lambda: graph.find_neighborhood(_next_seed(), max_hops=3, max_facts=50),
            warmup=2,
            iters=24,
            unit_count=1.0,
            unit_label="ops/s",
        )
        h4_wrap_stats, _ = _measure(
            lambda: graph.find_neighborhood(_next_seed(), max_hops=4, max_facts=2000),
            warmup=2,
            iters=12,
            unit_count=1.0,
            unit_label="ops/s",
        )
        p3d_wrap_stats, last_3d = _measure(
            lambda: graph.get_3d_payload(),
            warmup=1,
            iters=7,
            unit_count=1.0,
            unit_label="payloads/s",
        )

        # Parity across all 6 seeds
        parity_seeds: list[dict[str, Any]] = []
        for s in seeds:
            parity_seeds.append(
                {
                    "seed": s,
                    "relations": graph.find_relation_for(s),
                    "hops_3_cap_50": graph.find_neighborhood(s, max_hops=3, max_facts=50),
                    "hops_4_cap_2000": graph.find_neighborhood(s, max_hops=4, max_facts=2000),
                }
            )

        nodes_3d_norm = [
            (nd["id"], nd["type"], nd["color"], int(nd["degree"]), round(float(nd["val"]), 12))
            for nd in last_3d["nodes"]
        ]
        links_3d_norm = [
            (lk["source"], lk["target"], lk["relation"]) for lk in last_3d["links"]
        ]

        scale_entry: dict[str, Any] = {
            "n_nodes": n,
            "n_edges": 4 * n,
            "wrapper": {
                "find_relation_for": rel_wrap_stats,
                "find_neighborhood_3h_50": h3_wrap_stats,
                "find_neighborhood_4h_2000": h4_wrap_stats,
                "get_3d_payload": p3d_wrap_stats,
            },
            "parity": {
                "seeds": parity_seeds,
                "payload_3d_nodes_digest": zlib.crc32(json.dumps(nodes_3d_norm).encode("utf-8")),
                "payload_3d_links_digest": zlib.crc32(json.dumps(links_3d_norm).encode("utf-8")),
                "payload_3d_counts": [len(nodes_3d_norm), len(links_3d_norm)],
            },
        }

        if mode == "1":
            tg = graph._turbo_graph
            assert tg is not None
            tg_rel_stats, _ = _measure(
                lambda: tg.find_relation_for(_next_seed()),
                warmup=2,
                iters=30,
                unit_count=1.0,
                unit_label="ops/s",
            )
            tg_h3_stats, _ = _measure(
                lambda: tg.find_neighborhood(_next_seed(), max_hops=3, max_facts=50),
                warmup=2,
                iters=30,
                unit_count=1.0,
                unit_label="ops/s",
            )
            tg_h4_stats, _ = _measure(
                lambda: tg.find_neighborhood(_next_seed(), max_hops=4, max_facts=2000),
                warmup=2,
                iters=15,
                unit_count=1.0,
                unit_label="ops/s",
            )
            tg_3d_stats, tg_last_3d = _measure(
                lambda: tg.get_3d_payload_data(),
                warmup=1,
                iters=10,
                unit_count=1.0,
                unit_label="payloads/s",
            )
            # Verify direct TurboGraph matches NetworkXGraph parity
            for seed_item in parity_seeds:
                s = seed_item["seed"]
                assert tg.find_relation_for(s) == seed_item["relations"]
                assert tg.find_neighborhood(s, max_hops=3, max_facts=50) == seed_item["hops_3_cap_50"]
                assert tg.find_neighborhood(s, max_hops=4, max_facts=2000) == seed_item["hops_4_cap_2000"]
            tg_nodes_norm = [
                (nm, tp, col, int(deg), round(float(val), 12))
                for nm, tp, col, deg, val in tg_last_3d[0]
            ]
            assert tg_nodes_norm == nodes_3d_norm
            assert tg_last_3d[1] == links_3d_norm

            scale_entry["turbo_direct"] = {
                "find_relation_for": tg_rel_stats,
                "find_neighborhood_3h_50": tg_h3_stats,
                "find_neighborhood_4h_2000": tg_h4_stats,
                "get_3d_payload": tg_3d_stats,
            }

        d4_results[str(n)] = scale_entry

    # ------------------------------------------------------------------
    # Domain 5: Multi-Domain E2E Retrieval Scenarios (4 Concrete Scenarios)
    # ------------------------------------------------------------------
    d5_results: dict[str, Any] = {}
    for scen in _make_e2e_scenarios():
        e2e_chunker = DocumentChunker(chunk_size=280, chunk_overlap=30)
        base_texts = [
            scen["base_template"].format(
                idx=i,
                c=i % 8,
                special=scen["special_doc"] if i in (120, 480) else "",
            )
            for i in range(600)
        ]
        live_texts = [scen["live_template"].format(idx=i) for i in range(25)]

        base_chunks: list[Any] = []
        for idx, txt in enumerate(base_texts):
            base_chunks.extend(
                e2e_chunker.chunk_text(
                    txt,
                    source=scen["source"],
                    metadata={"subject": f"{scen['id']}_{idx}"},
                    parent_id=f"base_{idx}",
                )
            )
        base_vecs = emb.embed_documents([c.page_content for c in base_chunks])

        live_chunks_ref: list[Any] = []
        for idx, txt in enumerate(live_texts):
            live_chunks_ref.extend(
                e2e_chunker.chunk_text(
                    txt,
                    source=scen["source"],
                    metadata={"subject": f"{scen['id']}_live_{idx}"},
                    parent_id=f"live_{idx}",
                )
            )
        live_vecs = emb.embed_documents([c.page_content for c in live_chunks_ref])

        db = InMemoryDB(embedding_function=emb)
        db.add_documents(base_chunks, embeddings=base_vecs)

        # Build 1,500-node / 6,000-edge scenario graph with concrete anchor subgraph
        graph, _ = _make_microservice_graph(1500)
        graph.add_relations(
            [
                {
                    "source": s,
                    "relation": r,
                    "target": t,
                    "source_type": st,
                    "target_type": tt,
                }
                for s, r, t, st, tt in scen["anchor_edges"]
            ]
        )

        rag = HybridRAGEngine(vector_store=db, graph_store=graph)
        # Warm sync before timing steady-state queries and live-ingest+retrieve turns
        rag.retrieve_context(scen["query"], k=10, max_hops=3, max_graph_facts=40)

        def _do_e2e_full_turn() -> dict[str, Any]:
            new_chunks: list[Any] = []
            for idx, txt in enumerate(live_texts):
                new_chunks.extend(
                    e2e_chunker.chunk_text(
                        txt,
                        source=scen["source"],
                        metadata={"subject": f"{scen['id']}_live_{idx}"},
                        parent_id=f"live_{idx}",
                    )
                )
            db.upsert(new_chunks, embeddings=live_vecs)
            return rag.retrieve_context(scen["query"], k=10, max_hops=3, max_graph_facts=40)

        full_turn_iters = 10 if mode == "1" else 6
        full_turn_stats, last_full = _measure(
            _do_e2e_full_turn,
            warmup=1,
            iters=full_turn_iters,
            unit_count=1.0,
            unit_label="scenarios/s",
        )

        warm_iters = 15 if mode == "1" else 10
        warm_query_stats, last_warm = _measure(
            lambda: rag.retrieve_context(scen["query"], k=10, max_hops=3, max_graph_facts=40),
            warmup=2,
            iters=warm_iters,
            unit_count=1.0,
            unit_label="queries/s",
        )

        d5_results[scen["id"]] = {
            "label": scen["label"],
            "corpus_chunks": db.count(),
            "graph_nodes": graph.count_nodes(),
            "graph_edges": graph.count_edges(),
            "full_turn_chunk_upsert_retrieve": full_turn_stats,
            "warm_retrieve_context": warm_query_stats,
            "parity": {
                "chunk_ids": [d.metadata["chunk_id"] for d in last_full["vector_documents"]],
                "warm_chunk_ids": [d.metadata["chunk_id"] for d in last_warm["vector_documents"]],
                "entities_detected": last_full["entities_detected"],
                "graph_triples": last_full["graph_triples"],
                "formatted_context": last_full["formatted_context"],
            },
        }

    payload = {
        "mode": mode,
        "accel_status": st,
        "synapse_version": synapse_version,
        "domain_1_vector": d1_results,
        "domain_2_hybrid_rag": d2_results,
        "domain_3_chunking": d3_results,
        "domain_4_graph": d4_results,
        "domain_5_e2e": d5_results,
    }
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")


def _assert_parity_and_merge(py_data: dict[str, Any], rs_data: dict[str, Any]) -> dict[str, Any]:
    """Strictly verifies 100% parity between pure-Python and Rust Turbo outputs before merging."""
    parity_checks: list[dict[str, Any]] = []

    # Domain 1 parity
    d1_merged: dict[str, Any] = {}
    for scale_key, py_item in py_data["domain_1_vector"].items():
        rs_item = rs_data["domain_1_vector"][scale_key]
        p_py = py_item["parity"]
        p_rs = rs_item["parity"]
        assert p_py["count"] == p_rs["count"]
        assert p_py["add_ids_head_tail"] == p_rs["add_ids_head_tail"]
        assert p_py["upsert_ids_head_tail"] == p_rs["upsert_ids_head_tail"]

        max_score_diff = 0.0
        for q_py, q_rs in zip(p_py["queries"], p_rs["queries"]):
            assert q_py["ids"] == q_rs["ids"], f"Domain 1 ID mismatch at N={scale_key}"
            for s0, s1 in zip(q_py["scores"], q_rs["scores"]):
                diff = abs(s0 - s1)
                assert diff <= 1e-9, f"Domain 1 score diff {diff} > 1e-9 at N={scale_key}"
                max_score_diff = max(max_score_diff, diff)

        parity_checks.append(
            {
                "domain": f"Domain 1 Vector ({scale_key})",
                "passed": True,
                "max_score_diff": max_score_diff,
            }
        )

        search_speedup = py_item["similarity_search"]["p50_ms"] / max(
            rs_item["similarity_search"]["p50_ms"], 1e-9
        )
        add_speedup = py_item["add_documents"]["p50_ms"] / max(
            rs_item["add_documents"]["p50_ms"], 1e-9
        )
        upsert_speedup = py_item["upsert_batch_1000"]["p50_ms"] / max(
            rs_item["upsert_batch_1000"]["p50_ms"], 1e-9
        )
        d1_merged[scale_key] = {
            "n_vectors": py_item["n_vectors"],
            "dim": py_item["dim"],
            "k": py_item["k"],
            "similarity_search": {
                "python": py_item["similarity_search"],
                "turbo": rs_item["similarity_search"],
                "speedup_x": round(search_speedup, 2),
            },
            "add_documents": {
                "python": py_item["add_documents"],
                "turbo": rs_item["add_documents"],
                "speedup_x": round(add_speedup, 2),
            },
            "upsert_batch_1000": {
                "python": py_item["upsert_batch_1000"],
                "turbo": rs_item["upsert_batch_1000"],
                "speedup_x": round(upsert_speedup, 2),
            },
            "parity_passed": True,
            "max_score_diff": max_score_diff,
        }

    # Domain 2 parity
    d2_merged: dict[str, Any] = {}
    for scale_key, py_item in py_data["domain_2_hybrid_rag"].items():
        rs_item = rs_data["domain_2_hybrid_rag"][scale_key]
        max_bm25_diff = 0.0
        for q_py, q_rs in zip(py_item["parity"], rs_item["parity"]):
            assert q_py["query"] == q_rs["query"]
            assert len(q_py["bm25_scores"]) == len(q_rs["bm25_scores"])
            for s0, s1 in zip(q_py["bm25_scores"], q_rs["bm25_scores"]):
                diff = abs(s0 - s1)
                assert diff <= 1e-9, f"Domain 2 BM25 diff {diff} > 1e-9 at N={scale_key}"
                max_bm25_diff = max(max_bm25_diff, diff)
            assert q_py["rrf_ids"] == q_rs["rrf_ids"], f"Domain 2 RRF mismatch at N={scale_key}"
            assert q_py["ctx_ids"] == q_rs["ctx_ids"], f"Domain 2 ctx IDs mismatch at N={scale_key}"
            assert (
                q_py["formatted_context"] == q_rs["formatted_context"]
            ), f"Domain 2 context text mismatch at N={scale_key}"

        parity_checks.append(
            {
                "domain": f"Domain 2 Hybrid RAG ({scale_key})",
                "passed": True,
                "max_score_diff": max_bm25_diff,
            }
        )

        d2_merged[scale_key] = {
            "n_chunks": py_item["n_chunks"],
            "k": py_item["k"],
            "bm25_stateless": {
                "python": py_item["bm25_stateless"],
                "turbo": rs_item["bm25_stateless"],
                "speedup_x": round(
                    py_item["bm25_stateless"]["p50_ms"] / max(rs_item["bm25_stateless"]["p50_ms"], 1e-9),
                    2,
                ),
            },
            "rrf_stateless": {
                "python": py_item["rrf_stateless"],
                "turbo": rs_item["rrf_stateless"],
                "speedup_x": round(
                    py_item["rrf_stateless"]["p50_ms"] / max(rs_item["rrf_stateless"]["p50_ms"], 1e-9),
                    2,
                ),
            },
            "retrieve_context_cached": {
                "python": py_item["retrieve_context_cached"],
                "turbo": rs_item["retrieve_context_cached"],
                "speedup_x": round(
                    py_item["retrieve_context_cached"]["p50_ms"]
                    / max(rs_item["retrieve_context_cached"]["p50_ms"], 1e-9),
                    2,
                ),
            },
            "parity_passed": True,
            "max_bm25_diff": max_bm25_diff,
        }

    # Domain 3 parity
    d3_batches_merged: dict[str, Any] = {}
    for scale_key, py_item in py_data["domain_3_chunking"]["batches"].items():
        rs_item = rs_data["domain_3_chunking"]["batches"][scale_key]
        assert py_item["parity_digest"] == rs_item["parity_digest"], f"Domain 3 digest mismatch at {scale_key}"
        assert py_item["parity_counts"] == rs_item["parity_counts"]
        assert py_item["parity_sample_first_last"] == rs_item["parity_sample_first_last"]
        parity_checks.append({"domain": f"Domain 3 Chunking ({scale_key} docs)", "passed": True})

        batch_entry: dict[str, Any] = {
            "n_docs": py_item["n_docs"],
            "total_chunks": py_item["total_chunks"],
            "chunk_text_loop": {
                "python": py_item["chunk_text_loop"],
                "turbo_wrapper": rs_item["chunk_text_loop"],
                "speedup_x": round(
                    py_item["chunk_text_loop"]["p50_ms"] / max(rs_item["chunk_text_loop"]["p50_ms"], 1e-9),
                    2,
                ),
            },
            "parity_passed": True,
        }
        if "chunk_batch" in rs_item:
            batch_entry["chunk_batch"] = {
                "python_baseline": py_item["chunk_text_loop"],
                "turbo_batch": rs_item["chunk_batch"],
                "speedup_x": round(
                    py_item["chunk_text_loop"]["p50_ms"] / max(rs_item["chunk_batch"]["p50_ms"], 1e-9),
                    2,
                ),
            }
        d3_batches_merged[scale_key] = batch_entry

    py_1mb = py_data["domain_3_chunking"]["single_1mb"]
    rs_1mb = rs_data["domain_3_chunking"]["single_1mb"]
    assert py_1mb["parity_digest"] == rs_1mb["parity_digest"], "Domain 3 1MB doc parity mismatch"
    assert py_1mb["parity_head_tail"] == rs_1mb["parity_head_tail"]
    parity_checks.append({"domain": "Domain 3 Single 1MB Doc", "passed": True})

    d3_1mb_merged: dict[str, Any] = {
        "bytes": py_1mb["bytes"],
        "chars": py_1mb["chars"],
        "chunks": py_1mb["chunks"],
        "chunk_text": {
            "python": py_1mb["chunk_text"],
            "turbo_wrapper": rs_1mb["chunk_text"],
            "speedup_x": round(py_1mb["chunk_text"]["p50_ms"] / max(rs_1mb["chunk_text"]["p50_ms"], 1e-9), 2),
        },
        "parity_passed": True,
    }
    if "chunk_text_records" in rs_1mb:
        d3_1mb_merged["chunk_text_records"] = {
            "python_baseline": py_1mb["chunk_text"],
            "turbo_direct": rs_1mb["chunk_text_records"],
            "speedup_x": round(
                py_1mb["chunk_text"]["p50_ms"] / max(rs_1mb["chunk_text_records"]["p50_ms"], 1e-9),
                2,
            ),
        }

    # Domain 4 parity
    d4_merged: dict[str, Any] = {}
    for scale_key, py_item in py_data["domain_4_graph"].items():
        rs_item = rs_data["domain_4_graph"][scale_key]
        assert py_item["parity"]["seeds"] == rs_item["parity"]["seeds"], f"Domain 4 seeds mismatch at {scale_key}"
        assert py_item["parity"]["payload_3d_nodes_digest"] == rs_item["parity"]["payload_3d_nodes_digest"]
        assert py_item["parity"]["payload_3d_links_digest"] == rs_item["parity"]["payload_3d_links_digest"]
        assert py_item["parity"]["payload_3d_counts"] == rs_item["parity"]["payload_3d_counts"]
        parity_checks.append({"domain": f"Domain 4 Graph ({scale_key} nodes)", "passed": True})

        ops_merged: dict[str, Any] = {}
        for op_name in ("find_relation_for", "find_neighborhood_3h_50", "find_neighborhood_4h_2000", "get_3d_payload"):
            py_op = py_item["wrapper"][op_name]
            rs_wrap = rs_item["wrapper"][op_name]
            rs_dir = rs_item["turbo_direct"][op_name]
            ops_merged[op_name] = {
                "python": py_op,
                "turbo_wrapper": rs_wrap,
                "turbo_direct": rs_dir,
                "wrapper_speedup_x": round(py_op["p50_ms"] / max(rs_wrap["p50_ms"], 1e-9), 2),
                "direct_speedup_x": round(py_op["p50_ms"] / max(rs_dir["p50_ms"], 1e-9), 2),
            }
        d4_merged[scale_key] = {
            "n_nodes": py_item["n_nodes"],
            "n_edges": py_item["n_edges"],
            "operations": ops_merged,
            "parity_passed": True,
        }

    # Domain 5 parity
    d5_merged: dict[str, Any] = {}
    for scen_id, py_item in py_data["domain_5_e2e"].items():
        rs_item = rs_data["domain_5_e2e"][scen_id]
        assert py_item["parity"] == rs_item["parity"], f"Domain 5 E2E mismatch in {scen_id}"
        assert py_item["corpus_chunks"] == rs_item["corpus_chunks"]
        parity_checks.append({"domain": f"Domain 5 E2E ({scen_id})", "passed": True})

        d5_merged[scen_id] = {
            "label": py_item["label"],
            "corpus_chunks": py_item["corpus_chunks"],
            "graph_nodes": py_item["graph_nodes"],
            "graph_edges": py_item["graph_edges"],
            "full_turn_chunk_upsert_retrieve": {
                "python": py_item["full_turn_chunk_upsert_retrieve"],
                "turbo": rs_item["full_turn_chunk_upsert_retrieve"],
                "speedup_x": round(
                    py_item["full_turn_chunk_upsert_retrieve"]["p50_ms"]
                    / max(rs_item["full_turn_chunk_upsert_retrieve"]["p50_ms"], 1e-9),
                    2,
                ),
            },
            "warm_retrieve_context": {
                "python": py_item["warm_retrieve_context"],
                "turbo": rs_item["warm_retrieve_context"],
                "speedup_x": round(
                    py_item["warm_retrieve_context"]["p50_ms"]
                    / max(rs_item["warm_retrieve_context"]["p50_ms"], 1e-9),
                    2,
                ),
            },
            "parity_passed": True,
        }

    return {
        "parity_all_passed": all(c["passed"] for c in parity_checks),
        "parity_checks": parity_checks,
        "domain_1_fintech_vector": d1_merged,
        "domain_2_sre_hybrid_rag": d2_merged,
        "domain_3_clinical_code_chunking": {
            "batches": d3_batches_merged,
            "single_1mb": d3_1mb_merged,
        },
        "domain_4_microservice_graph": d4_merged,
        "domain_5_e2e_scenarios": d5_merged,
    }


def _collect_machine_metadata(py_status: dict[str, Any], rs_status: dict[str, Any], synapse_ver: str) -> dict[str, Any]:
    """Captures reproducible hardware, OS, Python, and package metadata."""
    cpu_model = platform.processor() or platform.machine()
    ram_gb: float | None = None
    os_detail = f"{platform.system()} {platform.release()}"

    if platform.system() == "Darwin":
        try:
            brand = subprocess.check_output(["sysctl", "-n", "machdep.cpu.brand_string"], text=True).strip()
            if brand:
                cpu_model = brand
        except Exception:
            pass
        try:
            mem_bytes = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True).strip())
            ram_gb = round(mem_bytes / (1024**3), 1)
        except Exception:
            pass
        try:
            prod_ver = subprocess.check_output(["sw_vers", "-productVersion"], text=True).strip()
            if prod_ver:
                os_detail = f"macOS {prod_ver} ({platform.machine()})"
        except Exception:
            pass

    return {
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "cpu_model": cpu_model,
        "cpu_count": os.cpu_count() or 1,
        "ram_gb": ram_gb,
        "os": os_detail,
        "arch": platform.machine(),
        "python_version": platform.python_version(),
        "synapse_version": synapse_ver,
        "synapse_turbo_version": rs_status.get("version"),
        "turbo_abi_version": rs_status.get("turbo_abi_version"),
        "turbo_features": rs_status.get("features", []),
        "python_mode_backend": py_status.get("backend"),
        "turbo_mode_backend": rs_status.get("backend"),
        "footprint": FOOTPRINT_SUMMARY,
    }


def _generate_plots(results: dict[str, Any]) -> None:
    """Generates dark-graphite developer-aesthetic PNG charts in assets/ at 180 dpi."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import FancyBboxPatch

    ASSETS_DIR.mkdir(parents=True, exist_ok=True)

    bg = "#0b0c0e"
    card = "#14171b"
    grid = "#22262e"
    slate = "#687182"
    blue = "#3b82f6"
    emerald = "#10b981"
    text_hi = "#f4f4f5"
    text_mid = "#a1a1aa"
    text_dim = "#71717a"

    plt.rcParams.update(
        {
            "font.family": "sans-serif",
            "font.sans-serif": ["Inter", "SF Pro Display", "DejaVu Sans", "Arial"],
            "axes.edgecolor": grid,
            "axes.linewidth": 0.9,
            "xtick.color": text_mid,
            "ytick.color": text_mid,
            "text.color": text_hi,
        }
    )

    meta = results["metadata"]
    ram_str = f"{meta['ram_gb']:.0f} GB RAM" if meta.get("ram_gb") else "RAM N/A"
    footer_txt = (
        f"Hardware: {meta['cpu_model']} ({meta['cpu_count']} cores) · {ram_str} · {meta['os']} · "
        f"Python {meta['python_version']} · synapse-framework {meta['synapse_version']} · "
        f"synapse-turbo {meta['synapse_turbo_version']} (release)"
    )

    # ==================================================================
    # Plot 1: Multi-Domain Overview + Speedup + Package Footprint
    # ==================================================================
    d1 = results["domain_1_fintech_vector"]
    d2 = results["domain_2_sre_hybrid_rag"]
    d3 = results["domain_3_clinical_code_chunking"]
    d4 = results["domain_4_microservice_graph"]
    d5 = results["domain_5_e2e_scenarios"]

    e2e_py_avg = statistics.fmean(
        [v["full_turn_chunk_upsert_retrieve"]["python"]["p50_ms"] for v in d5.values()]
    )
    e2e_rs_avg = statistics.fmean(
        [v["full_turn_chunk_upsert_retrieve"]["turbo"]["p50_ms"] for v in d5.values()]
    )
    e2e_speedup = e2e_py_avg / max(e2e_rs_avg, 1e-9)

    overview_rows = [
        {
            "label": "FinTech Vector Search\n(25k × 384d, k=10)",
            "py_ms": d1["25000"]["similarity_search"]["python"]["p50_ms"],
            "rs_ms": d1["25000"]["similarity_search"]["turbo"]["p50_ms"],
            "speedup": d1["25000"]["similarity_search"]["speedup_x"],
            "rs_color": blue,
        },
        {
            "label": "FinTech Vector Search\n(10k × 384d, k=10)",
            "py_ms": d1["10000"]["similarity_search"]["python"]["p50_ms"],
            "rs_ms": d1["10000"]["similarity_search"]["turbo"]["p50_ms"],
            "speedup": d1["10000"]["similarity_search"]["speedup_x"],
            "rs_color": blue,
        },
        {
            "label": "SRE Hybrid BM25 + RRF\n(10k chunks, stateless)",
            "py_ms": d2["10000"]["rrf_stateless"]["python"]["p50_ms"],
            "rs_ms": d2["10000"]["rrf_stateless"]["turbo"]["p50_ms"],
            "speedup": d2["10000"]["rrf_stateless"]["speedup_x"],
            "rs_color": blue,
        },
        {
            "label": "SRE HybridRAG Cached\n(10k × 384d, retrieve_context)",
            "py_ms": d2["10000"]["retrieve_context_cached"]["python"]["p50_ms"],
            "rs_ms": d2["10000"]["retrieve_context_cached"]["turbo"]["p50_ms"],
            "speedup": d2["10000"]["retrieve_context_cached"]["speedup_x"],
            "rs_color": emerald,
        },
        {
            "label": "Clinical/Code Chunking\n(1,000 docs, chunk_batch)",
            "py_ms": d3["batches"]["1000"]["chunk_batch"]["python_baseline"]["p50_ms"],
            "rs_ms": d3["batches"]["1000"]["chunk_batch"]["turbo_batch"]["p50_ms"],
            "speedup": d3["batches"]["1000"]["chunk_batch"]["speedup_x"],
            "rs_color": emerald,
        },
        {
            "label": "Microservice Graph 3D\n(10k nodes / 40k edges, direct)",
            "py_ms": d4["10000"]["operations"]["get_3d_payload"]["python"]["p50_ms"],
            "rs_ms": d4["10000"]["operations"]["get_3d_payload"]["turbo_direct"]["p50_ms"],
            "speedup": d4["10000"]["operations"]["get_3d_payload"]["direct_speedup_x"],
            "rs_color": emerald,
        },
        {
            "label": "Microservice Graph BFS\n(4-hop cap=2k, 10k nodes)",
            "py_ms": d4["10000"]["operations"]["find_neighborhood_4h_2000"]["python"]["p50_ms"],
            "rs_ms": d4["10000"]["operations"]["find_neighborhood_4h_2000"]["turbo_direct"]["p50_ms"],
            "speedup": d4["10000"]["operations"]["find_neighborhood_4h_2000"]["direct_speedup_x"],
            "rs_color": emerald,
        },
        {
            "label": "E2E Context Pipeline\n(4-scenario avg, chunk+RAG+BFS)",
            "py_ms": e2e_py_avg,
            "rs_ms": e2e_rs_avg,
            "speedup": round(e2e_speedup, 2),
            "rs_color": blue,
        },
    ]

    fig = plt.figure(figsize=(16.5, 10.4), dpi=180, facecolor=bg)
    gs = fig.add_gridspec(
        2,
        2,
        height_ratios=[3.3, 1.12],
        width_ratios=[1.38, 1.0],
        left=0.20,
        right=0.96,
        top=0.83,
        bottom=0.075,
        wspace=0.14,
        hspace=0.28,
    )

    ax_lat = fig.add_subplot(gs[0, 0])
    ax_spd = fig.add_subplot(gs[0, 1], sharey=ax_lat)
    ax_fp = fig.add_subplot(gs[1, :])

    y_pos = list(range(len(overview_rows)))
    bar_h = 0.34

    # Latency panel (log scale)
    ax_lat.set_facecolor(card)
    py_vals = [r["py_ms"] for r in overview_rows]
    rs_vals = [r["rs_ms"] for r in overview_rows]
    rs_colors = [r["rs_color"] for r in overview_rows]

    ax_lat.barh(
        [y - bar_h / 2 for y in y_pos],
        py_vals,
        height=bar_h,
        color=slate,
        edgecolor="#7c8698",
        linewidth=0.5,
        zorder=3,
    )
    ax_lat.barh(
        [y + bar_h / 2 for y in y_pos],
        rs_vals,
        height=bar_h,
        color=rs_colors,
        edgecolor="none",
        zorder=3,
    )
    ax_lat.set_xscale("log")
    max_lat = max(py_vals)
    min_lat = min(rs_vals)
    ax_lat.set_xlim(max(0.05, min_lat * 0.45), max_lat * 5.2)
    ax_lat.invert_yaxis()
    ax_lat.set_yticks(y_pos)
    ax_lat.set_yticklabels([r["label"] for r in overview_rows], fontsize=9.3, color=text_hi)
    ax_lat.set_xlabel("Median p50 Latency (ms, log scale — lower is better)", fontsize=9.5, color=text_mid, labelpad=6)
    ax_lat.set_title("Multi-Domain Execution Latency (ms)", fontsize=11.5, fontweight="bold", color=text_hi, pad=10, loc="left")
    ax_lat.grid(axis="x", which="major", color=grid, linestyle="-", linewidth=0.8, zorder=0)
    ax_lat.grid(axis="x", which="minor", color=grid, linestyle=":", linewidth=0.5, alpha=0.5, zorder=0)
    for spine in ("top", "right"):
        ax_lat.spines[spine].set_visible(False)

    for y, r in zip(y_pos, overview_rows):
        py_txt = f"{r['py_ms']:.2f} ms" if r["py_ms"] < 100 else f"{r['py_ms']:.1f} ms"
        rs_txt = f"{r['rs_ms']:.2f} ms" if r["rs_ms"] < 100 else f"{r['rs_ms']:.1f} ms"
        ax_lat.text(r["py_ms"] * 1.14, y - bar_h / 2, py_txt, va="center", ha="left", fontsize=8.3, color="#b0b8c5")
        ax_lat.text(r["rs_ms"] * 1.14, y + bar_h / 2, rs_txt, va="center", ha="left", fontsize=8.5, fontweight="bold", color=text_hi)

    # Top horizontal figure legend so chart bars remain 100% unobstructed
    from matplotlib.patches import Patch

    lat_handles = [
        Patch(facecolor=slate, label="Pure Python (SYNAPSE_TURBO=0)"),
        Patch(facecolor=blue, label="[turbo] Default / Wrapper (SYNAPSE_TURBO=1)"),
        Patch(facecolor=emerald, label="[turbo] Cached / Batch / Direct Rust"),
    ]
    fig.legend(
        handles=lat_handles,
        loc="upper center",
        bbox_to_anchor=(0.58, 0.892),
        ncol=3,
        fontsize=8.6,
        facecolor=card,
        edgecolor=grid,
        framealpha=0.98,
        labelcolor=text_hi,
    )

    # Speedup panel
    ax_spd.set_facecolor(card)
    speedups = [r["speedup"] for r in overview_rows]
    ax_spd.barh(
        y_pos,
        speedups,
        height=0.54,
        color=rs_colors,
        alpha=0.92,
        zorder=3,
    )
    ax_spd.axvline(1.0, color=slate, linestyle="--", linewidth=1.1, zorder=2, label="1.0x Baseline")
    ax_spd.set_xscale("log")
    ax_spd.set_xlim(0.7, max(speedups) * 3.0)
    ax_spd.tick_params(axis="y", labelleft=False)
    ax_spd.set_xlabel("Speedup Ratio (x vs Pure Python, log scale — higher is better)", fontsize=9.5, color=text_mid, labelpad=6)
    ax_spd.set_title("Acceleration Factor (x)", fontsize=11.5, fontweight="bold", color=text_hi, pad=10, loc="left")
    ax_spd.grid(axis="x", which="major", color=grid, linestyle="-", linewidth=0.8, zorder=0)
    ax_spd.grid(axis="x", which="minor", color=grid, linestyle=":", linewidth=0.5, alpha=0.5, zorder=0)
    for spine in ("top", "right"):
        ax_spd.spines[spine].set_visible(False)

    for y, sp in zip(y_pos, speedups):
        ax_spd.text(
            sp * 1.15,
            y,
            f"{sp:.1f}x",
            va="center",
            ha="left",
            fontsize=9.5,
            fontweight="bold",
            color=text_hi,
        )

    # Footprint summary card panel
    ax_fp.set_facecolor(card)
    ax_fp.set_xlim(0, 100)
    ax_fp.set_ylim(0, 10)
    ax_fp.set_xticks([])
    ax_fp.set_yticks([])
    for spine in ax_fp.spines.values():
        spine.set_color(grid)
        spine.set_linewidth(1.0)

    ax_fp.text(
        1.5,
        8.35,
        "Base Package Footprint & Security Audit (pip install synapse-framework)",
        fontsize=11.0,
        fontweight="bold",
        color=text_hi,
        va="center",
    )
    ax_fp.text(
        98.5,
        8.35,
        "Optional [turbo] wheel: 815 KB (abi3-py310, zero unsafe blocks)",
        fontsize=9.0,
        color=blue,
        fontweight="bold",
        va="center",
        ha="right",
    )

    fp_bloated = meta["footprint"]["bloated_legacy"]
    fp_lean = meta["footprint"]["lean_v027"]

    # Left column bars (kept inside x=1.5..64.0 so right badges at x=67.5+ never collide)
    ax_fp.text(1.5, 5.75, "Legacy Base (Pre-v0.2.7)", fontsize=9.1, color=text_mid, va="center")
    bar_x0, bar_w_max = 19.8, 22.0
    bloated_patch = FancyBboxPatch(
        (bar_x0, 4.95),
        bar_w_max,
        1.45,
        boxstyle="round,pad=0.1,rounding_size=0.3",
        facecolor=slate,
        edgecolor="none",
    )
    lean_w = max(1.6, bar_w_max * (fp_lean["disk_mb"] / fp_bloated["disk_mb"]))
    lean_patch = FancyBboxPatch(
        (bar_x0, 2.25),
        lean_w,
        1.45,
        boxstyle="round,pad=0.1,rounding_size=0.3",
        facecolor=emerald,
        edgecolor="none",
    )
    ax_fp.add_patch(bloated_patch)
    ax_fp.add_patch(lean_patch)

    ax_fp.text(
        bar_x0 + bar_w_max + 1.1,
        5.68,
        f"{fp_bloated['disk_mb']:.0f} MB ({fp_bloated['packages']} pkgs · {fp_bloated['base_cves']} CVEs)",
        fontsize=8.9,
        color="#b0b8c5",
        va="center",
    )
    ax_fp.text(1.5, 2.98, f"v{meta['synapse_version']} Pure-Python Base", fontsize=9.1, color=emerald, fontweight="bold", va="center")
    ax_fp.text(
        bar_x0 + lean_w + 1.1,
        2.98,
        f"{fp_lean['disk_mb']:.0f} MB ({fp_lean['packages']} pkgs · {fp_lean['direct_deps']} direct · {fp_lean['base_cves']} CVEs)",
        fontsize=9.0,
        color=text_hi,
        fontweight="bold",
        va="center",
    )

    # Right summary badges inside footprint card
    badge_x = 67.5
    badge_specs = [
        ("-74%", "Packages", "138 -> 36 dists", blue),
        ("-93%", "Disk Size", "562 MB -> 41 MB", emerald),
        ("0 CVEs", "pip-audit", "Lean Core Clean", emerald),
    ]
    for bi, (big_v, k_lbl, sub_lbl, col) in enumerate(badge_specs):
        bx = badge_x + bi * 10.4
        box = FancyBboxPatch(
            (bx, 1.3),
            9.6,
            5.6,
            boxstyle="round,pad=0.15,rounding_size=0.45",
            facecolor="#0e1116",
            edgecolor=grid,
            linewidth=1.0,
        )
        ax_fp.add_patch(box)
        ax_fp.text(bx + 4.8, 5.15, big_v, ha="center", va="center", fontsize=12.2, fontweight="bold", color=col)
        ax_fp.text(bx + 4.8, 3.45, k_lbl, ha="center", va="center", fontsize=8.4, fontweight="bold", color=text_hi)
        ax_fp.text(bx + 4.8, 2.05, sub_lbl, ha="center", va="center", fontsize=7.5, color=text_dim)

    fig.text(
        0.035,
        0.958,
        f"Synapse v{meta['synapse_version']} — Rust [turbo] vs Pure Python Multi-Domain Benchmarks",
        fontsize=15.5,
        fontweight="bold",
        color=text_hi,
    )
    fig.text(
        0.035,
        0.925,
        "100% Output Parity Verified (IDs, Ranks, Chunks, Graph Facts, Scores <= 1e-9)  |  Isolated SYNAPSE_TURBO=0 vs SYNAPSE_TURBO=1 Runs",
        fontsize=10.2,
        color=text_mid,
    )
    fig.text(0.5, 0.018, footer_txt, ha="center", va="center", fontsize=8.6, color=text_dim)

    fig.savefig(OVERVIEW_PLOT_PATH, dpi=180, facecolor=bg)
    plt.close(fig)

    # ==================================================================
    # Plot 2: 2x2 Scaling Curves Across All 4 Core Engines
    # ==================================================================
    fig2, axes = plt.subplots(2, 2, figsize=(15.8, 10.6), dpi=180, facecolor=bg)
    fig2.subplots_adjust(left=0.075, right=0.965, top=0.855, bottom=0.10, wspace=0.21, hspace=0.31)

    def _style_scaling_ax(ax: Any, title: str, xlabel: str, ylabel: str) -> None:
        ax.set_facecolor(card)
        ax.set_title(title, fontsize=11.0, fontweight="bold", color=text_hi, pad=10, loc="left")
        ax.set_xlabel(xlabel, fontsize=9.3, color=text_mid, labelpad=6)
        ax.set_ylabel(ylabel, fontsize=9.3, color=text_mid, labelpad=6)
        ax.set_yscale("log")
        ax.margins(x=0.09)
        ax.grid(True, which="major", color=grid, linestyle="-", linewidth=0.8, zorder=0)
        ax.grid(True, which="minor", color=grid, linestyle=":", linewidth=0.5, alpha=0.45, zorder=0)
        for spine in ("top", "right"):
            ax.spines[spine].set_visible(False)

    # (0, 0) Domain 1: Vector Search Scaling
    ax00 = axes[0, 0]
    _style_scaling_ax(
        ax00,
        "1. FinTech Vector Search (InMemoryDB, 384d, k=10)",
        "Indexed Vector Count",
        "Median p50 Latency (ms, log)",
    )
    x1 = [d1[str(s)]["n_vectors"] for s in (1000, 5000, 10000, 25000)]
    y1_py = [d1[str(s)]["similarity_search"]["python"]["p50_ms"] for s in (1000, 5000, 10000, 25000)]
    y1_rs = [d1[str(s)]["similarity_search"]["turbo"]["p50_ms"] for s in (1000, 5000, 10000, 25000)]
    ax00.plot(x1, y1_py, color=slate, linestyle="--", linewidth=2.2, marker="o", markersize=6.5, label="Pure Python (SYNAPSE_TURBO=0)")
    ax00.plot(x1, y1_rs, color=blue, linestyle="-", linewidth=2.5, marker="s", markersize=6.5, label="[turbo] InMemoryDB (SYNAPSE_TURBO=1)")
    ax00.set_xticks(x1)
    ax00.set_xticklabels(["1k", "5k", "10k", "25k"])
    ax00.set_ylim(min(y1_rs) * 0.28, max(y1_py) * 3.5)
    for idx_pt, (xv, pyv, rsv) in enumerate(zip(x1, y1_py, y1_rs)):
        sp = pyv / max(rsv, 1e-9)
        if idx_pt == 0:
            ax00.annotate(f"{pyv:.1f}ms", (xv, pyv), textcoords="offset points", xytext=(-2, 11), ha="left", fontsize=8.0, color="#b0b8c5")
            ax00.annotate(f"{rsv:.2f}ms ({sp:.0f}x)", (xv, rsv), textcoords="offset points", xytext=(8, -14), ha="left", fontsize=8.0, fontweight="bold", color=blue)
        elif idx_pt == len(x1) - 1:
            ax00.annotate(f"{pyv:.1f}ms", (xv, pyv), textcoords="offset points", xytext=(-6, 9), ha="right", fontsize=8.0, color="#b0b8c5")
            ax00.annotate(f"{rsv:.2f}ms ({sp:.0f}x)", (xv, rsv), textcoords="offset points", xytext=(-4, -16), ha="right", fontsize=8.0, fontweight="bold", color=blue)
        else:
            ax00.annotate(f"{pyv:.1f}ms", (xv, pyv), textcoords="offset points", xytext=(0, 10), ha="center", fontsize=8.0, color="#b0b8c5")
            ax00.annotate(f"{rsv:.2f}ms ({sp:.0f}x)", (xv, rsv), textcoords="offset points", xytext=(4, -16), ha="left", fontsize=8.0, fontweight="bold", color=blue)
    ax00.legend(loc="upper left", fontsize=8.2, facecolor="#0f1216", edgecolor=grid, labelcolor=text_hi)

    # (0, 1) Domain 2: SRE Hybrid RAG Scaling
    ax01 = axes[0, 1]
    _style_scaling_ax(
        ax01,
        "2. SRE Incident Hybrid RAG (BM25+RRF & Cached Context, k=10)",
        "Corpus Chunks",
        "Median p50 Latency (ms, log)",
    )
    x2 = [d2[str(s)]["n_chunks"] for s in (500, 2000, 5000, 10000)]
    y2_rrf_py = [d2[str(s)]["rrf_stateless"]["python"]["p50_ms"] for s in (500, 2000, 5000, 10000)]
    y2_rrf_rs = [d2[str(s)]["rrf_stateless"]["turbo"]["p50_ms"] for s in (500, 2000, 5000, 10000)]
    y2_ctx_py = [d2[str(s)]["retrieve_context_cached"]["python"]["p50_ms"] for s in (500, 2000, 5000, 10000)]
    y2_ctx_rs = [d2[str(s)]["retrieve_context_cached"]["turbo"]["p50_ms"] for s in (500, 2000, 5000, 10000)]
    ax01.plot(x2, y2_rrf_py, color=slate, linestyle="--", linewidth=2.1, marker="o", markersize=6.0, label="Pure Python BM25+RRF (stateless)")
    ax01.plot(x2, y2_rrf_rs, color=blue, linestyle="-", linewidth=2.4, marker="s", markersize=6.0, label="[turbo] BM25+RRF (stateless)")
    ax01.plot(x2, y2_ctx_py, color="#94a3b8", linestyle=":", linewidth=2.0, marker="^", markersize=5.8, label="Pure Python retrieve_context (cached)")
    ax01.plot(x2, y2_ctx_rs, color=emerald, linestyle="-", linewidth=2.4, marker="D", markersize=5.8, label="[turbo] retrieve_context (cached)")
    ax01.set_xticks(x2)
    ax01.set_xticklabels(["500", "2k", "5k", "10k"])
    ax01.set_ylim(min(y2_rrf_rs) * 0.30, max(max(y2_rrf_py), max(y2_ctx_py)) * 4.0)
    sp2_rrf = d2["10000"]["rrf_stateless"]["speedup_x"]
    sp2_ctx = d2["10000"]["retrieve_context_cached"]["speedup_x"]
    ax01.annotate(
        f"10k RRF: {y2_rrf_rs[-1]:.2f}ms ({sp2_rrf:.1f}x)",
        (x2[-1], y2_rrf_rs[-1]),
        textcoords="offset points",
        xytext=(-6, 10),
        ha="right",
        fontsize=8.2,
        fontweight="bold",
        color=blue,
    )
    ax01.annotate(
        f"10k Ctx: {y2_ctx_rs[-1]:.2f}ms ({sp2_ctx:.1f}x)",
        (x2[-1], y2_ctx_rs[-1]),
        textcoords="offset points",
        xytext=(-6, 10),
        ha="right",
        fontsize=8.2,
        fontweight="bold",
        color=emerald,
    )
    ax01.legend(loc="upper left", fontsize=7.9, facecolor="#0f1216", edgecolor=grid, labelcolor=text_hi)

    # (1, 0) Domain 3: Document Chunking Scaling
    ax10 = axes[1, 0]
    _style_scaling_ax(
        ax10,
        "3. Clinical & Code Chunking (DocumentChunker 280/30, Mixed Unicode/JSON)",
        "Document Batch Size",
        "Batch Latency (ms, log)",
    )
    x3 = [d3["batches"][str(s)]["n_docs"] for s in (100, 500, 1000)]
    y3_py = [d3["batches"][str(s)]["chunk_text_loop"]["python"]["p50_ms"] for s in (100, 500, 1000)]
    y3_wrap = [d3["batches"][str(s)]["chunk_text_loop"]["turbo_wrapper"]["p50_ms"] for s in (100, 500, 1000)]
    y3_batch = [d3["batches"][str(s)]["chunk_batch"]["turbo_batch"]["p50_ms"] for s in (100, 500, 1000)]
    ax10.plot(x3, y3_py, color=slate, linestyle="--", linewidth=2.2, marker="o", markersize=6.5, label="Pure Python chunk_text loop")
    ax10.plot(x3, y3_wrap, color=blue, linestyle="-", linewidth=2.3, marker="s", markersize=6.0, label="[turbo] chunk_text wrapper loop")
    ax10.plot(x3, y3_batch, color=emerald, linestyle="-", linewidth=2.5, marker="D", markersize=6.2, label="[turbo] TurboChunker.chunk_batch")
    ax10.set_xticks(x3)
    ax10.set_xticklabels(["100 docs", "500 docs", "1,000 docs"])
    ax10.set_ylim(min(y3_batch) * 0.22, max(y3_py) * 3.8)
    for idx_pt, (xv, pyv, bv) in enumerate(zip(x3, y3_py, y3_batch)):
        sp = pyv / max(bv, 1e-9)
        if idx_pt == 0:
            ax10.annotate(f"{pyv:.1f}ms", (xv, pyv), textcoords="offset points", xytext=(-2, 11), ha="left", fontsize=8.0, color="#b0b8c5")
            ax10.annotate(f"{bv:.2f}ms ({sp:.1f}x)", (xv, bv), textcoords="offset points", xytext=(8, -13), ha="left", fontsize=8.0, fontweight="bold", color=emerald)
        elif idx_pt == len(x3) - 1:
            ax10.annotate(f"{pyv:.1f}ms", (xv, pyv), textcoords="offset points", xytext=(-6, 9), ha="right", fontsize=8.0, color="#b0b8c5")
            ax10.annotate(f"{bv:.2f}ms ({sp:.1f}x)", (xv, bv), textcoords="offset points", xytext=(-4, -15), ha="right", fontsize=8.0, fontweight="bold", color=emerald)
        else:
            ax10.annotate(f"{pyv:.1f}ms", (xv, pyv), textcoords="offset points", xytext=(0, 10), ha="center", fontsize=8.0, color="#b0b8c5")
            ax10.annotate(f"{bv:.2f}ms ({sp:.1f}x)", (xv, bv), textcoords="offset points", xytext=(6, -15), ha="left", fontsize=8.0, fontweight="bold", color=emerald)

    d3_1mb = d3["single_1mb"]
    mb_note = (
        f"Single 1 MiB Doc ({d3_1mb['chunks']:,} chunks): "
        f"{d3_1mb['chunk_text']['python']['p50_ms']:.1f}ms -> "
        f"{d3_1mb['chunk_text']['turbo_wrapper']['p50_ms']:.1f}ms (wrap) / "
        f"{d3_1mb['chunk_text_records']['turbo_direct']['p50_ms']:.1f}ms (direct)"
    )
    ax10.text(
        0.5,
        0.045,
        mb_note,
        transform=ax10.transAxes,
        ha="center",
        va="bottom",
        fontsize=8.0,
        color=text_hi,
        bbox={"boxstyle": "round,pad=0.35", "facecolor": "#0e1116", "edgecolor": grid},
    )
    ax10.legend(loc="upper left", fontsize=8.0, facecolor="#0f1216", edgecolor=grid, labelcolor=text_hi)

    # (1, 1) Domain 4: Knowledge Graph Scaling
    ax11 = axes[1, 1]
    _style_scaling_ax(
        ax11,
        "4. Microservice Knowledge Graph (4 edges/node, 4-Hop BFS & 3D Export)",
        "Graph Size (Nodes / Directed Edges)",
        "Median p50 Latency (ms, log)",
    )
    x4 = [d4[str(s)]["n_nodes"] for s in (1000, 5000, 10000)]
    y4_h4_py = [d4[str(s)]["operations"]["find_neighborhood_4h_2000"]["python"]["p50_ms"] for s in (1000, 5000, 10000)]
    y4_h4_wrap = [d4[str(s)]["operations"]["find_neighborhood_4h_2000"]["turbo_wrapper"]["p50_ms"] for s in (1000, 5000, 10000)]
    y4_h4_dir = [d4[str(s)]["operations"]["find_neighborhood_4h_2000"]["turbo_direct"]["p50_ms"] for s in (1000, 5000, 10000)]
    y4_3d_py = [d4[str(s)]["operations"]["get_3d_payload"]["python"]["p50_ms"] for s in (1000, 5000, 10000)]
    y4_3d_dir = [d4[str(s)]["operations"]["get_3d_payload"]["turbo_direct"]["p50_ms"] for s in (1000, 5000, 10000)]

    ax11.plot(x4, y4_3d_py, color="#94a3b8", linestyle=":", linewidth=2.0, marker="^", markersize=5.8, label="Pure Python get_3d_payload")
    ax11.plot(x4, y4_3d_dir, color="#60a5fa", linestyle="-", linewidth=2.2, marker="^", markersize=5.8, label="[turbo] TurboGraph 3D payload")
    ax11.plot(x4, y4_h4_py, color=slate, linestyle="--", linewidth=2.2, marker="o", markersize=6.2, label="Pure Python BFS (4-hop, cap=2k)")
    ax11.plot(x4, y4_h4_wrap, color=blue, linestyle="-", linewidth=2.2, marker="s", markersize=6.0, label="[turbo] NetworkXGraph BFS (4-hop)")
    ax11.plot(x4, y4_h4_dir, color=emerald, linestyle="-", linewidth=2.4, marker="D", markersize=6.0, label="[turbo] Direct TurboGraph BFS (4-hop)")

    ax11.set_xticks(x4)
    ax11.set_xticklabels(["1k / 4k", "5k / 20k", "10k / 40k"])
    ax11.set_ylim(min(y4_h4_dir) * 0.28, max(max(y4_3d_py), max(y4_h4_py)) * 4.5)
    sp4_h4 = d4["10000"]["operations"]["find_neighborhood_4h_2000"]["direct_speedup_x"]
    sp4_3d = d4["10000"]["operations"]["get_3d_payload"]["direct_speedup_x"]
    ax11.annotate(
        f"10k 3D: {y4_3d_dir[-1]:.1f}ms ({sp4_3d:.1f}x)",
        (x4[-1], y4_3d_dir[-1]),
        textcoords="offset points",
        xytext=(-6, 10),
        ha="right",
        fontsize=8.0,
        fontweight="bold",
        color="#60a5fa",
    )
    ax11.annotate(
        f"10k 4-hop: {y4_h4_dir[-1]:.2f}ms ({sp4_h4:.1f}x)",
        (x4[-1], y4_h4_dir[-1]),
        textcoords="offset points",
        xytext=(-6, -15),
        ha="right",
        fontsize=8.0,
        fontweight="bold",
        color=emerald,
    )
    ax11.legend(loc="upper left", fontsize=7.6, ncol=1, facecolor="#0f1216", edgecolor=grid, labelcolor=text_hi)

    fig2.text(
        0.04,
        0.952,
        f"Synapse v{meta['synapse_version']} — Scaling Curves Across Vector, Hybrid RAG, Chunking, and Knowledge Graph Engines",
        fontsize=15.0,
        fontweight="bold",
        color=text_hi,
    )
    fig2.text(
        0.04,
        0.918,
        "Dashed Slate = Pure Python (SYNAPSE_TURBO=0)  |  Solid Blue/Emerald = Rust [turbo] (SYNAPSE_TURBO=1)  |  Log Latency Scales",
        fontsize=10.0,
        color=text_mid,
    )
    fig2.text(0.5, 0.022, footer_txt, ha="center", va="center", fontsize=8.6, color=text_dim)

    fig2.savefig(SCALING_PLOT_PATH, dpi=180, facecolor=bg)
    plt.close(fig2)


def _run_orchestrator() -> dict[str, Any]:
    """Runs isolated SYNAPSE_TURBO=0 and SYNAPSE_TURBO=1 workers, asserts parity, writes JSON & charts."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp_path = Path(tmp_dir)
        py_out = tmp_path / "worker_py.json"
        rs_out = tmp_path / "worker_rs.json"

        env_py = os.environ.copy()
        env_py["SYNAPSE_TURBO"] = "0"
        subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--worker", "--mode", "0", "--out", str(py_out)],
            env=env_py,
            check=True,
        )

        env_rs = os.environ.copy()
        env_rs["SYNAPSE_TURBO"] = "1"
        subprocess.run(
            [sys.executable, str(Path(__file__).resolve()), "--worker", "--mode", "1", "--out", str(rs_out)],
            env=env_rs,
            check=True,
        )

        py_data = json.loads(py_out.read_text(encoding="utf-8"))
        rs_data = json.loads(rs_out.read_text(encoding="utf-8"))

    merged = _assert_parity_and_merge(py_data, rs_data)
    metadata = _collect_machine_metadata(
        py_status=py_data["accel_status"],
        rs_status=rs_data["accel_status"],
        synapse_ver=py_data["synapse_version"],
    )
    results = {"metadata": metadata, **merged}
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.write_text(json.dumps(results, indent=2), encoding="utf-8")
    _generate_plots(results)
    return results


def main() -> int:
    """CLI entry point supporting full benchmark execution, worker mode, and plot regeneration."""
    parser = argparse.ArgumentParser(description="Benchmark Synapse Pure Python vs Rust [turbo].")
    parser.add_argument("--worker", action="store_true", help="Internal worker mode")
    parser.add_argument("--mode", choices=("0", "1"), default="0", help="SYNAPSE_TURBO worker mode")
    parser.add_argument("--out", type=Path, help="Worker output JSON path")
    parser.add_argument("--plot-only", action="store_true", help="Regenerate charts from existing results.json")
    args = parser.parse_args()

    if args.worker:
        if not args.out:
            raise SystemExit("--out is required in --worker mode")
        _run_worker(args.mode, args.out)
        return 0

    if args.plot_only:
        data = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
        _generate_plots(data)
        print(f"Regenerated plots from {RESULTS_PATH}")
        return 0

    results = _run_orchestrator()
    assert results["parity_all_passed"] is True
    print(f"Parity verified across {len(results['parity_checks'])} benchmark suites.")
    print(f"Saved JSON: {RESULTS_PATH}")
    print(f"Saved Overview Plot: {OVERVIEW_PLOT_PATH}")
    print(f"Saved Scaling Plot: {SCALING_PLOT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
