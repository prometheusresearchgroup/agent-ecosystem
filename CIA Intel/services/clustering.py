"""
CIA Intel — Event clustering: group related articles into events.

Uses headline similarity (sentence-transformers) to cluster articles,
then creates/updates event records with aggregated metadata.
"""
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import select, update, func, and_

from config import CLUSTER_SIMILARITY_THRESHOLD, EVENT_CATEGORIES
from db.session import get_db
from db.schema import articles, sources, events
from services.dedup import find_clusters


def _now():
    return datetime.now(timezone.utc)


def _guess_category(headlines: list[str], bodies: list[str]) -> str:
    """Guess event category from article text using keyword matching."""
    text = " ".join(headlines + bodies).lower()

    category_keywords = {
        "military": ["military", "army", "troops", "missile", "weapon", "war",
                      "conflict", "defense", "attack", "strike", "nato", "nuclear",
                      "bomb", "soldier", "combat", "invasion", "airforce", "navy"],
        "financial": ["market", "stock", "trade", "economy", "gdp", "inflation",
                       "bank", "currency", "dollar", "invest", "tariff", "recession",
                       "fiscal", "debt", "treasury", "crypto", "bitcoin"],
        "political": ["election", "president", "minister", "parliament", "vote",
                       "diplomat", "sanction", "treaty", "govern", "policy",
                       "democrat", "republican", "legislation", "congress", "senate"],
        "health": ["health", "virus", "pandemic", "vaccine", "disease", "hospital",
                    "medical", "patient", "outbreak", "who ", "drug", "pharma"],
        "environmental": ["climate", "environment", "carbon", "emission", "flood",
                           "drought", "wildfire", "pollution", "ocean", "deforestation"],
        "technological": ["technology", "cyber", "hack", "ai ", "artificial intelligence",
                           "satellite", "quantum", "robot", "autonomous"],
        "social": ["protest", "refugee", "migrant", "human rights", "crisis",
                    "humanitarian", "famine", "poverty", "inequality"],
        "materials_science": ["material", "alloy", "polymer", "ceramic", "composite",
                               "graphene", "nanostructure", "superconductor", "crystal",
                               "thin film", "semiconductor", "metamaterial", "biomaterial",
                               "nanomaterial", "lattice", "perovskite", "topological",
                               "ferroelectric", "piezoelectric", "tensile", "synthesis"],
        "cosmology": ["galaxy", "exoplanet", "telescope", "jwst", "hubble", "webb",
                       "cosmic", "redshift", "dark matter", "dark energy", "supernova",
                       "black hole", "neutron star", "gravitational wave", "nebula",
                       "pulsar", "quasar", "stellar", "infrared", "spectroscopy",
                       "cosmological", "big bang", "astrophysic"],
        "physics": ["particle", "collider", "hadron", "muon", "neutrino", "quark",
                     "boson", "lepton", "plasma", "electron", "photon", "proton",
                     "accelerator", "cern", "fermilab", "quantum field", "higgs",
                     "antimatter", "fusion", "fission", "magnetic confinement",
                     "tokamak", "detector", "cross section", "decay channel"],
    }

    scores = {}
    for cat, keywords in category_keywords.items():
        # Weight by keyword specificity: longer keywords are more specific
        # Also count occurrences, not just presence
        score = 0.0
        for kw in keywords:
            count = text.count(kw)
            if count > 0:
                # Longer keywords get more weight (more specific)
                specificity = min(2.0, len(kw) / 5.0)
                score += count * specificity
        # Normalize by number of keywords to prevent categories with more
        # keywords from dominating
        scores[cat] = score / len(keywords) if keywords else 0.0

    if max(scores.values()) == 0:
        return "political"  # default
    return max(scores, key=scores.get)


def cluster_articles(
    threshold: float = CLUSTER_SIMILARITY_THRESHOLD,
    limit: int = 2000,
) -> dict:
    """
    Cluster unclustered, undismissed articles into events.

    Returns summary of clustering operation.
    """
    engine = get_db()

    # Get unclustered, undismissed articles
    with engine.connect() as conn:
        rows = conn.execute(
            select(
                articles.c.id,
                articles.c.headline,
                articles.c.body,
                articles.c.source_id,
                articles.c.published_at,
                articles.c.ingested_at,
                articles.c.location_text,
                articles.c.lat,
                articles.c.lon,
                sources.c.name.label("source_name"),
                sources.c.config_json.label("source_config_json"),
            )
            .select_from(articles.join(sources, articles.c.source_id == sources.c.id))
            .where(and_(
                articles.c.event_id.is_(None),
                articles.c.dismissed == False,
            ))
            .order_by(articles.c.ingested_at.desc())
            .limit(limit)
        ).mappings().all()

    if not rows:
        return {"clustered": 0, "events_created": 0, "events_updated": 0}

    rows = [dict(r) for r in rows]
    headlines = [r["headline"] for r in rows]
    ids = [r["id"] for r in rows]

    # Run clustering
    clusters = find_clusters(headlines, ids, threshold=threshold)

    events_created = 0
    events_updated = 0
    articles_clustered = 0

    for cluster_ids in clusters:
        if len(cluster_ids) < 1:
            continue

        cluster_rows = [r for r in rows if r["id"] in cluster_ids]
        cluster_headlines = [r["headline"] for r in cluster_rows]
        cluster_bodies = [r.get("body") or "" for r in cluster_rows]

        # Determine event properties
        # Check if source has a science_category hint (arXiv, CERN, etc.)
        source_category_hint = None
        for r in cluster_rows:
            if r.get("source_config_json"):
                try:
                    cfg = json.loads(r["source_config_json"])
                    if cfg.get("science_category"):
                        source_category_hint = cfg["science_category"]
                        break
                except (json.JSONDecodeError, TypeError):
                    pass

        category = source_category_hint or _guess_category(cluster_headlines, cluster_bodies)
        source_names = list(set(r["source_name"] for r in cluster_rows))

        # Use the most common location
        locations = [r for r in cluster_rows if r.get("lat") is not None]
        lat = locations[0]["lat"] if locations else None
        lon = locations[0]["lon"] if locations else None
        location_text = locations[0]["location_text"] if locations else (
            cluster_rows[0].get("location_text")
        )

        # Summary = first headline (most representative)
        summary = cluster_headlines[0]

        # Timestamps
        times = [r.get("published_at") or r["ingested_at"] for r in cluster_rows]
        valid_times = [t for t in times if t is not None]
        first_seen = min(valid_times) if valid_times else _now()

        # Confidence based on source diversity
        confidence = min(0.95, 0.3 + (len(source_names) * 0.15))

        # Create event
        event_id = str(uuid.uuid4())
        with engine.begin() as conn:
            conn.execute(events.insert().values(
                id=event_id,
                summary=summary,
                category=category,
                location_text=location_text,
                lat=lat,
                lon=lon,
                confidence=confidence,
                article_count=len(cluster_ids),
                source_count=len(source_names),
                first_seen=first_seen,
                last_updated=_now(),
                coordinated_flag=False,
                propaganda_flag=False,
                dismissed=False,
                metadata_json=json.dumps({
                    "sources": source_names,
                    "headlines": cluster_headlines[:5],
                }),
            ))

            # Assign articles to event
            for aid in cluster_ids:
                conn.execute(update(articles).where(articles.c.id == aid).values(
                    event_id=event_id
                ))

        events_created += 1
        articles_clustered += len(cluster_ids)

    return {
        "articles_processed": len(rows),
        "events_created": events_created,
        "articles_clustered": articles_clustered,
    }
