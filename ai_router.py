"""
Wiggleworm AI Router — shared module for all bots
Location: Productivity Tools/ai_router.py

Usage:
    import sys
    sys.path.insert(0, "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools")
    from ai_router import route, route_async, route_ensemble

    result = route(
        task_type="research",
        messages=[{"role": "user", "content": "Summarize Solana's Q1 2026 performance."}],
        entity="dengjen",
        system="You are a financial research assistant.",
    )
    print(result["content"])
    print(result["cost_usd"])  # tracks per-entity AI spend

    # Memory-augmented routing (FAISS context injection)
    result = route(
        task_type="research",
        messages=[{"role": "user", "content": "How does the hedge pair system work?"}],
        entity="market_app",
        memory_context=True,
        memory_tiers=["master", "department"],
        memory_tier_names=["market_app_trading"],
    )

    # Ensemble mode (Three Musketeers)
    result = route_ensemble(
        task_type="research",
        messages=[{"role": "user", "content": "Analyze SOL price action"}],
        entity="market_app",
        providers=["grok", "gemini_cli"],
        arbiter="claude",
        constraints=["Each fund has independent margin pools"],
        context_facts=["Scalper fund: $200, 10x max leverage", "Longterm fund: $200, 5x max leverage"],
        anti_patterns=["Do not assume shared margin between funds"],
    )

Routing table (from ecosystem bible):
    coordinate / draft   → Claude   (Anthropic)
    bias_check / legal   → Gemini   (Google)
    compliance           → Gemini
    research / news      → Grok     (xAI)
    social_pulse         → Grok
    x_search             → Grok     (requires x_search tool)
    gemini_cli           → Gemini CLI (subscription, $0 cost)
    fallback             → Grok     (always available)

Fallback chain: if primary unavailable, tries next in chain.
Usage is logged to Productivity Tools/data/ai_usage.db per entity + task_type.
"""

import json
import logging
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ── Configuration ─────────────────────────────────────────────────────────────

_PT_ROOT = Path(__file__).parent
_ENV_PATH = _PT_ROOT / ".env"

# Load .env into os.environ if not already set
def _load_env():
    if not _ENV_PATH.exists():
        return
    with open(_ENV_PATH) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            key, _, val = line.partition("=")
            val = val.split("  #")[0].split(" #")[0].strip()  # strip inline comments
            if key and val and key not in os.environ:
                os.environ[key] = val

_load_env()

# ── Routing Table ─────────────────────────────────────────────────────────────

# Maps task_type → preferred provider
ROUTING_TABLE: dict[str, str] = {
    # Claude — coordination, drafting, long-context reasoning
    "coordinate":   "claude",
    "draft":        "claude",
    "summarize":    "claude",
    "analyze":      "claude",
    # Gemini — bias checking, legal, compliance review
    "bias_check":   "gemini",
    "legal":        "gemini",
    "compliance":   "gemini",
    # Grok — real-time research, social pulse, X/news search
    "research":     "grok",
    "news":         "grok",
    "social_pulse": "grok",
    "x_search":     "grok",
    "market":       "grok",
    # Gemini CLI — subscription-based, zero marginal cost
    "quick_check":  "gemini_cli",
    "translate":    "gemini_cli",
    # Default for unknown task types
    "generic":      "grok",
}

# Fallback order when primary provider is unavailable
FALLBACK_CHAIN: dict[str, list[str]] = {
    "claude":     ["grok", "gemini", "gemini_cli"],
    "gemini":     ["claude", "grok"],
    "grok":       ["claude", "gemini", "gemini_cli"],
    "gemini_cli": ["gemini", "claude", "grok"],
}

# ── Model Selection ───────────────────────────────────────────────────────────

DEFAULT_MODELS: dict[str, str] = {
    "claude":     "claude-sonnet-4-6",
    "gemini":     "gemini-2.0-flash",
    "grok":       "grok-3",
    "gemini_cli": "gemini-cli",
}

# Cost per 1M tokens (USD) — approximate as of 2026-02
COST_PER_1M: dict[str, dict[str, float]] = {
    "claude":     {"input": 3.00,  "output": 15.00},
    "gemini":     {"input": 0.10,  "output": 0.40},   # gemini-2.0-flash
    "grok":       {"input": 3.00,  "output": 15.00},  # grok-3
    "gemini_cli": {"input": 0.00,  "output": 0.00},   # subscription-based, zero marginal cost
}

# ── Usage DB ──────────────────────────────────────────────────────────────────

_USAGE_DB_PATH = _PT_ROOT / "data" / "ai_usage.db"

def _get_usage_db():
    _USAGE_DB_PATH.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(str(_USAGE_DB_PATH))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS ai_usage (
            id TEXT PRIMARY KEY,
            entity TEXT NOT NULL,
            task_type TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            input_tokens INTEGER NOT NULL,
            output_tokens INTEGER NOT NULL,
            cost_usd REAL NOT NULL,
            fallback_used INTEGER NOT NULL DEFAULT 0,
            timestamp TEXT NOT NULL
        )
    """)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.commit()
    return conn


def _log_usage(entity: str, task_type: str, provider: str, model: str,
               input_tokens: int, output_tokens: int, fallback_used: bool):
    cost_table = COST_PER_1M.get(provider, {"input": 0, "output": 0})
    cost_usd = (input_tokens * cost_table["input"] + output_tokens * cost_table["output"]) / 1_000_000
    try:
        conn = _get_usage_db()
        conn.execute(
            "INSERT INTO ai_usage VALUES (?,?,?,?,?,?,?,?,?,?)",
            (str(uuid.uuid4()), entity, task_type, provider, model,
             input_tokens, output_tokens, round(cost_usd, 8),
             int(fallback_used), datetime.now(timezone.utc).isoformat())
        )
        conn.commit()
        conn.close()
    except Exception:
        pass  # Never crash the bot due to usage logging
    return cost_usd

# ── Provider Availability ─────────────────────────────────────────────────────

def _available_providers() -> set[str]:
    available = set()
    if os.getenv("GROK_API_KEY"):
        available.add("grok")
    if os.getenv("GEMINI_API_KEY"):
        available.add("gemini")
    if os.getenv("ANTHROPIC_API_KEY"):
        available.add("claude")
    # Gemini CLI — check if installed (no API key needed, uses subscription auth)
    try:
        from gemini_cli import is_cli_available
        if is_cli_available():
            available.add("gemini_cli")
    except Exception:
        pass
    return available


def _resolve_provider(task_type: str) -> tuple[str, bool]:
    """
    Returns (provider, fallback_used).
    Raises RuntimeError if no provider is available.
    """
    preferred = ROUTING_TABLE.get(task_type, "grok")
    available = _available_providers()

    if preferred in available:
        return preferred, False

    for fallback in FALLBACK_CHAIN.get(preferred, []):
        if fallback in available:
            return fallback, True

    raise RuntimeError(
        f"No AI provider available for task_type='{task_type}'. "
        f"Preferred: '{preferred}'. Available keys: {available}. "
        "Set GROK_API_KEY, GEMINI_API_KEY, or ANTHROPIC_API_KEY in .env."
    )

# ── Provider Callers ──────────────────────────────────────────────────────────

def _call_claude(messages: list, system: Optional[str], model: str,
                 max_tokens: int, **kwargs) -> dict:
    import time
    import anthropic
    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    params = dict(
        model=model,
        max_tokens=max_tokens,
        messages=messages,
    )
    if system:
        params["system"] = system
    params.update(kwargs)
    # Retry on transient overloaded/rate-limit errors
    last_err = None
    for attempt in range(3):
        try:
            resp = client.messages.create(**params)
            content = resp.content[0].text if resp.content else ""
            return {
                "content": content,
                "input_tokens": resp.usage.input_tokens,
                "output_tokens": resp.usage.output_tokens,
                "model": resp.model,
                "stop_reason": resp.stop_reason,
            }
        except (anthropic.InternalServerError, anthropic.RateLimitError) as e:
            last_err = e
            wait = 5 * (attempt + 1)
            logger.warning("Claude API %s (attempt %d/3) — retrying in %ds",
                           type(e).__name__, attempt + 1, wait)
            time.sleep(wait)
    raise last_err


def _call_gemini(messages: list, system: Optional[str], model: str,
                 max_tokens: int, **kwargs) -> dict:
    import google.generativeai as genai
    genai.configure(api_key=os.environ["GEMINI_API_KEY"])
    # Convert OpenAI-style messages to Gemini format
    history = []
    last_user = None
    for msg in messages:
        role = "user" if msg["role"] == "user" else "model"
        if msg["role"] == "user":
            last_user = msg["content"]
        history.append({"role": role, "parts": [msg["content"]]})

    cfg = genai.GenerationConfig(max_output_tokens=max_tokens)
    sys_instruction = system or None
    gmodel = genai.GenerativeModel(model, system_instruction=sys_instruction,
                                   generation_config=cfg)
    chat = gmodel.start_chat(history=history[:-1] if len(history) > 1 else [])
    resp = chat.send_message(last_user or messages[-1]["content"])
    content = resp.text
    # Gemini usage metadata
    in_tok = getattr(resp.usage_metadata, "prompt_token_count", 0) or 0
    out_tok = getattr(resp.usage_metadata, "candidates_token_count", 0) or 0
    return {
        "content": content,
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "model": model,
        "stop_reason": "stop",
    }


def _call_grok(messages: list, system: Optional[str], model: str,
               max_tokens: int, tools: Optional[list] = None, **kwargs) -> dict:
    from openai import OpenAI
    client = OpenAI(api_key=os.environ["GROK_API_KEY"],
                    base_url="https://api.x.ai/v1")
    msgs = []
    if system:
        msgs.append({"role": "system", "content": system})
    msgs.extend(messages)
    params = dict(model=model, messages=msgs, max_tokens=max_tokens)
    if tools:
        params["tools"] = tools
    params.update({k: v for k, v in kwargs.items() if k not in ("tools",)})
    resp = client.chat.completions.create(**params)
    choice = resp.choices[0]
    content = choice.message.content or ""
    return {
        "content": content,
        "input_tokens": resp.usage.prompt_tokens,
        "output_tokens": resp.usage.completion_tokens,
        "model": resp.model,
        "stop_reason": choice.finish_reason,
        "tool_calls": choice.message.tool_calls,
    }

def _call_gemini_cli(messages: list, system: Optional[str], model: str,
                     max_tokens: int, **kwargs) -> dict:
    from gemini_cli import gemini_query
    # Flatten messages into a single prompt for the CLI
    prompt_parts = []
    for msg in messages:
        if msg["role"] == "user":
            prompt_parts.append(msg["content"])
        elif msg["role"] == "assistant":
            prompt_parts.append(f"[Previous response]: {msg['content']}")
    prompt = "\n\n".join(prompt_parts)
    result = gemini_query(prompt, system=system)
    return {
        "content": result["content"],
        "input_tokens": 0,
        "output_tokens": 0,
        "model": "gemini-cli",
        "stop_reason": "stop",
    }


# ── Memory Context Injection ─────────────────────────────────────────────────

def _inject_memory_context(
    system: Optional[str],
    messages: list[dict],
    memory_tiers: Optional[list[str]],
    memory_tier_names: Optional[list[str]],
    memory_k: int,
    memory_threshold: float,
    entity: Optional[str],
) -> Optional[str]:
    """Query FAISS memory and inject relevant context into the system prompt."""
    try:
        from memory import query as mem_query, MemoryTier
        tier_map = {t.value: t for t in MemoryTier}
        tiers = [tier_map[t] for t in (memory_tiers or ["master"]) if t in tier_map]

        # Use last user message as query
        query_text = ""
        for msg in reversed(messages):
            if msg["role"] == "user":
                query_text = msg["content"]
                break
        if not query_text:
            return system

        results = mem_query(
            query_text,
            tiers=tiers,
            tier_names=memory_tier_names,
            k=memory_k,
            threshold=memory_threshold,
            entity=entity,
        )
        if not results:
            return system

        context_block = "\n\n---\n**Relevant memory context:**\n"
        for r in results:
            context_block += f"\n[{r['tier']}/{r.get('tier_name','')}] (score: {r['score']}):\n{r['text']}\n"
        context_block += "---\n"

        return (system or "") + context_block
    except Exception:
        return system  # Memory failure never crashes routing


def _store_response_memory(
    content: str,
    tier_str: str,
    tags: Optional[list[str]],
    entity: str,
):
    """Store an AI response back into FAISS memory."""
    try:
        from memory import store as mem_store, MemoryTier
        tier_map = {t.value: t for t in MemoryTier}
        tier = tier_map.get(tier_str, MemoryTier.MASTER)
        mem_store(content, tier=tier, source="ai_router_response", tags=tags, entity=entity)
    except Exception:
        pass  # Memory failure never crashes routing


# ── Public Interface ──────────────────────────────────────────────────────────

def route(
    task_type: str,
    messages: list[dict],
    entity: str,
    system: Optional[str] = None,
    model_override: Optional[str] = None,
    provider_override: Optional[str] = None,
    max_tokens: int = 2048,
    # Memory context injection (opt-in)
    memory_context: bool = False,
    memory_tiers: Optional[list[str]] = None,
    memory_tier_names: Optional[list[str]] = None,
    memory_k: int = 3,
    memory_threshold: float = 0.5,
    memory_store_response: bool = False,
    memory_store_tier: str = "master",
    memory_store_tags: Optional[list[str]] = None,
    **kwargs,
) -> dict:
    """
    Synchronous AI call. Routes by task_type to the correct provider.

    Args:
        task_type:              One of the keys in ROUTING_TABLE (e.g. "research", "bias_check")
        messages:               OpenAI-style list of {"role": "user"|"assistant", "content": "..."}
        entity:                 Wiggleworm entity for usage billing
        system:                 System prompt (optional)
        model_override:         Force a specific model ID, skipping routing
        provider_override:      Force a specific provider (used by route_ensemble)
        max_tokens:             Max output tokens
        memory_context:         Enable FAISS memory lookup before routing
        memory_tiers:           Which tiers to search (default: ["master"])
        memory_tier_names:      Which tier names to search
        memory_k:               How many context chunks to inject
        memory_threshold:       Minimum relevance score (0.0-1.0)
        memory_store_response:  Store AI response back into memory
        memory_store_tier:      Target tier for stored response
        memory_store_tags:      Tags for stored response
        **kwargs:               Extra provider-specific params (e.g. tools=[...] for Grok x_search)

    Returns:
        {
            "content":       str,
            "provider":      str,   # "claude" | "gemini" | "grok" | "gemini_cli"
            "model":         str,
            "task_type":     str,
            "entity":        str,
            "input_tokens":  int,
            "output_tokens": int,
            "cost_usd":      float,
            "fallback_used": bool,
            "stop_reason":   str,
            "memory_hits":   int,   # number of memory chunks injected (0 if memory_context=False)
        }
    """
    # Memory context injection (before routing)
    effective_system = system
    memory_hits = 0
    if memory_context:
        effective_system = _inject_memory_context(
            system, messages, memory_tiers, memory_tier_names,
            memory_k, memory_threshold, entity,
        )
        if effective_system and effective_system != system:
            memory_hits = effective_system.count("[master/") + effective_system.count("[entity/") + \
                          effective_system.count("[department/") + effective_system.count("[project/")

    if provider_override:
        provider, fallback_used = provider_override, False
    else:
        provider, fallback_used = _resolve_provider(task_type)
    model = model_override or DEFAULT_MODELS[provider]

    CALLERS = {
        "claude":     _call_claude,
        "gemini":     _call_gemini,
        "grok":       _call_grok,
        "gemini_cli": _call_gemini_cli,
    }
    try:
        result = CALLERS[provider](messages, effective_system, model, max_tokens, **kwargs)
    except Exception as e:
        err_str = str(e)
        # Auto-fallback on credit/billing errors (provider key exists but account exhausted)
        if not provider_override and ("credit balance" in err_str or "billing" in err_str.lower()
                                       or "insufficient" in err_str.lower()):
            logger.warning("Provider '%s' credit/billing error — attempting fallback chain", provider)
            for fb in FALLBACK_CHAIN.get(provider, []):
                if fb in _available_providers() and fb != provider:
                    fb_model = DEFAULT_MODELS[fb]
                    try:
                        result = CALLERS[fb](messages, effective_system, fb_model, max_tokens, **kwargs)
                        provider, fallback_used, model = fb, True, fb_model
                        logger.info("Fallback to '%s' succeeded", fb)
                        break
                    except Exception as fb_err:
                        logger.warning("Fallback '%s' also failed: %s", fb, fb_err)
                        continue
            else:
                raise  # All fallbacks failed, re-raise original
        else:
            raise
    cost_usd = _log_usage(entity, task_type, provider, result["model"],
                          result["input_tokens"], result["output_tokens"], fallback_used)

    # Store response back into memory (feedback loop)
    if memory_store_response and result["content"]:
        _store_response_memory(result["content"], memory_store_tier, memory_store_tags, entity)

    return {
        "content":       result["content"],
        "provider":      provider,
        "model":         result["model"],
        "task_type":     task_type,
        "entity":        entity,
        "input_tokens":  result["input_tokens"],
        "output_tokens": result["output_tokens"],
        "cost_usd":      cost_usd,
        "fallback_used": fallback_used,
        "stop_reason":   result.get("stop_reason"),
        "tool_calls":    result.get("tool_calls"),
        "memory_hits":   memory_hits,
    }


async def route_async(
    task_type: str,
    messages: list[dict],
    entity: str,
    system: Optional[str] = None,
    model_override: Optional[str] = None,
    max_tokens: int = 2048,
    **kwargs,
) -> dict:
    """
    Async wrapper — runs route() in a thread pool so async bots don't block.
    """
    import asyncio
    import functools
    loop = asyncio.get_event_loop()
    fn = functools.partial(route, task_type, messages, entity,
                           system=system, model_override=model_override,
                           max_tokens=max_tokens, **kwargs)
    return await loop.run_in_executor(None, fn)


# ── Ensemble Mode (Three Musketeers) ─────────────────────────────────────────

_DEFAULT_ROLES = {
    "grok":       "Focus on real-time signals, current events, and market data. Challenge assumptions about timing and sequencing.",
    "gemini_cli": "Focus on logical consistency, bias detection, and structural validity. Flag unsupported assumptions.",
    "claude":     "Synthesize, check against constraints, and identify where responses disagree.",
}


def _build_structured_header(
    constraints: Optional[list[str]],
    context_facts: Optional[list[str]],
    anti_patterns: Optional[list[str]],
    role: Optional[str],
) -> str:
    """Build a structured context header for provider prompts."""
    parts = []
    if constraints:
        items = "\n".join(f"- {c}" for c in constraints)
        parts.append(f"HARD CONSTRAINTS (violations invalidate the analysis):\n{items}")
    if context_facts:
        items = "\n".join(f"- {f}" for f in context_facts)
        parts.append(f"ARCHITECTURAL FACTS (structural realities — do not assume otherwise):\n{items}")
    if anti_patterns:
        items = "\n".join(f"- {a}" for a in anti_patterns)
        parts.append(f"KNOWN PITFALLS (these errors have occurred before — avoid them):\n{items}")
    if role:
        parts.append(f"YOUR ROLE: {role}")
    return "\n\n".join(parts)


def route_ensemble(
    task_type: str,
    messages: list[dict],
    entity: str,
    system: Optional[str] = None,
    providers: Optional[list[str]] = None,
    arbiter: str = "claude",
    max_tokens: int = 2048,
    memory_context: bool = False,
    memory_tiers: Optional[list[str]] = None,
    memory_tier_names: Optional[list[str]] = None,
    constraints: Optional[list[str]] = None,
    context_facts: Optional[list[str]] = None,
    roles: Optional[dict[str, str]] = None,
    anti_patterns: Optional[list[str]] = None,
    **kwargs,
) -> dict:
    """
    Query multiple AI providers, then have an arbiter synthesize the best answer.

    Args:
        task_type:   Task type for routing/logging
        messages:    User messages
        entity:      Billing entity
        system:      System prompt
        providers:   List of providers to query (default: ["grok", "gemini_cli"])
        arbiter:     Provider that synthesizes final answer (default: "claude")
        max_tokens:  Max output tokens per provider
        memory_context/tiers/tier_names: Passed to each sub-route
        constraints:   Hard constraints that MUST be respected (violations flagged)
        context_facts: Architectural facts about the system under analysis
        roles:         Provider-specific focus areas {provider: role_description}
        anti_patterns: Known pitfalls to avoid (from past consultation failures)

    Returns:
        {
            "content":            str,    # Arbiter's synthesized answer
            "provider":           str,    # "ensemble"
            "arbiter":            str,    # arbiter provider name
            "ensemble_sources":   list,   # providers that contributed
            "ensemble_responses": list,   # raw responses from each provider
            "cost_usd":           float,  # total across all calls
            ...
        }
    """
    if providers is None:
        providers = ["grok", "gemini_cli"]

    available = _available_providers()
    active_providers = [p for p in providers if p in available]
    if not active_providers:
        raise RuntimeError(f"No ensemble providers available. Requested: {providers}, available: {available}")

    # Resolve roles: explicit > defaults > none
    effective_roles = roles if roles is not None else _DEFAULT_ROLES

    # Query each provider with structured context
    responses = []
    total_cost = 0.0
    total_in = 0
    total_out = 0
    for prov in active_providers:
        # Build provider-specific header
        header = _build_structured_header(
            constraints=constraints,
            context_facts=context_facts,
            anti_patterns=anti_patterns,
            role=effective_roles.get(prov),
        )

        # Prepend header to first user message if we have structured context
        prov_messages = messages
        if header:
            prov_messages = []
            for i, msg in enumerate(messages):
                if i == 0 and msg.get("role") == "user":
                    content = msg["content"]
                    if isinstance(content, str):
                        content = header + "\n\n───────────────────────────\n\n" + content
                    prov_messages.append({**msg, "content": content})
                else:
                    prov_messages.append(msg)
            if not prov_messages:
                prov_messages = messages

        try:
            result = route(
                task_type=task_type,
                messages=prov_messages,
                entity=entity,
                system=system,
                provider_override=prov,
                max_tokens=max_tokens,
                memory_context=memory_context,
                memory_tiers=memory_tiers,
                memory_tier_names=memory_tier_names,
                **kwargs,
            )
            responses.append({"provider": prov, "content": result["content"], "model": result["model"]})
            total_cost += result["cost_usd"]
            total_in += result["input_tokens"]
            total_out += result["output_tokens"]
        except Exception as e:
            responses.append({"provider": prov, "content": f"[Error: {e}]", "model": "error"})

    # Build constraint-aware synthesis prompt for arbiter
    synthesis_parts = []
    for r in responses:
        synthesis_parts.append(f"=== Response from {r['provider']} ({r['model']}) ===\n{r['content']}")

    synth_header = "You are synthesizing answers from multiple AI models.\n"
    if constraints:
        items = "\n".join(f"- {c}" for c in constraints)
        synth_header += f"\nHARD CONSTRAINTS — flag any response that violates these:\n{items}\n"
    if anti_patterns:
        items = "\n".join(f"- {a}" for a in anti_patterns)
        synth_header += f"\nKNOWN PITFALLS — check each response for these errors:\n{items}\n"
    if constraints or anti_patterns:
        synth_header += (
            "\nIf a response violates a constraint or falls into a known pitfall, "
            "NOTE THE VIOLATION explicitly rather than incorporating it.\n"
        )
    synth_header += (
        "\nCombine the best insights from each response into a single, comprehensive answer. "
        "Resolve any contradictions by choosing the most well-supported position.\n"
    )

    synthesis_prompt = (
        synth_header + "\n"
        + "\n\n".join(synthesis_parts)
        + "\n\n=== Your synthesized answer ===\n"
    )

    arbiter_role = effective_roles.get(arbiter, "")
    arbiter_system = system
    if arbiter_role and not arbiter_system:
        arbiter_system = arbiter_role

    # Route to arbiter
    arbiter_result = route(
        task_type="analyze",
        messages=[{"role": "user", "content": synthesis_prompt}],
        entity=entity,
        system=arbiter_system,
        provider_override=arbiter,
        max_tokens=max_tokens,
    )
    total_cost += arbiter_result["cost_usd"]
    total_in += arbiter_result["input_tokens"]
    total_out += arbiter_result["output_tokens"]

    return {
        "content":            arbiter_result["content"],
        "provider":           "ensemble",
        "arbiter":            arbiter,
        "model":              arbiter_result["model"],
        "task_type":          task_type,
        "entity":             entity,
        "ensemble_sources":   [r["provider"] for r in responses],
        "ensemble_responses": responses,
        "input_tokens":       total_in,
        "output_tokens":      total_out,
        "cost_usd":           total_cost,
        "fallback_used":      False,
        "stop_reason":        arbiter_result.get("stop_reason"),
        "memory_hits":        0,
    }


# ── Usage Query ───────────────────────────────────────────────────────────────

def get_usage_summary(entity: Optional[str] = None,
                      since: Optional[str] = None) -> dict:
    """
    Return usage + cost summary, optionally filtered by entity and/or ISO date.
    Used by Software Team billing tracker.
    """
    conn = _get_usage_db()
    where_clauses = []
    params = []
    if entity:
        where_clauses.append("entity = ?")
        params.append(entity)
    if since:
        where_clauses.append("timestamp >= ?")
        params.append(since)
    where = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

    rows = conn.execute(
        f"""SELECT entity, provider, task_type,
                   SUM(input_tokens) as in_tok,
                   SUM(output_tokens) as out_tok,
                   SUM(cost_usd) as total_cost,
                   COUNT(*) as calls
            FROM ai_usage {where}
            GROUP BY entity, provider, task_type
            ORDER BY total_cost DESC""",
        params
    ).fetchall()
    conn.close()

    total_cost = sum(r[5] for r in rows)
    return {
        "total_cost_usd": round(total_cost, 6),
        "filter": {"entity": entity, "since": since},
        "breakdown": [
            {"entity": r[0], "provider": r[1], "task_type": r[2],
             "input_tokens": r[3], "output_tokens": r[4],
             "cost_usd": round(r[5], 6), "calls": r[6]}
            for r in rows
        ],
    }


if __name__ == "__main__":
    # Quick smoke test
    import sys
    print("Wiggleworm AI Router — smoke test")
    print(f"Available providers: {_available_providers()}")
    print(f"Routing table sample:")
    for tt in ["coordinate", "research", "bias_check", "x_search", "quick_check", "translate"]:
        try:
            p, fb = _resolve_provider(tt)
            print(f"  {tt:15s} → {p}{'  (fallback)' if fb else ''}")
        except RuntimeError as e:
            print(f"  {tt:15s} → ERROR: {e}")
    print(f"\nMemory-augmented routing: route(..., memory_context=True)")
    print(f"Ensemble mode: route_ensemble(..., providers=['grok', 'gemini_cli'], arbiter='claude')")
