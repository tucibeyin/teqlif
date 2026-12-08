#!/usr/bin/env bash
# model_sync.sh — ML eğitim sonrası model dosyalarını rsync ile hedef node'a aktarır.
#
# Çağıran  : worker.py _sync_models_to_target() (MODEL_SYNC_TARGET set olduğunda)
# Kaynak   : /var/www/teqlif.com/backend/.model_cache/  +  /var/www/teqlif.com/models/
# Hedef    : MODEL_SYNC_TARGET env (örn: 10.10.0.1) — aynı dizinler
#
# Ön koşul : SSH key-based auth; hedef node authorized_keys'e kaynak public key eklenmiş olmalı.
#            Bootstrap: ssh-copy-id -i ~/.ssh/id_ed25519.pub tucibeyin@${MODEL_SYNC_TARGET}

set -euo pipefail

# ── Config ───────────────────────────────────────────────────────────────────
TARGET_HOST="${MODEL_SYNC_TARGET:-}"
SSH_USER="${MODEL_SYNC_USER:-tucibeyin}"
SSH_OPTS="-o StrictHostKeyChecking=no -o ConnectTimeout=10 -o BatchMode=yes"
REPO_ROOT="/var/www/teqlif.com"
MODEL_CACHE_DIR="${REPO_ROOT}/backend/.model_cache"
MODELS_DIR="${REPO_ROOT}/models"

log() { echo "[$(date -u +%H:%M:%SZ)] [model_sync] $*"; }

if [[ -z "${TARGET_HOST}" ]]; then
    log "HATA: MODEL_SYNC_TARGET set edilmemiş, çıkılıyor"
    exit 1
fi

log "Başladı → ${SSH_USER}@${TARGET_HOST}"

# ── 1. .model_cache (item2vec, bpr, kmeans, quality) ─────────────────────────
if [[ -d "${MODEL_CACHE_DIR}" ]]; then
    rsync -az --checksum \
        -e "ssh ${SSH_OPTS}" \
        "${MODEL_CACHE_DIR}/" \
        "${SSH_USER}@${TARGET_HOST}:${MODEL_CACHE_DIR}/"
    log ".model_cache sync tamamlandı"
else
    log "UYARI: ${MODEL_CACHE_DIR} bulunamadı, atlanıyor"
fi

# ── 2. models/ (churn_model.pkl) ─────────────────────────────────────────────
if [[ -d "${MODELS_DIR}" ]]; then
    rsync -az --checksum \
        -e "ssh ${SSH_OPTS}" \
        "${MODELS_DIR}/" \
        "${SSH_USER}@${TARGET_HOST}:${MODELS_DIR}/"
    log "models/ sync tamamlandı"
else
    log "UYARI: ${MODELS_DIR} bulunamadı, atlanıyor"
fi

log "Tamamlandı → ${SSH_USER}@${TARGET_HOST}"
