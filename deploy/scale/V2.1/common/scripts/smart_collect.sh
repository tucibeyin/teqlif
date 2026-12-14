#!/usr/bin/env bash
# NVMe ve SATA/HDD SMART metriklerini Prometheus textfile_collector formatında üretir.
# Her 15 dakikada teqlif-smart-collect.timer tarafından çalıştırılır.
# Gerektirir: smartctl (smartmontools), jq
# Çalıştırma: sudo (smartctl root gerektirir)
#
# Node bazında davranış:
#   node1  — /dev/nvme[0-9] tarar (SATA döngüsü boş geçer)
#   node2  — /dev/sd[a-z]   tarar (NVMe döngüsü boş geçer)
#   nodeData — /dev/nvme[0-9] tarar (nodeData'ya özgü script hâlâ geçerli)
set -euo pipefail

OUTDIR="/var/lib/node_exporter/textfile_collector"
TMPFILE="${OUTDIR}/smartmon.prom.tmp"
OUTFILE="${OUTDIR}/smartmon.prom"

mkdir -p "${OUTDIR}"

{
  cat <<'HEADER'
# HELP smartmon_smart_passed SMART genel durum (1=ok, 0=fail)
# TYPE smartmon_smart_passed gauge
# HELP smartmon_available_spare NVMe kullanılabilir yedek yüzdesi
# TYPE smartmon_available_spare gauge
# HELP smartmon_available_spare_threshold NVMe yedek alarm eşiği
# TYPE smartmon_available_spare_threshold gauge
# HELP smartmon_percentage_used NVMe ömür tüketimi yüzdesi
# TYPE smartmon_percentage_used gauge
# HELP smartmon_media_errors_total NVMe medya hata sayısı (toplam)
# TYPE smartmon_media_errors_total counter
# HELP smartmon_temperature_celsius Disk sensör sıcaklığı (Celsius)
# TYPE smartmon_temperature_celsius gauge
# HELP smartmon_power_on_hours_total Disk toplam güç açık saat
# TYPE smartmon_power_on_hours_total counter
# HELP smartmon_reallocated_sector_ct_raw_value HDD yeniden tahsis edilmiş sektör sayısı
# TYPE smartmon_reallocated_sector_ct_raw_value gauge
# HELP smartmon_current_pending_sector_raw_value HDD bekleyen hatalı sektör sayısı
# TYPE smartmon_current_pending_sector_raw_value gauge
# HELP smartmon_offline_uncorrectable_raw_value HDD çevrimdışı düzeltilemez hata sayısı
# TYPE smartmon_offline_uncorrectable_raw_value gauge
HEADER

  # ── NVMe diskler ──────────────────────────────────────────────────────────
  for dev in /dev/nvme[0-9]; do
    [ -c "${dev}" ] || continue

    rc=0; json=$(smartctl --all --json "${dev}" 2>/dev/null) || rc=$?
    # bit 0 (1) = komut-satırı hatası, bit 1 (2) = aygıt açılamadı — gerçek disk hatası değil
    (( (rc & 3) != 0 )) && continue
    [ -z "${json}" ] && continue

    disk="${dev}"
    passed=$(echo "${json}" | jq -r '.smart_status.passed // false | if . then "1" else "0" end')
    avail_spare=$(echo "${json}" | jq -r '.nvme_smart_health_information_log.available_spare // "NaN"')
    avail_spare_thresh=$(echo "${json}" | jq -r '.nvme_smart_health_information_log.available_spare_threshold // "NaN"')
    pct_used=$(echo "${json}" | jq -r '.nvme_smart_health_information_log.percentage_used // "NaN"')
    media_errors=$(echo "${json}" | jq -r '.nvme_smart_health_information_log.media_errors // "NaN"')
    temp=$(echo "${json}" | jq -r '.temperature.current // "NaN"')
    power_on=$(echo "${json}" | jq -r '.power_on_time.hours // "NaN"')

    printf 'smartmon_smart_passed{disk="%s"} %s\n'              "${disk}" "${passed}"
    printf 'smartmon_available_spare{disk="%s"} %s\n'           "${disk}" "${avail_spare}"
    printf 'smartmon_available_spare_threshold{disk="%s"} %s\n' "${disk}" "${avail_spare_thresh}"
    printf 'smartmon_percentage_used{disk="%s"} %s\n'           "${disk}" "${pct_used}"
    printf 'smartmon_media_errors_total{disk="%s"} %s\n'        "${disk}" "${media_errors}"
    printf 'smartmon_temperature_celsius{disk="%s"} %s\n'       "${disk}" "${temp}"
    printf 'smartmon_power_on_hours_total{disk="%s"} %s\n'      "${disk}" "${power_on}"
  done

  # ── SATA/HDD diskler ──────────────────────────────────────────────────────
  # /dev/sda, /dev/sdb … — partition değil (sd[a-z] tek karakter, sda1 eşleşmez)
  for dev in /dev/sd[a-z]; do
    [ -b "${dev}" ] || continue

    rc=0; json=$(smartctl --all --json "${dev}" 2>/dev/null) || rc=$?
    # bit 0 (1) = komut-satırı hatası, bit 1 (2) = aygıt açılamadı — gerçek disk hatası değil
    (( (rc & 3) != 0 )) && continue
    [ -z "${json}" ] && continue

    disk="${dev}"
    passed=$(echo "${json}" | jq -r '.smart_status.passed // false | if . then "1" else "0" end')
    temp=$(echo "${json}" | jq -r '.temperature.current // "NaN"')
    power_on=$(echo "${json}" | jq -r '.power_on_time.hours // "NaN"')

    # ATA SMART attribute'ları: id 5=Reallocated, 197=Pending, 198=Uncorrectable
    reallocated=$(echo "${json}" | jq -r '
      .ata_smart_attributes.table // []
      | map(select(.id == 5))
      | if length > 0 then .[0].raw.value else "NaN" end')
    pending=$(echo "${json}" | jq -r '
      .ata_smart_attributes.table // []
      | map(select(.id == 197))
      | if length > 0 then .[0].raw.value else "NaN" end')
    uncorrectable=$(echo "${json}" | jq -r '
      .ata_smart_attributes.table // []
      | map(select(.id == 198))
      | if length > 0 then .[0].raw.value else "NaN" end')

    printf 'smartmon_smart_passed{disk="%s"} %s\n'                     "${disk}" "${passed}"
    printf 'smartmon_temperature_celsius{disk="%s"} %s\n'              "${disk}" "${temp}"
    printf 'smartmon_power_on_hours_total{disk="%s"} %s\n'             "${disk}" "${power_on}"
    printf 'smartmon_reallocated_sector_ct_raw_value{disk="%s"} %s\n'  "${disk}" "${reallocated}"
    printf 'smartmon_current_pending_sector_raw_value{disk="%s"} %s\n' "${disk}" "${pending}"
    printf 'smartmon_offline_uncorrectable_raw_value{disk="%s"} %s\n'  "${disk}" "${uncorrectable}"
  done
} > "${TMPFILE}"

mv "${TMPFILE}" "${OUTFILE}"
