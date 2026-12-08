"""
reference_manager.py — Handles 10-100+ source documents for research writing.

Manages references in a SQLite database, extracts claims via AI, and provides
search/context-building for injection into writing prompts.
"""
import hashlib
import json
import logging
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import sys
_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)
from ai_router import route

logger = logging.getLogger(__name__)


# ── Schema ────────────────────────────────────────────────────────────────────

def init_writer_tables(db_path: Path):
    """Create references and reference_claims tables if they don't exist."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.executescript("""
        CREATE TABLE IF NOT EXISTS references_ (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            authors TEXT DEFAULT '',
            source_url TEXT DEFAULT '',
            source_type TEXT DEFAULT 'article',
            content TEXT DEFAULT '',
            content_hash TEXT DEFAULT '',
            summary TEXT DEFAULT '',
            key_claims_json TEXT DEFAULT '[]',
            reliability_score REAL DEFAULT 50.0,
            citation_key TEXT DEFAULT '',
            metadata_json TEXT DEFAULT '{}',
            ingested_at TEXT NOT NULL,
            indexed INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS reference_claims (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reference_id INTEGER NOT NULL,
            claim_text TEXT NOT NULL,
            claim_type TEXT DEFAULT 'factual',
            page_or_section TEXT DEFAULT '',
            confidence REAL DEFAULT 0.5,
            verified INTEGER DEFAULT NULL,
            FOREIGN KEY (reference_id) REFERENCES references_(id)
        );

        CREATE INDEX IF NOT EXISTS idx_references_project
            ON references_(project_id);
        CREATE INDEX IF NOT EXISTS idx_references_hash
            ON references_(content_hash);
        CREATE INDEX IF NOT EXISTS idx_claims_reference
            ON reference_claims(reference_id);
    """)
    conn.commit()
    conn.close()
    logger.info("Writer tables initialized at %s", db_path)


def _get_conn(db_path: Path) -> sqlite3.Connection:
    """Open a connection with WAL mode and row factory."""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


# ── Citation Key Generation ───────────────────────────────────────────────────

def _generate_citation_key(authors: str, metadata: Optional[dict]) -> str:
    """Generate an AuthorYear citation key like 'Smith2025'.

    Uses the first author's last name and the year from metadata.
    Falls back to 'Unknown' and current year if not available.
    """
    # Extract first author last name
    last_name = "Unknown"
    if authors:
        # Handle "Smith, J." or "John Smith" or "Smith" or "Smith; Jones"
        first_author = authors.split(";")[0].strip()
        first_author = first_author.split(",")[0].strip()
        parts = first_author.split()
        if parts:
            # If "John Smith", take last word; if "Smith", take it
            last_name = parts[-1] if len(parts) > 1 else parts[0]
            # Clean non-alpha chars
            last_name = re.sub(r'[^a-zA-Z]', '', last_name) or "Unknown"

    # Extract year
    year = str(datetime.now(timezone.utc).year)
    if metadata:
        for key in ("year", "date", "published", "publication_date"):
            val = metadata.get(key, "")
            if val:
                # Extract 4-digit year from value
                match = re.search(r'(19|20)\d{2}', str(val))
                if match:
                    year = match.group(0)
                    break

    return f"{last_name}{year}"


def _ensure_unique_citation_key(conn: sqlite3.Connection, project_id: int, base_key: str) -> str:
    """Append a/b/c suffix if the citation key already exists in the project."""
    existing = conn.execute(
        "SELECT citation_key FROM references_ WHERE project_id = ? AND citation_key LIKE ?",
        (project_id, f"{base_key}%"),
    ).fetchall()
    existing_keys = {r["citation_key"] for r in existing}

    if base_key not in existing_keys:
        return base_key

    # Append suffix a, b, c, ...
    for suffix_ord in range(ord('a'), ord('z') + 1):
        candidate = f"{base_key}{chr(suffix_ord)}"
        if candidate not in existing_keys:
            return candidate

    # Extremely unlikely fallback
    return f"{base_key}_{len(existing_keys)}"


# ── CRUD Operations ──────────────────────────────────────────────────────────

def add_reference(
    db_path: Path,
    project_id: int,
    title: str,
    content: str,
    source_type: str = "article",
    authors: str = "",
    source_url: str = "",
    metadata: Optional[dict] = None,
) -> int:
    """Insert a new reference. Deduplicates by content hash. Returns reference_id."""
    db_path = Path(db_path)
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()

    conn = _get_conn(db_path)

    # Check for duplicate
    existing = conn.execute(
        "SELECT id FROM references_ WHERE project_id = ? AND content_hash = ?",
        (project_id, content_hash),
    ).fetchone()
    if existing:
        logger.info("Duplicate reference detected (hash %s), returning existing id %d",
                     content_hash[:12], existing["id"])
        conn.close()
        return existing["id"]

    metadata = metadata or {}
    base_key = _generate_citation_key(authors, metadata)
    citation_key = _ensure_unique_citation_key(conn, project_id, base_key)
    now = datetime.now(timezone.utc).isoformat()

    conn.execute(
        """INSERT INTO references_
           (project_id, title, authors, source_url, source_type, content,
            content_hash, citation_key, metadata_json, ingested_at, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (project_id, title, authors, source_url, source_type, content,
         content_hash, citation_key, json.dumps(metadata), now, now),
    )
    conn.commit()
    ref_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    conn.close()

    logger.info("Added reference %d: '%s' [%s] as %s", ref_id, title, source_type, citation_key)
    return ref_id


def get_references(db_path: Path, project_id: int, source_type: Optional[str] = None) -> list[dict]:
    """List all references for a project, optionally filtered by source_type."""
    conn = _get_conn(db_path)

    if source_type:
        rows = conn.execute(
            """SELECT id, project_id, title, authors, source_url, source_type,
                      content_hash, summary, reliability_score, citation_key,
                      metadata_json, ingested_at, indexed
               FROM references_ WHERE project_id = ? AND source_type = ?
               ORDER BY ingested_at DESC""",
            (project_id, source_type),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT id, project_id, title, authors, source_url, source_type,
                      content_hash, summary, reliability_score, citation_key,
                      metadata_json, ingested_at, indexed
               FROM references_ WHERE project_id = ?
               ORDER BY ingested_at DESC""",
            (project_id,),
        ).fetchall()

    conn.close()
    return [dict(r) for r in rows]


def get_reference(db_path: Path, reference_id: int) -> Optional[dict]:
    """Get a single reference with its claims."""
    conn = _get_conn(db_path)

    ref = conn.execute(
        "SELECT * FROM references_ WHERE id = ?", (reference_id,)
    ).fetchone()

    if not ref:
        conn.close()
        return None

    result = dict(ref)

    # Attach claims
    claims = conn.execute(
        "SELECT * FROM reference_claims WHERE reference_id = ? ORDER BY id",
        (reference_id,),
    ).fetchall()
    result["claims"] = [dict(c) for c in claims]

    # Parse JSON fields
    try:
        result["key_claims_json"] = json.loads(result.get("key_claims_json") or "[]")
    except (json.JSONDecodeError, TypeError):
        result["key_claims_json"] = []
    try:
        result["metadata_json"] = json.loads(result.get("metadata_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        result["metadata_json"] = {}

    conn.close()
    return result


def search_references(db_path: Path, project_id: int, query: str) -> list[dict]:
    """Search references by LIKE matching across title, content, and claim text."""
    conn = _get_conn(db_path)
    pattern = f"%{query}%"

    # Search in references (title + content + summary)
    ref_rows = conn.execute(
        """SELECT DISTINCT r.id, r.title, r.authors, r.source_type, r.citation_key,
                  r.summary, r.reliability_score, r.ingested_at
           FROM references_ r
           WHERE r.project_id = ?
             AND (r.title LIKE ? OR r.content LIKE ? OR r.summary LIKE ?)
           ORDER BY r.reliability_score DESC""",
        (project_id, pattern, pattern, pattern),
    ).fetchall()

    results = [dict(r) for r in ref_rows]
    ref_ids_found = {r["id"] for r in results}

    # Also search in claims
    claim_rows = conn.execute(
        """SELECT DISTINCT rc.reference_id, r.title, r.authors, r.source_type,
                  r.citation_key, r.summary, r.reliability_score, r.ingested_at
           FROM reference_claims rc
           JOIN references_ r ON rc.reference_id = r.id
           WHERE r.project_id = ? AND rc.claim_text LIKE ?
           ORDER BY r.reliability_score DESC""",
        (project_id, pattern),
    ).fetchall()

    for row in claim_rows:
        row_dict = dict(row)
        if row_dict["reference_id"] not in ref_ids_found:
            row_dict["id"] = row_dict.pop("reference_id")
            results.append(row_dict)
            ref_ids_found.add(row_dict["id"])

    conn.close()
    return results


# ── AI-Powered Claim Extraction ──────────────────────────────────────────────

def extract_claims_from_reference(db_path: Path, reference_id: int) -> list[dict]:
    """Use AI Router to extract key claims from a reference's content.

    Extracts verifiable claims, statistical data, methodological details,
    and conclusions. Stores each in the reference_claims table and marks
    the reference as indexed.

    Returns the list of extracted claims as dicts.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)

    ref = conn.execute(
        "SELECT id, title, content, source_type FROM references_ WHERE id = ?",
        (reference_id,),
    ).fetchone()

    if not ref:
        conn.close()
        logger.warning("Reference %d not found", reference_id)
        return []

    content = ref["content"]
    if not content or not content.strip():
        conn.close()
        logger.warning("Reference %d has no content to extract claims from", reference_id)
        return []

    # Truncate content for the AI call if extremely long (keep first 12K chars)
    ai_content = content[:12000] if len(content) > 12000 else content

    system_prompt = (
        "You are a research analyst. Extract all verifiable claims from the following source text. "
        "For each claim, provide:\n"
        "- claim_text: the specific claim or data point\n"
        "- claim_type: one of 'factual', 'statistical', 'methodological', 'conclusion'\n"
        "- page_or_section: where in the source this appears (use 'intro', 'body', 'conclusion', "
        "or approximate location if sections are not obvious)\n"
        "- confidence: your confidence that this is a real, extractable claim (0.0 to 1.0)\n\n"
        "Return ONLY a JSON array of objects. No markdown, no explanation, just the JSON array."
    )

    user_prompt = (
        f"Source title: {ref['title']}\n"
        f"Source type: {ref['source_type']}\n\n"
        f"Content:\n{ai_content}"
    )

    try:
        result = route(
            task_type="analyze",
            messages=[{"role": "user", "content": user_prompt}],
            entity="basement",
            system=system_prompt,
            max_tokens=8192,
        )
        response_text = result.get("content", "")
    except Exception as e:
        logger.error("AI Router failed for claim extraction on ref %d: %s", reference_id, e)
        conn.close()
        return []

    # Parse the JSON response
    claims = []
    try:
        # Handle potential markdown code fences
        cleaned = response_text.strip()
        if cleaned.startswith("```"):
            # Remove markdown fencing
            lines = cleaned.split("\n")
            lines = [l for l in lines if not l.strip().startswith("```")]
            cleaned = "\n".join(lines).strip()

        claims = json.loads(cleaned)
        if not isinstance(claims, list):
            claims = [claims]
    except json.JSONDecodeError:
        logger.error("Failed to parse AI claim extraction response for ref %d", reference_id)
        conn.close()
        return []

    # Store claims in the database
    stored_claims = []
    for claim in claims:
        if not isinstance(claim, dict) or "claim_text" not in claim:
            continue

        claim_text = str(claim["claim_text"]).strip()
        if not claim_text:
            continue

        claim_type = claim.get("claim_type", "factual")
        if claim_type not in ("factual", "statistical", "methodological", "conclusion"):
            claim_type = "factual"

        page_or_section = str(claim.get("page_or_section", "")).strip()
        confidence = float(claim.get("confidence", 0.5))
        confidence = max(0.0, min(1.0, confidence))

        conn.execute(
            """INSERT INTO reference_claims
               (reference_id, claim_text, claim_type, page_or_section, confidence)
               VALUES (?, ?, ?, ?, ?)""",
            (reference_id, claim_text, claim_type, page_or_section, confidence),
        )
        stored_claims.append({
            "claim_text": claim_text,
            "claim_type": claim_type,
            "page_or_section": page_or_section,
            "confidence": confidence,
            "verified": None,
        })

    # Update the reference: mark as indexed, store key_claims_json, generate summary
    key_claims_json = json.dumps([c["claim_text"] for c in stored_claims[:20]])

    # Generate a brief summary if we have claims
    summary = ""
    if stored_claims:
        try:
            summary_result = route(
                task_type="summarize",
                messages=[{"role": "user", "content": (
                    f"Summarize this source in 2-3 sentences. Title: {ref['title']}. "
                    f"Key claims: {key_claims_json}"
                )}],
                entity="basement",
                system="You are a concise research summarizer. Respond with only the summary.",
            )
            summary = summary_result.get("content", "").strip()
        except Exception as e:
            logger.warning("Summary generation failed for ref %d: %s", reference_id, e)
            summary = f"Source with {len(stored_claims)} extracted claims."

    conn.execute(
        "UPDATE references_ SET indexed = 1, key_claims_json = ?, summary = ? WHERE id = ?",
        (key_claims_json, summary, reference_id),
    )
    conn.commit()
    conn.close()

    logger.info("Extracted %d claims from reference %d ('%s')",
                len(stored_claims), reference_id, ref["title"])
    return stored_claims


def index_reference_fast(db_path: Path, reference_id: int, chunk_size: int = 300) -> int:
    """Index a reference by chunking its text into searchable segments — no AI call.

    Splits content into overlapping paragraph/sentence chunks and stores each
    as a 'factual' claim. Much faster than AI extraction and works well for
    research papers where the source text IS the evidence.

    Returns the number of chunks stored.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)

    ref = conn.execute(
        "SELECT id, title, content, source_type FROM references_ WHERE id = ?",
        (reference_id,),
    ).fetchone()

    if not ref:
        conn.close()
        return 0

    content = ref["content"]
    if not content or not content.strip():
        conn.close()
        return 0

    # Already indexed? Clear old claims first to allow re-indexing
    conn.execute("DELETE FROM reference_claims WHERE reference_id = ?", (reference_id,))

    # Split into paragraphs, then chunk
    paragraphs = [p.strip() for p in re.split(r'\n\s*\n', content) if p.strip()]

    chunks = []
    current_chunk = []
    current_len = 0

    for para in paragraphs:
        words = para.split()
        if current_len + len(words) > chunk_size and current_chunk:
            chunks.append(" ".join(current_chunk))
            # Overlap: keep last paragraph for context continuity
            current_chunk = [para]
            current_len = len(words)
        else:
            current_chunk.append(para)
            current_len += len(words)

    if current_chunk:
        chunks.append(" ".join(current_chunk))

    # Store each chunk as a claim
    for i, chunk in enumerate(chunks):
        section_label = f"chunk_{i+1}_of_{len(chunks)}"
        conn.execute(
            """INSERT INTO reference_claims
               (reference_id, claim_text, claim_type, page_or_section, confidence)
               VALUES (?, ?, 'factual', ?, 0.8)""",
            (reference_id, chunk, section_label),
        )

    # Build key_claims from first few chunks (truncated for summary)
    key_claims = [c[:200] for c in chunks[:10]]
    summary = f"Source with {len(chunks)} indexed text segments from '{ref['title']}'."

    conn.execute(
        "UPDATE references_ SET indexed = 1, key_claims_json = ?, summary = ? WHERE id = ?",
        (json.dumps(key_claims), summary, reference_id),
    )
    conn.commit()
    conn.close()

    logger.info("Fast-indexed reference %d: %d chunks from '%s'",
                reference_id, len(chunks), ref["title"])
    return len(chunks)


def index_all_references_fast(db_path: Path, project_id: int) -> dict:
    """Fast-index all unindexed references for a project. No AI calls."""
    db_path = Path(db_path)
    conn = _get_conn(db_path)
    rows = conn.execute(
        "SELECT id FROM references_ WHERE project_id = ? AND indexed = 0",
        (project_id,),
    ).fetchall()
    conn.close()

    total_chunks = 0
    indexed = 0
    for row in rows:
        count = index_reference_fast(db_path, row["id"])
        total_chunks += count
        if count > 0:
            indexed += 1

    return {"indexed": indexed, "total_chunks": total_chunks, "skipped": len(rows) - indexed}


def extract_nested_citations(db_path: Path, project_id: int) -> list[dict]:
    """Scan all reference content for real academic citations and register them.

    Finds patterns like "Author (YYYY)", "Author et al. YYYY", "Author & Author YYYY"
    within the loaded reference documents. Creates lightweight reference entries for
    each unique external source found, so the paper can cite original sources
    (e.g., [Penrose1974]) instead of container documents (e.g., [TLTArchive2026h]).

    Returns list of newly created citation entries.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)

    refs = conn.execute(
        "SELECT id, title, citation_key, content FROM references_ WHERE project_id = ?",
        (project_id,),
    ).fetchall()

    # Patterns for academic citations
    patterns = [
        # "Author (YYYY)" or "Author (YYYY)"
        re.compile(r'([A-Z][a-z]{2,20})\s*[\(\[]((?:19|20)\d{2})[\)\]]'),
        # "Author et al. (YYYY)"
        re.compile(r'([A-Z][a-z]{2,20})\s+et\s+al\.?\s*[\(\[]((?:19|20)\d{2})[\)\]]'),
        # "Author & Author (YYYY)" or "Author and Author (YYYY)"
        re.compile(r'([A-Z][a-z]{2,20})\s+(?:&|and)\s+([A-Z][a-z]{2,20})\s*[\(\[]((?:19|20)\d{2})[\)\]]'),
        # "Author YYYY" at start of line or after bullet (reference list style)
        re.compile(r'(?:^|\n)\s*[-•*]?\s*([A-Z][a-z]{2,20}(?:\s+(?:&|and)\s+[A-Z][a-z]{2,20})?(?:\s+et\s+al\.?)?)\s*[\(\[]?((?:19|20)\d{2})[\)\]]?[,\.\s]'),
    ]

    # Collect all found citations with context
    found = {}  # citation_key -> {authors, year, contexts: [(ref_id, surrounding_text)]}

    for ref in refs:
        content = ref["content"] or ""
        for pattern in patterns:
            for match in pattern.finditer(content):
                groups = match.groups()
                if len(groups) == 3:  # Author & Author Year
                    author = f"{groups[0]} & {groups[1]}"
                    year = groups[2]
                else:
                    author = groups[0]
                    year = groups[1]

                # Skip common false positives
                if author.lower() in ("the", "this", "that", "with", "from", "into",
                                       "section", "figure", "table", "chapter", "part",
                                       "equation", "phase", "batch", "track", "test",
                                       "nature", "science", "march", "june", "december",
                                       "january", "february", "april", "may", "july",
                                       "august", "september", "october", "november",
                                       "advances", "communications", "multiple", "prize",
                                       "bound", "electron", "algebra", "nothing",
                                       "model", "life", "physics", "proposal",
                                       "collaboration", "planck", "standard"):
                    continue

                citation_key = f"{author.split()[0]}{year}"

                if citation_key not in found:
                    found[citation_key] = {
                        "authors": author,
                        "year": year,
                        "source_refs": [],
                        "contexts": [],
                    }

                if ref["citation_key"] not in found[citation_key]["source_refs"]:
                    found[citation_key]["source_refs"].append(ref["citation_key"])

                # Grab surrounding context (100 chars before and after)
                start = max(0, match.start() - 100)
                end = min(len(content), match.end() + 200)
                context = content[start:end].replace("\n", " ").strip()
                if len(found[citation_key]["contexts"]) < 3:  # Max 3 context snippets
                    found[citation_key]["contexts"].append(context)

    # Get existing citation keys to avoid duplicates
    existing = {r["citation_key"] for r in conn.execute(
        "SELECT citation_key FROM references_ WHERE project_id = ?",
        (project_id,),
    ).fetchall()}

    created = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for ckey, info in sorted(found.items()):
        if ckey in existing:
            continue

        # Build a content summary from the contexts where this source is cited
        content_summary = (
            f"External source cited in TLT Archive (timeledgertheory.com) documentation.\n"
            f"Author(s): {info['authors']}\n"
            f"Year: {info['year']}\n"
            f"Found in: {', '.join(info['source_refs'])}\n\n"
            f"Citation contexts:\n" +
            "\n---\n".join(info["contexts"])
        )

        title = f"{info['authors']} ({info['year']})"

        conn.execute(
            """INSERT INTO references_
               (project_id, title, authors, source_type, content,
                content_hash, citation_key, reliability_score, ingested_at, indexed)
               VALUES (?, ?, ?, 'external_citation', ?, ?, ?, 70.0, ?, 0)""",
            (project_id, title, info["authors"], content_summary,
             hashlib.sha256(content_summary.encode()).hexdigest(),
             ckey, now_iso),
        )

        created.append({
            "citation_key": ckey,
            "authors": info["authors"],
            "year": info["year"],
            "source_refs": info["source_refs"],
            "context_count": len(info["contexts"]),
        })

    conn.commit()

    # Fast-index the newly created entries
    if created:
        new_refs = conn.execute(
            "SELECT id FROM references_ WHERE project_id = ? AND source_type = 'external_citation' AND indexed = 0",
            (project_id,),
        ).fetchall()
        conn.close()
        for row in new_refs:
            index_reference_fast(db_path, row["id"], chunk_size=200)
    else:
        conn.close()

    logger.info("Extracted %d nested citations from %d references for project %d",
                len(created), len(refs), project_id)

    # Phase 2: Register well-known figures mentioned in context
    known_created = _register_known_figure_citations(db_path, project_id, refs)
    created.extend(known_created)

    return created


# Well-known figures and their seminal works — used when source docs mention
# a researcher by name without a formal (Author YYYY) citation.
_KNOWN_FIGURES = {
    "Einstein": [
        {"key": "Einstein1905", "title": "On the Electrodynamics of Moving Bodies", "year": "1905"},
        {"key": "Einstein1915", "title": "The Field Equations of Gravitation", "year": "1915"},
    ],
    "Weinstein": [
        {"key": "Weinstein2013", "title": "Geometric Unity", "year": "2013"},
    ],
    "Wheeler": [
        {"key": "Wheeler1957", "title": "Geometrodynamics (Misner & Wheeler)", "year": "1957"},
        {"key": "Wheeler1990", "title": "Information, Physics, Quantum: The Search for Links", "year": "1990"},
    ],
    "Higgs": [
        {"key": "Higgs1964", "title": "Broken Symmetries and the Masses of Gauge Bosons", "year": "1964"},
    ],
    "Bekenstein": [
        {"key": "Bekenstein1973", "title": "Black Holes and Entropy", "year": "1973"},
    ],
    "Hawking": [
        {"key": "Hawking1975", "title": "Particle Creation by Black Holes", "year": "1975"},
    ],
    "Dirac": [
        {"key": "Dirac1928", "title": "The Quantum Theory of the Electron", "year": "1928"},
    ],
    "Feynman": [
        {"key": "Feynman1948", "title": "Space-Time Approach to Non-Relativistic Quantum Mechanics", "year": "1948"},
    ],
    "Noether": [
        {"key": "Noether1918", "title": "Invariante Variationsprobleme (Noether's Theorem)", "year": "1918"},
    ],
    "Boltzmann": [
        {"key": "Boltzmann1877", "title": "On the Relationship between the Second Law and Probability", "year": "1877"},
    ],
    "Zurek": [
        {"key": "Zurek2003", "title": "Decoherence, Einselection, and the Quantum Origins of the Classical", "year": "2003"},
        {"key": "Zurek2009", "title": "Quantum Darwinism", "year": "2009"},
    ],
    "Caldeira": [
        {"key": "Caldeira1983", "title": "Path Integral Approach to Quantum Brownian Motion (Caldeira & Leggett)", "year": "1983"},
    ],
    "Newton": [
        {"key": "Newton1687", "title": "Philosophiae Naturalis Principia Mathematica", "year": "1687"},
    ],
    "Maxwell": [
        {"key": "Maxwell1865", "title": "A Dynamical Theory of the Electromagnetic Field", "year": "1865"},
    ],
    "Planck": [
        {"key": "Planck1900", "title": "On the Law of Distribution of Energy in the Normal Spectrum", "year": "1900"},
    ],
    "Bessel": [
        {"key": "Bessel1824", "title": "Untersuchung des Theils der planetarischen Störungen", "year": "1824"},
    ],
}


def _register_known_figure_citations(
    db_path: Path, project_id: int, refs: list
) -> list[dict]:
    """Register citations for well-known figures mentioned in source docs."""
    conn = _get_conn(db_path)

    existing = {r["citation_key"] for r in conn.execute(
        "SELECT citation_key FROM references_ WHERE project_id = ?",
        (project_id,),
    ).fetchall()}

    created = []
    now_iso = datetime.now(timezone.utc).isoformat()

    for name, works in _KNOWN_FIGURES.items():
        # Check if this figure is mentioned in any source doc
        mentioned_in = []
        contexts = []
        for ref in refs:
            content = ref["content"] or ""
            matches = list(re.finditer(re.escape(name), content, re.IGNORECASE))
            if matches:
                mentioned_in.append(ref["citation_key"])
                # Grab context around first mention
                m = matches[0]
                start = max(0, m.start() - 100)
                end = min(len(content), m.end() + 300)
                ctx = content[start:end].replace("\n", " ").strip()
                if len(contexts) < 2:
                    contexts.append(ctx)

        if not mentioned_in:
            continue

        for work in works:
            ckey = work["key"]
            if ckey in existing:
                continue

            content_summary = (
                f"Well-known work by {name}.\n"
                f"Title: {work['title']}\n"
                f"Year: {work['year']}\n"
                f"Referenced in TLT Archive documents: {', '.join(mentioned_in[:5])}\n\n"
                f"Context where mentioned:\n" +
                "\n---\n".join(contexts)
            )

            conn.execute(
                """INSERT INTO references_
                   (project_id, title, authors, source_type, content,
                    content_hash, citation_key, reliability_score, ingested_at, indexed)
                   VALUES (?, ?, ?, 'known_work', ?, ?, ?, 90.0, ?, 0)""",
                (project_id, work["title"], name, content_summary,
                 hashlib.sha256(content_summary.encode()).hexdigest(),
                 ckey, now_iso),
            )
            existing.add(ckey)

            created.append({
                "citation_key": ckey,
                "authors": name,
                "year": work["year"],
                "source_refs": mentioned_in[:5],
                "context_count": len(contexts),
            })

    conn.commit()

    # Fast-index new entries
    if created:
        new_refs = conn.execute(
            "SELECT id FROM references_ WHERE project_id = ? AND source_type = 'known_work' AND indexed = 0",
            (project_id,),
        ).fetchall()
        conn.close()
        for row in new_refs:
            index_reference_fast(db_path, row["id"], chunk_size=200)
    else:
        conn.close()

    logger.info("Registered %d known-figure citations for project %d", len(created), project_id)
    return created


# ── Evidence Search ──────────────────────────────────────────────────────────

def find_supporting_evidence(
    db_path: Path,
    project_id: int,
    claim_text: str,
    min_confidence: float = 0.5,
) -> list[dict]:
    """Search reference_claims for claims that support or relate to a given statement.

    Returns matches with their confidence scores and parent reference citation keys.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)

    # Extract keywords from the claim for LIKE searching
    # Remove common stop words and search for each significant word
    stop_words = {
        "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for",
        "of", "with", "by", "from", "is", "are", "was", "were", "be", "been",
        "has", "have", "had", "do", "does", "did", "will", "would", "could",
        "should", "may", "might", "can", "it", "this", "that", "not", "as",
        "its", "they", "their", "them", "he", "she", "his", "her", "we", "our",
    }
    words = re.findall(r'\b[a-zA-Z]{3,}\b', claim_text.lower())
    keywords = [w for w in words if w not in stop_words]

    if not keywords:
        conn.close()
        return []

    # Limit keywords BEFORE building conditions so placeholder count matches
    keywords = keywords[:10]

    # Build query: match any keyword in claim_text
    conditions = " OR ".join(["rc.claim_text LIKE ?"] * len(keywords))
    params = [f"%{kw}%" for kw in keywords]

    query = f"""
        SELECT rc.id, rc.claim_text, rc.claim_type, rc.page_or_section,
               rc.confidence, rc.verified,
               r.id as ref_id, r.title as ref_title, r.citation_key,
               r.authors, r.reliability_score
        FROM reference_claims rc
        JOIN references_ r ON rc.reference_id = r.id
        WHERE r.project_id = ? AND rc.confidence >= ? AND ({conditions})
        ORDER BY rc.confidence DESC, r.reliability_score DESC
    """

    rows = conn.execute(query, [project_id, min_confidence] + params).fetchall()
    conn.close()

    # Score matches by keyword overlap
    results = []
    for row in rows:
        row_dict = dict(row)
        row_claim_lower = row_dict["claim_text"].lower()
        matching_kws = sum(1 for kw in keywords if kw in row_claim_lower)
        row_dict["keyword_match_ratio"] = matching_kws / len(keywords) if keywords else 0
        results.append(row_dict)

    # Sort by keyword match ratio, then confidence
    results.sort(key=lambda x: (x["keyword_match_ratio"], x["confidence"]), reverse=True)

    return results


# ── Context Building ─────────────────────────────────────────────────────────

def build_reference_context(
    db_path: Path,
    project_id: int,
    topic: str,
    max_refs: int = 20,
) -> str:
    """Build a formatted context block of relevant references for writing prompts.

    Searches by topic keywords across titles, summaries, and claims. Returns
    a string suitable for injection into an AI writing prompt.
    """
    db_path = Path(db_path)
    matches = search_references(db_path, project_id, topic)

    if not matches:
        return "(No relevant references found for this topic.)"

    # Limit to max_refs
    matches = matches[:max_refs]

    conn = _get_conn(db_path)
    lines = ["=== REFERENCE CONTEXT ===", ""]

    for ref in matches:
        ref_id = ref.get("id")
        citation_key = ref.get("citation_key", "???")
        title = ref.get("title", "Untitled")
        authors = ref.get("authors", "")
        source_type = ref.get("source_type", "")
        summary = ref.get("summary", "")
        reliability = ref.get("reliability_score", 50.0)

        header = f"[{citation_key}] {title}"
        if authors:
            header += f" — {authors}"
        lines.append(header)
        lines.append(f"  Type: {source_type} | Reliability: {reliability:.0f}/100")

        if summary:
            lines.append(f"  Summary: {summary}")

        # Include top claims for this reference
        if ref_id:
            claims = conn.execute(
                """SELECT claim_text, claim_type, confidence
                   FROM reference_claims
                   WHERE reference_id = ? AND confidence >= 0.5
                   ORDER BY confidence DESC LIMIT 5""",
                (ref_id,),
            ).fetchall()
            if claims:
                lines.append("  Key claims:")
                for claim in claims:
                    verified_mark = ""
                    lines.append(
                        f"    - [{claim['claim_type']}] {claim['claim_text']} "
                        f"(confidence: {claim['confidence']:.2f}){verified_mark}"
                    )

        lines.append("")

    conn.close()
    lines.append("=== END REFERENCE CONTEXT ===")
    return "\n".join(lines)


def build_section_source_context(
    db_path: Path,
    project_id: int,
    section_topic: str,
    ref_keys: list[str],
    max_chars_per_ref: int = 4000,
) -> str:
    """Build detailed source context for writing a specific section.

    Unlike build_reference_context (which gives summaries), this returns actual
    source text from the references — the chunks most relevant to the section topic.
    Prioritizes references explicitly cited (ref_keys) and supplements with
    keyword-matched chunks from other sources.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)

    lines = ["=== SOURCE MATERIAL FOR THIS SECTION ===", ""]

    # 1. Pull full content from explicitly cited references
    if ref_keys:
        placeholders = ",".join("?" * len(ref_keys))
        cited_refs = conn.execute(
            f"SELECT id, title, citation_key, content FROM references_ "
            f"WHERE project_id = ? AND citation_key IN ({placeholders})",
            [project_id] + ref_keys,
        ).fetchall()

        for ref in cited_refs:
            content = ref["content"] or ""
            # Find the most relevant portion using keyword matching
            topic_words = set(re.findall(r'\b[a-zA-Z]{4,}\b', section_topic.lower()))
            paragraphs = [p.strip() for p in re.split(r'\n\s*\n', content) if p.strip()]

            # Score paragraphs by keyword overlap
            scored = []
            for para in paragraphs:
                para_lower = para.lower()
                hits = sum(1 for w in topic_words if w in para_lower)
                scored.append((hits, para))
            scored.sort(key=lambda x: x[0], reverse=True)

            # Take highest-scoring paragraphs up to char limit
            selected = []
            char_count = 0
            for score, para in scored:
                if char_count + len(para) > max_chars_per_ref:
                    break
                selected.append(para)
                char_count += len(para)

            if selected:
                lines.append(f"[{ref['citation_key']}] {ref['title']}")
                lines.append("---")
                lines.append("\n\n".join(selected))
                lines.append("---")
                lines.append("")

    # 2. Supplement with keyword-matched chunks from ALL references
    topic_keywords = re.findall(r'\b[a-zA-Z]{4,}\b', section_topic.lower())
    stop_words = {
        "the", "and", "that", "this", "with", "from", "have", "been", "their",
        "which", "would", "could", "should", "about", "into", "through", "between",
        "where", "when", "what", "each", "also", "more", "some", "than", "other",
    }
    topic_keywords = [w for w in topic_keywords if w not in stop_words][:8]

    if topic_keywords:
        conditions = " OR ".join(["rc.claim_text LIKE ?"] * len(topic_keywords))
        params = [f"%{kw}%" for kw in topic_keywords]

        chunks = conn.execute(
            f"""SELECT rc.claim_text, r.citation_key, r.title
                FROM reference_claims rc
                JOIN references_ r ON rc.reference_id = r.id
                WHERE r.project_id = ? AND ({conditions})
                ORDER BY rc.confidence DESC
                LIMIT 20""",
            [project_id] + params,
        ).fetchall()

        if chunks:
            lines.append("=== ADDITIONAL RELEVANT SOURCE PASSAGES ===")
            seen_keys = set()
            for chunk in chunks:
                key = chunk["citation_key"]
                if key not in seen_keys:
                    lines.append(f"\n[{key}] {chunk['title']}:")
                    seen_keys.add(key)
                lines.append(f"  {chunk['claim_text'][:500]}")
            lines.append("")

    conn.close()
    lines.append("=== END SOURCE MATERIAL ===")
    return "\n".join(lines)


def build_topic_inventory(db_path: Path, project_id: int) -> str:
    """Scan ALL reference content and build a comprehensive topic inventory.

    Unlike build_reference_context (which samples 5 claims per ref), this reads
    the full content of every reference and extracts section headings, key terms,
    and distinct concepts. Returns a structured inventory that ensures the outline
    generator knows about ALL available topics — not just the ones that match
    a keyword search.

    Returns a formatted string listing every distinct topic, concept, and data point
    found across the reference corpus, grouped by source.
    """
    db_path = Path(db_path)
    conn = _get_conn(db_path)

    refs = conn.execute(
        "SELECT id, title, citation_key, content FROM references_ WHERE project_id = ?",
        (project_id,),
    ).fetchall()
    conn.close()

    if not refs:
        return "(No references loaded.)"

    lines = ["=== COMPLETE TOPIC INVENTORY ===", ""]
    lines.append(f"Total sources: {len(refs)}")
    lines.append("")

    all_headings = []

    for ref in refs:
        content = ref["content"] or ""
        if not content.strip():
            continue

        # Extract section headings (lines that look like headers)
        headings = []
        for line in content.split("\n"):
            stripped = line.strip()
            # Detect markdown-style headers, ALL CAPS lines, or numbered sections
            if stripped.startswith("#"):
                headings.append(stripped.lstrip("#").strip())
            elif stripped.isupper() and 3 < len(stripped) < 100:
                headings.append(stripped)
            elif re.match(r'^\d+[\.\)]\s+\w', stripped) and len(stripped) < 120:
                headings.append(stripped)
            elif stripped.endswith(":") and 5 < len(stripped) < 80 and "\n" not in stripped:
                headings.append(stripped.rstrip(":"))

        # Extract key conceptual terms (capitalized multi-word phrases)
        concepts = set()
        for match in re.finditer(
            r'\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+)\b', content
        ):
            phrase = match.group(1)
            if len(phrase) > 8 and phrase not in ("The The",):
                concepts.add(phrase)

        # Also grab terms in quotes or emphasis that might be theory-specific
        for match in re.finditer(r'["\u201c]([^"\u201d]{5,60})["\u201d]', content):
            concepts.add(match.group(1))

        # First ~500 words as abstract/intro context
        words = content.split()
        intro = " ".join(words[:500])

        lines.append(f"[{ref['citation_key']}] {ref['title']}")
        if headings:
            lines.append(f"  Sections: {' | '.join(headings[:20])}")
            all_headings.extend(headings)
        if concepts:
            lines.append(f"  Key concepts: {', '.join(sorted(concepts)[:15])}")
        lines.append(f"  Opening: {intro[:600]}...")
        lines.append("")

    # Deduplicated topic summary across all sources
    if all_headings:
        unique_headings = sorted(set(all_headings))
        lines.append("=== ALL DISTINCT SECTION HEADINGS ACROSS SOURCES ===")
        for h in unique_headings:
            lines.append(f"  - {h}")
        lines.append("")

    lines.append("=== END TOPIC INVENTORY ===")
    return "\n".join(lines)


# ── Statistics ────────────────────────────────────────────────────────────────

def get_reference_stats(db_path: Path, project_id: int) -> dict:
    """Return statistics about the reference collection for a project."""
    db_path = Path(db_path)
    conn = _get_conn(db_path)

    total = conn.execute(
        "SELECT COUNT(*) as cnt FROM references_ WHERE project_id = ?",
        (project_id,),
    ).fetchone()["cnt"]

    indexed = conn.execute(
        "SELECT COUNT(*) as cnt FROM references_ WHERE project_id = ? AND indexed = 1",
        (project_id,),
    ).fetchone()["cnt"]

    claim_count = conn.execute(
        """SELECT COUNT(*) as cnt FROM reference_claims rc
           JOIN references_ r ON rc.reference_id = r.id
           WHERE r.project_id = ?""",
        (project_id,),
    ).fetchone()["cnt"]

    by_type_rows = conn.execute(
        """SELECT source_type, COUNT(*) as cnt
           FROM references_ WHERE project_id = ?
           GROUP BY source_type ORDER BY cnt DESC""",
        (project_id,),
    ).fetchall()
    by_type = {r["source_type"]: r["cnt"] for r in by_type_rows}

    verified_count = conn.execute(
        """SELECT COUNT(*) as cnt FROM reference_claims rc
           JOIN references_ r ON rc.reference_id = r.id
           WHERE r.project_id = ? AND rc.verified = 1""",
        (project_id,),
    ).fetchone()["cnt"]

    disputed_count = conn.execute(
        """SELECT COUNT(*) as cnt FROM reference_claims rc
           JOIN references_ r ON rc.reference_id = r.id
           WHERE r.project_id = ? AND rc.verified = 0""",
        (project_id,),
    ).fetchone()["cnt"]

    conn.close()

    return {
        "total_refs": total,
        "indexed_count": indexed,
        "unindexed_count": total - indexed,
        "claim_count": claim_count,
        "verified_claims": verified_count,
        "disputed_claims": disputed_count,
        "by_type": by_type,
    }
