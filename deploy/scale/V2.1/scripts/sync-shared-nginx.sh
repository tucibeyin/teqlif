#!/bin/bash
# sync-shared-nginx.sh — 00-shared/ nginx config'ini tüm nginx node'larına dağıtır
#
# Kullanım: ./sync-shared-nginx.sh
#
# Neden bu script var?
#   sync_nginx() (teqlif-restart.sh) 00-* dizinlerine kasıtlı dokunmaz (ADR-16/ADR-17):
#   00-shared/ bootstrap-only olarak tasarlanmıştır ve proje bazlı sync'ten bağımsız tutulur.
#   00-blocklist.conf'a acil kalıcı IP eklenince commit + push'tan sonra bu script çalıştırılır.
#
# Çalıştırma zamanı: lokal makina (SSH erişimi olan geliştirici ortamı)
# Önkoşul: her node'da git pull --ff-only zaten yapılmış olmalı

set -euo pipefail

NODES=(node1 node2 node3 node4 node5 nodeData)

ok=0; fail=0

for node in "${NODES[@]}"; do
    printf "[%s] syncing 00-shared/... " "$node"
    if ssh "$node" 'sudo bash -s' <<'REMOTE'
set -e
REPO=/var/www/teqlif.com
NODE_NAME=$(hostname -s)
SRC="${REPO}/deploy/scale/V2.1/${NODE_NAME}/resources/nginx/conf.d/00-shared"
if [[ ! -d "$SRC" ]]; then
    echo "SKIP (00-shared/ yok: ${SRC})"
    exit 0
fi
mkdir -p /etc/nginx/conf.d/00-shared
cp "${SRC}"/*.conf /etc/nginx/conf.d/00-shared/ 2>/dev/null || true
nginx -t 2>/dev/null && systemctl reload nginx
REMOTE
    then
        printf "OK\n"; (( ok++ )) || true
    else
        printf "FAIL\n"; (( fail++ )) || true
    fi
done

echo ""
echo "Tamamlandı: ${ok} OK, ${fail} FAIL"
(( fail == 0 ))
