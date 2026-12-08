"""
context_strategy.py — Determine ingestion strategy based on manuscript token count.
"""


def count_tokens(text: str) -> int:
    """Estimate token count. Uses tiktoken if available, falls back to word-count heuristic."""
    try:
        import tiktoken
        enc = tiktoken.get_encoding("cl100k_base")
        return len(enc.encode(text))
    except Exception:
        # Fallback: ~0.75 words per token
        return int(len(text.split()) / 0.75)


def determine_strategy(token_count: int) -> str:
    """
    Returns ingestion strategy name:
    - 'single_pass': < 150K tokens
    - 'tight_single_pass': 150K-200K tokens (open_road_redemption falls here at ~172K)
    - 'parallel_chapter': > 200K tokens
    """
    if token_count < 150_000:
        return "single_pass"
    elif token_count <= 200_000:
        return "tight_single_pass"
    else:
        return "parallel_chapter"


def get_strategy_description(strategy: str) -> str:
    descriptions = {
        "single_pass": "Full manuscript in one context; extract all analysis in one call.",
        "tight_single_pass": (
            "Full manuscript loaded; aggressive structured extraction prompt. "
            "Best for 150K-200K tokens."
        ),
        "parallel_chapter": (
            "Split at chapter boundaries; one agent per chapter group; "
            "synthesis agent combines results."
        ),
    }
    return descriptions.get(strategy, "Unknown strategy")
