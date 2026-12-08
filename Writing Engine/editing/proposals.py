"""
proposals.py — Edit proposal generation, voice scoring, approval/rejection, and application.
"""
import json
from datetime import datetime
from pathlib import Path
from typing import Optional

import re

import httpx

from db.session import get_conn, get_project_conn


def build_project_memory(project_id: int, db_path) -> str:
    """Stub: build project memory context string from the project database.

    TODO: implement full memory aggregation from sections, outlines, and references.
    """
    conn = get_conn(db_path)
    rows = conn.execute(
        "SELECT heading, content FROM sections ORDER BY order_index"
    ).fetchall()
    conn.close()
    if not rows:
        return ""
    parts = []
    for r in rows:
        heading = r["heading"] if isinstance(r, dict) else r[0]
        content = (r["content"] if isinstance(r, dict) else r[1]) or ""
        if content.strip():
            parts.append(f"## {heading}\n{content[:500]}")
    return "\n\n".join(parts)


def get_voice_samples(project_id: int, db_path) -> list[dict]:
    """Stub: retrieve voice samples stored for a project.

    TODO: implement full voice sample retrieval with profile JSON parsing.
    """
    conn = get_conn(db_path)
    rows = conn.execute(
        "SELECT id, label, sample_text FROM voice_samples ORDER BY id"
    ).fetchall()
    conn.close()
    return [
        {"id": r["id"] if isinstance(r, dict) else r[0],
         "label": r["label"] if isinstance(r, dict) else r[1],
         "sample_text": r["sample_text"] if isinstance(r, dict) else r[2]}
        for r in rows
    ]


def _resolve_anchors_to_text(first_sentence: str, last_sentence: str, manuscript_text: str) -> str:
    """Given anchor sentences, extract the full passage from the manuscript.
    Returns the verbatim text between first_sentence and last_sentence (inclusive)."""
    from core.documents import _normalize

    # Normalize for matching
    norm_ms = _normalize(manuscript_text)
    norm_first = _normalize(first_sentence)
    norm_last = _normalize(last_sentence)

    # Find start position
    start_pos = norm_ms.find(norm_first)
    if start_pos == -1:
        # Try fuzzy: find best substring match for first 60 chars
        import difflib
        target = norm_first[:60]
        best_ratio, best_pos = 0, -1
        for i in range(0, len(norm_ms) - len(target), 20):
            chunk = norm_ms[i:i + len(target) + 20]
            r = difflib.SequenceMatcher(None, target, chunk).ratio()
            if r > best_ratio:
                best_ratio, best_pos = r, i
        if best_ratio >= 0.75:
            start_pos = best_pos
        else:
            return ""

    # Find end position (search after start)
    search_from = start_pos + len(norm_first)
    end_pos = norm_ms.find(norm_last, search_from)
    if end_pos == -1:
        # Try fuzzy for last sentence
        import difflib
        target = norm_last[:60]
        best_ratio, best_pos = 0, -1
        for i in range(search_from, min(search_from + 10000, len(norm_ms) - len(target)), 20):
            chunk = norm_ms[i:i + len(target) + 20]
            r = difflib.SequenceMatcher(None, target, chunk).ratio()
            if r > best_ratio:
                best_ratio, best_pos = r, i
        if best_ratio >= 0.75:
            end_pos = best_pos
        else:
            return ""

    # Extract from original (non-normalized) manuscript
    # Map normalized positions back to original text positions
    # Simple approach: find the anchor text in the original
    orig_start = manuscript_text.lower().find(first_sentence[:30].lower())
    if orig_start == -1:
        orig_start = max(0, start_pos)
    orig_end_search = manuscript_text.lower().find(last_sentence[-30:].lower(), orig_start)
    if orig_end_search == -1:
        orig_end = min(len(manuscript_text), end_pos + len(norm_last))
    else:
        orig_end = orig_end_search + len(last_sentence[-30:])

    # Extend to paragraph boundaries
    while orig_start > 0 and manuscript_text[orig_start - 1] != '\n':
        orig_start -= 1
    while orig_end < len(manuscript_text) and manuscript_text[orig_end] != '\n':
        orig_end += 1

    return manuscript_text[orig_start:orig_end].strip()


def _parse_json_response(raw: str) -> list:
    """Robustly extract a JSON array from a Claude response.
    Handles markdown fences, leading prose, and common escape issues."""
    text = raw.strip()

    # Strip markdown code fences
    if "```" in text:
        parts = text.split("```")
        # Take the part after the first fence
        text = parts[1] if len(parts) > 1 else text
        if text.startswith("json"):
            text = text[4:]
        text = text.strip()

    # Find the outermost JSON array using bracket matching
    start = text.find("[")
    if start == -1:
        raise ValueError("No JSON array found in response")

    depth = 0
    end = -1
    in_string = False
    escape_next = False
    for i, ch in enumerate(text[start:], start):
        if escape_next:
            escape_next = False
            continue
        if ch == "\\" and in_string:
            escape_next = True
            continue
        if ch == '"' and not escape_next:
            in_string = not in_string
            continue
        if not in_string:
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break

    if end == -1:
        raise ValueError("Unterminated JSON array in response")

    json_str = text[start:end]

    try:
        return json.loads(json_str)
    except json.JSONDecodeError:
        # Replace curly/smart quotes
        json_str = json_str.replace("\u201c", '\\"').replace("\u201d", '\\"')
        json_str = json_str.replace("\u2018", "'").replace("\u2019", "'")
        json_str = json_str.replace("\u2014", "--").replace("\u2013", "-")
        json_str = json_str.replace("\u2026", "...")
        try:
            return json.loads(json_str)
        except json.JSONDecodeError:
            # Nuclear option: use regex to extract individual JSON objects
            # This handles cases where verbatim text contains unescaped quotes
            objects = []
            pattern = re.compile(
                r'\{\s*"original_text"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*'
                r'"proposed_text"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,\s*'
                r'"rationale"\s*:\s*"((?:[^"\\]|\\.)*)"\s*\}',
                re.DOTALL,
            )
            for m in pattern.finditer(json_str):
                objects.append({
                    "original_text": m.group(1).replace('\\"', '"').replace('\\n', '\n'),
                    "proposed_text": m.group(2).replace('\\"', '"').replace('\\n', '\n'),
                    "rationale": m.group(3).replace('\\"', '"').replace('\\n', '\n'),
                })
            if objects:
                return objects
            raise ValueError(f"Could not parse JSON response. First 500 chars: {json_str[:500]}")
from core.voice import score_against_profile, get_voice_warning
from core.documents import apply_text_replacement, get_copy_path


CUT_PROMPT = """You are a developmental editor with one specific job: identify passages that \
weaken or dilute the manuscript's central thesis.

THESIS: The narrator is a self-deceiver who has been avoiding the truth of his relationship with \
his father for twenty-seven years. The motorcycle in the garage is the physical emblem of \
everything unresolved. The book's contract with the reader is: the narrator will learn to \
tell the truth — to himself first, then to us — and through that truth-telling reach some \
form of forgiveness. Every page should either deepen the reader's understanding of what the \
narrator is hiding, show a moment of honest reckoning, or dramatise the cost of continued \
avoidance.

A passage WEAKENS the thesis when it:
- Is pure entertainment or anecdote with no connection to self-deception or wound
- Performs a persona (witty, charming, capable) without any self-correction or reckoning
- Digresses into factual exposition that serves no emotional or thematic purpose
- Creates reader fatigue that dilutes the impact of genuine thesis moments

MANUSCRIPT TEXT:
---
{manuscript}
---

THESIS ANALYSIS (already computed — use as context):
{thesis_analysis}

PASSAGES ALREADY PROPOSED FOR CUTTING (do not re-target these — find different passages):
{already_proposed}

AUTHOR'S VOICE SAMPLES — match this exact rhythm and diction when writing any bridge sentence:
{voice_samples}

Identify exactly {count} passages that most significantly weaken the thesis. \
Do NOT target any passage already listed above. Prioritize the weakest remaining passages.

IMPORTANT: Because long passages are hard to copy exactly, identify each passage by its \
FIRST SENTENCE and LAST SENTENCE rather than copying the whole block. The system will \
locate the full block automatically using these anchors.

For each passage return a JSON object:
{{
  "first_sentence": "<copy the EXACT first sentence of the passage to cut — character for character from the manuscript>",
  "last_sentence": "<copy the EXACT last sentence of the passage to cut — character for character from the manuscript>",
  "proposed_text": "<if the cut creates a narrative gap, write a 1-2 sentence bridge in EXACTLY the author's voice — match the rhythm and diction of the VOICE SAMPLES above. Otherwise empty string ''.>",
  "rationale": "<1-2 sentences: why this passage weakens the thesis and why it is a cut candidate>"
}}

Return ONLY a valid JSON array of {count} objects."""


THESIS_STRENGTH_PROMPT = """You are a developmental editor. Map how each identifiable story, \
scene, or section in this manuscript relates to the central thesis.

THESIS: The narrator is a self-deceiver who has been avoiding the truth of his relationship with \
his father for twenty-seven years. The motorcycle in the garage is the physical emblem of \
everything unresolved. The book's contract with the reader is: the narrator will learn to \
tell the truth — to himself first, then to us — and through that truth-telling reach some \
form of forgiveness.

MANUSCRIPT:
---
{manuscript}
---

THESIS ANALYSIS CONTEXT:
{thesis_analysis}

For each identifiable story, scene, or section (use chapter titles, section breaks, or a \
brief identifying phrase) evaluate its thesis contribution:
- STRENGTHENS: Directly advances the thesis — shows self-deception, honest reckoning, or cost \
of avoidance
- NEUTRAL: Neither helps nor hurts — could be cut or kept without affecting thesis logic
- WEAKENS: Digresses from or dilutes the thesis — thematic dead weight

Return a JSON array:
[
  {{
    "section": "<chapter/section title or identifying phrase>",
    "verdict": "STRENGTHENS",
    "key_passage": "<5-15 word verbatim quote that best identifies this section>",
    "rationale": "<1-2 sentences explaining the verdict>",
    "cut_priority": <integer 1-5 where 5=must cut, 1=definitely keep>
  }}
]

Order by cut_priority descending (highest cut priority first). \
Return ONLY a valid JSON array."""


SCRAPE_REFERENCES_PROMPT = """A passage was cut from this manuscript. Find any references in \
the remaining manuscript that now dangle — references that assume the reader has read the \
cut passage.

CUT PASSAGE:
---
{cut_text}
---

CURRENT MANUSCRIPT (after the cut was applied):
---
{manuscript}
---

Find every place in the current manuscript where:
- A person, place, object, or event from the cut passage is mentioned or assumed known
- A callback or "as I mentioned" type reference points to content in the cut passage
- An emotional beat or relationship introduced in the cut passage is taken for granted

For each dangling reference return:
{{
  "original_text": "<verbatim passage in the current manuscript containing the dangling \
reference, 10-80 words>",
  "proposed_text": "<rewritten version that either removes the reference or provides the \
missing context inline, in the author's voice>",
  "rationale": "<what was cut, why this reference now dangles, how the rewrite fixes it>"
}}

Return ONLY a valid JSON array. If no dangling references exist, return []."""


THESIS_PROMPT = """You are a developmental editor with one specific job: evaluate whether each passage \
advances the manuscript's central thesis.

THESIS: The narrator is a self-deceiver who has been avoiding the truth of his relationship with \
his father for twenty-seven years. The motorcycle in the garage is the physical emblem of \
everything unresolved. The book's contract with the reader is: the narrator will learn to \
tell the truth — to himself first, then to us — and through that truth-telling reach some \
form of forgiveness. Every page should either deepen the reader's understanding of what the \
narrator is hiding, show a moment of honest reckoning, or dramatise the cost of continued \
avoidance.

CRITICAL EDITORIAL NOTE: Timeline jumps, non-linear structure, and essayistic digressions are \
NOT problems in themselves. The only question is: does this passage, wherever it sits in the \
timeline, move the thesis forward? Does it deepen the reader's understanding of the \
narrator's self-deception, his wound, or his slow movement toward truth? If yes — it earns \
its place regardless of where it sits chronologically. If no — it is thematic dead weight \
regardless of how entertaining it is.

The self-correction device ("I just lied to you") is the thesis engine. Where the narrator \
catches himself performing rather than being honest, that is the thesis made visible. Flag \
passages where this honesty is absent and the narrator is performing instead of reckoning.

MANUSCRIPT TEXT:
---
{manuscript}
---

THESIS ANALYSIS (already computed — use as context):
{thesis_analysis}

Generate exactly {count} specific proposals. Each should identify a passage where the thesis \
thread is weak or absent, and propose a concrete rewrite that makes the thesis connection \
explicit — using the author's own voice and the self-correction device where appropriate.

For each proposal return a JSON object:
{{
  "original_text": "<COPY-PASTE the exact text from the manuscript above. Do NOT paraphrase, summarize, or reword. Include the complete scene or passage — all paragraphs from setup through payoff. 50-500 words. The text must match the manuscript CHARACTER FOR CHARACTER including punctuation and line breaks.>",
  "proposed_text": "<rewritten version that strengthens the thesis thread, preserving the author's voice>",
  "rationale": "<1-2 sentences: what thesis work the original fails to do and how the rewrite fixes it>"
}}

CRITICAL: The original_text field must be an EXACT COPY of text from the manuscript above. \
Do not change a single word, comma, or quotation mark. If you cannot copy it exactly, use a \
shorter passage that you CAN copy exactly. The system will reject any original_text that does \
not match the manuscript verbatim.

Return ONLY a valid JSON array of {count} objects."""


async def generate_proposals(
    project_id: int,
    db_path: Path,
    project_dir: Path,
    chapter_id: Optional[int],
    proposal_type: str,
    count: int,
    api_key: str,
    model: str = "claude-sonnet-4-6",
) -> list:
    """Generate edit proposals via Claude API, score each for voice preservation, store in DB."""
    from documents import read_docx_text

    conn = get_conn(db_path)

    # Get voice profile for scoring
    vp_row = conn.execute(
        "SELECT * FROM voice_profile WHERE project_id=?", (project_id,)
    ).fetchone()
    if not vp_row:
        conn.close()
        raise ValueError("No voice profile found. Run ingestion first.")

    voice_profile = dict(vp_row)

    # Pull thesis analysis sections for context
    thesis_rows = conn.execute(
        """SELECT section_name, content FROM analysis_sections
           WHERE project_id=? AND section_name IN
           ('thesis_central_argument','thesis_support_map','priority_edit_list')""",
        (project_id,),
    ).fetchall()
    thesis_analysis = "\n\n".join(
        f"[{r['section_name'].upper()}]\n{r['content']}" for r in thesis_rows
    )

    # Get chapter context if specified
    chapter_context = ""
    if chapter_id:
        ch = conn.execute("SELECT * FROM chapters WHERE id=?", (chapter_id,)).fetchone()
        if ch:
            chapter_context = (
                f"\nFocus on Chapter {ch['number']}: {ch['title'] or '(untitled)'}\n"
                f"Summary: {ch['summary'] or '(no summary)'}"
            )

    # Get the source path to read the manuscript
    project_row = conn.execute(
        "SELECT source_path, slug FROM projects WHERE id=?", (project_id,)
    ).fetchone()

    # For CUT proposals: pull pending + recently rejected proposals so Claude doesn't re-target them
    pending_cuts = []
    if proposal_type == "CUT":
        skip_rows = conn.execute(
            """SELECT original_text FROM edit_proposals
               WHERE project_id=? AND proposal_type='CUT'
               AND status IN ('PENDING', 'REJECTED', 'APPROVED', 'AUTO_APPLIED')""",
            (project_id,),
        ).fetchall()
        pending_cuts = [r["original_text"][:120] for r in skip_rows]

    conn.close()

    # Load manuscript text from human_approved copy
    manuscript_text = ""
    if project_row:
        slug = project_row["slug"]
        ha_path = project_dir / "human_approved" / Path(project_row["source_path"]).name
        if ha_path.exists():
            try:
                full_text = read_docx_text(ha_path)
                # For thesis proposals use full text (fits in 200K context);
                # for others use a representative excerpt to keep prompt size reasonable
                if proposal_type in ("THESIS", "CUT"):
                    manuscript_text = full_text[:170_000]
                else:
                    manuscript_text = full_text[:60_000]
            except Exception:
                manuscript_text = "(manuscript text unavailable)"

    # Build the appropriate prompt
    if proposal_type == "THESIS":
        prompt = THESIS_PROMPT.format(
            manuscript=manuscript_text,
            thesis_analysis=thesis_analysis,
            count=count,
        )
        if chapter_context:
            prompt = chapter_context + "\n\n" + prompt
    elif proposal_type == "CUT":
        if pending_cuts:
            already_proposed = "\n".join(f"- \"{t}...\"" for t in pending_cuts)
        else:
            already_proposed = "(none yet)"
        voice_samples = get_voice_samples(project_id, db_path)
        prompt = CUT_PROMPT.format(
            manuscript=manuscript_text,
            thesis_analysis=thesis_analysis,
            count=count,
            already_proposed=already_proposed,
            voice_samples=voice_samples,
        )
        if chapter_context:
            prompt = chapter_context + "\n\n" + prompt
    elif proposal_type == "SCENE":
        prompt = f"""You are a developmental editor. Generate exactly {count} SCENE-level edit proposals.
These operate on complete scenes (multiple paragraphs, 200-800 words).
{chapter_context}

MANUSCRIPT EXCERPT:
---
{manuscript_text[:60_000]}
---

THESIS ANALYSIS:
{thesis_analysis}

For each proposal, return a JSON object:
{{
  "original_text": "<Complete scene verbatim from the manuscript. Include ALL paragraphs from scene setup through payoff. 200-800 words.>",
  "proposed_text": "<rewritten scene that strengthens thesis alignment while preserving the author's voice>",
  "rationale": "<1-2 sentences: how this scene edit improves thesis cohesion>"
}}

Voice preservation is critical — maintain the author's distinctive style.
CRITICAL: The original_text field must be an EXACT COPY of text from the manuscript above. \
Do not change a single word, comma, or quotation mark. Copy-paste directly. The system will \
reject any original_text that does not match the manuscript verbatim.
Return ONLY a valid JSON array of {count} objects."""
    else:
        # GRAMMAR, SPELLING, WORD_CHOICE use sentence-level; PARAGRAPH/SENTENCE use broader ranges
        if proposal_type in ("PARAGRAPH", "SENTENCE"):
            text_range = "30-200 words"
        else:
            text_range = "10-60 words"
        prompt = f"""You are a professional book editor. Generate exactly {count} specific edit proposals.
Edit type: {proposal_type.replace('_', ' ').title()}
{chapter_context}

MANUSCRIPT EXCERPT:
---
{manuscript_text[:40_000]}
---

For each proposal, return a JSON object:
{{
  "original_text": "<exact verbatim passage from the manuscript above, {text_range}>",
  "proposed_text": "<your improved version>",
  "rationale": "<brief explanation, 1-2 sentences>"
}}

Voice preservation is critical — maintain the author's distinctive style.
CRITICAL: The original_text field must be an EXACT COPY of text from the manuscript above. \
Do not change a single word, comma, or quotation mark. Copy-paste directly. The system will \
reject any original_text that does not match the manuscript verbatim.
Return ONLY a valid JSON array of {count} objects."""

    # Prepend project memory so Claude has full editorial context
    project_memory = build_project_memory(project_id, db_path)

    # Inject FAISS-sourced editorial patterns (fire-and-forget on failure)
    try:
        from memory_bridge import build_faiss_context
        faiss_context = build_faiss_context(proposal_type, manuscript_text[:200])
        if faiss_context:
            project_memory += faiss_context
    except Exception:
        pass

    prompt = project_memory + prompt

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": prompt}],
    }

    raw_proposals = []
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers=headers,
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        raw = data["content"][0]["text"].strip()
        raw_proposals = _parse_json_response(raw)

    # Get thesis for composite scoring
    conn2 = get_conn(db_path)
    thesis_row = conn2.execute(
        "SELECT content FROM analysis_sections WHERE project_id=? AND section_name='thesis_central_argument'",
        (project_id,),
    ).fetchone()
    thesis_text = thesis_row["content"][:600] if thesis_row else ""
    conn2.close()

    # Score each proposal and store in DB
    conn = get_conn(db_path)
    now = datetime.utcnow().isoformat()
    stored = []

    for p in raw_proposals:
        original = p.get("original_text", "")
        proposed = p.get("proposed_text", "")
        rationale = p.get("rationale", "")

        # CUT proposals use anchor-based format: resolve first/last_sentence to full text
        if proposal_type == "CUT" and not original and p.get("first_sentence"):
            original = _resolve_anchors_to_text(
                p["first_sentence"], p.get("last_sentence", ""), manuscript_text
            )
            if not original:
                continue  # Skip if we couldn't resolve the anchors

        vs = score_against_profile(proposed, voice_profile) if proposed else 100
        warning = get_voice_warning(vs)

        # Composite scoring (V2)
        composite_score = None
        tier = None
        try:
            from composite_scorer import score_edit
            comp_result = score_edit(original, proposed, thesis_text, voice_profile)
            composite_score = comp_result["composite_score"]
            tier = comp_result["tier"]
        except Exception:
            pass

        cursor = conn.execute(
            """INSERT INTO edit_proposals
               (project_id, chapter_id, proposal_type, original_text, proposed_text,
                rationale, voice_preservation_score, composite_score, tier, status)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (project_id, chapter_id, proposal_type, original, proposed, rationale,
             vs, composite_score, tier, "PENDING"),
        )
        proposal_id = cursor.lastrowid
        stored.append({
            "id": proposal_id,
            "proposal_type": proposal_type,
            "original_text": original,
            "proposed_text": proposed,
            "rationale": rationale,
            "voice_preservation_score": vs,
            "voice_warning": warning,
            "composite_score": composite_score,
            "tier": tier,
            "status": "PENDING",
        })

    conn.commit()
    conn.close()
    return stored


async def propose_from_strength_map(
    project_id: int,
    db_path: Path,
    project_dir: Path,
    source_filename: str,
    api_key: str,
    min_priority: int = 4,
    verdicts: list = None,
    model: str = "claude-sonnet-4-6",
) -> list:
    """Generate targeted CUT proposals directly from the thesis strength map.
    Reads WEAKENS (and optionally NEUTRAL) sections from the DB, passes their
    identifying passages to Claude, and returns one focused proposal per section.
    Eliminates the iteration problem of open-ended CUT generation."""
    from documents import read_docx_text

    if verdicts is None:
        verdicts = ["WEAKENS"]

    conn = get_conn(db_path)
    strength_row = conn.execute(
        "SELECT content FROM analysis_sections WHERE project_id=? AND section_name='thesis_strength_map'",
        (project_id,),
    ).fetchone()
    if not strength_row:
        conn.close()
        raise ValueError("No thesis strength map found. Run POST /analysis/thesis_strength first.")

    sections = json.loads(strength_row["content"])
    targets = [
        s for s in sections
        if s.get("verdict") in verdicts and s.get("cut_priority", 0) >= min_priority
    ]

    if not targets:
        conn.close()
        return []

    # Pull already-proposed originals to skip
    skip_rows = conn.execute(
        """SELECT original_text FROM edit_proposals
           WHERE project_id=? AND proposal_type='CUT'
           AND status IN ('PENDING','APPROVED','AUTO_APPLIED','REJECTED')""",
        (project_id,),
    ).fetchall()
    already_proposed = [r["original_text"][:80] for r in skip_rows]

    thesis_rows = conn.execute(
        """SELECT section_name, content FROM analysis_sections
           WHERE project_id=? AND section_name IN
           ('thesis_central_argument','thesis_support_map','priority_edit_list')""",
        (project_id,),
    ).fetchall()
    thesis_analysis = "\n\n".join(
        f"[{r['section_name'].upper()}]\n{r['content']}" for r in thesis_rows
    )

    vp_row = conn.execute(
        "SELECT * FROM voice_profile WHERE project_id=?", (project_id,)
    ).fetchone()
    voice_profile = dict(vp_row) if vp_row else {}
    conn.close()

    ha_path = project_dir / "human_approved" / source_filename
    try:
        manuscript_text = read_docx_text(ha_path)[:170_000]
    except Exception:
        manuscript_text = "(manuscript text unavailable)"

    # Build a targeted list of sections for the prompt
    target_list = "\n".join(
        f'{i+1}. Section: "{t["section"]}" | key passage: "{t["key_passage"]}" | '
        f'verdict: {t["verdict"]} | priority: {t["cut_priority"]}'
        for i, t in enumerate(targets)
    )
    skip_list = "\n".join(f'- "{s}..."' for s in already_proposed) if already_proposed else "(none)"
    voice_samples = get_voice_samples(project_id, db_path)

    prompt = f"""You are a developmental editor. The thesis strength map has identified the following \
sections as weakening or diluting the central thesis. For each section listed, find the exact \
verbatim passage in the manuscript and propose a precise cut.

THESIS:
{thesis_analysis[:1500]}

AUTHOR'S VOICE SAMPLES — match this exact rhythm and diction when writing any bridge sentence:
{voice_samples}

TARGET SECTIONS (these weaken the thesis — find and propose cuts for each):
{target_list}

ALREADY PROPOSED (do not re-target these):
{skip_list}

MANUSCRIPT:
---
{manuscript_text}
---

For each target section, return one JSON object:
{{
  "section": "<section identifier from the list above>",
  "original_text": "<COMPLETE scene block verbatim from the manuscript. Begin at the first sentence of scene setup, end at the last sentence of scene payoff. Include ALL paragraphs of the scene — do NOT extract a partial excerpt from the interior. 50-500 words.>",
  "proposed_text": "<if the cut creates a narrative gap, write a 1-2 sentence bridge in EXACTLY the author's voice — match the rhythm and diction of the VOICE SAMPLES above. Otherwise empty string ''.>",
  "rationale": "<1-2 sentences: why this passage weakens the thesis>"
}}

Return ONLY a valid JSON array with one object per target section. \
Every original_text must be verbatim from the manuscript."""

    project_memory = build_project_memory(project_id, db_path)
    prompt = project_memory + prompt

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 6000,
        "messages": [{"role": "user", "content": prompt}],
    }

    async with httpx.AsyncClient(timeout=180.0) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers=headers,
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        raw = data["content"][0]["text"].strip()
        raw_proposals = _parse_json_response(raw)

    now = datetime.utcnow().isoformat()
    stored = []
    conn = get_conn(db_path)
    for p in raw_proposals:
        original = p.get("original_text", "")
        proposed = p.get("proposed_text", "")
        rationale = p.get("rationale", "")
        vs = score_against_profile(proposed, voice_profile) if proposed and voice_profile else 100
        warning = get_voice_warning(vs)
        cursor = conn.execute(
            """INSERT INTO edit_proposals
               (project_id, chapter_id, proposal_type, original_text, proposed_text,
                rationale, voice_preservation_score, status)
               VALUES (?,?,?,?,?,?,?,?)""",
            (project_id, None, "CUT", original, proposed, rationale, vs, "PENDING"),
        )
        stored.append({
            "id": cursor.lastrowid,
            "section": p.get("section", ""),
            "proposal_type": "CUT",
            "original_text": original,
            "proposed_text": proposed,
            "rationale": rationale,
            "voice_preservation_score": vs,
            "voice_warning": warning,
            "status": "PENDING",
        })
    conn.commit()
    conn.close()
    return stored


async def batch_scrape_continuity(
    project_id: int,
    db_path: Path,
    project_dir: Path,
    source_filename: str,
    api_key: str,
    since_proposal_id: int = 0,
    model: str = "claude-sonnet-4-6",
) -> list:
    """One consolidated reference scrape for all approved CUT proposals since a given ID.
    Combines all cut passages into a single Claude call — no overlap, no duplicates."""
    from documents import read_docx_text

    conn = get_conn(db_path)
    cut_rows = conn.execute(
        """SELECT id, original_text FROM edit_proposals
           WHERE project_id=? AND proposal_type='CUT' AND status='APPROVED'
           AND id > ? ORDER BY id""",
        (project_id, since_proposal_id),
    ).fetchall()

    if not cut_rows:
        conn.close()
        return []

    vp_row = conn.execute(
        "SELECT * FROM voice_profile WHERE project_id=?", (project_id,)
    ).fetchone()
    voice_profile = dict(vp_row) if vp_row else {}
    conn.close()

    ha_path = project_dir / "human_approved" / source_filename
    try:
        manuscript_text = read_docx_text(ha_path)[:80_000]
    except Exception:
        return []

    # Build combined cut summary
    cut_summary = "\n\n".join(
        f"CUT {i+1} (proposal {r['id']}):\n{r['original_text'][:300]}"
        for i, r in enumerate(cut_rows)
    )

    project_memory = build_project_memory(project_id, db_path)
    prompt = project_memory + f"""The following passages were cut from this manuscript. \
Find every reference in the current manuscript that now dangles — assumes the reader \
has seen the cut content.

CUT PASSAGES:
---
{cut_summary}
---

CURRENT MANUSCRIPT (after all cuts applied):
---
{manuscript_text}
---

For each dangling reference found, return:
{{
  "original_text": "<verbatim passage in current manuscript containing the dangling reference, 10-80 words>",
  "proposed_text": "<rewritten version that removes the reference or provides missing context inline, in the author's voice>",
  "rationale": "<which cut created this dangle and how the rewrite resolves it>"
}}

Deduplicate: if multiple cuts produce the same dangling reference, return it only once.
Return ONLY a valid JSON array. If no dangling references exist, return []."""

    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": prompt}],
    }

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers=headers,
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        raw = data["content"][0]["text"].strip()
        raw_proposals = _parse_json_response(raw)

    if not raw_proposals:
        return []

    now = datetime.utcnow().isoformat()
    stored = []
    conn = get_conn(db_path)
    for p in raw_proposals:
        original = p.get("original_text", "")
        proposed = p.get("proposed_text", "")
        rationale = p.get("rationale", "")
        vs = score_against_profile(proposed, voice_profile) if proposed and voice_profile else 100
        warning = get_voice_warning(vs)
        cursor = conn.execute(
            """INSERT INTO edit_proposals
               (project_id, chapter_id, proposal_type, original_text, proposed_text,
                rationale, voice_preservation_score, status)
               VALUES (?,?,?,?,?,?,?,?)""",
            (project_id, None, "CONTINUITY", original, proposed, rationale, vs, "PENDING"),
        )
        stored.append({
            "id": cursor.lastrowid,
            "proposal_type": "CONTINUITY",
            "original_text": original,
            "proposed_text": proposed,
            "rationale": rationale,
            "voice_preservation_score": vs,
            "voice_warning": warning,
            "status": "PENDING",
        })
    conn.commit()
    conn.close()
    return stored


def list_proposals(
    project_id: int,
    db_path: Path,
    status: Optional[str] = None,
    proposal_type: Optional[str] = None,
    chapter_id: Optional[int] = None,
) -> list:
    conn = get_conn(db_path)
    query = "SELECT * FROM edit_proposals WHERE project_id=?"
    params = [project_id]
    if status:
        query += " AND status=?"
        params.append(status.upper())
    if proposal_type:
        query += " AND proposal_type=?"
        params.append(proposal_type.upper())
    if chapter_id:
        query += " AND chapter_id=?"
        params.append(chapter_id)
    query += " ORDER BY id"
    rows = conn.execute(query, params).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_proposal(proposal_id: int, db_path: Path) -> Optional[dict]:
    conn = get_conn(db_path)
    row = conn.execute("SELECT * FROM edit_proposals WHERE id=?", (proposal_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def approve_proposal(
    proposal_id: int,
    project_id: int,
    db_path: Path,
    project_dir: Path,
    source_filename: str,
    approved_by: str = "jonathan",
) -> dict:
    """Apply proposal to human_approved copy only. Original is never touched.
    For CUT proposals, returns APPROVED_PENDING_SCRAPE instead of immediately applying scrape."""
    conn = get_conn(db_path)
    row = conn.execute(
        "SELECT * FROM edit_proposals WHERE id=? AND project_id=?",
        (proposal_id, project_id),
    ).fetchone()
    if not row:
        conn.close()
        raise ValueError("Proposal not found")

    proposal = dict(row)
    if proposal["status"] not in ("PENDING", "NEEDS_CONFIRMATION"):
        conn.close()
        raise ValueError(f"Proposal status is '{proposal['status']}', expected PENDING or NEEDS_CONFIRMATION")

    ha_path = get_copy_path(project_dir, "human_approved", source_filename)
    if not ha_path:
        conn.close()
        raise FileNotFoundError("human_approved copy not found")

    match_result = apply_text_replacement(ha_path, proposal["original_text"], proposal["proposed_text"])
    now = datetime.utcnow().isoformat()

    if match_result.get("matched"):
        # Determine status based on proposal type
        new_status = "APPROVED"
        if proposal["proposal_type"] == "CUT":
            new_status = "APPROVED_PENDING_SCRAPE"

        conn.execute(
            "UPDATE edit_proposals SET status=?, approved_by=?, approved_at=? WHERE id=?",
            (new_status, approved_by, now, proposal_id),
        )
        conn.execute(
            """INSERT INTO edit_history (proposal_id, document_copy, applied_at, applied_by)
               VALUES (?, 'HUMAN_APPROVED', ?, ?)""",
            (proposal_id, now, approved_by),
        )

        # Record in live learner
        try:
            from live_learner import record_decision
            record_decision(proposal["proposal_type"], approved=True)
        except Exception:
            pass

        # Store approval decision in FAISS memory (fire-and-forget)
        try:
            from memory_bridge import store_edit_decision, store_voice_insight
            project_row = conn.execute(
                "SELECT name FROM projects WHERE id=?", (project_id,)
            ).fetchone()
            pname = project_row["name"] if project_row else "unknown"
            store_edit_decision(
                pname, proposal["proposal_type"], proposal["original_text"],
                proposal["proposed_text"], proposal.get("rationale", ""),
                proposal.get("voice_preservation_score", 0), new_status, approved_by,
            )
            vs = proposal.get("voice_preservation_score", 0)
            if vs and (vs >= 90 or vs < 70):
                insight = f"{'High' if vs >= 90 else 'Low'}-voice {proposal['proposal_type']}: {proposal.get('rationale', '')[:150]}"
                store_voice_insight(pname, vs, proposal["proposal_type"], insight)
        except Exception:
            pass

        conn.commit()
        conn.close()
        return {
            "applied": True,
            "proposal_id": proposal_id,
            "copy": "human_approved",
            "status": new_status,
            "match_phase": match_result.get("phase"),
            "match_confidence": match_result.get("confidence"),
        }

    elif match_result.get("status") == "NEEDS_CONFIRMATION":
        # Store candidates and mark for human confirmation
        import json as _json
        conn.execute(
            "UPDATE edit_proposals SET status='NEEDS_CONFIRMATION', match_candidates=? WHERE id=?",
            (_json.dumps(match_result.get("candidates", [])), proposal_id),
        )
        conn.commit()
        conn.close()
        return {
            "applied": False,
            "proposal_id": proposal_id,
            "status": "NEEDS_CONFIRMATION",
            "confidence": match_result.get("confidence"),
            "candidates": match_result.get("candidates"),
            "message": "Fuzzy match found but needs human confirmation. Use confirm_apply with candidate index.",
        }

    else:
        # Match failed entirely
        conn.execute(
            "UPDATE edit_proposals SET status='MATCH_FAILED', match_candidates=? WHERE id=?",
            (json.dumps(match_result.get("candidates") or []), proposal_id),
        )
        conn.commit()
        conn.close()
        return {
            "applied": False,
            "proposal_id": proposal_id,
            "status": "MATCH_FAILED",
            "confidence": match_result.get("confidence", 0),
            "candidates": match_result.get("candidates"),
        }


def reject_proposal(proposal_id: int, project_id: int, db_path: Path) -> dict:
    conn = get_conn(db_path)

    # Fetch proposal details before rejecting (for memory storage)
    proposal = None
    try:
        row = conn.execute(
            "SELECT * FROM edit_proposals WHERE id=? AND project_id=?",
            (proposal_id, project_id),
        ).fetchone()
        if row:
            proposal = dict(row)
    except Exception:
        pass

    conn.execute(
        "UPDATE edit_proposals SET status='REJECTED' WHERE id=? AND project_id=?",
        (proposal_id, project_id),
    )
    conn.commit()

    # Record in live learner
    if proposal:
        try:
            from live_learner import record_decision
            record_decision(proposal["proposal_type"], approved=False)
        except Exception:
            pass

    # Store rejection in FAISS memory (fire-and-forget)
    if proposal:
        try:
            from memory_bridge import store_edit_decision
            project_row = conn.execute(
                "SELECT name FROM projects WHERE id=?", (project_id,)
            ).fetchone()
            pname = project_row["name"] if project_row else "unknown"
            store_edit_decision(
                pname, proposal["proposal_type"], proposal["original_text"],
                proposal["proposed_text"], proposal.get("rationale", ""),
                proposal.get("voice_preservation_score", 0), "REJECTED",
            )
        except Exception:
            pass

    conn.close()
    return {"rejected": True, "proposal_id": proposal_id}


async def scrape_cut_references(
    cut_text: str,
    project_id: int,
    db_path: Path,
    project_dir: Path,
    source_filename: str,
    api_key: str,
    model: str = "claude-sonnet-4-6",
) -> list:
    """After a CUT is applied, find dangling references in the remaining manuscript.
    Returns list of newly-created CONTINUITY proposals."""
    from documents import read_docx_text

    ha_path = project_dir / "human_approved" / source_filename
    if not ha_path.exists():
        return []

    try:
        manuscript_text = read_docx_text(ha_path)[:80_000]
    except Exception:
        return []

    project_memory = build_project_memory(project_id, db_path)
    prompt = project_memory + SCRAPE_REFERENCES_PROMPT.format(
        cut_text=cut_text,
        manuscript=manuscript_text,
    )
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 4096,
        "messages": [{"role": "user", "content": prompt}],
    }

    raw_proposals = []
    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers=headers,
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        raw = data["content"][0]["text"].strip()
        raw_proposals = _parse_json_response(raw)

    if not raw_proposals:
        return []

    conn = get_conn(db_path)
    vp_row = conn.execute(
        "SELECT * FROM voice_profile WHERE project_id=?", (project_id,)
    ).fetchone()
    voice_profile = dict(vp_row) if vp_row else {}
    conn.close()

    now = datetime.utcnow().isoformat()
    stored = []
    conn = get_conn(db_path)
    for p in raw_proposals:
        original = p.get("original_text", "")
        proposed = p.get("proposed_text", "")
        rationale = p.get("rationale", "")
        vs = score_against_profile(proposed, voice_profile) if proposed and voice_profile else 100
        warning = get_voice_warning(vs)
        cursor = conn.execute(
            """INSERT INTO edit_proposals
               (project_id, chapter_id, proposal_type, original_text, proposed_text,
                rationale, voice_preservation_score, status)
               VALUES (?,?,?,?,?,?,?,?)""",
            (project_id, None, "CONTINUITY", original, proposed, rationale, vs, "PENDING"),
        )
        stored.append({
            "id": cursor.lastrowid,
            "proposal_type": "CONTINUITY",
            "original_text": original,
            "proposed_text": proposed,
            "rationale": rationale,
            "voice_preservation_score": vs,
            "voice_warning": warning,
            "status": "PENDING",
        })
    conn.commit()
    conn.close()
    return stored


async def generate_thesis_strength_map(
    project_id: int,
    db_path: Path,
    project_dir: Path,
    source_filename: str,
    api_key: str,
    model: str = "claude-sonnet-4-6",
) -> dict:
    """Score each story/section as STRENGTHENS, NEUTRAL, or WEAKENS vs the thesis.
    Stores result as analysis_section 'thesis_strength_map' and returns summary."""
    from documents import read_docx_text

    conn = get_conn(db_path)
    thesis_rows = conn.execute(
        """SELECT section_name, content FROM analysis_sections
           WHERE project_id=? AND section_name IN
           ('thesis_central_argument','thesis_support_map','priority_edit_list')""",
        (project_id,),
    ).fetchall()
    thesis_analysis = "\n\n".join(
        f"[{r['section_name'].upper()}]\n{r['content']}" for r in thesis_rows
    )
    conn.close()

    ha_path = project_dir / "human_approved" / source_filename
    try:
        manuscript_text = read_docx_text(ha_path)[:170_000]
    except Exception:
        manuscript_text = "(manuscript text unavailable)"

    project_memory = build_project_memory(project_id, db_path)
    prompt = project_memory + THESIS_STRENGTH_PROMPT.format(
        manuscript=manuscript_text,
        thesis_analysis=thesis_analysis,
    )
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": model,
        "max_tokens": 8192,
        "messages": [{"role": "user", "content": prompt}],
    }

    async with httpx.AsyncClient(timeout=180.0) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers=headers,
            json=payload,
        )
        resp.raise_for_status()
        data = resp.json()
        raw = data["content"][0]["text"].strip()
        sections = _parse_json_response(raw)

    now = datetime.utcnow().isoformat()
    conn = get_conn(db_path)
    conn.execute(
        "DELETE FROM analysis_sections WHERE project_id=? AND section_name='thesis_strength_map'",
        (project_id,),
    )
    conn.execute(
        """INSERT INTO analysis_sections
           (project_id, section_name, content, generated_at, model_used)
           VALUES (?, 'thesis_strength_map', ?, ?, ?)""",
        (project_id, json.dumps(sections), now, model),
    )
    conn.commit()
    conn.close()

    weakens = [s for s in sections if s.get("verdict") == "WEAKENS"]
    strengthens = [s for s in sections if s.get("verdict") == "STRENGTHENS"]
    neutral = [s for s in sections if s.get("verdict") == "NEUTRAL"]
    return {
        "total_sections": len(sections),
        "strengthens_count": len(strengthens),
        "neutral_count": len(neutral),
        "weakens_count": len(weakens),
        "sections": sections,
        "top_cut_candidates": sorted(
            weakens, key=lambda x: x.get("cut_priority", 0), reverse=True
        )[:5],
    }


def auto_apply_proposals(
    project_id: int, db_path: Path, project_dir: Path, source_filename: str
) -> dict:
    """Apply all PENDING proposals with voice_preservation_score >= 70 to ai_auto copy."""
    conn = get_conn(db_path)
    eligible = conn.execute(
        """SELECT * FROM edit_proposals
           WHERE project_id=? AND status='PENDING' AND voice_preservation_score >= 70""",
        (project_id,),
    ).fetchall()
    conn.close()

    # Find ai_auto docx
    ai_path = get_copy_path(project_dir, "ai_auto", source_filename)
    if not ai_path:
        # Try glob
        ai_dir = project_dir / "ai_auto"
        docx_files = list(ai_dir.glob("*.docx")) if ai_dir.exists() else []
        if not docx_files:
            raise FileNotFoundError("ai_auto copy not found")
        ai_path = docx_files[0]

    applied = []
    not_found = []
    now = datetime.utcnow().isoformat()

    conn = get_conn(db_path)
    for row in eligible:
        p = dict(row)
        match_result = apply_text_replacement(ai_path, p["original_text"], p["proposed_text"])
        success = match_result.get("matched", False) if isinstance(match_result, dict) else match_result
        if success:
            conn.execute(
                "UPDATE edit_proposals SET status='AUTO_APPLIED', auto_applied_at=? WHERE id=?",
                (now, p["id"]),
            )
            conn.execute(
                """INSERT INTO edit_history (proposal_id, document_copy, applied_at, applied_by)
                   VALUES (?, 'AI_AUTO', ?, 'ai_auto')""",
                (p["id"], now),
            )
            applied.append(p["id"])
        else:
            not_found.append(p["id"])

    conn.commit()
    conn.close()
    return {
        "applied_count": len(applied),
        "not_found_count": len(not_found),
        "applied_ids": applied,
        "not_found_ids": not_found,
    }
