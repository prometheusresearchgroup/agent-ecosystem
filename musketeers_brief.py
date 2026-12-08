"""
Three Musketeers — Structured Consultation Brief Generator

Generates formatted briefing documents for manual Three Musketeers consultations
(the kind run through conversation, not the route_ensemble() API).

Forces the caller to state constraints, architectural facts, and anti-patterns
BEFORE the question — preventing the context omission failures that caused:
  - Prometheus: static analysis of a dynamic theory (6 wasted batches)
  - Trading Bot: false alarm about shared margin on independent funds

Usage:
    from musketeers_brief import format_brief

    brief = format_brief(
        topic="Trading Bot Fund Architecture",
        question="Should we cap combined leverage across dual funds?",
        constraints=["Each fund has independent margin pools"],
        context_facts=["Scalper: $200, 10x max", "Longterm: $200, 5x max"],
        anti_patterns=["Do not assume shared margin between funds"],
    )
"""

from datetime import datetime, timezone
from typing import Optional


def format_brief(
    topic: str,
    question: str,
    constraints: list[str],
    context_facts: list[str],
    anti_patterns: Optional[list[str]] = None,
    evidence_files: Optional[list[str]] = None,
    participants: Optional[list[str]] = None,
) -> str:
    """Generate a structured Three Musketeers consultation brief.

    Args:
        topic:          Short title for the consultation
        question:       The specific question to be analyzed
        constraints:    Hard constraints that MUST be respected
        context_facts:  Architectural facts about the system
        anti_patterns:  Known pitfalls from past failures
        evidence_files: Paths to reference documents
        participants:   Override default participant list

    Returns:
        Formatted brief string ready for consultation
    """
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    parts = []

    parts.append(f"{'═' * 60}")
    parts.append(f"THREE MUSKETEERS CONSULTATION BRIEF")
    parts.append(f"Generated: {ts}")
    if participants:
        parts.append(f"Participants: {', '.join(participants)}")
    else:
        parts.append("Participants: Claude (Opus 4.6), Gemini (2.5 Flash), Grok (3)")
    parts.append(f"{'═' * 60}")

    parts.append(f"\nTOPIC: {topic}")
    parts.append(f"\nQUESTION: {question}")

    parts.append(f"\nHARD CONSTRAINTS (violations invalidate the analysis):")
    for i, c in enumerate(constraints, 1):
        parts.append(f"  {i}. {c}")

    parts.append(f"\nARCHITECTURAL FACTS (structural realities — do not assume otherwise):")
    for i, f in enumerate(context_facts, 1):
        parts.append(f"  {i}. {f}")

    if anti_patterns:
        parts.append(f"\nKNOWN PITFALLS (these errors have occurred before — avoid them):")
        for i, a in enumerate(anti_patterns, 1):
            parts.append(f"  {i}. {a}")

    if evidence_files:
        parts.append(f"\nEVIDENCE FILES:")
        for ef in evidence_files:
            parts.append(f"  - {ef}")

    parts.append(f"\n{'═' * 60}")
    parts.append("PROTOCOL: 3-round dialogue")
    parts.append("  Round 1: Independent analysis (each AI responds separately)")
    parts.append("  Round 2: Cross-challenge (critique each other's responses)")
    parts.append("  Round 3: Convergence (synthesize into consensus + dissents)")
    parts.append(f"{'═' * 60}")
    parts.append("\nBEGIN INDEPENDENT ANALYSIS")

    return "\n".join(parts)


if __name__ == "__main__":
    # Example: the trading bot incident that would have been caught
    print(format_brief(
        topic="Trading Bot Dual-Fund Risk Assessment",
        question="Should we implement a combined leverage cap across both funds?",
        constraints=[
            "Each fund has an independent capital pool — Fund A's margin is inaccessible to Fund B",
            "Liquidation risk is per-fund, not per-account",
        ],
        context_facts=[
            "Scalper fund: $200 initial, 10x max leverage, momentum trades",
            "Longterm fund: $200 initial, 5x max leverage, funding rate signals",
            "Both trade SOL perpetual futures on Drift Protocol",
            "Cell division (R14) active: fund splits when balance > $500",
        ],
        anti_patterns=[
            "Do not assume shared margin — a 10x scalper + 5x longterm is NOT 15x combined risk",
            "Do not recommend constraints that nerf individual fund performance below tested parameters",
        ],
    ))
