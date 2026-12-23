#!/bin/bash
# /usr/local/sbin/teqlif-restart
#
# Her node'da ne yapılır:
#   node1    — git pull → pip sync → servis güncelle → alembic + sync → teqlif + workers restart
#   node2    — git pull (backup node, uygulama yok)
#   node3    — git pull; --livekit ile LiveKit restart (aktif yayınları keser)
#   node4    — git pull; --livekit ile LiveKit restart (aktif yayınları keser)
#   node5    — git pull → pip sync → servis güncelle → alembic + sync → teqlif-staging + workers restart
#   node6    — git pull → teqlif-ai-proxy restart
#   nodeData — git pull → pip sync → servis güncelle → tracking + worker restart
#              Data plane: CH (lokal) + PG (node1 WireGuard) + ML eğitim + lambda precompute
#
# Kullanım:
#   sudo teqlif-restart              # normal restart
#   sudo teqlif-restart --livekit    # node3/node4'te LiveKit'i de restart et

set -uo pipefail

REPO=/var/www/teqlif.com
NODE=$(hostname -s)

GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
log()  { echo -e "${GREEN}▶ [teqlif-restart]${NC} $*"; }
warn() { echo -e "${YELLOW}⚠ [teqlif-restart]${NC} $*"; }
err()  { echo -e "${RED}✖ [teqlif-restart]${NC} $*" >&2; exit 1; }

RESTART_LIVEKIT=false
FORCE_AGENT_SYNC=false
for arg in "$@"; do
  case $arg in
    --livekit)           RESTART_LIVEKIT=true ;;
    --force-agent-sync)  FORCE_AGENT_SYNC=true ;;
    *) err "Bilinmeyen flag: $arg  (kullanım: teqlif-restart [--livekit] [--force-agent-sync])" ;;
  esac
done

# ── 1. git pull ───────────────────────────────────────────────────────────────
log "git pull — $REPO"
cd "$REPO"
BEFORE=$(git rev-parse HEAD)
su -s /bin/bash tucibeyin -c "cd $REPO && git pull --ff-only" 2>&1 || err "git pull başarısız — önce merge conflict'i çöz"
AFTER=$(git rev-parse HEAD)

if [ "$BEFORE" = "$AFTER" ]; then
  log "Kod değişmemiş ($(git rev-parse --short HEAD))"
else
  log "Güncellendi: $(git rev-parse --short "$BEFORE")..$(git rev-parse --short "$AFTER")"
  git log --oneline "$BEFORE..$AFTER"
fi

# ── 2. pip sync (requirements değişmişse) ─────────────────────────────────────
pip_sync() {
  local reqs="$REPO/backend/requirements.txt"
  if [ "$BEFORE" != "$AFTER" ] && git diff --name-only "$BEFORE" "$AFTER" 2>/dev/null | grep -q "requirements.txt"; then
    log "requirements.txt değişti — pip install..."
    "$REPO/.venv/bin/pip" install -q -r "$reqs"
  fi
}

# ── 2b. agent sync (deploy/scale/V2.1/teqlif-agent/ veya cluster.yaml değişmişse) ─
agent_sync() {
  local agent_src="$REPO/deploy/scale/V2.1/teqlif-agent"
  local cluster_src="$REPO/deploy/scale/V2.1/cluster.yaml"
  local agent_dst="/opt/teqlif-agent"

  local changed=false
  if $FORCE_AGENT_SYNC; then
    changed=true
  elif [ "$BEFORE" != "$AFTER" ]; then
    git diff --name-only "$BEFORE" "$AFTER" 2>/dev/null \
      | grep -qE '^deploy/scale/V2\.1/(teqlif-agent/|cluster\.yaml)' \
      && changed=true
  fi
  # Double-pull koruması: BEFORE==AFTER olsa bile deploy hash farklıysa sync yap
  if ! $changed && [ -d "$agent_dst" ]; then
    local deployed_hash=""
    [ -f "$agent_dst/.git_hash" ] && deployed_hash=$(cat "$agent_dst/.git_hash")
    [ "$deployed_hash" != "$AFTER" ] && changed=true
    # Restart script'in kendisi de farklıysa sync gerekir
    local self_src="$REPO/deploy/scale/V2.1/scripts/teqlif-restart.sh"
    if ! diff -q "$self_src" /usr/local/sbin/teqlif-restart >/dev/null 2>&1; then
      changed=true
    fi
  fi

  # Polkit kuralı her zaman sync et — NoNewPrivileges=true sebebiyle sudo çalışmaz
  local polkit_src="$REPO/deploy/scale/V2.1/teqlif-agent/setup/50-teqlif-agent.rules"
  local polkit_dst="/etc/polkit-1/rules.d/50-teqlif-agent.rules"
  if [ -f "$polkit_src" ] && ! diff -q "$polkit_src" "$polkit_dst" >/dev/null 2>&1; then
    mkdir -p /etc/polkit-1/rules.d
    install -m 644 "$polkit_src" "$polkit_dst"
    changed=true
    log "Polkit kuralı güncellendi → $polkit_dst"
  fi

  # teqlif-agent kullanıcısı systemd-journal grubunda değilse ekle (journalctl okuma için)
  if id teqlif-agent &>/dev/null && ! id -nG teqlif-agent | grep -qw systemd-journal; then
    usermod -aG systemd-journal teqlif-agent || true
    log "teqlif-agent → systemd-journal grubuna eklendi"
  fi

  # CrowdSec sshd-logs parser: yeni Ubuntu'da process adı sshd-session, eski parser sadece sshd'ye bakar
  local cs_parser="/etc/crowdsec/parsers/s01-parse/sshd-logs.yaml"
  if [ -f "$cs_parser" ] && grep -q "program == 'sshd'" "$cs_parser"; then
    sed -i "s/evt.Parsed.program == 'sshd'/evt.Parsed.program in ['sshd', 'sshd-session']/" "$cs_parser"
    systemctl restart crowdsec 2>/dev/null || true
    log "CrowdSec sshd parser güncellendi (sshd-session desteği eklendi)"
  fi

  # CrowdSec profiles.yaml: LAPI profil politikaları (nodeMonitor'de geçerli)
  local profiles_src="$REPO/deploy/scale/V2.1/${NODE}/resources/crowdsec/profiles.yaml"
  local profiles_dst="/etc/crowdsec/profiles.yaml"
  if [ -f "$profiles_src" ] && [ -f "$profiles_dst" ] && ! diff -q "$profiles_src" "$profiles_dst" >/dev/null 2>&1; then
    cp "$profiles_src" "$profiles_dst"
    systemctl reload crowdsec 2>/dev/null || systemctl restart crowdsec 2>/dev/null || true
    log "CrowdSec profiles.yaml güncellendi (${NODE})"
  fi

  # schedule.yaml her zaman sync et — code değişikliğinden bağımsız
  local sched_src="$REPO/deploy/scale/V2.1/schedule.yaml"
  if ! diff -q "$sched_src" "$agent_dst/schedule.yaml" >/dev/null 2>&1; then
    cp "$sched_src" "$agent_dst/schedule.yaml"
    chown teqlif-agent:teqlif-agent "$agent_dst/schedule.yaml"
    changed=true
    log "schedule.yaml güncellendi → /opt/teqlif-agent/schedule.yaml"
  fi

  # Node-specific config: configs/$NODE.yaml → /etc/teqlif-agent/config.yaml
  local config_src="$agent_src/configs/$NODE.yaml"
  local config_dst="/etc/teqlif-agent/config.yaml"
  if [ -f "$config_src" ] && ! diff -q "$config_src" "$config_dst" >/dev/null 2>&1; then
    cp "$config_src" "$config_dst"
    chown teqlif-agent:teqlif-agent "$config_dst" 2>/dev/null || true
    changed=true
    log "teqlif-agent config güncellendi → $config_dst"
  fi

  # teqlif-agent env — secrets repoya girmez; her node kendi kaynağından okur.
  local env_dst="/etc/teqlif-agent/env"

  # Telegram tokens — .env.monitor'dan senkronize et (nodeMonitor)
  # Her node bu bloğu çalıştırır ama dosya yalnızca nodeMonitor'da mevcut olur.
  local _monitor_env="/project/teqlif/config/.env.monitor"
  if [ -f "$_monitor_env" ]; then
    mkdir -p /etc/teqlif-agent
    touch "$env_dst" 2>/dev/null || true
    for _var in TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID \
                STAGING_TELEGRAM_BOT_TOKEN STAGING_TELEGRAM_CHAT_ID; do
      local _val
      _val=$(grep "^${_var}=" "$_monitor_env" 2>/dev/null | head -1 | cut -d= -f2-)
      [ -z "$_val" ] && continue
      if grep -q "^${_var}=" "$env_dst" 2>/dev/null; then
        local _cur
        _cur=$(grep "^${_var}=" "$env_dst" | head -1 | cut -d= -f2-)
        if [ "$_cur" != "$_val" ]; then
          sed -i "s|^${_var}=.*|${_var}=${_val}|" "$env_dst"
          changed=true
          log "teqlif-agent env güncellendi: ${_var}"
        fi
      else
        echo "${_var}=${_val}" >> "$env_dst"
        changed=true
        log "teqlif-agent env eklendi: ${_var}"
      fi
    done
    chown teqlif-agent:teqlif-agent "$env_dst" 2>/dev/null || true
    chmod 640 "$env_dst"
  fi

  # Redis env — REDIS_URL yoksa yerel secrets'tan otomatik doldur.
  if ! grep -qE "^(REDIS_URL|CORE_REDIS_URL)=redis://:.+@" "$env_dst" 2>/dev/null; then
    local _redis_url=""
    # node1: .env.production (REDIS_URL=redis://:pass@127.0.0.1:6379/0)
    if [ -f /project/teqlif/config/.env.production ]; then
      _redis_url=$(grep "^REDIS_URL=" /project/teqlif/config/.env.production 2>/dev/null \
                    | head -1 | cut -d= -f2-)
    fi
    # node2: cluster_secrets backup → CORE_REDIS_PASS → 10.10.0.1
    if [ -z "$_redis_url" ]; then
      local _bp="/project/teqlif/backups/cluster_secrets/node2/env/.env.backup"
      if [ -f "$_bp" ]; then
        local _pass
        _pass=$(grep "^CORE_REDIS_PASS=" "$_bp" 2>/dev/null | head -1 | cut -d= -f2-)
        [ -n "$_pass" ] && _redis_url="redis://:${_pass}@10.10.0.1:6379/0"
      fi
    fi
    # node3-6, nodeMonitor: .env.metrics-agent (CORE_REDIS_URL=redis://:pass@10.10.0.1:6379/0)
    if [ -z "$_redis_url" ] && [ -f /project/teqlif/config/.env.metrics-agent ]; then
      _redis_url=$(grep "^CORE_REDIS_URL=" /project/teqlif/config/.env.metrics-agent 2>/dev/null \
                    | head -1 | cut -d= -f2-)
    fi
    if [ -n "$_redis_url" ]; then
      mkdir -p /etc/teqlif-agent
      printf 'REDIS_URL=%s\n' "$_redis_url" > "$env_dst"
      chown teqlif-agent:teqlif-agent "$env_dst" 2>/dev/null || true
      chmod 640 "$env_dst"
      changed=true
      log "teqlif-agent Redis env yapılandırıldı → $env_dst"
    else
      log "teqlif-agent Redis env kaynağı bulunamadı ($NODE) — gossip-only devam"
    fi
  fi

  if $changed; then
    log "teqlif-agent kodu güncellendi — /opt/teqlif-agent sync ediliyor..."
    rsync -a --exclude '__pycache__' --exclude '*.pyc' \
          --exclude 'configs/' --exclude 'setup/' \
          "$agent_src/" "$agent_dst/"
    cp "$cluster_src" "$agent_dst/cluster.yaml"
    echo "$AFTER" > "$agent_dst/.git_hash"
    chown -R teqlif-agent:teqlif-agent "$agent_dst"
    systemctl restart teqlif-agent.service
    log "teqlif-agent yeniden başlatıldı"
    # Script kendini de günceller — sonraki çalışmada yeni versiyon kullanılır
    local self_src="$REPO/deploy/scale/V2.1/scripts/teqlif-restart.sh"
    if ! diff -q "$self_src" /usr/local/sbin/teqlif-restart >/dev/null 2>&1; then
      cp "$self_src" /usr/local/sbin/teqlif-restart.new
      chmod 755 /usr/local/sbin/teqlif-restart.new
      mv /usr/local/sbin/teqlif-restart.new /usr/local/sbin/teqlif-restart
      log "teqlif-restart scripti güncellendi (sonraki çalıştırmada aktif)"
    fi
  fi
}

# ── sync_promtail: config değiştiyse güncelle, kurulu değilse kur ────────────
sync_promtail() {
  local node_dir="$1"
  local cfg_src="$node_dir/resources/promtail/config.yml"
  local cfg_dst="/etc/promtail/config.yml"

  [ -f "$cfg_src" ] || return 0

  # Promtail kurulu değilse Grafana apt repo'dan kur
  if ! command -v promtail >/dev/null 2>&1; then
    log "Promtail kuruluyor..."
    if [ ! -f /etc/apt/sources.list.d/grafana.list ]; then
      apt-get install -y -qq gnupg
      curl -fsSL https://apt.grafana.com/gpg.key \
        | gpg --dearmor | tee /usr/share/keyrings/grafana.gpg > /dev/null
      echo "deb [signed-by=/usr/share/keyrings/grafana.gpg] https://apt.grafana.com stable main" \
        | tee /etc/apt/sources.list.d/grafana.list
      apt-get update -qq
    fi
    apt-get install -y -qq promtail
    usermod -aG systemd-journal promtail 2>/dev/null || true
    usermod -aG adm            promtail 2>/dev/null || true
    mkdir -p /etc/systemd/system/promtail.service.d
    cat > /etc/systemd/system/promtail.service.d/override.conf <<'EOF'
[Service]
SupplementaryGroups=systemd-journal adm
User=tucibeyin
EOF
    systemctl daemon-reload
    log "Promtail kuruldu"
  fi

  mkdir -p /var/lib/promtail /etc/promtail
  chown -R tucibeyin:tucibeyin /var/lib/promtail
  if ! diff -q "$cfg_src" "$cfg_dst" >/dev/null 2>&1; then
    cp "$cfg_src" "$cfg_dst"
    log "Promtail config güncellendi"
    systemctl enable promtail
    systemctl restart promtail
    log "promtail yeniden başlatıldı"
  elif ! systemctl is-active promtail >/dev/null 2>&1; then
    systemctl enable --now promtail
    log "promtail başlatıldı"
  fi
}

# ── sync_nginx: nginx conf.d/<proje>/ subdirectory'lerini /etc/nginx/conf.d/<proje>/ ile senkronize et ─
# ADR-16: Her proje kendi conf.d/<proje>/ subdirectory'sini yönetir.
# shared/ global config içindir (blocklist, güvenlik başlıkları); bootstrap kurar.
# Bu fonksiyon yalnızca repo'daki conf.d/ altındaki subdirectory'lere dokunur —
# diğer projelerin conf.d/<başka-proje>/ dizinlerine hiç karışmaz.
# nginx -t başarısız olursa YALNIZCA bu çalıştırmada değiştirilen dosyalar geri alınır.
sync_nginx() {
  local node_dir="$1"
  local conf_root="$node_dir/resources/nginx/conf.d"
  [ -d "$conf_root" ] || return 0

  local reloaded=""
  local all_updated=() all_added=()

  for src_dir in "$conf_root"/*/; do
    [ -d "$src_dir" ] || continue
    local project
    project=$(basename "$src_dir")

    # 00-shared* global config — bootstrap kurar, teqlif-restart dokunmaz.
    # Birden fazla proje aynı node'da çalışırken her proje kendi 00-shared'ini
    # güncellemeye çalışmasın; tek kaynak bootstrap scriptidir.
    [[ "$project" == 00-* ]] && continue

    local dst_dir="/etc/nginx/conf.d/$project"
    mkdir -p "$dst_dir"

    # Repo'da olmayan ama live'da olan .conf dosyalarını temizle (deleted-file cleanup)
    for live_conf in "$dst_dir"/*.conf; do
      [ -f "$live_conf" ] || continue
      local live_fname
      live_fname=$(basename "$live_conf")
      if [ ! -f "$src_dir/$live_fname" ]; then
        rm -f "$live_conf"
        log "Nginx config silindi (repo'da yok): $project/$live_fname"
        reloaded="yes"
      fi
    done

    for conf in "$src_dir"*.conf; do
      [ -f "$conf" ] || continue
      local fname dst
      fname=$(basename "$conf")
      dst="$dst_dir/$fname"
      if ! diff -q "$conf" "$dst" > /dev/null 2>&1; then
        if [ -f "$dst" ]; then
          cp "$dst" "${dst}.bak"
          all_updated+=("$dst")
        else
          all_added+=("$dst")
        fi
        cp "$conf" "$dst"
        log "Nginx config güncellendi: $project/$fname"
        reloaded="yes"
      fi
    done
  done

  if [ -n "$reloaded" ]; then
    if ! systemctl is-active nginx > /dev/null 2>&1; then
      log "Nginx config güncellendi (nginx şu an durmuş — test ve reload atlandı)"
    elif nginx -t 2>/dev/null; then
      systemctl reload nginx
      log "nginx reload tamamlandı"
      # Başarılı reload sonrası .bak dosyalarını temizle
      local f
      for f in ${all_updated[@]+"${all_updated[@]}"}; do
        rm -f "${f}.bak"
      done
    else
      warn "nginx -t başarısız — backup'tan geri yükleniyor..."
      local f
      for f in ${all_updated[@]+"${all_updated[@]}"}; do
        cp "${f}.bak" "$f"
        rm -f "${f}.bak"
      done
      for f in ${all_added[@]+"${all_added[@]}"}; do
        rm -f "$f"
      done
      nginx -t 2>/dev/null && systemctl reload nginx
      err "Nginx config hatası — restart iptal edildi"
    fi
  fi
  return 0
}

# ── sync_logrotate: logrotate conf güncel mi kontrol et ───────────────────────
sync_logrotate() {
  local src="$REPO/deploy/scale/V2.1/scripts/resources/logrotate.d/teqlif"
  local dst="/etc/logrotate.d/teqlif"
  [ -f "$src" ] || return 0
  if ! diff -q "$src" "$dst" >/dev/null 2>&1; then
    cp "$src" "$dst"
    log "logrotate güncellendi"
  fi
}

# ── sync_journald: journald kota conf güncel mi kontrol et ────────────────────
sync_journald() {
  local src="$REPO/deploy/scale/V2.1/scripts/resources/journald.conf.d/teqlif.conf"
  local dst_dir="/etc/systemd/journald.conf.d"
  local dst="${dst_dir}/teqlif.conf"
  [ -f "$src" ] || return 0
  mkdir -p "$dst_dir"
  if ! diff -q "$src" "$dst" >/dev/null 2>&1; then
    cp "$src" "$dst"
    systemctl restart systemd-journald
    journalctl --vacuum-size=200M >/dev/null 2>&1 || true
    log "journald kota güncellendi (SystemMaxUse=200M)"
  fi
}

# ── sync_services: servis dosyaları değiştiyse /etc/systemd/system/ güncelle ─
sync_services() {
  local node_dir="$1"
  local reloaded=""
  for svc in "$node_dir/systemd/"*.service "$node_dir/systemd/"*.timer; do
    [ -f "$svc" ] || continue
    local fname
    fname=$(basename "$svc")
    if ! diff -q "$svc" "/etc/systemd/system/$fname" > /dev/null 2>&1; then
      cp "$svc" "/etc/systemd/system/$fname"
      log "Servis dosyası güncellendi: $fname"
      reloaded="yes"
    fi
  done
  [ -n "$reloaded" ] && systemctl daemon-reload && log "systemctl daemon-reload tamamlandı"
  return 0
}

# ── sync_timer_overrides: systemd-overrides/ drop-in conf'larını /etc/systemd/system/ altına al ─
# node_dir/systemd-overrides/<unit>.d/<conf> → /etc/systemd/system/<unit>.d/<conf>
sync_timer_overrides() {
  local node_dir="$1"
  local overrides_dir="$node_dir/systemd-overrides"
  [ -d "$overrides_dir" ] || return 0
  local reloaded=""
  for unit_d in "$overrides_dir"/*.d; do
    [ -d "$unit_d" ] || continue
    local unit_name
    unit_name=$(basename "$unit_d")
    local dst_dir="/etc/systemd/system/${unit_name}"
    mkdir -p "$dst_dir"
    for conf in "$unit_d"/*.conf; do
      [ -f "$conf" ] || continue
      local fname dst
      fname=$(basename "$conf")
      dst="${dst_dir}/${fname}"
      if ! diff -q "$conf" "$dst" > /dev/null 2>&1; then
        cp "$conf" "$dst"
        log "Timer override güncellendi: ${unit_name}/${fname}"
        reloaded="yes"
      fi
    done
  done
  if [ -n "$reloaded" ]; then
    systemctl daemon-reload
    log "daemon-reload (timer overrides) tamamlandı"
    for unit_d in "$overrides_dir"/*.d; do
      [ -d "$unit_d" ] || continue
      local timer_unit
      timer_unit="$(basename "${unit_d%.d}")"
      systemctl restart "$timer_unit" 2>/dev/null || true
    done
  fi
  return 0
}

# ── sync_scripts: resources/scripts/ altındaki shell scriptleri /usr/local/bin/'e sync et ─
sync_scripts() {
  local node_dir="$1"
  local scripts_dir="$node_dir/resources/scripts"
  [ -d "$scripts_dir" ] || return 0
  for script in "$scripts_dir"/*.sh; do
    [ -f "$script" ] || continue
    local fname dst
    fname=$(basename "$script")
    dst="/usr/local/bin/$fname"
    if ! diff -q "$script" "$dst" > /dev/null 2>&1; then
      cp "$script" "$dst"
      chmod +x "$dst"
      log "Script güncellendi: $fname → /usr/local/bin/"
    fi
  done
  return 0
}

# ── sync_pgbouncer: pgbouncer.ini değiştiyse /etc/pgbouncer/pgbouncer.ini güncelle ─
sync_pgbouncer() {
  local node_dir="$1"
  local conf_src="$node_dir/resources/pgbouncer/pgbouncer.ini"
  [ -f "$conf_src" ] || return 0
  local conf_dst="/etc/pgbouncer/pgbouncer.ini"
  if ! diff -q "$conf_src" "$conf_dst" > /dev/null 2>&1; then
    cp "$conf_src" "$conf_dst"
    chown postgres:postgres "$conf_dst"
    chmod 640 "$conf_dst"
    log "PgBouncer config güncellendi: $conf_dst"
    if systemctl is-active pgbouncer > /dev/null 2>&1; then
      systemctl reload pgbouncer
      log "pgbouncer reload tamamlandı"
    fi
  fi
  return 0
}

# ── alembic_and_sync: migration + veri sync (deployment anında, her restart'ta değil) ─
alembic_and_sync() {
  local env_file="$1"
  log "alembic upgrade head..."
  systemd-run \
    --uid=tucibeyin --gid=tucibeyin \
    --wait --collect \
    --working-directory="$REPO/backend" \
    --property="EnvironmentFile=$env_file" \
    -- "$REPO/.venv/bin/alembic" upgrade head \
    || err "alembic upgrade başarısız — restart iptal edildi"
  log "sync_main.py (kategori/lokasyon/i18n/feed cache)..."
  systemd-run \
    --uid=tucibeyin --gid=tucibeyin \
    --wait --collect \
    --working-directory="$REPO/backend" \
    --property="EnvironmentFile=$env_file" \
    -- "$REPO/.venv/bin/python" scripts/sync_main.py \
    || warn "sync_main.py hata verdi — devam ediliyor"
}

# ── 3. Tüm node'larda ortak conf sync ────────────────────────────────────────
sync_logrotate
sync_journald

# ── 4. node'a göre restart ────────────────────────────────────────────────────
case "$NODE" in

  node1)
    pip_sync
    agent_sync
    sync_promtail "$REPO/deploy/scale/V2.1/node1"
    sync_services "$REPO/deploy/scale/V2.1/node1"
    sync_timer_overrides "$REPO/deploy/scale/V2.1/node1"
    sync_nginx "$REPO/deploy/scale/V2.1/node1"
    sync_pgbouncer "$REPO/deploy/scale/V2.1/node1"
    alembic_and_sync /project/teqlif/config/.env.production
    log "teqlif.service yeniden başlatılıyor..."
    systemctl restart teqlif.service
    log "teqlif.service aktif — workerlar başlatılıyor..."
    systemctl restart teqlif-worker.service teqlif-worker-critical.service teqlif-worker-video.service
    log "Tüm servisler hazır"
    echo ""
    log "Son loglar:"
    journalctl -u teqlif.service -n 20 --no-pager
    ;;

  node2)
    agent_sync
    sync_promtail "$REPO/deploy/scale/V2.1/node2"
    sync_services "$REPO/deploy/scale/V2.1/node2"
    sync_timer_overrides "$REPO/deploy/scale/V2.1/node2"
    sync_scripts "$REPO/deploy/scale/V2.1/node2"
    # İlk defa yükleniyorsa etkinleştir
    if ! systemctl is-enabled teqlif-financial-worm.timer >/dev/null 2>&1; then
        systemctl enable --now teqlif-financial-worm.timer
    fi
    log "node2 — backup node, uygulama servisi yok. git pull tamamlandı."
    ;;

  node3|node4)
    agent_sync
    sync_promtail "$REPO/deploy/scale/V2.1/$NODE"
    sync_services "$REPO/deploy/scale/V2.1/$NODE"
    sync_timer_overrides "$REPO/deploy/scale/V2.1/$NODE"
    # VIP timer — ilk defa yükleniyorsa etkinleştir
    if ! systemctl is-enabled teqlif-redis-vip.timer >/dev/null 2>&1; then
        systemctl enable --now teqlif-redis-vip.timer
        log "teqlif-redis-vip.timer etkinleştirildi"
    elif ! systemctl is-active teqlif-redis-vip.timer >/dev/null 2>&1; then
        systemctl start teqlif-redis-vip.timer
        log "teqlif-redis-vip.timer başlatıldı"
    fi
    if $RESTART_LIVEKIT; then
      warn "LiveKit yeniden başlatılıyor — aktif yayınlar kesilecek!"
      systemctl restart teqlif-livekit.service
      log "teqlif-livekit.service hazır"
      journalctl -u teqlif-livekit.service -n 20 --no-pager
    else
      log "$NODE — LiveKit restart için: sudo teqlif-restart --livekit"
      log "git pull tamamlandı, servis restart edilmedi."
    fi
    ;;

  node5)
    pip_sync
    agent_sync
    sync_promtail "$REPO/deploy/scale/V2.1/node5"
    sync_services "$REPO/deploy/scale/V2.1/node5"
    sync_timer_overrides "$REPO/deploy/scale/V2.1/node5"
    sync_nginx "$REPO/deploy/scale/V2.1/node5"
    if ! systemctl is-enabled teqlif-redis-vip.timer >/dev/null 2>&1; then
        systemctl enable --now teqlif-redis-vip.timer
        log "teqlif-redis-vip.timer etkinleştirildi"
    elif ! systemctl is-active teqlif-redis-vip.timer >/dev/null 2>&1; then
        systemctl start teqlif-redis-vip.timer
        log "teqlif-redis-vip.timer başlatıldı"
    fi
    alembic_and_sync /project/teqlif/config/.env.staging
    log "teqlif-ai-proxy.service yeniden başlatılıyor..."
    systemctl restart teqlif-ai-proxy.service
    log "teqlif-ai-proxy.service hazır"
    log "teqlif-staging.service yeniden başlatılıyor..."
    systemctl restart teqlif-staging.service
    log "teqlif-staging.service aktif — worker'lar başlatılıyor..."
    systemctl restart teqlif-worker-staging.service teqlif-worker-critical-staging.service teqlif-worker-video-staging.service
    log "Tüm servisler hazır"
    echo ""
    log "Son loglar:"
    journalctl -u teqlif-staging.service -n 20 --no-pager
    ;;

  node6)
    agent_sync
    sync_promtail "$REPO/deploy/scale/V2.1/node6"
    sync_services "$REPO/deploy/scale/V2.1/node6"
    sync_timer_overrides "$REPO/deploy/scale/V2.1/node6"
    if ! systemctl is-enabled teqlif-redis-vip.timer >/dev/null 2>&1; then
        systemctl enable --now teqlif-redis-vip.timer
        log "teqlif-redis-vip.timer etkinleştirildi"
    elif ! systemctl is-active teqlif-redis-vip.timer >/dev/null 2>&1; then
        systemctl start teqlif-redis-vip.timer
        log "teqlif-redis-vip.timer başlatıldı"
    fi
    log "teqlif-ai-proxy.service yeniden başlatılıyor..."
    systemctl restart teqlif-ai-proxy.service
    log "teqlif-ai-proxy.service hazır"
    journalctl -u teqlif-ai-proxy.service -n 20 --no-pager
    ;;

  nodeMonitor)
    agent_sync
    sync_promtail "$REPO/deploy/scale/V2.1/nodeMonitor"
    sync_services "$REPO/deploy/scale/V2.1/nodeMonitor"
    sync_timer_overrides "$REPO/deploy/scale/V2.1/nodeMonitor"
    systemctl restart teqlif-prometheus teqlif-loki 2>/dev/null || true
    # sysctl tuning — idempotent
    nm_sysctl_src="$REPO/deploy/scale/V2.1/nodeMonitor/resources/sysctl.d/99-teqlif.conf"
    if [ -f "$nm_sysctl_src" ] && ! diff -q "$nm_sysctl_src" /etc/sysctl.d/99-teqlif.conf >/dev/null 2>&1; then
      cp "$nm_sysctl_src" /etc/sysctl.d/99-teqlif.conf
      sysctl --system >/dev/null
      log "sysctl güncellendi (vm.swappiness=$(sysctl -n vm.swappiness))"
    fi
    # MariaDB innodb tuning — idempotent
    nm_mariadb_src="$REPO/deploy/scale/V2.1/nodeMonitor/resources/mariadb.conf.d/99-teqlif.cnf"
    if [ -f "$nm_mariadb_src" ] && ! diff -q "$nm_mariadb_src" /etc/mysql/mariadb.conf.d/99-teqlif.cnf >/dev/null 2>&1; then
      cp "$nm_mariadb_src" /etc/mysql/mariadb.conf.d/99-teqlif.cnf
      systemctl restart mariadb
      log "MariaDB innodb_buffer_pool_size güncellendi"
    fi
    log "nodeMonitor — izleme node'u. git pull tamamlandı."
    ;;

  node101)
    agent_sync
    sync_promtail "$REPO/deploy/scale/V2.1/node101"
    sync_services "$REPO/deploy/scale/V2.1/node101"
    sync_scripts  "$REPO/deploy/scale/V2.1/node101"
    log "node101 — offsite-backup node, restic-rest-server ve teqlif-agent güncellendi."
    ;;

  nodeData)
    # DATA PLANE NODE — CH (lokal) + PG (node1 WireGuard) + ML eğitim + lambda precompute
    # DATABASE_URL /project/teqlif/config/.env.production'da tanımlı olmalı (node1 PG, WireGuard)
    pip_sync
    agent_sync
    sync_promtail "$REPO/deploy/scale/V2.1/nodeData"
    sync_services "$REPO/deploy/scale/V2.1/nodeData"
    sync_timer_overrides "$REPO/deploy/scale/V2.1/nodeData"
    sync_nginx "$REPO/deploy/scale/V2.1/nodeData"
    sync_scripts "$REPO/deploy/scale/V2.1/nodeData"
    # CH backup timer — ilk defa yükleniyorsa etkinleştir
    if ! systemctl is-enabled teqlif-clickhouse-backup.timer >/dev/null 2>&1; then
        systemctl enable --now teqlif-clickhouse-backup.timer
        log "teqlif-clickhouse-backup.timer etkinleştirildi"
    fi
    log "teqlif-tracking.service yeniden başlatılıyor..."
    systemctl restart teqlif-tracking.service
    log "teqlif-tracking.service aktif — worker (data plane) yeniden başlatılıyor..."
    systemctl restart teqlif-worker.service
    log "Tüm servisler hazır"
    echo ""
    log "Son loglar:"
    journalctl -u teqlif-tracking.service -n 10 --no-pager
    journalctl -u teqlif-worker.service -n 15 --no-pager
    ;;

  *)
    err "Bilinmeyen hostname: $NODE"
    ;;
esac
