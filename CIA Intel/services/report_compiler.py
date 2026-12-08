"""
CIA Intel — Bot 6: Intel Report Compiler

Generates:
1. HTML report with Leaflet.js embedded map
2. X thread draft
"""
import json
import os
import sys
from datetime import datetime, timezone

from sqlalchemy import select, update

from db.session import get_db
from db.schema import intel_briefs, events, correlations
from config import CATEGORY_COLORS

_PT_ROOT = "/root/rhetroiluso/Wiggle Worm Media/Productivity Tools"
if _PT_ROOT not in sys.path:
    sys.path.insert(0, _PT_ROOT)


def _now():
    return datetime.now(timezone.utc)


def _parse_raw_brief(raw: str) -> dict:
    """Parse a raw_brief string (possibly code-fenced / truncated JSON)."""
    import re
    # Strip code fences
    clean = re.sub(r'^```(?:json)?\s*', '', raw.strip())
    clean = re.sub(r'```\s*$', '', clean.strip())

    # Try full parse
    try:
        return json.loads(clean)
    except json.JSONDecodeError:
        pass

    # Try to find and close truncated JSON
    match = re.search(r'\{', clean)
    if not match:
        return {}

    text = clean[match.start():]

    # Trim trailing incomplete values
    text = re.sub(r',\s*"[^"]*$', '', text)
    text = re.sub(r',\s*$', '', text)
    text = re.sub(r':\s*"[^"]*$', ': null', text)
    text = re.sub(r':\s*$', ': null', text)

    # Count and close open brackets
    opens = []
    in_str = False
    esc = False
    closers = {'[': ']', '{': '}'}
    for c in text:
        if esc:
            esc = False
            continue
        if c == '\\':
            esc = True
            continue
        if c == '"':
            in_str = not in_str
            continue
        if in_str:
            continue
        if c in ('{', '['):
            opens.append(c)
        elif c == '}' and opens and opens[-1] == '{':
            opens.pop()
        elif c == ']' and opens and opens[-1] == '[':
            opens.pop()

    suffix = ''.join(closers[o] for o in reversed(opens))
    try:
        return json.loads(text + suffix)
    except json.JSONDecodeError:
        return {}


def generate_map_html(brief_id: str) -> str:
    """Generate a standalone Leaflet.js map HTML for the intel brief."""
    engine = get_db()

    with engine.connect() as conn:
        brief = conn.execute(
            select(intel_briefs).where(intel_briefs.c.id == brief_id)
        ).mappings().first()
        if not brief:
            return "<h1>Brief not found</h1>"

        # Get events with locations
        event_rows = conn.execute(
            select(events)
            .where(events.c.lat.isnot(None))
            .where(events.c.dismissed == False)
            .order_by(events.c.last_updated.desc())
            .limit(200)
        ).mappings().all()

        # Get correlations between located events
        corr_rows = conn.execute(
            select(correlations)
            .order_by(correlations.c.confidence.desc())
            .limit(100)
        ).mappings().all()

    # Build event markers
    markers_js = []
    event_coords = {}
    for e in event_rows:
        color = CATEGORY_COLORS.get(e["category"], "#999999")
        meta = json.loads(e.get("metadata_json") or "{}")
        sources = meta.get("sources", [])
        popup = (
            f"<b>{e['summary'][:100]}</b><br>"
            f"Category: {e['category']}<br>"
            f"Sources: {', '.join(sources[:3])}<br>"
            f"Confidence: {e['confidence']:.0%}<br>"
            f"Articles: {e['article_count']}"
        ).replace("'", "\\'").replace("\n", "")

        markers_js.append(
            f"L.circleMarker([{e['lat']}, {e['lon']}], "
            f"{{radius: {min(12, 4 + e['article_count'])}, "
            f"fillColor: '{color}', color: '#333', weight: 1, "
            f"fillOpacity: 0.8}}).addTo(map).bindPopup('{popup}');"
        )
        event_coords[e["id"]] = (e["lat"], e["lon"])

    # Build correlation lines
    lines_js = []
    for c in corr_rows:
        a_coords = event_coords.get(c["event_a_id"])
        b_coords = event_coords.get(c["event_b_id"])
        if a_coords and b_coords:
            opacity = max(0.3, c["confidence"])
            weight = max(1, int(c["confidence"] * 4))
            lines_js.append(
                f"L.polyline([[{a_coords[0]},{a_coords[1]}],[{b_coords[0]},{b_coords[1]}]], "
                f"{{color: '#ff6600', weight: {weight}, opacity: {opacity:.2f}, "
                f"dashArray: '5,5'}}).addTo(map);"
            )

    # Build legend
    legend_items = "".join(
        f"<div><span style='display:inline-block;width:12px;height:12px;"
        f"background:{color};border-radius:50%;margin-right:6px'></span>{cat}</div>"
        for cat, color in CATEGORY_COLORS.items()
    )

    week_label = brief["week_start"].strftime("%Y-%m-%d") if brief["week_start"] else "?"

    return f"""<!DOCTYPE html>
<html><head>
<title>CIA Intel Map — Week of {week_label}</title>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<style>
  body {{ margin:0; background:#1a1a2e; font-family:'Courier New',monospace; color:#e0e0e0 }}
  #map {{ width:100%; height:80vh }}
  .header {{ padding:10px 20px; background:#16213e; border-bottom:2px solid #0f3460 }}
  .header h1 {{ margin:0; color:#e94560; font-size:1.4em }}
  .header p {{ margin:2px 0; font-size:0.85em; color:#a0a0a0 }}
  .legend {{ position:absolute; bottom:30px; right:10px; background:rgba(22,33,62,0.9);
    padding:10px 14px; border-radius:6px; z-index:1000; font-size:0.8em }}
  .stats {{ padding:8px 20px; background:#0f3460; display:flex; gap:30px; font-size:0.85em }}
  .stats span {{ color:#e94560; font-weight:bold }}
</style>
</head><body>
<div class="header">
  <h1>BASEMENT PRODUCTIONS — CIA INTELLIGENCE MAP</h1>
  <p>Week of {week_label} | CLASSIFIED — FOR INTERNAL USE ONLY</p>
</div>
<div class="stats">
  <div>Events: <span>{len(event_rows)}</span></div>
  <div>Correlations: <span>{len(lines_js)}</span></div>
  <div>Total Events (DB): <span>{brief.get('total_events', '?')}</span></div>
</div>
<div id="map"></div>
<div class="legend">{legend_items}</div>
<script>
var map = L.map('map', {{zoomControl:true}}).setView([20, 0], 2);
L.tileLayer('https://{{s}}.basemaps.cartocdn.com/dark_all/{{z}}/{{x}}/{{y}}{{r}}.png', {{
  attribution: '&copy; OpenStreetMap &copy; CARTO',
  maxZoom: 19
}}).addTo(map);
{"".join(markers_js)}
{"".join(lines_js)}
</script>
</body></html>"""


def generate_report_html(brief_id: str) -> str:
    """Generate full HTML intel report with embedded map."""
    engine = get_db()

    with engine.connect() as conn:
        brief = conn.execute(
            select(intel_briefs).where(intel_briefs.c.id == brief_id)
        ).mappings().first()

    if not brief:
        return "<h1>Brief not found</h1>"

    brief_data = json.loads(brief.get("brief_json") or "{}")

    # Handle raw_brief (code-fenced/truncated AI response)
    if "raw_brief" in brief_data and "executive_summary" not in brief_data:
        brief_data = _parse_raw_brief(brief_data["raw_brief"])

    week_label = brief["week_start"].strftime("%Y-%m-%d") if brief["week_start"] else "?"

    # Build sections
    exec_summary = brief_data.get("executive_summary", "No executive summary available.")
    if isinstance(exec_summary, dict):
        exec_summary = "</p><p>".join(exec_summary.values())
    elif isinstance(exec_summary, list):
        exec_summary = "</p><p>".join(exec_summary)

    key_devs = brief_data.get("key_developments", [])
    key_devs_html = ""
    for d in key_devs[:10]:
        if isinstance(d, dict):
            raw_cat = d.get("category", "political")
            # Normalize "MILITARY / POLITICAL" -> "military"
            badge_cat = raw_cat.split("/")[0].strip().lower().replace(" ", "_")
            sig = d.get("significance", "")
            sig_html = f"<span class='sig'>SIG: {sig}/10</span>" if sig else ""
            conf = d.get("confidence")
            conf_html = f" | Confidence: {conf:.0%}" if isinstance(conf, (int, float)) else ""
            sources = d.get("sources", [])
            sources_html = (
                f"<div class='sources-list'>Sources: {', '.join(sources)}</div>"
                if sources else ""
            )
            watch = " [WATCH]" if d.get("watch_flag") else ""
            key_devs_html += (
                f"<div class='dev-card'>"
                f"<span class='badge {badge_cat}'>{raw_cat}</span>{sig_html}"
                f"<b>{d.get('headline', '')}{watch}</b>{conf_html}"
                f"<p>{d.get('analysis', d.get('summary', ''))}</p>"
                f"{sources_html}</div>"
            )
        elif isinstance(d, str):
            key_devs_html += f"<div class='dev-card'><p>{d}</p></div>"

    threat_matrix = brief_data.get("threat_matrix", "")
    if isinstance(threat_matrix, list):
        threat_matrix = "<ul>" + "".join(f"<li>{t}</li>" for t in threat_matrix) + "</ul>"
    elif isinstance(threat_matrix, dict):
        threat_matrix = "<ul>" + "".join(
            f"<li><b>{k}</b>: {v}</li>" for k, v in threat_matrix.items()
        ) + "</ul>"

    propaganda_alerts = brief_data.get("propaganda_alerts", "")
    if isinstance(propaganda_alerts, list):
        propaganda_alerts = "<ul>" + "".join(f"<li>{p}</li>" for p in propaganda_alerts) + "</ul>"
    elif isinstance(propaganda_alerts, dict):
        propaganda_alerts = json.dumps(propaganda_alerts, indent=2)

    coverage_gaps = brief_data.get("coverage_gaps", "")
    if isinstance(coverage_gaps, list):
        coverage_gaps = "<ul>" + "".join(f"<li>{g}</li>" for g in coverage_gaps) + "</ul>"

    corr_highlights = brief_data.get("correlation_highlights", "")
    if isinstance(corr_highlights, list):
        corr_highlights = "".join(
            f"<div class='dev-card'><p>{c if isinstance(c, str) else c.get('description', json.dumps(c))}</p></div>"
            for c in corr_highlights
        )
    elif isinstance(corr_highlights, dict):
        corr_highlights = json.dumps(corr_highlights, indent=2)

    prov_findings = brief_data.get("provenance_findings", "")
    if isinstance(prov_findings, list):
        prov_findings = "".join(
            f"<div class='dev-card'><p>{p if isinstance(p, str) else p.get('finding', json.dumps(p))}</p></div>"
            for p in prov_findings
        )
    elif isinstance(prov_findings, dict):
        prov_findings = "<ul>" + "".join(
            f"<li><b>{k}</b>: {v}</li>" for k, v in prov_findings.items()
        ) + "</ul>"

    outlook = brief_data.get("outlook", "")
    if isinstance(outlook, list):
        outlook = "<ul>" + "".join(f"<li>{o}</li>" for o in outlook) + "</ul>"
    elif isinstance(outlook, dict):
        outlook = "<ul>" + "".join(
            f"<li><b>{k}</b>: {v}</li>" for k, v in outlook.items()
        ) + "</ul>"

    return f"""<!DOCTYPE html>
<html><head>
<title>Black Ops / Grey Man Intel Report — {week_label}</title>
<meta charset="utf-8">
<style>
  body {{ margin:0; padding:0; background:#0d1117; color:#c9d1d9; font-family:'Courier New',monospace }}
  .container {{ max-width:900px; margin:0 auto; padding:20px 30px }}
  h1 {{ color:#e94560; border-bottom:2px solid #e94560; padding-bottom:10px }}
  h2 {{ color:#0f3460; margin-top:30px; border-left:4px solid #e94560; padding-left:10px }}
  h3 {{ color:#e94560 }}
  .classified {{ text-align:center; color:#e94560; font-size:0.9em; letter-spacing:3px; margin:20px 0 }}
  .dev-card {{ background:#161b22; border:1px solid #30363d; border-radius:6px; padding:12px 16px; margin:8px 0 }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:3px; font-size:0.75em; color:white;
    background:#333; margin-right:8px }}
  .badge.military {{ background:#DC143C }} .badge.political {{ background:#4169E1 }}
  .badge.financial {{ background:#FFD700; color:#000 }} .badge.social {{ background:#32CD32 }}
  .badge.technological {{ background:#00CED1 }} .badge.environmental {{ background:#8B4513 }}
  .badge.health {{ background:#9370DB }} .badge.materials_science {{ background:#FF6347 }}
  .badge.cosmology {{ background:#7B68EE }} .badge.physics {{ background:#00FF7F; color:#000 }}
  .sig {{ display:inline-block; margin-left:8px; font-size:0.75em; color:#e94560 }}
  .sources-list {{ font-size:0.8em; color:#8b949e; margin-top:4px }}
  .alert {{ background:#2d1b1b; border:1px solid #e94560; border-radius:6px; padding:12px 16px; margin:8px 0 }}
  .gap {{ background:#1b2d1b; border:1px solid #32CD32; border-radius:6px; padding:12px 16px; margin:8px 0 }}
  .meta {{ color:#666; font-size:0.85em; margin-top:40px; border-top:1px solid #30363d; padding-top:10px }}
  a {{ color:#58a6ff }}
  p {{ line-height:1.6 }}
</style>
</head><body>
<div class="container">
  <div class="classified">TOP SECRET // BASEMENT PRODUCTIONS // NOFORN</div>
  <h1>BLACK OPS / GREY MAN INTEL REPORT</h1>
  <p>Week of {week_label} | Events: {brief.get('total_events', '?')} | Correlations: {brief.get('total_correlations', '?')}</p>

  <h2>EXECUTIVE SUMMARY</h2>
  <p>{exec_summary}</p>

  <h2>KEY DEVELOPMENTS</h2>
  {key_devs_html or '<p>No key developments compiled.</p>'}

  <h2>THREAT MATRIX</h2>
  {threat_matrix or '<p>No threats identified this period.</p>'}

  <h2>PROPAGANDA WATCH</h2>
  <div class="alert">{propaganda_alerts or 'No propaganda alerts this period.'}</div>

  <h2>CORRELATION HIGHLIGHTS</h2>
  {corr_highlights or '<p>No significant correlations this period.</p>'}

  <h2>SOURCE PROVENANCE</h2>
  {prov_findings or '<p>No provenance findings this period.</p>'}

  <h2>COVERAGE GAPS</h2>
  <div class="gap">{coverage_gaps or 'No significant coverage gaps identified.'}</div>

  <h2>OUTLOOK</h2>
  <p>{outlook or 'Outlook analysis pending.'}</p>

  <div class="meta">
    <p>Generated: {_now().strftime('%Y-%m-%d %H:%M UTC')}<br>
    Cost: ${brief.get('total_cost_usd', 0):.4f}<br>
    Basement Productions CIA Department — Wiggle Worm Media LLC</p>
  </div>
</div>
</body></html>"""


def generate_x_thread(brief_id: str) -> list[str]:
    """Generate an X thread from the intel brief."""
    engine = get_db()

    with engine.connect() as conn:
        brief = conn.execute(
            select(intel_briefs).where(intel_briefs.c.id == brief_id)
        ).mappings().first()

    if not brief:
        return ["Brief not found"]

    brief_data = json.loads(brief.get("brief_json") or "{}")
    week_label = brief["week_start"].strftime("%Y-%m-%d") if brief["week_start"] else "?"

    # Try AI-generated thread
    try:
        from ai_router import route
        exec_summary = brief_data.get("executive_summary", "")
        key_devs = brief_data.get("key_developments", [])

        prompt = (
            "Convert this intelligence brief into a compelling X/Twitter thread "
            "(5-8 tweets, each under 280 chars). Use the Basement Productions CIA "
            "department persona — authoritative but with dry humor.\n\n"
            f"Week: {week_label}\n"
            f"Executive Summary: {exec_summary[:500]}\n"
            f"Key Developments: {json.dumps(key_devs[:5])[:500]}\n\n"
            "Return JSON: {\"tweets\": [str, str, ...]}"
        )
        result = route(
            task_type="draft",
            messages=[{"role": "user", "content": prompt}],
            entity="basement_productions",
        )
        content = result.get("content", "")
        import re
        match = re.search(r'\{.*\}', content, re.DOTALL)
        if match:
            parsed = json.loads(match.group(0))
            return parsed.get("tweets", [])
    except Exception:
        pass

    # Fallback: simple thread
    tweets = [
        f"WEEKLY INTEL BRIEF — {week_label}\n\nBasement Productions CIA Dept reporting. "
        f"{brief.get('total_events', '?')} events tracked across {32} sources.\n\nThread 🧵",
    ]
    key_devs = brief_data.get("key_developments", [])
    for d in key_devs[:5]:
        if isinstance(d, dict):
            tweets.append(f"[{d.get('category', '?').upper()}] {d.get('headline', '')[:240]}")

    tweets.append(
        "Full report available to subscribers. Stay informed, stay skeptical.\n\n"
        "— Basement Productions CIA Dept"
    )
    return tweets
