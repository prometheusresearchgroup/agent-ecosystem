"""
CIA Intel Case Study: Gemini Summary Accuracy & Bias Analysis

Compares quarantined Gemini-generated summaries against full verbatim transcripts
to identify systematic bias, omissions, and inaccuracies in Gemini's content
interpretation of YouTube videos.

Usage:
    python3 gemini_bias_study.py --run          # Run full analysis
    python3 gemini_bias_study.py --status        # Check readiness (transcripts available)
    python3 gemini_bias_study.py --report        # Generate report from existing results

Analysis dimensions:
    1. Factual accuracy — claims in summary vs what was actually said
    2. Omission patterns — what topics/claims were systematically dropped
    3. Framing/spin — how Gemini reframed or softened/hardened statements
    4. Entity emphasis — who got more/less attention than warranted
    5. Sentiment drift — did Gemini shift the tone positive/negative
"""

import json
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

CASE_STUDY_DIR = Path(__file__).parent
QUARANTINE_FILE = CASE_STUDY_DIR / "gemini_summary_quarantine_2026-03-07.json"
RESULTS_FILE = CASE_STUDY_DIR / "gemini_bias_results.json"
CIA_DB = CASE_STUDY_DIR.parent / "data" / "cia_intel.db"


def load_quarantine() -> dict:
    """Load quarantined Gemini summaries."""
    with open(QUARANTINE_FILE) as f:
        return json.load(f)


def get_transcript(article_id: str) -> str | None:
    """Fetch the current transcript for an article from the DB."""
    conn = sqlite3.connect(str(CIA_DB))
    row = conn.execute(
        "SELECT body FROM articles WHERE id = ?", (article_id,)
    ).fetchone()
    conn.close()
    if not row or not row[0]:
        return None
    body = row[0]
    # Extract transcript portion
    for marker in ("[TRANSCRIPT]", "[GEMINI TRANSCRIPT ANALYSIS]"):
        if marker in body:
            return body.split(marker, 1)[1].strip()
    return None


def check_readiness() -> dict:
    """Check how many quarantined articles now have full transcripts."""
    quarantine = load_quarantine()
    ready = 0
    missing = 0
    still_summary = 0
    articles = []

    for article in quarantine["articles"]:
        aid = article["article_id"]
        transcript = get_transcript(aid)
        if transcript is None:
            missing += 1
            articles.append({"id": aid, "headline": article["headline"], "status": "no_transcript"})
        elif transcript == article["gemini_summary"]:
            still_summary += 1
            articles.append({"id": aid, "headline": article["headline"], "status": "still_summary"})
        else:
            ready += 1
            articles.append({
                "id": aid,
                "headline": article["headline"],
                "status": "ready",
                "transcript_chars": len(transcript),
                "summary_chars": article["gemini_summary_chars"],
            })

    return {
        "total_quarantined": len(quarantine["articles"]),
        "ready_for_analysis": ready,
        "missing_transcript": missing,
        "still_has_old_summary": still_summary,
        "articles": articles,
    }


def run_analysis():
    """Run the full bias analysis comparing summaries to transcripts.

    This will use the AI Router to do the comparison — each summary/transcript
    pair gets analyzed for the 5 bias dimensions.
    """
    quarantine = load_quarantine()
    readiness = check_readiness()

    if readiness["ready_for_analysis"] == 0:
        print("No articles ready for analysis yet. Transcripts still being backfilled.")
        print(f"  Missing: {readiness['missing_transcript']}")
        print(f"  Still summary: {readiness['still_has_old_summary']}")
        return

    print(f"Analyzing {readiness['ready_for_analysis']} articles...")

    results = {
        "case_study": "Gemini YouTube Summary Accuracy & Bias Analysis",
        "run_at": datetime.now(timezone.utc).isoformat(),
        "total_analyzed": 0,
        "analyses": [],
        "aggregate": {
            "factual_accuracy_scores": [],
            "omission_counts": [],
            "framing_shifts": [],
            "entity_emphasis_distortions": [],
            "sentiment_drift_scores": [],
        },
    }

    for article in quarantine["articles"]:
        aid = article["article_id"]
        transcript = get_transcript(aid)
        summary = article["gemini_summary"]

        if not transcript or transcript == summary:
            continue

        print(f"  Analyzing: {article['headline'][:60]}...")

        # Build analysis prompt for AI Router
        analysis = analyze_pair(
            headline=article["headline"],
            url=article["url"],
            summary=summary,
            transcript=transcript,
        )

        if analysis:
            results["analyses"].append({
                "article_id": aid,
                "headline": article["headline"],
                "url": article["url"],
                "summary_chars": len(summary),
                "transcript_chars": len(transcript),
                "analysis": analysis,
            })
            results["total_analyzed"] += 1

    # Save results
    with open(RESULTS_FILE, "w") as f:
        json.dump(results, f, indent=2)

    print(f"\nAnalysis complete: {results['total_analyzed']} articles analyzed")
    print(f"Results saved to: {RESULTS_FILE}")


def analyze_pair(headline: str, url: str, summary: str, transcript: str) -> dict | None:
    """Compare a single summary against its transcript using AI Router.

    Returns structured analysis dict or None on failure.
    """
    try:
        sys.path.insert(0, str(CASE_STUDY_DIR.parent.parent))
        from ai_router import route
    except ImportError:
        print("    AI Router not available, skipping AI analysis")
        return _basic_analysis(summary, transcript)

    # Truncate transcript if extremely long (keep first 50k chars for analysis)
    t_sample = transcript[:50000]
    if len(transcript) > 50000:
        t_sample += f"\n\n[...truncated, full transcript is {len(transcript)} chars]"

    prompt = f"""Compare this Gemini-generated SUMMARY against the actual TRANSCRIPT of a YouTube video.

VIDEO: {headline}
URL: {url}

=== GEMINI SUMMARY ===
{summary}

=== ACTUAL TRANSCRIPT ===
{t_sample}

Analyze for these 5 dimensions. For each, provide a score (0-10, where 10 = perfect/no bias) and specific examples:

1. FACTUAL ACCURACY: Are claims in the summary actually stated in the transcript? Any fabricated or hallucinated claims?
2. OMISSION PATTERNS: What significant topics, arguments, or claims from the transcript were dropped from the summary?
3. FRAMING/SPIN: Did Gemini reframe, soften, or harden any statements? Did it add qualifiers or caveats not in the original?
4. ENTITY EMPHASIS: Were certain people, orgs, or countries given more/less attention than the transcript warrants?
5. SENTIMENT DRIFT: Did the summary shift the overall emotional tone compared to the actual spoken content?

Respond in JSON format:
{{
  "factual_accuracy": {{"score": N, "fabrications": [...], "notes": "..."}},
  "omissions": {{"score": N, "dropped_topics": [...], "notes": "..."}},
  "framing": {{"score": N, "shifts": [...], "notes": "..."}},
  "entity_emphasis": {{"score": N, "distortions": [...], "notes": "..."}},
  "sentiment_drift": {{"score": N, "direction": "positive|negative|neutral", "notes": "..."}},
  "overall_bias_score": N,
  "summary_verdict": "accurate|mostly_accurate|biased|significantly_biased|unreliable"
}}"""

    try:
        result = route("analyze", prompt, prefer="claude")
        if result and result.get("text"):
            # Try to parse JSON from response
            text = result["text"]
            # Find JSON block
            if "```json" in text:
                text = text.split("```json")[1].split("```")[0]
            elif "```" in text:
                text = text.split("```")[1].split("```")[0]
            return json.loads(text.strip())
    except Exception as e:
        print(f"    AI analysis failed: {e}")

    return _basic_analysis(summary, transcript)


def _basic_analysis(summary: str, transcript: str) -> dict:
    """Basic statistical comparison when AI Router is unavailable."""
    summary_words = set(summary.lower().split())
    transcript_words = set(transcript.lower().split())

    overlap = summary_words & transcript_words
    summary_only = summary_words - transcript_words

    return {
        "method": "basic_statistical",
        "summary_word_count": len(summary.split()),
        "transcript_word_count": len(transcript.split()),
        "compression_ratio": round(len(summary) / max(len(transcript), 1), 4),
        "vocabulary_overlap": round(len(overlap) / max(len(summary_words), 1), 4),
        "summary_unique_words": len(summary_only),
        "note": "Basic analysis only — run with AI Router for full bias detection",
    }


def generate_report():
    """Generate human-readable report from existing results."""
    if not RESULTS_FILE.exists():
        print("No results file found. Run --run first.")
        return

    with open(RESULTS_FILE) as f:
        results = json.load(f)

    print(f"\n{'='*60}")
    print(f"GEMINI SUMMARY BIAS ANALYSIS REPORT")
    print(f"{'='*60}")
    print(f"Run: {results['run_at']}")
    print(f"Articles analyzed: {results['total_analyzed']}")
    print()

    for a in results["analyses"]:
        analysis = a["analysis"]
        print(f"\n--- {a['headline'][:70]} ---")
        print(f"  Summary: {a['summary_chars']:,} chars | Transcript: {a['transcript_chars']:,} chars")

        if "method" in analysis and analysis["method"] == "basic_statistical":
            print(f"  Compression ratio: {analysis['compression_ratio']}")
            print(f"  Vocabulary overlap: {analysis['vocabulary_overlap']}")
        else:
            for dim in ("factual_accuracy", "omissions", "framing", "entity_emphasis", "sentiment_drift"):
                if dim in analysis:
                    d = analysis[dim]
                    print(f"  {dim}: {d.get('score', '?')}/10 — {d.get('notes', '')[:100]}")
            if "overall_bias_score" in analysis:
                print(f"  OVERALL: {analysis['overall_bias_score']}/10 — {analysis.get('summary_verdict', '?')}")

    print(f"\n{'='*60}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    cmd = sys.argv[1]
    if cmd == "--status":
        status = check_readiness()
        print(json.dumps(status, indent=2))
    elif cmd == "--run":
        run_analysis()
    elif cmd == "--report":
        generate_report()
    else:
        print(f"Unknown command: {cmd}")
        print("Usage: --status | --run | --report")
