#!/bin/bash
# Backfill all YouTube articles with verbatim transcripts.
# Uses youtube-transcript-api via Webshare residential proxy (no LLM).
# Safe to re-run — skips articles that already have [TRANSCRIPT] marker.
#
# Usage:
#   ./backfill_transcripts.sh              # Enrich unenriched only
#   ./backfill_transcripts.sh --force      # Replace ALL (including old Gemini summaries)

LOGFILE="$(dirname "$0")/backfill_transcripts.log"
CIA_URL="http://localhost:8102"
FORCE="${1:---no-force}"

log() {
    echo "$(date -u +%FT%TZ) $*" | tee -a "$LOGFILE"
}

# Health check
HEALTH=$(curl -s --max-time 5 "$CIA_URL/health" 2>/dev/null)
if ! echo "$HEALTH" | grep -q '"ok"'; then
    log "ERROR: CIA Intel not healthy. Response: $HEALTH"
    exit 1
fi

STATS=$(curl -s "$CIA_URL/youtube/stats" 2>/dev/null)
WITH=$(echo "$STATS" | python3 -c "import sys,json; print(json.load(sys.stdin).get('with_transcripts',0))" 2>/dev/null)
WITHOUT=$(echo "$STATS" | python3 -c "import sys,json; print(json.load(sys.stdin).get('without_transcripts',0))" 2>/dev/null)
TOTAL=$(echo "$STATS" | python3 -c "import sys,json; print(json.load(sys.stdin).get('total_videos',0))" 2>/dev/null)

log "Starting backfill: $WITH with transcripts, $WITHOUT without, $TOTAL total"

if [ "$FORCE" = "--force" ]; then
    log "FORCE MODE: replacing all existing transcripts/summaries"
    ENDPOINT="$CIA_URL/youtube/enrich?limit=500&force=true"
else
    if [ "$WITHOUT" = "0" ]; then
        log "All videos already have transcripts. Use --force to re-pull."
        exit 0
    fi
    ENDPOINT="$CIA_URL/youtube/enrich?limit=500&force=false"
fi

log "Kicking off enrichment..."
RESPONSE=$(curl -s -X POST "$ENDPOINT")
log "Response: $RESPONSE"

# Monitor progress
STALL=0
PREV=0
while [ $STALL -lt 10 ]; do
    sleep 15
    STATS=$(curl -s "$CIA_URL/youtube/stats" 2>/dev/null)
    CUR=$(echo "$STATS" | python3 -c "import sys,json; print(json.load(sys.stdin).get('with_transcripts',0))" 2>/dev/null)
    REM=$(echo "$STATS" | python3 -c "import sys,json; print(json.load(sys.stdin).get('without_transcripts',0))" 2>/dev/null)

    if [ -z "$CUR" ]; then
        log "  Stats unavailable, retrying..."
        continue
    fi

    log "  Progress: $CUR with transcripts, $REM remaining"

    if [ "$CUR" = "$PREV" ]; then
        STALL=$((STALL + 1))
    else
        STALL=0
    fi
    PREV="$CUR"
done

FINAL=$(curl -s "$CIA_URL/youtube/stats" 2>/dev/null)
log "Backfill complete. Final: $FINAL"
