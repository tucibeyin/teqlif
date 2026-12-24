#!/usr/bin/env python3
"""
crowdsec-cf-sync — CrowdSec ban decisions → Cloudflare IP list sync

Cloudflare Firewall Rules API deprecated (error 10020) olduğu için
crowdsec-cloudflare-bouncer v0.3.0 çalışmıyor. Bu script bouncer'ın
yapması gereken tek işi doğrudan yapar:
  1. CrowdSec'ten aktif ban kararlarını al  (cscli decisions list)
  2. Cloudflare'daki crowdsec_block IP listesini diff ile güncelle

Çalışma şekli:
  - systemd timer (crowdsec-cf-sync.timer) tarafından 300s'de bir tetiklenir
  - Type=oneshot: çalışır, biter, journal'a yazar
  - Başarılı sync sonunda opsiyonel Uptime Kuma heartbeat gönderir

Gerekli izinler (token):
  - Account Filter Lists: Edit   (IP listesi okuma/yazma)

Credentials kaynağı:
  /etc/crowdsec/bouncers/crowdsec-cloudflare-bouncer.yaml
  (apply_secrets tarafından doldurulur)
"""

import ipaddress
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request

BOUNCER_CFG   = '/etc/crowdsec/bouncers/crowdsec-cloudflare-bouncer.yaml'
CF_API        = 'https://api.cloudflare.com/client/v4'
IP_LIST_NAME  = 'crowdsec_block'
CSCLI         = '/usr/bin/cscli'
CACHE_PATH    = '/var/cache/crowdsec-cf-sync/state.json'
CACHE_TTL     = 1800  # 30 dakikada bir tam CF okuma
RL_PATH       = '/var/cache/crowdsec-cf-sync/rate_limited_until'
RL_BACKOFF    = 1800  # 429 alındığında 30 dk CF'ye istek atma



def _creds():
    txt = open(BOUNCER_CFG).read()
    # "    - id: <hex>" veya "      id: <hex>" formatlarını destekle
    m_id = re.search(r'[-\s]+id:\s+([a-f0-9]{20,})', txt, re.M)
    if not m_id:
        raise RuntimeError(f'account id bulunamadı: {BOUNCER_CFG}')
    account_id = m_id.group(1)
    # Token single/double quote veya bare olabilir
    m_tok = re.search(r"^\s+token:\s+['\"]?([^\s'\"]+)['\"]?", txt, re.M)
    if not m_tok:
        raise RuntimeError(f'token bulunamadı: {BOUNCER_CFG}')
    token = m_tok.group(1)
    return account_id, token


class RateLimitError(Exception):
    pass


def _api(method, path, body=None, *, token):
    req = urllib.request.Request(
        CF_API + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={
            'Authorization': f'Bearer {token}',
            'Content-Type':  'application/json',
        },
    )
    try:
        return json.loads(urllib.request.urlopen(req, timeout=15).read())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode()[:400]
        if exc.code == 429:
            raise RateLimitError(f'CF API 429 rate limit — {body}') from exc
        raise RuntimeError(f'CF API {exc.code}: {body}') from exc


def _list_id(account_id, token):
    r = _api('GET', f'/accounts/{account_id}/rules/lists', token=token)
    for lst in r.get('result') or []:
        if lst['name'] == IP_LIST_NAME:
            return lst['id']
    raise RuntimeError(f"IP list '{IP_LIST_NAME}' bulunamadı — bouncer henüz çalışmadı mı?")


def _list_items(account_id, list_id, token):
    """Mevcut listedeki tüm item'ları {ip: id} olarak döndürür (paginated)."""
    items, cursor = {}, None
    while True:
        path = f'/accounts/{account_id}/rules/lists/{list_id}/items'
        if cursor:
            path += f'?cursor={cursor}'
        r = _api('GET', path, token=token)
        for item in r.get('result') or []:
            items[item['ip']] = item['id']
        cursor = ((r.get('result_info') or {}).get('cursors') or {}).get('after')
        if not cursor:
            break
    return items


def _rate_limited():
    """Backoff süresi dolmadıysa True döndürür (CF'ye istek atma)."""
    try:
        until = float(open(RL_PATH).read().strip())
        if time.time() < until:
            remaining = int(until - time.time())
            print(f'CF rate limit backoff: {remaining}s kaldı', file=sys.stderr)
            return True
    except Exception:
        pass
    return False


def _set_rate_limited():
    try:
        os.makedirs(os.path.dirname(RL_PATH), exist_ok=True)
        with open(RL_PATH, 'w') as f:
            f.write(str(time.time() + RL_BACKOFF))
    except Exception:
        pass


def _clear_rate_limit():
    try:
        os.remove(RL_PATH)
    except Exception:
        pass


def _load_cache():
    """Cache varsa ve CACHE_TTL içindeyse (list_id, {ip: id}) döndürür, yoksa (None, None)."""
    try:
        with open(CACHE_PATH) as f:
            data = json.load(f)
        if time.time() - data.get('ts', 0) < CACHE_TTL:
            return data.get('list_id'), data.get('items', {})
    except Exception:
        pass
    return None, None


def _save_cache(list_id, items):
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        with open(CACHE_PATH, 'w') as f:
            json.dump({'ts': time.time(), 'list_id': list_id, 'items': items}, f)
    except Exception as exc:
        print(f'Cache yazılamadı (devam): {exc}', file=sys.stderr)


def _is_valid_ip_or_cidr(value):
    try:
        ipaddress.ip_network(value, strict=False)
        return True
    except ValueError:
        return False


def _ban_ips():
    """CrowdSec'teki aktif ban kararlarından IP/CIDR kümesi döndürür.

    cscli decisions list -o json çıktısı alert bazlıdır; her alert'in
    nested 'decisions' listesinden değer çıkarılmalı.
    Sadece Ip/Range scope'lu kararlar alınır — ülke/AS kararları atlanır.
    """
    r = subprocess.run(
        [CSCLI, 'decisions', 'list', '--type', 'ban', '-o', 'json'],
        capture_output=True, text=True, timeout=15,
    )
    if r.returncode != 0:
        raise RuntimeError(f'cscli başarısız: {r.stderr.strip()[:200]}')
    alerts = json.loads(r.stdout or 'null') or []
    ips = set()
    for alert in alerts:
        for dec in alert.get('decisions') or []:
            val = dec.get('value', '')
            scope = dec.get('scope', '').lower()
            if scope in ('ip', 'range') and _is_valid_ip_or_cidr(val):
                ips.add(val)
    return ips


def _waf_ensure_enabled(zone_id, ruleset_id, rule_id, token):
    """WAF kuralı disable ise enable yapar; hata olursa sessizce devam eder."""
    try:
        r = _api('GET', f'/zones/{zone_id}/rulesets/{ruleset_id}', token=token)
        for rule in (r.get('result') or {}).get('rules') or []:
            if rule.get('id') == rule_id:
                if rule.get('enabled'):
                    return
                break
        _api('PATCH',
             f'/zones/{zone_id}/rulesets/{ruleset_id}/rules/{rule_id}',
             {'enabled': True},
             token=token)
        print('WAF rule enabled')
    except Exception as exc:
        print(f'WAF enable başarısız (devam): {exc}', file=sys.stderr)


def _heartbeat(url):
    if not url:
        return
    try:
        urllib.request.urlopen(url, timeout=5)
    except Exception:
        pass  # heartbeat opsiyonel — başarısız olsa bile sync OK


def main():
    if _rate_limited():
        sys.exit(0)

    account_id, token = _creds()
    want = _ban_ips()

    # Cache'den oku; list_id + items cache'lenmiş — fresh iken sıfır CF çağrısı
    list_id, have = _load_cache()
    if list_id is None:
        list_id = _list_id(account_id, token)
        have = _list_items(account_id, list_id, token)
        _save_cache(list_id, have)

    to_add = want - have.keys()
    to_rem = have.keys() - want

    # DELETE için item ID gerekir; cache'de ID'si bilinmeyen IP varsa tam okuma
    if to_rem and any(not have.get(ip) for ip in to_rem):
        have = _list_items(account_id, list_id, token)
        _save_cache(list_id, have)
        to_rem = have.keys() - want

    if to_add:
        _api('POST',
             f'/accounts/{account_id}/rules/lists/{list_id}/items',
             [{'ip': ip} for ip in sorted(to_add)],
             token=token)
        for ip in to_add:
            have[ip] = ''  # ID bilinmiyor; bir sonraki tam okumada güncellenir
        _save_cache(list_id, have)

    if to_rem:
        _api('DELETE',
             f'/accounts/{account_id}/rules/lists/{list_id}/items',
             {'items': [{'id': have[ip]} for ip in sorted(to_rem)]},
             token=token)
        for ip in to_rem:
            have.pop(ip, None)
        _save_cache(list_id, have)

    _clear_rate_limit()
    print(f'+{len(to_add)} -{len(to_rem)} total={len(want)}')

    # Ban kalktıktan sonra ilk başarılı sync'te WAF kuralını otomatik aktif et
    waf_token   = os.environ.get('CF_WAF_TOKEN', '')
    waf_zone    = os.environ.get('CF_ZONE_ID', '')
    waf_ruleset = os.environ.get('CF_WAF_RULESET_ID', '')
    waf_rule    = os.environ.get('CF_WAF_RULE_ID', '')
    if waf_token and waf_zone and waf_ruleset and waf_rule and want:
        _waf_ensure_enabled(waf_zone, waf_ruleset, waf_rule, waf_token)

    _heartbeat(os.environ.get('HEARTBEAT_URL', ''))


if __name__ == '__main__':
    try:
        main()
    except RateLimitError as exc:
        # 429: RL_BACKOFF süresince CF'ye istek atma; servis çalışıyor heartbeat gönder
        _set_rate_limited()
        print(f'SKIP: {exc}', file=sys.stderr)
        url = os.environ.get('HEARTBEAT_URL', '')
        if url:
            _heartbeat(url.replace('msg=OK', 'msg=CF_RateLimit'))
        sys.exit(0)
    except Exception as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        sys.exit(1)
