"""Native iterative multi-hop RAG retrieval engine for Agent-RS.

Composes Agent-RS's standard single-hop ``retrieve_rag_context`` pipeline inside
a bounded, bridge-entity-aware retrieval loop:

    Hop 1 (original question) -> Planner sufficiency check & bridge-entity query
    -> Hop 2..K (follow-up retrieval with cross-hop deduplication) -> Unified
    budgeted context + structured ``multihop`` trace telemetry.

Designed with clean dependency injection (``embed_fn`` and ``plan_fn``) so both
production LLM planners and deterministic unit tests share the exact same loop.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

import httpx

from app.agent.config import ResolvedAIConfig
from app.agent.rag.service import RAGResult, _limit_context, retrieve_rag_context
from app.core.settings import get_settings
from app.db.repositories.vector_search import search_hybrid_rrf

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class HopPlan:
    """Decision returned by the multi-hop controller after inspecting evidence."""

    sufficient: bool
    next_query: str = ""
    bridge_entity: str = ""
    reason: str = ""


EmbedFn = Callable[[str], Awaitable[list[float]]]
PlanFn = Callable[[str, str, int], Awaitable[HopPlan]]

_PLANNER_SYSTEM_PROMPT = (
    "You are a multi-hop RAG retrieval controller. Given the user question and the evidence "
    "retrieved so far, decide whether ALL reasoning hops are supported or whether a missing "
    "bridge entity/fact requires one more targeted search query. "
    'Return strict JSON: {"sufficient": true/false, "bridge_entity": "...", "next_query": "...", "reason": "..."}.'
)


def _parse_json_object(raw: str) -> dict[str, Any]:
    text = (raw or "").strip()
    if not text:
        return {}
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            try:
                obj = json.loads(match.group(0))
                return obj if isinstance(obj, dict) else {}
            except Exception:
                return {}
    return {}


def build_llm_hop_planner(
    config: ResolvedAIConfig,
    *,
    client: httpx.AsyncClient | None = None,
    max_tokens: int = 1024,
) -> PlanFn:
    """Create a production OpenAI-compatible multi-hop retrieval planner."""

    async def _plan(question: str, accumulated_evidence: str, hop_index: int) -> HopPlan:
        payload = {
            "model": str(config.model),
            "temperature": 0.0,
            "max_tokens": max_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": _PLANNER_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": (
                        f"Question: {question}\n"
                        f"Current Hop: {hop_index}\n\n"
                        f"Evidence retrieved so far:\n{(accumulated_evidence or '(None)')[:6000]}"
                    ),
                },
            ],
        }
        headers = {"Authorization": f"Bearer {config.api_key}"}
        owns_client = client is None
        http = client or httpx.AsyncClient(
            base_url=str(config.base_url).rstrip("/"),
            timeout=90.0,
            trust_env=False,
        )
        try:
            raw = ""
            for attempt in range(3):
                try:
                    resp = await http.post("/chat/completions", headers=headers, json=payload)
                    resp.raise_for_status()
                    raw = (resp.json()["choices"][0]["message"]["content"] or "").strip()
                    if raw:
                        break
                except Exception:
                    if attempt == 2:
                        logger.warning("multi-hop planner failed on hop %d; stopping early", hop_index)
                        return HopPlan(sufficient=True, reason="planner_error")
            data = _parse_json_object(raw)
            return HopPlan(
                sufficient=bool(data.get("sufficient", False)),
                next_query=str(data.get("next_query") or "").strip(),
                bridge_entity=str(data.get("bridge_entity") or "").strip(),
                reason=str(data.get("reason") or "").strip(),
            )
        finally:
            if owns_client:
                await http.aclose()

    return _plan


async def retrieve_rag_context_multihop(
    pool,
    *,
    query: str,
    embedding: list[float],
    user_id: str | None,
    trace: dict[str, Any],
    embed_fn: EmbedFn,
    plan_fn: PlanFn,
    max_hops: int | None = None,
    max_context_chars: int | None = None,
    search_fn: Callable[..., Awaitable[list[dict[str, Any]]]] = search_hybrid_rrf,
) -> RAGResult:
    """Run bounded iterative multi-hop RAG retrieval with cross-hop deduplication."""
    settings = get_settings()
    hops_limit = max(1, int(max_hops if max_hops is not None else settings.rag_multihop_max_hops))
    total_budget = max(
        1000,
        int(max_context_chars if max_context_chars is not None else settings.rag_multihop_max_context_chars),
    )

    hop1_trace: dict[str, Any] = {}
    hop1_res = await retrieve_rag_context(
        pool,
        query=query,
        embedding=embedding,
        user_id=user_id,
        trace=hop1_trace,
        search_fn=search_fn,
    )
    trace.update(hop1_trace)

    seen_queries = {query.strip().lower()}
    seen_doc_ids: list[str] = []
    merged_entries: list[dict[str, Any]] = []
    seen_chunk_keys: set[tuple[str, int | None]] = set()
    hop_sections: list[str] = []
    bridge_entities: list[str] = []
    hop_history: list[dict[str, Any]] = []

    def _absorb(hop_idx: int, hop_query: str, res: RAGResult, h_trace: dict[str, Any]) -> int:
        added_docs = 0
        for ent in h_trace.get("retrieved") or []:
            did = str(ent.get("document_id") or "")
            cidx = ent.get("chunk_index")
            if did and did not in seen_doc_ids:
                seen_doc_ids.append(did)
                added_docs += 1
            key = (did, cidx)
            if key not in seen_chunk_keys:
                seen_chunk_keys.add(key)
                merged_entries.append(dict(ent))
        if res.context:
            header = f"--- Hop {hop_idx} ---" if hop_idx == 1 else f"--- Hop {hop_idx} ({hop_query}) ---"
            hop_sections.append(f"{header}\n{res.context}")
        hop_history.append(
            {
                "hop": hop_idx,
                "query": hop_query,
                "retrieved_chunks": res.retrieved_chunks,
                "new_documents": added_docs,
                "recall_ms": h_trace.get("recall_ms"),
            }
        )
        return added_docs

    _absorb(1, query, hop1_res, hop1_trace)
    hops_executed = 1
    stop_reason = "single_hop_limit" if hops_limit == 1 else "max_hops_reached"

    for hop_idx in range(2, hops_limit + 1):
        plan = await plan_fn(query, "\n\n".join(hop_sections), hop_idx - 1)
        if plan.bridge_entity and plan.bridge_entity not in bridge_entities:
            bridge_entities.append(plan.bridge_entity)
        if plan.sufficient:
            stop_reason = "planner_sufficient"
            break
        next_q = plan.next_query.strip()
        if not next_q:
            stop_reason = "empty_next_query"
            break
        if next_q.lower() in seen_queries:
            stop_reason = "duplicate_query"
            break
        seen_queries.add(next_q.lower())

        next_vec = await embed_fn(next_q)
        hop_trace: dict[str, Any] = {}
        hop_res = await retrieve_rag_context(
            pool,
            query=next_q,
            embedding=next_vec,
            user_id=user_id,
            trace=hop_trace,
            search_fn=search_fn,
        )
        _absorb(hop_idx, next_q, hop_res, hop_trace)
        hops_executed = hop_idx

    combined = _limit_context("\n\n".join(hop_sections), total_budget) if hop_sections else ""
    trace["retrieved"] = merged_entries
    trace["context_chars"] = len(combined)
    trace["multihop"] = {
        "hops_executed": hops_executed,
        "max_hops": hops_limit,
        "stop_reason": stop_reason,
        "bridge_entities": bridge_entities,
        "unique_document_ids": seen_doc_ids,
        "hops": hop_history,
    }
    return RAGResult(
        context=combined or None,
        retrieved_chunks=len(merged_entries),
        trace=trace,
    )
