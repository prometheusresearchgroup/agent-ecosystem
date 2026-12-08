# Basement Productions — Newsroom Vision (ON ICE)

## Concept
Consumer-facing intelligence media platform powered by CIA Intel aggregation engine.
Users select topics of interest and receive auto-generated, approval-gated content
across multiple formats: articles, podcasts, newscasts, and an interactive intelligence map.

**Key principle:** Jonathan approves the story (no hallucinations), then everything
downstream — article, podcast, newscast segment, map updates — is auto-generated.

## Content Formats
| Format | Description | Generation |
|--------|-------------|------------|
| Articles | Written intelligence briefs per topic/event | AI-drafted from approved events |
| Podcasts | Audio deep-dives on key developments | TTS from approved scripts |
| Newscasts | Video/audio news segments | AI-generated broadcast format |
| Interactive Map | Leaflet.js heatmap with drill-down | Live from CIA Intel event data |

## User Experience
- **Topic selection**: Users pick interests (geopolitics, military, finance, science, etc.)
  maps to CIA Intel EVENT_CATEGORIES + custom sub-topics
- **Personalized feed**: Filtered by user topics, sorted by significance/recency
- **Map view**: Global heatmap (event density) → zoom into granular connections
  - Cluster markers at world view
  - Individual events + correlation lines at zoom
  - Click-through to full article/analysis
- **Podcast player**: Per-topic or daily digest audio
- **Newscast**: Daily/weekly video-style broadcast (AI anchor reading approved copy)

## Approval Flow
```
CIA Intel pipeline runs daily
    → Events + correlations + brief compiled
    → Jonathan reviews in Approval Hub
    → APPROVED stories enter content generation
        → Article auto-generated (Claude draft)
        → Podcast script generated → TTS
        → Newscast script generated → video/audio
        → Map updated with approved events
    → Published to website + mobile app
    → Push notifications to users by topic
```

## Platform Architecture (Scaffold)
```
Productivity Tools/Newsroom/          # Future service (port TBD)
  main.py                             # FastAPI app
  db/
    schema.py                         # users, subscriptions, content_items, playlists
    session.py
  routers/
    feed.py                           # Personalized content feed API
    topics.py                         # Topic management (user preferences)
    map_api.py                        # Map data API (heatmap tiles, event clusters)
    podcasts.py                       # Podcast feed + streaming
    newscasts.py                      # Newscast segments
    auth.py                           # User auth (signup/login/JWT)
  services/
    content_generator.py              # Approved event → article/podcast/newscast
    podcast_producer.py               # Script → TTS → audio file
    newscast_producer.py              # Script → video/audio broadcast
    map_service.py                    # Heatmap tile generation, cluster logic
    notification.py                   # Push notifications by topic
    subscription.py                   # User topic subscription management
  static/
    app/                              # Web app (or separate repo)
  mobile/                             # React Native or Flutter (separate repo)
```

## Database Schema (Sketch)
```sql
-- Users
users (id, email, display_name, created_at, preferences_json)

-- Topic subscriptions
subscriptions (id, user_id, category, sub_topic, notify_push, notify_email)

-- Published content (approved + auto-generated)
content_items (id, event_id, brief_id, format [article|podcast|newscast],
               title, body_html, audio_url, video_url, script_text,
               category, significance, status [generating|published|archived],
               approved_at, published_at, generated_cost_usd)

-- Podcast episodes
podcasts (id, title, description, audio_url, duration_sec,
          content_item_ids_json, published_at)

-- Newscast segments
newscasts (id, title, script, audio_url, video_url,
           duration_sec, published_at)

-- User engagement (for future recommendation tuning)
engagement (id, user_id, content_item_id, action [view|listen|share|save],
            duration_sec, created_at)
```

## Integration with Existing Services
| Service | Role |
|---------|------|
| CIA Intel (8102) | Source engine — events, correlations, briefs, map data |
| Approval Hub (8096) | Gate — Jonathan approves stories before generation |
| Content Pipeline (8098) | Publishing workflow — approved → generate → publish |
| AI Router | All AI generation (articles, scripts, summaries) |
| Memory Cortex (8101) | Historical context for richer articles |
| EZ Rendering (8092) | HTML report rendering if needed |

## Map Heatmap Design
- **World view (zoom 2-4)**: Heatmap overlay (event density by region)
- **Region view (zoom 5-7)**: Cluster markers with count badges
- **City view (zoom 8-12)**: Individual event markers, correlation lines visible
- **Event detail (click)**: Popup with summary, significance, sources, link to article
- **Correlation drill-down**: Click correlation line → see evidence, connected events
- **Filters**: By category, time range, significance threshold, confidence level
- **Live updates**: WebSocket or SSE for real-time event additions

## TTS / Newscast Options (Research Later)
- ElevenLabs API (high quality, per-character cost)
- OpenAI TTS (good quality, lower cost)
- Coqui / XTTS (self-hosted, $0 after setup)
- For newscasts: AI avatar (HeyGen, Synthesia) or audio-only with graphics

## Revenue Model Ideas (Jonathan's Call)
- Free tier: daily digest, limited map
- Premium: full map access, podcast library, push alerts, newscast archive
- Enterprise: API access, custom topic tracking, white-label

## Open Questions
- [ ] Web framework: Next.js / Nuxt / SvelteKit?
- [ ] Mobile: React Native vs Flutter vs PWA-first?
- [ ] TTS provider selection (cost vs quality)
- [ ] Newscast: audio-only or AI video avatar?
- [ ] Monetization model (Jonathan's decision)
- [ ] Domain: news.basement.productions? separate brand?
- [ ] User auth: OAuth (Google/Apple) or email/password or both?

## Priority When We Return
1. Map heatmap API (builds on existing CIA Intel /events/map-data)
2. Content auto-generation pipeline (event → article)
3. Podcast producer (script → TTS)
4. Web app shell (feed + map + player)
5. User auth + topic subscriptions
6. Mobile app
7. Newscast producer
