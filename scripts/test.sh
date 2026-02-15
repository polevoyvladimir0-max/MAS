#!/bin/bash
set -e

COMPOSE_FILE="infrastructure/docker-compose.yml"
export COMPOSE_PROJECT_NAME=mas

echo "Starting test infrastructure..."
docker compose -f "$COMPOSE_FILE" up -d postgres redis minio
echo "Waiting for services..."
sleep 5

echo "Running backend tests..."
cd backend && pytest tests/ -v --tb=short
cd ..

echo "Running worker tests..."
pytest workers/tests/ -v --tb=short

echo "All tests passed!"
