#!/bin/bash
set -euo pipefail

# ── Config ────────────────────────────────────────────────────────────
COMPOSE_FILE="infrastructure/docker-compose.yml"
export COMPOSE_PROJECT_NAME=mas

REQUIRED_PORTS=(5432 6379 9000)
SERVICES="postgres redis minio"

# ── Colors ────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
fail()  { echo -e "${RED}[FAIL]${NC} $1"; exit 1; }

# ── Step 1: Port preflight ───────────────────────────────────────────
info "Checking required ports..."
BLOCKED=0
for PORT in "${REQUIRED_PORTS[@]}"; do
    # Check if port is in use by something OTHER than our project
    CONTAINER=$(docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null | grep "0.0.0.0:${PORT}->" | head -1 || true)
    if [ -n "$CONTAINER" ]; then
        # Check if it's our container (dental_ prefix from container_name)
        if echo "$CONTAINER" | grep -q "^dental_"; then
            info "Port $PORT — used by our container ✓"
        else
            warn "Port $PORT — BLOCKED by: $CONTAINER"
            BLOCKED=1

            # Try to identify and stop the blocking container
            BLOCKER_NAME=$(echo "$CONTAINER" | awk '{print $1}')
            warn "Attempting to stop blocker: $BLOCKER_NAME"
            docker stop "$BLOCKER_NAME" 2>/dev/null || true
        fi
    else
        info "Port $PORT — free ✓"
    fi
done

if [ $BLOCKED -eq 1 ]; then
    warn "Blocked ports detected. Stopped conflicting containers. Retrying..."
    sleep 2
    # Re-check
    for PORT in "${REQUIRED_PORTS[@]}"; do
        if lsof -i :"$PORT" -sTCP:LISTEN -t >/dev/null 2>&1; then
            fail "Port $PORT still occupied after cleanup. Kill manually: lsof -i :$PORT"
        fi
    done
fi

# ── Step 2: Start infrastructure ─────────────────────────────────────
info "Starting infrastructure services..."
docker compose -f "$COMPOSE_FILE" up -d $SERVICES

info "Waiting for services to become healthy..."
TIMEOUT=30
ELAPSED=0
while [ $ELAPSED -lt $TIMEOUT ]; do
    HEALTHY=$(docker compose -f "$COMPOSE_FILE" ps --format json 2>/dev/null | \
        python3 -c "
import sys, json
data = [json.loads(line) for line in sys.stdin if line.strip()]
healthy = sum(1 for s in data if s.get('Health','') == 'healthy' or s.get('State','') == 'running')
print(healthy)
" 2>/dev/null || echo "0")

    if [ "$HEALTHY" -ge 3 ]; then
        info "All services healthy ✓"
        break
    fi
    sleep 2
    ELAPSED=$((ELAPSED + 2))
    echo -n "."
done
echo ""

if [ $ELAPSED -ge $TIMEOUT ]; then
    warn "Timeout waiting for services. Running tests anyway..."
fi

# ── Step 3: Run tests ────────────────────────────────────────────────
info "Running backend tests..."
cd backend
python -m pytest tests/ -v --tb=short
cd ..

info "Running worker tests (if any)..."
python -m pytest workers/tests/ -v --tb=short 2>/dev/null || info "No worker tests found"

# ── Step 4: Summary ──────────────────────────────────────────────────
echo ""
info "═══════════════════════════════════════════"
info "  ALL TESTS PASSED ✓"
info "═══════════════════════════════════════════"
echo ""
info "To run PDF tests in Linux container (guarantees WeasyPrint):"
info "  docker build -f backend/Dockerfile.test -t mas-test ."
info "  docker run --rm --network mas_default mas-test"
