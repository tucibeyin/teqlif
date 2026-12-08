import os

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = ""
    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_timeout: int = 30
    db_pool_recycle: int = 1800
    use_pgbouncer: bool = True
    redis_url: str = "redis://localhost:6379"
    secret_key: str = ""
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 30
    upload_dir: str = "/var/www/teqlif.com/uploads"
    mail_sender_name: str = "teqlif"
    mail_noreply_teqlif_password: str = ""
    # --- V1.4 EDGE MİMARİSİ (Dinamik Medya & Yayın) ---
    edge_livekit_urls: str | list[str] = []
    edge_minio_urls: str | list[str] = []
    edge_livekit_node_map: dict[str, str] = {}  # {livekit_url: node_id} — H1 fallback node_id çözümü
    minio_storage_quota_percent: int = 80
    edge_metrics_interval_sec: int = 3

    livekit_api_key: str = ""
    livekit_api_secret: str = ""

    @field_validator("edge_livekit_urls", "edge_minio_urls", mode="before")
    def parse_comma_separated_list(cls, v):
        if isinstance(v, str):
            return [url.strip() for url in v.split(",") if url.strip()]
        return v or []

    firebase_service_account: str = ""  # path to service account JSON
    sentry_backend_dsn: str | None = None
    sentry_environment: str = "production"
    google_client_id: str = ""
    google_play_package_name: str = "com.teqlif.app"
    google_play_service_account_path: str = ""  # path to Google Play service account JSON
    site_url: str = ""
    admin_email: str = ""
    admin_password_hash: str = ""
    captcha_enabled: bool = False
    captcha_provider: str = "turnstile"
    captcha_secret_key: str = ""
    debug: bool = False  # True → localhost CORS origins eklenir (sadece geliştirme ortamı)
    web_app_enabled: bool = False  # Staging için index.html sunulmasını kontrol eder
    groq_api_key: str = ""
    gemini_api_key: str = ""
    ai_proxy_internal_token: str = ""  # Shared bearer token — node1, node5, node6 aynı değeri kullanır
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    minio_access_key: str = ""
    minio_secret_key: str = ""
    minio_bucket: str = "teqlif"
    minio_dm_bucket: str = "teqlif-dm"  # private bucket for DM media (presigned access)
    minio_secure: bool = False
    minio_region: str = "us-east-1"  # S3 API uyumluluğu ve ağ keşfini atlamak için
    minio_endpoint: str = "http://10.10.0.1:9000"
    minio_endpoint_dm: str = "http://10.10.0.1:9000"
    minio_public_base: str = ""  # Staging override: https://staging.uploads.teqlif.com
    minio_node2_rehydrate_url: str = "http://10.10.0.2:9200"  # node2 on-demand rehydrate (WireGuard internal)
    media_host: str = ""
    uploads_host: str = ""
    upload_presign_ttl: int = 900

    # FAISS vektör arama index dizini
    faiss_index_dir: str = "/var/www/teqlif.com/faiss"

    # ML model sync — nodeData → serving node
    # Boş bırakılırsa sync devre dışı (no-op). nodeData .env'inde hedef IP/hostname set edilir.
    # Örnek: MODEL_SYNC_TARGET=10.10.0.1
    model_sync_target: str = ""

    # ClickHouse analytics
    clickhouse_host: str = "localhost"
    clickhouse_port: int = 8123
    clickhouse_db: str = "teqlif_prod_analytics"
    clickhouse_user: str = "default"
    clickhouse_password: str = ""

    # APNS VoIP Push Ayarları
    # Token-based auth (.p8) — süresi dolmaz, tercih edilen yöntem.
    # apns_key_path + apns_key_id + apns_team_id üçü set edilirse token-based kullanılır.
    apns_key_path: str = ""  # /path/to/AuthKey_XXXXXXXXXX.p8
    apns_key_id: str = ""  # 10 karakterlik Key ID (Apple Developer Portal)
    apns_team_id: str = ""  # 10 karakterlik Team ID
    # Eski sertifika bazlı auth (.pem) — yıllık yenileme gerekir, fallback olarak korundu.
    apns_cert_path: str = ""
    ios_bundle_id: str = "teqlif"
    apns_use_sandbox: bool = False
    iap_allow_sandbox: bool = False  # True yalnızca test/staging — production'da False zorunlu
    defender_ip_limit: int = 1500  # dakikada IP başına max istek; CG-NAT için 1500 (DDoS bot >5000/dk atar)

    # App Store Server API (subscription reconciliation için — App Store Connect API key)
    # App Store Connect → Users and Access → Integrations → App Store Connect API
    # Rol: App Manager veya Developer
    appstore_issuer_id: str = ""  # UUID formatında Issuer ID
    appstore_key_id: str = ""  # 10 karakterlik Key ID (AuthKey_KEYID.p8)
    appstore_private_key_path: str = ""  # /path/to/AuthKey_KEYID.p8
    appstore_private_key: str = ""  # PEM içeriği (alternatif — path yoksa kullanılır)

    model_config = SettingsConfigDict(
        env_file=os.environ.get("TEQLIF_ENV_FILE", ".env.production"), env_ignore_empty=True, extra="ignore"
    )


settings = Settings()
