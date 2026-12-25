# Cloudflare Çalışma Notları

## Hesap Transferi — 24 Aralık 2026

Eski CF hesabından yeni hesaba geçiş yapıldı.

### Yeni Hesap Bilgileri
- **Zone ID:** `7a2688b497e146ef786de3ef763ac1bb`
- **Account ID:** `a9335ba7d7896cad2eee0c3b7eed21b9`
- **Nameservers:** `achiel.ns.cloudflare.com` + `joselyn.ns.cloudflare.com`

### Yapılan Değişiklikler
- Domain aktif, mTLS (Authenticated Origin Pulls) açık
- SSL/TLS: Always HTTPS + TLS 1.3 aktif
- WAF kuralları oluşturuldu:
  1. `crowdsec-block` — `(ip.src in $crowdsec_block)` → Block
  2. `Allow Mobile API` — `/api/` path → Skip (managed rules + Browser Integrity Check)
- webmail kuralları (SSL Flexible + port 80) aktif
- Turnstile yeni site key/secret key güncellendi
- `crowdsec_block` IP listesi oluşturuldu, 41 IP sync edildi

### API Token
- Token adı: `teqlif`
- İzinler: Zone→Firewall Services:Edit, Zone→Zone:Read, Account→Account Firewall Access Rules:Edit, Account→Account Filter Lists:Edit
- secrets.env'de `CF_WAF_TOKEN` olarak kayıtlı

---

## CrowdSec ↔ Cloudflare Entegrasyonu

### Mevcut Durum (26 Aralık 2026) — KARAR: Option B kalıcı

**A) Resmi `crowdsec-cloudflare-bouncer` v0.3.0 — DEVRE DIŞI (kalıcı)**
- **İki ayrı bug bulundu:**
  1. 429 rate limit → "access forbidden" olarak loglayıp çöküyor
  2. LAPI key yenilendikten sonra: "setup of firewall rules complete" başarılı,
     ama ilk `update_frequency` (30s) sonraki `UpdateIPLists` çağrısında
     nil pointer panic (`cloudflare.go:539`) — crash-loop
- Apt'te v0.3.0'dan yeni sürüm yok; GitHub'dan manuel kurulum gerekiyor
- **Servis: disabled** (`sudo systemctl disable crowdsec-cloudflare-bouncer`)
- LAPI key: 25 Aralık güncellendi (`crowdsec_cf_bouncer_lapi_key` secrets.env'de)

**B) Custom `crowdsec-cf-sync.py` scripti — AKTİF (kalıcı çözüm)**
- `/usr/local/bin/crowdsec-cf-sync.py` (repo: `deploy/scale/V2.1/node1/resources/crowdsec/`)
- Timer: `crowdsec-cf-sync.timer` (300s, **enabled + active**)
- RL_BACKOFF 90dk — bouncer crash-loop'u rate limit tüketti, ~90dk sonra normale döner
- Yönetim: `ssh node1 "sudo systemctl status crowdsec-cf-sync.timer"`

### Bilinen Sorunlar
- CF IP Lists API (error 10040): yoğun kullanımda rate limit devreye giriyor. Free plan'da sınır düşük.
- Bouncer v0.3.0 nil pointer bug: `UpdateIPLists` → crash (apt'te fix yok).
- Bouncer systemd servis dosyası paketten eksik çıktı → manuel oluşturuldu (`/etc/systemd/system/crowdsec-cloudflare-bouncer.service`).
