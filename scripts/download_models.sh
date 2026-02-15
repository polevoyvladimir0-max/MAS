#!/bin/bash
set -euo pipefail

# ── Download AI models for Phase 4B providers ─────────────────────────────
# Usage:
#   ./scripts/download_models.sh           # download all
#   ./scripts/download_models.sh whisper   # only whisper
#   ./scripts/download_models.sh llm       # only LLM

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
fail()  { echo -e "${RED}[FAIL]${NC} $1"; exit 1; }

# ── Configuration ──────────────────────────────────────────────────────────

MODELS_DIR="${MODELS_DIR:-./models}"
WHISPER_DIR="${MODELS_DIR}/whisper"
LLM_DIR="${MODELS_DIR}/llm"

# faster-whisper model (CTranslate2 format)
WHISPER_MODEL_SIZE="${WHISPER_MODEL_SIZE:-medium}"
WHISPER_REPO="Systran/faster-whisper-${WHISPER_MODEL_SIZE}"

# LLM model (GGUF format)
LLM_REPO="Qwen/Qwen2.5-7B-Instruct-GGUF"
LLM_FILE="qwen2.5-7b-instruct-q4_k_m.gguf"

# ── Helpers ────────────────────────────────────────────────────────────────

check_huggingface_cli() {
    if ! command -v huggingface-cli &>/dev/null; then
        fail "huggingface-cli not found. Install: pip install huggingface-hub"
    fi
}

# ── Download Whisper ───────────────────────────────────────────────────────

download_whisper() {
    info "Downloading faster-whisper model: ${WHISPER_MODEL_SIZE}"
    info "  Repo: ${WHISPER_REPO}"
    info "  Target: ${WHISPER_DIR}/${WHISPER_MODEL_SIZE}"

    mkdir -p "${WHISPER_DIR}"

    check_huggingface_cli

    huggingface-cli download "${WHISPER_REPO}" \
        --local-dir "${WHISPER_DIR}/${WHISPER_MODEL_SIZE}" \
        --local-dir-use-symlinks False

    if [ -d "${WHISPER_DIR}/${WHISPER_MODEL_SIZE}" ]; then
        SIZE=$(du -sh "${WHISPER_DIR}/${WHISPER_MODEL_SIZE}" | cut -f1)
        info "Whisper model downloaded: ${SIZE}"
    else
        fail "Whisper model download failed"
    fi
}

# ── Download LLM ───────────────────────────────────────────────────────────

download_llm() {
    info "Downloading LLM model: ${LLM_FILE}"
    info "  Repo: ${LLM_REPO}"
    info "  Target: ${LLM_DIR}/${LLM_FILE}"

    mkdir -p "${LLM_DIR}"

    check_huggingface_cli

    huggingface-cli download "${LLM_REPO}" "${LLM_FILE}" \
        --local-dir "${LLM_DIR}" \
        --local-dir-use-symlinks False

    if [ -f "${LLM_DIR}/${LLM_FILE}" ]; then
        SIZE=$(du -sh "${LLM_DIR}/${LLM_FILE}" | cut -f1)
        info "LLM model downloaded: ${SIZE}"
    else
        fail "LLM model download failed"
    fi
}

# ── Main ───────────────────────────────────────────────────────────────────

TARGET="${1:-all}"

info "Models directory: ${MODELS_DIR}"

# ── Download VAD ───────────────────────────────────────────────────────────

download_vad() {
    info "Downloading Silero VAD model for offline use..."
    mkdir -p "${MODELS_DIR}/vad"

    python3 -c "
import torch
torch.hub.load('snakers4/silero-vad', 'silero_vad', force_reload=True, trust_repo=True)
print('Silero VAD cached in torch hub cache')
# Also copy to local dir for VAD_MODEL_DIR
import shutil, os
hub_dir = os.path.join(torch.hub.get_dir(), 'snakers4_silero-vad_master')
if os.path.isdir(hub_dir):
    for f in os.listdir(hub_dir):
        src = os.path.join(hub_dir, f)
        dst = os.path.join('${MODELS_DIR}/vad', f)
        if os.path.isfile(src):
            shutil.copy2(src, dst)
    print('Silero VAD copied to ${MODELS_DIR}/vad')
"

    if [ -d "${MODELS_DIR}/vad" ]; then
        info "VAD model downloaded"
    else
        warn "VAD model download may have failed — check manually"
    fi
}

# ── Main ───────────────────────────────────────────────────────────────────

case "$TARGET" in
    whisper)
        download_whisper
        ;;
    llm)
        download_llm
        ;;
    vad)
        download_vad
        ;;
    all)
        download_whisper
        echo ""
        download_llm
        echo ""
        download_vad
        ;;
    *)
        fail "Unknown target: $TARGET. Use: whisper, llm, vad, or all"
        ;;
esac

echo ""
info "Done! Model files:"
find "${MODELS_DIR}" -type f -name "*.bin" -o -name "*.gguf" -o -name "*.json" 2>/dev/null | head -20
echo ""
info "To use models, set env vars:"
info "  WHISPER_MODELS_DIR=${WHISPER_DIR}"
info "  LLM_MODEL_PATH=${LLM_DIR}/${LLM_FILE}"
