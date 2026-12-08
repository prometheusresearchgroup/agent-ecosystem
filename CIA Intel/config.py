"""
CIA Intelligence Aggregator — Configuration

Source registry, filtering rules, schedule constants.
"""

# ── Filtering Rules ──────────────────────────────────────────────────────────

# Minimum reliability score to include in analysis (below = auto-dismissed)
MIN_RELIABILITY_SCORE = 30

# Cosine similarity threshold for dedup (above = merge into same event)
DEDUP_SIMILARITY_THRESHOLD = 0.9

# Cosine similarity threshold for event clustering
CLUSTER_SIMILARITY_THRESHOLD = 0.7

# Number of mainstream sources with identical messaging to flag as coordinated
COORDINATED_MESSAGING_MIN_SOURCES = 3

# Time window (hours) for coordinated messaging detection
COORDINATED_MESSAGING_WINDOW_HOURS = 24

# Phrases that indicate unsourced claims
UNSOURCED_PHRASES = [
    "sources say",
    "sources familiar with",
    "according to sources",
    "people familiar with the matter",
    "officials say",
    "according to officials",
    "a source close to",
    "sources who spoke on condition of anonymity",
]

# Event categories
EVENT_CATEGORIES = [
    "financial", "political", "military", "social",
    "technological", "environmental", "health",
    "materials_science", "cosmology", "physics",
]

# Correlation types
CORRELATION_TYPES = [
    "causal", "temporal", "geographic", "thematic", "financial", "actor_overlap",
]

# ── Correlation Fidelity (Three Musketeers P0 — 2026-02-26) ────────────────

# Minimum independent signal types to CONFIRM a correlation (e.g. entity + temporal)
# Single-signal correlations are saved as "provisional" for analyst review
MIN_SIGNAL_TYPES_CONFIRMED = 2

# Minimum corroborating sources for a single-signal correlation to be confirmed
MIN_SOURCES_SINGLE_SIGNAL = 3

# Entity salience: entities appearing in > this fraction of events are downweighted
ENTITY_HIGH_FREQUENCY_THRESHOLD = 0.15

# Minimum entity salience score for an entity to count in overlap calculations
MIN_ENTITY_SALIENCE = 0.2

# Confidence decay: points lost per week for unreinforced correlations
CORRELATION_DECAY_PER_WEEK = 0.05

# Correlation archived (soft-deleted) when confidence falls below this
CORRELATION_ARCHIVE_THRESHOLD = 0.3

# Category colors for map visualization
CATEGORY_COLORS = {
    "financial":         "#FFD700",
    "political":         "#4169E1",
    "military":          "#DC143C",
    "social":            "#32CD32",
    "technological":     "#00CED1",
    "environmental":     "#8B4513",
    "health":            "#9370DB",
    "materials_science": "#FF6347",
    "cosmology":         "#7B68EE",
    "physics":           "#00FF7F",
}

# ── Schedule ─────────────────────────────────────────────────────────────────

# Daily analysis cycle: every day 02:00 UTC
DAILY_ANALYSIS_CRON = {"hour": 2, "minute": 0}

# Default poll intervals by source category (minutes)
DEFAULT_POLL_INTERVALS = {
    "wire_service":  15,
    "international": 30,
    "alternative":   60,
    "social":        360,
    "video":         120,
    "academic":      360,   # includes science feeds
    "financial":     30,
    "government":    60,
}

# ── Initial Source Registry ──────────────────────────────────────────────────

INITIAL_SOURCES = [
    # Wire Services (reliability 85-90, poll 15min)
    {
        "name": "Associated Press",
        "url": "https://rsshub.app/apnews/topics/apf-topnews",
        "connector_type": "rss",
        "category": "wire_service",
        "reliability_score": 90,
        "country": "US",
        "poll_interval_min": 15,
    },
    {
        "name": "Reuters — World",
        "url": "https://www.reutersagency.com/feed/?best-topics=world",
        "connector_type": "rss",
        "category": "wire_service",
        "reliability_score": 88,
        "country": "UK",
        "poll_interval_min": 15,
    },
    {
        "name": "AFP — Top Stories",
        "url": "https://rsshub.app/afp/news",
        "connector_type": "rss",
        "category": "wire_service",
        "reliability_score": 85,
        "country": "FR",
        "poll_interval_min": 15,
    },

    # International Outlets (reliability 70-80, poll 30min)
    {
        "name": "BBC — World",
        "url": "https://feeds.bbci.co.uk/news/world/rss.xml",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 78,
        "country": "UK",
        "poll_interval_min": 30,
    },
    {
        "name": "Al Jazeera — World",
        "url": "https://www.aljazeera.com/xml/rss/all.xml",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 72,
        "country": "QA",
        "poll_interval_min": 30,
    },
    {
        "name": "France24 — World",
        "url": "https://www.france24.com/en/rss",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 75,
        "country": "FR",
        "poll_interval_min": 30,
    },
    {
        "name": "Deutsche Welle — World",
        "url": "https://rss.dw.com/rdf/rss-en-world",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 76,
        "country": "DE",
        "poll_interval_min": 30,
    },
    {
        "name": "NHK World",
        "url": "https://www3.nhk.or.jp/rss/news/cat0.xml",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 74,
        "country": "JP",
        "poll_interval_min": 30,
    },
    {
        "name": "South China Morning Post",
        "url": "https://www.scmp.com/rss/91/feed",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 70,
        "country": "HK",
        "poll_interval_min": 30,
    },
    {
        "name": "The Guardian — World",
        "url": "https://www.theguardian.com/world/rss",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 73,
        "country": "UK",
        "poll_interval_min": 30,
    },

    # State Media (kept for propaganda detection, low reliability)
    {
        "name": "RT — World",
        "url": "https://www.rt.com/rss/news/",
        "connector_type": "rss",
        "category": "government",
        "reliability_score": 25,
        "political_flag": "state_media",
        "country": "RU",
        "poll_interval_min": 60,
    },
    {
        "name": "Xinhua — World",
        "url": "https://rsshub.app/xinhuanet/english",
        "connector_type": "rss",
        "category": "government",
        "reliability_score": 20,
        "political_flag": "state_media",
        "country": "CN",
        "poll_interval_min": 60,
    },
    {
        "name": "TASS",
        "url": "https://tass.com/rss/v2.xml",
        "connector_type": "rss",
        "category": "government",
        "reliability_score": 20,
        "political_flag": "state_media",
        "country": "RU",
        "poll_interval_min": 60,
    },

    # Alternative / Investigative Media (reliability 50-65, poll 60min)
    {
        "name": "The Intercept",
        "url": "https://theintercept.com/feed/?rss",
        "connector_type": "rss",
        "category": "alternative",
        "reliability_score": 62,
        "country": "US",
        "poll_interval_min": 60,
    },
    {
        "name": "ProPublica",
        "url": "https://www.propublica.org/feeds/propublica/main",
        "connector_type": "rss",
        "category": "alternative",
        "reliability_score": 65,
        "country": "US",
        "poll_interval_min": 60,
    },
    {
        "name": "Bellingcat",
        "url": "https://www.bellingcat.com/feed/",
        "connector_type": "rss",
        "category": "alternative",
        "reliability_score": 60,
        "country": "NL",
        "poll_interval_min": 60,
    },
    {
        "name": "OCCRP",
        "url": "https://www.occrp.org/en/component/ocrss/?feed=investigations",
        "connector_type": "rss",
        "category": "alternative",
        "reliability_score": 58,
        "country": "NL",
        "poll_interval_min": 60,
    },

    # Financial (reliability 75-85, poll 30min)
    {
        "name": "Bloomberg — Markets",
        "url": "https://feeds.bloomberg.com/markets/news.rss",
        "connector_type": "rss",
        "category": "financial",
        "reliability_score": 80,
        "country": "US",
        "poll_interval_min": 30,
    },
    {
        "name": "Financial Times — World",
        "url": "https://www.ft.com/rss/home",
        "connector_type": "rss",
        "category": "financial",
        "reliability_score": 82,
        "country": "UK",
        "poll_interval_min": 30,
    },
    {
        "name": "Nikkei Asia",
        "url": "https://asia.nikkei.com/rss",
        "connector_type": "rss",
        "category": "financial",
        "reliability_score": 78,
        "country": "JP",
        "poll_interval_min": 30,
    },

    # Academic / Think Tanks (reliability 80-90, poll 6h)
    {
        "name": "RAND Corporation",
        "url": "https://www.rand.org/content/rand/blog.rss.xml",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 85,
        "country": "US",
        "poll_interval_min": 360,
    },
    {
        "name": "Brookings Institution",
        "url": "https://www.brookings.edu/feed/",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 80,
        "country": "US",
        "poll_interval_min": 360,
    },
    {
        "name": "CSIS",
        "url": "https://www.csis.org/analysis/feed",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 82,
        "country": "US",
        "poll_interval_min": 360,
    },
    {
        "name": "Council on Foreign Relations",
        "url": "https://www.cfr.org/rss",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 83,
        "country": "US",
        "poll_interval_min": 360,
    },

    # Government (auto-flagged, reliability 0 for analysis, kept for propaganda detection)
    {
        "name": "White House Briefings",
        "url": "https://www.whitehouse.gov/feed/",
        "connector_type": "rss",
        "category": "government",
        "reliability_score": 0,
        "political_flag": "press_secretary",
        "country": "US",
        "poll_interval_min": 60,
    },
    {
        "name": "US State Department",
        "url": "https://www.state.gov/rss-feed/press-releases/feed/",
        "connector_type": "rss",
        "category": "government",
        "reliability_score": 0,
        "political_flag": "press_secretary",
        "country": "US",
        "poll_interval_min": 60,
    },

    # Social / X (via Grok x_search) — poll every 6h to control Grok API cost
    {
        "name": "X — Breaking News",
        "url": "x_search://breaking+news+geopolitics",
        "connector_type": "x_search",
        "category": "social",
        "reliability_score": 45,
        "poll_interval_min": 360,
        "config_json": '{"queries": ["breaking news geopolitics", "military conflict", "financial crisis"]}',
    },
    {
        "name": "X — OSINT",
        "url": "x_search://OSINT+intelligence",
        "connector_type": "x_search",
        "category": "social",
        "reliability_score": 50,
        "poll_interval_min": 360,
        "config_json": '{"queries": ["OSINT intelligence", "satellite imagery conflict"]}',
    },

    # Additional international
    {
        "name": "Anadolu Agency",
        "url": "https://www.aa.com.tr/en/rss/default?cat=world",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 60,
        "country": "TR",
        "poll_interval_min": 30,
    },
    {
        "name": "Kyodo News",
        "url": "https://english.kyodonews.net/rss/all.xml",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 74,
        "country": "JP",
        "poll_interval_min": 30,
    },
    {
        "name": "India Today",
        "url": "https://www.indiatoday.in/rss/home",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 65,
        "country": "IN",
        "poll_interval_min": 60,
    },
    {
        "name": "Africa News",
        "url": "https://www.africanews.com/feed/",
        "connector_type": "rss",
        "category": "international",
        "reliability_score": 62,
        "country": "FR",
        "poll_interval_min": 60,
    },

    # ── Materials Science (research papers + discoveries) ──────────────────────
    {
        "name": "arXiv — Materials Science",
        "url": "https://rss.arxiv.org/rss/cond-mat.mtrl-sci",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 95,
        "poll_interval_min": 360,
        "config_json": '{"science_category": "materials_science"}',
    },
    {
        "name": "Nature Materials",
        "url": "https://www.nature.com/nmat.rss",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 95,
        "country": "UK",
        "poll_interval_min": 360,
        "config_json": '{"science_category": "materials_science"}',
    },
    {
        "name": "Science Daily — Materials Science",
        "url": "https://www.sciencedaily.com/rss/matter_energy/materials_science.xml",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 75,
        "country": "US",
        "poll_interval_min": 360,
        "config_json": '{"science_category": "materials_science"}',
    },
    {
        "name": "Phys.org — Materials Science",
        "url": "https://phys.org/rss-feed/materials-science/",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 70,
        "country": "US",
        "poll_interval_min": 360,
        "config_json": '{"science_category": "materials_science"}',
    },
    {
        "name": "Materials Today",
        "url": "https://www.materialstoday.com/rss/",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 85,
        "country": "UK",
        "poll_interval_min": 720,
        "config_json": '{"science_category": "materials_science"}',
    },

    # ── Cosmology & Astronomy (telescopes, JWST, new studies) ──────────────────
    {
        "name": "arXiv — Astrophysics",
        "url": "https://rss.arxiv.org/rss/astro-ph",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 95,
        "poll_interval_min": 360,
        "config_json": '{"science_category": "cosmology"}',
    },
    {
        "name": "NASA — JWST News",
        "url": "https://www.nasa.gov/rss/dyn/lg_image_of_the_day.rss",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 92,
        "country": "US",
        "poll_interval_min": 720,
        "config_json": '{"science_category": "cosmology"}',
    },
    {
        "name": "ESA — Space Science",
        "url": "https://www.esa.int/rssfeed/Our_Activities/Space_Science",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 90,
        "country": "EU",
        "poll_interval_min": 720,
        "config_json": '{"science_category": "cosmology"}',
    },
    {
        "name": "Science Daily — Space & Time",
        "url": "https://www.sciencedaily.com/rss/space_time.xml",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 75,
        "country": "US",
        "poll_interval_min": 360,
        "config_json": '{"science_category": "cosmology"}',
    },
    {
        "name": "Phys.org — Astronomy & Astrophysics",
        "url": "https://phys.org/rss-feed/space-news/astronomy/",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 70,
        "country": "US",
        "poll_interval_min": 360,
        "config_json": '{"science_category": "cosmology"}',
    },
    {
        "name": "Astrobites",
        "url": "https://astrobites.org/feed/",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 80,
        "country": "US",
        "poll_interval_min": 720,
        "config_json": '{"science_category": "cosmology"}',
    },

    # ── Physics (particle physics, plasma, colliders, fundamental research) ────
    {
        "name": "arXiv — High Energy Physics (Experiment)",
        "url": "https://rss.arxiv.org/rss/hep-ex",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 95,
        "poll_interval_min": 360,
        "config_json": '{"science_category": "physics"}',
    },
    {
        "name": "arXiv — Plasma Physics",
        "url": "https://rss.arxiv.org/rss/physics.plasm-ph",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 95,
        "poll_interval_min": 360,
        "config_json": '{"science_category": "physics"}',
    },
    {
        "name": "arXiv — High Energy Physics (Phenomenology)",
        "url": "https://rss.arxiv.org/rss/hep-ph",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 95,
        "poll_interval_min": 360,
        "config_json": '{"science_category": "physics"}',
    },
    {
        "name": "CERN News",
        "url": "https://home.cern/api/news/news/feed.rss",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 92,
        "country": "CH",
        "poll_interval_min": 720,
        "config_json": '{"science_category": "physics"}',
    },
    {
        "name": "Phys.org — Physics",
        "url": "https://phys.org/rss-feed/physics-news/",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 70,
        "country": "US",
        "poll_interval_min": 360,
        "config_json": '{"science_category": "physics"}',
    },
    {
        "name": "Science Daily — Matter & Energy",
        "url": "https://www.sciencedaily.com/rss/matter_energy.xml",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 75,
        "country": "US",
        "poll_interval_min": 360,
        "config_json": '{"science_category": "physics"}',
    },
    {
        "name": "Fermilab News",
        "url": "https://news.fnal.gov/feed/",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 90,
        "country": "US",
        "poll_interval_min": 720,
        "config_json": '{"science_category": "physics"}',
    },
    {
        "name": "Symmetry Magazine",
        "url": "https://www.symmetrymagazine.org/feed",
        "connector_type": "rss",
        "category": "academic",
        "reliability_score": 85,
        "country": "US",
        "poll_interval_min": 720,
        "config_json": '{"science_category": "physics"}',
    },
]
