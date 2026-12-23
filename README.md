<div align="center">

# teqlif

**Live-stream-based C2C marketplace and real-time auction engine**

[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com)
[![Flutter](https://img.shields.io/badge/Flutter-3.x-02569B?style=flat-square&logo=flutter&logoColor=white)](https://flutter.dev)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-336791?style=flat-square&logo=postgresql&logoColor=white)](https://postgresql.org)
[![Redis](https://img.shields.io/badge/Redis-8.x-DC382D?style=flat-square&logo=redis&logoColor=white)](https://redis.io)
[![LiveKit](https://img.shields.io/badge/LiveKit-v1.13.7-00A0E3?style=flat-square)](https://livekit.io)
[![WireGuard](https://img.shields.io/badge/WireGuard-Mesh-88171A?style=flat-square&logo=wireguard&logoColor=white)](https://wireguard.com)

*ARC42 Architecture Document — Scale V2.1*

</div>

---

## Table of Contents

| # | Section |
|---|---|
| 1 | [Introduction and Goals](#1-introduction-and-goals) |
| 2 | [Architecture Constraints](#2-architecture-constraints) |
| 3 | [System Scope and Context](#3-system-scope-and-context) |
| 4 | [Solution Strategy](#4-solution-strategy) |
| 5 | [Building Block View](#5-building-block-view) |
| 6 | [Runtime View](#6-runtime-view) |
| 7 | [Deployment View (V2.1 Topology)](#7-deployment-view-v21-topology) |
| 8 | [Crosscutting Concepts](#8-crosscutting-concepts) |
| 9 | [Architecture Decisions (ADR)](#9-architecture-decisions-adr) |
| 10 | [Quality Requirements](#10-quality-requirements) |
| 11 | [Risks and Technical Debt](#11-risks-and-technical-debt) |
| 12 | [Glossary](#12-glossary) |

---

## 1. Introduction and Goals

### 1.1 What is the System?

teqlif is a C2C e-commerce platform targeting the Turkish market. It combines vertical-scroll live streams, real-time auctions, one-on-one video calls, stories, direct sales, and a virtual currency (teqlik) in a single mobile application.

### 1.2 Core Features

#### Commerce & Marketplace
| Feature | Description |
|---|---|
| **Live Auction** | Seller broadcasts live; viewers bid in real time — every bid is pushed to all viewers via WebSocket. Buy-Now, Pause/Resume, and winner-acceptance flows fully supported |
| **Direct Sale** | Fixed-price product listing during or outside live streams; start/stop/resume/end state machine |
| **Listing Management** | Images, video, extra fields; FAISS-based embeddings; quality score; pHash duplicate detection; NSFW scanning |
| **Listing Offer** | Buyer–seller price negotiation flow for listed items |
| **Presigned Upload (V2.0+)** | Client uploads directly to MinIO via S3 presigned URL; API never receives binary data |

#### Live Streaming & Social
| Feature | Description |
|---|---|
| **SwipeLive** | Vertical scroll feed; ML ranking (Thompson Sampling + ALS + FAISS + BPR) |
| **Co-host** | Invite a second host to the broadcast; invite/accept/remove/leave flow |
| **Moderation** | In-stream mute/remove/kick/promote-mod/demote-mod; moderator list |
| **Hype Meter** | Live excitement indicator fed by heart events; whale alerts |
| **Stories** | 24-hour photo/video; likes, views, viewer list |
| **1-to-1 Video Call** | WebRTC (LiveKit SFU); iOS CallKit + Android ConnectionService; VoIP push; call history |
| **Recording** | Stream recording; encoding → transfer → 24-hour viewing window; 2-day MinIO ILM + archive (after node2 confirms); `my_recordings_screen` |

#### Discovery & Personalization
| Feature | Description |
|---|---|
| **Personalized Feed** | ClickHouse + PostgreSQL signals; ALS model; "For You" cache; refreshed every 6 hours |
| **Search** | Listings, users, discover blend; full-text + embedding similarity |
| **Search Alerts** | Category/price/location/keyword push notification alerts; 15-minute check cycle |
| **Follow System** | Private/public accounts; follow requests; follower/following lists |
| **Suggested Sellers** | Badge-score-based seller recommendations |

#### AI & Analytics
| Feature | Description |
|---|---|
| **AI Description Generation** | Auto-generate listing description from title; Groq/Gemini API; node6 (US) → node5 (EU) → local fallback chain |
| **AI Price Estimation** | ClickHouse + pgvector market data; PRO credit system |
| **PRO Insights** | Seller performance indicators, market intelligence, competitor radar, demand trends |
| **Churn Prediction & Airdrop** | GradientBoosting churn model; automatic teqlik gift to high-risk users |

#### Economy & Advertising
| Feature | Description |
|---|---|
| **teqlik Economy** | Platform virtual currency; 100 teqlik signup bonus; used for gifts, bids, ads, AI |
| **Gift System** | Send teqlik gifts in live streams; PRO host 95%, standard 70% commission |
| **Ad Campaigns** | Sponsored listings; click/impression tracking (ClickHouse); campaign reports |
| **Blast Notifications** | Bulk push to target audience; audience estimation; charged in teqlik |
| **Retargeting** | Automatic retargeting notifications to hesitant buyers |
| **Lead Gen** | Buyer sends direct hot-lead notification to seller |

#### Platform Services
| Feature | Description |
|---|---|
| **OTA Localization** | tr / en / ar / ru — ARB → Redis; no app update required |
| **Referral System** | Referral code; teqlik bonus for referrer + referred |
| **Ratings** | Buyer↔seller 1–5 stars; rating reply; history; badge effect |
| **Notification Preferences** | Per-type follow/bid/message/stream toggles; quiet hours |
| **Messaging** | DM; media message; message request flow; unread counter; DM archive (tiered storage) |
| **Content Moderation** | Report (listing/user); NSFW auto-scan; shadowban |
| **Subscription (IAP)** | iOS App Store + Google Play native in-app purchase; 4 tiers × monthly/annual (8 product IDs: `teqlif_pro_*`, `teqlif_pro_plus_*`, `teqlif_premium_*`, `teqlif_premium_plus_*`); `StorePayloadBuilder` platform abstraction; server-side verify (`GooglePlayVerifier`/`AppleVerifier`); Apple Server Notifications + Google Play RTDN |

### 1.3 Stakeholders

| Role | Expectation |
|---|---|
| **Buyer** | Secure and fast auction experience in live streams |
| **Seller** | Easy stream start, listing management, earnings tracking |
| **Platform Admin** | System health, content moderation, analytics access |
| **Developer** | Zero-surprise deploy; single-command restart (`sudo teqlif-restart`) |

### 1.4 Quality Goals (SLA)

| Priority | Goal | Metric | Mechanism |
|---|---|---|---|
| 1 | **Data Integrity** | RPO ≈ 0 (WAL lag < 1 min) | pg_receivewal continuous stream, daily pg_dump |
| 2 | **Low Latency** | Bid → all viewers < 100 ms | Redis pub/sub → WebSocket fan-out (single serialize) |
| 3 | **Stream Continuity** | Zero new connection loss on single streaming node failure | DNS Round Robin — live1/live2 separate nodes |
| 4 | **Cache/Queue Continuity** | Redis node1 failure → < 30 s automatic failover | HAProxy + async replica + auto-promote timer |
| 5 | **AI Availability** | Gemini (US) failure → < 5 s Groq takeover | Node6 → Node5 in-code retry + fallback |

---

## 2. Architecture Constraints

### 2.1 Technical Constraints

| Constraint | Rationale |
|---|---|
| **Python 3.12+ / FastAPI** | Existing codebase; async-native ecosystem, asyncpg + ARQ compatibility |
| **Flutter 3.x / Dart** | iOS + Android single codebase; LiveKit Flutter SDK v2.5.4 requirement |
| **PostgreSQL 17 + asyncpg** | ACID requirement; auction `SELECT FOR UPDATE` row-lock semantics |
| **Systemd (not Kubernetes)** | V2.1 operational cost and complexity reduction; 8 nodes single-tenant managed with Systemd |
| **ZAP Hosting UDP Filter** | Node5 and Node6 corporate DDoS filter blocks standard WireGuard UDP 51820; tunnel runs via 443/UDP QUIC masking |
| **Presigned Upload Requirement** | V2.0+ — API never receives binary data; client writes directly to MinIO via S3 presigned URL |
| **asyncpg multi-statement ban** | Each SQL command in a separate `op.execute()` — asyncpg does not accept multiple statements in one request |
| **ARQ Delayed Transition Ban** | Use `scheduled_at` + poller instead of `asyncio.create_task + sleep`; no loss on system restart |

### 2.2 Organizational Constraints

| Constraint | Rationale |
|---|---|
| **Git Secrecy** | WireGuard private key, `.env`, and `alertmanager.yml` never enter Git; stored under `/project/teqlif/config/` with 600 permissions |
| **AI Location Constraint** | To bypass Gemini geographic restrictions, the primary AI Proxy (Node6) must be US-located |
| **EU Data Residency** | User data resides only on EU nodes (node1–5); Node6 (US) makes data-free AI calls only |
| **Multi-Project Isolation** | node1/node2 multi-project bare metal; each project isolated with separate user/password/port/service name |
| **Monorepo** | All nodes share `/var/www/teqlif.com` — same git monorepo for backend, mobile, deploy |

---

## 3. System Scope and Context

### 3.1 External System Map

```mermaid
flowchart TB
    MOB["📱 Mobile User\n(Flutter iOS/Android)"]
    WEB["🌐 Web User\n(Vanilla JS)"]

    subgraph TEQLIF["teqlif Platform (V2.1 — 9 nodes)"]
        direction TB
        CORE["node1 — Core\nFastAPI · PG · Redis · MinIO"]
        LK["node3 / node4\nLiveKit SFU"]
        AI["node5 / node6\nAI Proxy"]
        BACK["node2\nBackup · Redis replica · Mail"]
        DATA["nodeData\nClickHouse · teqlif-tracking · Lambda ARQ"]
        MON["nodeMonitor\nPrometheus · Loki · Uptime Kuma\n(Grafana on-demand)"]
    end

    subgraph EXT["External Systems"]
        CF["☁️ Cloudflare\nDDoS · CDN · Turnstile"]
        GROQ["🤖 Groq API\nLLM (EU)"]
        GEM["🤖 Google Gemini\nLLM (US)"]
        FCM["🔥 Firebase FCM\nAndroid push"]
        APNS["🍎 Apple APNs\niOS / VoIP push"]
        STALWART["📧 Stalwart Mail\nmail.teqlif.com"]
        SENTRY["🚨 Sentry\nError tracking"]
        GOAUTH["🔑 Google OAuth\nSocial login"]
        TCMB["🏦 TCMB\nExchange rates"]
        APPSTORE["🍎 App Store\nIAP verification"]
        GPLAY["🤖 Google Play\nIAP verification"]
    end

    MOB -->|"HTTPS / WSS"| CF
    WEB -->|"HTTPS"| CF
    CF -->|"Proxied HTTPS"| CORE
    MOB -->|"WebRTC (live1/live2)"| LK
    CORE -->|"AI proxy call (WG)"| AI
    AI -->|"HTTPS"| GROQ
    AI -->|"HTTPS"| GEM
    CORE -->|"Push"| FCM
    CORE -->|"VoIP push"| APNS
    CORE -->|"aiosmtplib SMTP:465"| STALWART
    CORE -->|"Errors"| SENTRY
    CORE -->|"OAuth"| GOAUTH
    CORE -->|"Exchange rates"| TCMB
    CORE -->|"IAP verify"| APPSTORE
    CORE -->|"IAP verify"| GPLAY
```

### 3.2 User–System Boundaries

| Interaction Point | Protocol | Description |
|---|---|---|
| REST API | HTTPS → Cloudflare → api.teqlif.com | CRUD operations, JWT auth |
| WebSocket | WSS → api.teqlif.com/ws | Real-time bids, chat, notifications |
| Media (upload) | HTTPS Presigned PUT → uploads.teqlif.com | Direct MinIO; API never receives binary |
| Media (read) | HTTPS GET → uploads.teqlif.com | CDN-free direct MinIO |
| Live Stream | WebRTC + TURN → live1/live2.teqlif.com | LiveKit SFU; node3 or node4 |
| Event Tracking | HTTPS → tracking.teqlif.com | Direct nodeData ingestion; bypasses node1 |
| Staging | HTTPS → api-staging.teqlif.com | node5 isolated stack |

---

## 4. Solution Strategy

| Decision Area | Chosen Approach | Rationale |
|---|---|---|
| **Backend architecture** | FastAPI monolith + CQRS internal structure | Modularity + async-native + single deploy unit; `use_cases/commands` and `use_cases/queries` strict separation |
| **Live Streaming** | Dual LiveKit Node (DNS — live1/live2) | WebRTC I/O isolation; separate from Core API; DNS TTL-based traffic shift on failure |
| **Real-time fan-out** | Redis pub/sub → WebSocket | Single serialize push to N viewers; < 100 ms latency |
| **Database concurrency** | PostgreSQL `SELECT FOR UPDATE` + Unit of Work | ACID + race condition prevention for auction bids |
| **Cache/Queue HA** | HAProxy + async Redis replica + auto-promote | < 30 s automatic failover to node2 on node1 Redis failure |
| **Background jobs** | ARQ (two queues: general + critical) | Python-native async; priority isolation; scheduled transitions via `scheduled_at` poller |
| **Media storage** | MinIO (self-hosted S3) + presigned URL | Data stays in EU; API carries no binary; client uploads directly |
| **Mobile client** | Flutter MVVM + Riverpod | iOS/Android single codebase; ViewModel has no BuildContext; compile-time safe async state |
| **AI requests** | US IP proxy chain (node6 → node5) | Bypass geographic restrictions; automatic retry to node5 on node6 failure |
| **OTA Localization** | ARB → Redis → client pull | 4 languages updated live without an app release |
| **Deploy** | Systemd + monorepo + `sudo teqlif-restart` | Zero-downtime restart; ExecStartPre alembic + sync_main; single command on all nodes |
| **Analytics** | nodeData ClickHouse (NVMe RAID-0) + Lambda pre-compute | ~30× faster than node2 HDD; active hours served from Redis `lambda:*` cache |
| **IAP** | Native StoreKit / Google Play Billing + server-side verify | Platform-native purchase flow; `StorePayloadBuilder` abstraction; server verifies to prevent bypass |
| **Isolation** | Multi-project separate user/port/service | node1/node2 bare metal multi-tenant; zero name collision |

---

## 5. Building Block View

### 5.1 Level 1 — System Components

The system consists of 6 main clusters plus a monitoring node. All internal communication is encrypted with ChaCha20-Poly1305 over the `10.10.0.0/24` WireGuard mesh.

```mermaid
flowchart TB
    subgraph CLIENT["Client Layer"]
        MOB["📱 Flutter Mobile\nRiverpod · MVVM\nLiveKit SDK v2.5.4"]
    end

    subgraph PLATFORM["teqlif Platform (V2.1)"]
        subgraph CORE["node1 — Core (10.10.0.1)"]
            API["FastAPI\nREST · WebSocket\n:8000"]
            WORKER["ARQ Workers\n(general + critical)"]
            PG[("PostgreSQL 17\nasyncpg\n:5432/6432")]
            RD[("Redis 8\ncache · pub/sub · queue\n:6379")]
            MN[("MinIO\nObject Storage\n:9000")]
        end

        subgraph STREAM["node3/4 — Streaming"]
            LK3["node3: LiveKit SFU\nlive1.teqlif.com"]
            LK4["node4: LiveKit SFU\nlive2.teqlif.com"]
        end

        subgraph AIPROXY["node5/6 — AI Proxy"]
            N6P["node6 — AI Primary\nVirginia US · :8001\nGemini (unrestricted)"]
            N5P["node5 — AI Fallback\nMünster EU · :8001\nGroq + Gemini"]
        end

        subgraph BACKUP["node2 — Backup + Mail (10.10.0.2)"]
            STALWART["Stalwart Mail\nmail.teqlif.com"]
            WALR["pg_receivewal\n(continuous WAL stream)"]
            RDREP["Redis Replica\n(async, :6379)"]
        end

        subgraph DATA["nodeData (10.10.0.10)"]
            ND[("ClickHouse\nNVMe RAID-0")]
            TRK["teqlif-tracking\ntracking.teqlif.com"]
            LMBD["Lambda ARQ\npre-compute"]
        end

        subgraph MON["nodeMonitor (10.10.0.99)"]
            PROM["Prometheus :9090"]
            LOKI["Loki :3100"]
            GRAFANA["Grafana :3000\n(on-demand)"]
            KUMA["Uptime Kuma :3001\n17 monitors"]
            ALERT["Alertmanager\n127.0.0.1:9093"]
        end
    end

    MOB -->|"REST/WS (Cloudflare)"| API
    MOB -->|"WebRTC"| LK3
    MOB -->|"WebRTC"| LK4
    MOB -->|"Event ingestion"| TRK
    API -->|"AI request (WG)"| N6P
    N6P -.->|"Failover"| N5P
    API --> PG & RD & MN
    WORKER --> PG & RD
    WORKER -->|"Event log (WG)"| ND
    PG -->|"WAL stream"| WALR
    RD -->|"async replica"| RDREP
    LK3 & LK4 -->|"coordination (WG)"| RD
    PROM -->|"scrape :9100"| API
    LOKI -->|"← push (Promtail)"| API
```

### 5.2 Level 2 — Backend Internal Structure (CQRS)

The FastAPI monolithic application is layered according to Clean Architecture rules.

```mermaid
flowchart TB
    subgraph PRES["Presentation Layer (app/routers) — 39 routers"]
        ROUTERS["Domain Routers\nauth · listings · auction · wallet\nstreams · chat · calls · stories\nmessages · notifications · feed\nads · analytics · search · follows\nratings · favorites · users · upload\nmoderation · direct_sale · onboarding\ncatalog · categories · config · i18n\nstates · field_config · search_alerts\nleads · reports · recordings · webhooks\nclient_log · admin_auth · admin_data\nadmin_nodes"]
        SEC["Security Middleware\nJWT · CAPTCHA · AntiBotMiddleware"]
    end

    subgraph APP["Application Layer (app/use_cases)"]
        UC_CMD["Commands\n(write operations)"]
        UC_QRY["Queries\n(read operations)"]
        CORE_L["Core (app/core)\nws_manager · event_bus\noutbox · uow · rate_limit\nscheduler"]
    end

    subgraph DOM["Domain Services (app/services)"]
        ML["ML Pipeline\nFAISS · ALS · BPR · Item2Vec\nThompson Sampling · KMeans\nQuality · NSFW · Churn · NER"]
        SVC["Domain Services\nfeed · auth · wallet · notification\nrecommendation · localization\ninfluence · fraud_detection\nalert_manager · edge_orchestrator"]
    end

    subgraph INFRA["Infrastructure Layer"]
        REPO["Repository Pattern\nSQLAlchemy 2.0 async"]
        REDIS_C["Redis Pool\n(app / arq / cache / pubsub)"]
        S3["MinIO S3 Client\n(presigned URL generation)"]
        EMAIL["aiosmtplib\n→ mail.teqlif.com:465"]
    end

    ROUTERS --> SEC --> UC_CMD & UC_QRY
    UC_CMD & UC_QRY --> CORE_L
    UC_CMD --> ML & SVC
    SVC --> REPO & REDIS_C & S3 & EMAIL
```

### 5.3 Level 3 — Mobile Client (Flutter MVVM)

```mermaid
flowchart TB
    subgraph UI["View Layer (screens/)"]
        SCR["Screen Widgets\n(BuildContext here)"]
        WID["Reusable Widgets\n(widgets/)"]
    end

    subgraph VM["ViewModel Layer (viewmodels/)"]
        RNOT["Riverpod Notifiers\nAutoDisposeAsyncNotifier"]
        STATE["State Classes\n(immutable, copyWith)"]
    end

    subgraph SVC_M["Service Layer (services/)"]
        API_S["ApiService (httpx)"]
        WS_S["WebSocketService"]
        LK_S["LiveKit SDK v2.5.4"]
        STOR["StorageService\n(SharedPreferences)"]
        LOC["LocalizationService\n(Redis OTA)"]
        IAP_S["IapService\n(in_app_purchase)"]
    end

    SCR -->|"ref.watch / ref.read"| RNOT
    RNOT --> STATE
    RNOT --> API_S & WS_S & LK_S & STOR & LOC & IAP_S
```

**Rule:** ViewModel cannot depend on BuildContext or UI classes. Navigation decisions are made in the View layer; ViewModel only manages state.

### 5.4 API Surface (Router Summary)

| Router | Prefix | Endpoints | Notes |
|---|---|---|---|
| `auth` | `/api/auth` | 31 | JWT, refresh cookie, OAuth, device token, KVKK |
| `listings` | `/api/listings` | 22 | CRUD, AI description, audience notify, price signal |
| `auction` | `/api/auction` | 12 + 1 WS | Bid, Buy-Now, accept/reject, state machine |
| `streams` | `/api/streams` | 32 | Stream CRUD, co-host, hearts, trade activity, recording |
| `direct_sale` | `/api/direct-sales` | 9 | In-stream and off-stream fixed-price sale |
| `wallet` | `/api/wallet` | 11 | Balance, transfer, gift, IAP verify, subscription sync |
| `chat` | `/api/chat` | 1 WS | Stream chat room |
| `calls` | `/api/calls` | 17 | LiveKit call, VoIP push, ACK, history |
| `messages` | `/api/messages` | 17 | DM, media message, message request flow, archive |
| `notifications` | `/api/notifications` | 5 + 1 WS | Notifications + real-time WS |
| `feed` | `/api/feed` | 9 | Home/personal/ForYou feeds, signal recording |
| `search` | `/api/search` | 4 | User, listing, discover, full search |
| `search_alerts` | `/api/search-alerts` | 4 | Search alert CRUD |
| `stories` | `/api/stories` | 10 | Upload/delete/like/view story |
| `follows` | `/api/follows` | 8 | Follow/unfollow, requests, lists |
| `users` | `/api/users` | 7 | Profile, block, referral, suggested sellers |
| `ratings` | `/api/ratings` | 9 | Rate, reply, summary, mark-read |
| `favorites` | `/api/favorites` | 4 | Favorite listing CRUD |
| `ads` | `/api/ads` | 7 | Campaign, click/impression, sponsored listings |
| `analytics` | `/api/analytics` | 23 | Event, sales report, AI price, PRO insights |
| `leads` | `/api/leads` | 7 | Hot-lead notification |
| `moderation` | `/api/moderation` | 7 | In-stream mute/kick/promote-mod |
| `reports` | `/api/reports` | 1 | Listing/user complaints |
| `recordings` | `/api/recordings` | 1 | Stream recording management |
| `upload` | `/api/upload` | 2 | Image, video (auto thumbnail) |
| `catalog` | `/api/catalog` | 2 | Category schema version |
| `categories` | `/api/categories` | 1 | Category list |
| `config` | `/api/config` | 2 | Version enforcement / store URL |
| `onboarding` | `/api/onboarding` | 1 | Category preference; clear feed cache |
| `i18n` | `/api/i18n` | 2 | Translation bundle |
| `states` | `/api/states` | 2 | Province/district list |
| `field_config` | `/api/field-config` | 1 | Dynamic form field configuration |
| `client_log` | `/api/client-log` | 1 | Mobile client log collection |
| `webhooks` | `/api/webhooks` | 1 | LiveKit webhook (over WG) |
| `admin_auth` | `/api/admin/auth` | 2 | Admin panel login |
| `admin_data` | `/api/admin/data` | 28 | Admin data operations |
| `admin_nodes` | `/api/admin/nodes` | 2 | Node management |

### 5.5 Mobile Application Screens

| Category | Screen | Function |
|---|---|---|
| **Auth** | `splash_screen` | Token check, routing |
| | `login_screen` | Email/username + password |
| | `register_screen` | New registration |
| | `verify_screen` | Email code verification |
| | `forgot/reset_password_screen` | Password reset flow |
| | `category_onboarding_screen` | Post-registration category preference |
| | `force_update_screen` | Mandatory app update |
| **Main Nav** | `main_screen` | Bottom bar navigation |
| | `home_screen` | Main feed |
| | `search_screen` | Search + discover (MVVM ViewModel) |
| | `profile_screen` | Own profile + teqlik wallet |
| | `public_profile_screen` | Another user's profile |
| **Listing** | `create_listing_screen` | Create listing |
| | `edit_listing_screen` | Edit listing |
| | `listing_detail_screen` | Listing detail |
| | `listing_analytics_screen` | Performance analytics |
| **Live Stream** | `host_stream_screen` | Broadcaster control panel |
| | `live_list_screen` | Active streams list |
| | `swipe_live_screen` | Vertical scroll feed |
| | `seller_report_screen` | Stream sales summary |
| | `live_stream_analytics_screen` | Stream analytics |
| | `live_stream_history_screen` | Past streams |
| | `pro_stream_analytics_screen` | PRO stream analytics |
| | `my_recordings_screen` | My recordings list |
| | `recording_detail_screen` | Recording detail and playback |
| **Commerce** | `direct_sale_detail_screen` | Direct sale detail |
| | `purchases/sales_screen` | Purchases/sales list |
| | `purchase/sale_detail_screen` | Transaction detail |
| **Messaging & Calls** | `messages_screen` | Conversation list |
| | `call_screen` | Active video/voice call |
| | `incoming_call_screen` | Incoming call |
| | `call_history_screen` | Call history |
| **Stories** | `story_viewer_screen` | Story viewer (swipe) |
| **PRO & AI** | `subscription_tools_screen` | Subscription tools / PRO hub |
| | `pro_insights_screen` | Seller insights |
| | `sub_insights_screen` | Subscription insights |
| | `market_intelligence_screen` | Market intelligence |
| | `competitor_radar_screen` | Competitor radar |
| | `demand_trends_screen` | Demand trends |
| | `retargeting_screen` | Retargeting management |
| **Social** | `follow_list/requests_screen` | Follow list, pending requests |
| | `blocked_users_screen` | Blocked users |
| | `my_ratings_screen` | My ratings |
| **Settings** | `notification_settings_screen` | Notification preferences |
| | `account_info_screen` | Account information |
| | `faq_screen` | FAQ (token-based icon render) |
| | `ad_report_screen` | Ad report |
| | `search_alert_settings_screen` | Search alert settings |

---

## 6. Runtime View

### 6.1 Real-Time Bid Flow

```mermaid
sequenceDiagram
    actor Bidder as 📱 Bidder
    participant API as node1 FastAPI
    participant LIM as Rate Limiter (Redis)
    participant PG as PostgreSQL
    participant RD as Redis pub/sub
    participant WS as WebSocket Manager
    participant Viewers as 📱 Viewers (N)

    Bidder->>API: POST /api/auction/{id}/bid
    API->>LIM: Redis INCR — 10 bids/min/user
    alt Rate limit exceeded
        LIM-->>Bidder: 429 Too Many Requests
    else Limit OK
        API->>API: Fraud service check
        API->>PG: BEGIN tx — SELECT ... FOR UPDATE
        PG-->>API: current_price, status, current_bidder
        API->>API: Business rule validation (amount > current)
        API->>PG: INSERT bid — UPDATE auction current_price
        API->>PG: COMMIT
        API->>RD: PUBLISH auction_broadcast:{id}
        API->>API: Outbid notification → ARQ
        API-->>Bidder: 200 OK
        RD-->>WS: message received
        WS->>WS: single JSON serialize (orjson)
        WS->>Viewers: WebSocket push — all viewers
    end
```

### 6.2 Auction State Machine

```
                 start()
[idle] ─────────────────────► [active]
                                  │
              pause()             │         resume()
                  ┌───────────────┤ ◄────────────────┐
                  ▼               │                   │
             [paused] ────────────┘                   │
                  │                                   │
                  │ end() / accept_bid()              │
                  ▼                                   │
             [completed]                              │
                                                      │
[active] ──── request_buy_it_now() ──► [buy_it_now_pending]
                                              │
                      accept_buy_it_now() ────┤──── reject_buy_it_now()
                                              ▼         │
                                         [completed]    ▼
                                                   (back to active/paused)
```

### 6.3 Stream Start and Disconnect Flow

```mermaid
sequenceDiagram
    actor Host as 📱 Host
    participant API as node1 FastAPI
    participant LK as LiveKit (node3 or node4)
    participant RD as Redis

    Host->>API: POST /api/streams/
    API->>LK: Create room + generate host token
    LK-->>API: roomName, token
    API->>RD: SET active_streams:{id} (metadata)
    API-->>Host: streamId, token, wsUrl (live1 or live2)

    Host->>LK: SDK connect (wss://live1.teqlif.com)
    LK-->>Host: RoomConnectedEvent
    Host->>API: POST /api/streams/{id}/confirm-live
    Host->>LK: Publish camera + mic track

    Note over LK: BWE drop or server-side room deletion
    LK-->>Host: RoomDisconnectedEvent (reason=roomDeleted)
    Host->>Host: _onRoomTerminatedByServer()
    Host->>API: POST /api/streams/{id}/end
    Host->>Host: Toast + navigate to SellerReport

    Note over Host: User ends voluntarily
    Host->>Host: _endStream() → dialog → confirm
    Host->>LK: disconnect()
    Host->>API: POST /api/streams/{id}/end
```

### 6.4 AI Proxy Fallback Chain

```mermaid
sequenceDiagram
    actor User as 📱 Seller
    participant API as node1 FastAPI
    participant N6 as node6 AI Proxy (Primary — US)
    participant N5 as node5 AI Proxy (Fallback — EU)
    participant GEM as Google Gemini
    participant GROQ as Groq API

    User->>API: POST /api/listings/generate-description
    API->>N6: POST /generate (timeout 45s, WG)
    alt node6 success
        N6->>GEM: generateContent (unrestricted US)
        GEM-->>N6: generated text
        N6-->>API: 200 {text, provider:"gemini"}
        API-->>User: description delivered
    else node6 timeout / 4xx / down
        API->>N5: POST /generate (timeout 30s, WG)
        N5->>GROQ: chat.completions
        GROQ-->>N5: generated text
        N5-->>API: 200 {text, provider:"groq"}
        API-->>User: description delivered
    end
```

### 6.5 Media Upload Flow (Presigned Upload — V2.0+)

```mermaid
sequenceDiagram
    actor Client as 📱 Client
    participant API as node1 FastAPI
    participant MN as MinIO (uploads.teqlif.com)

    Client->>API: POST /api/media/presign {filename, content_type}
    API->>MN: S3 generate_presigned_url (PUT, 5 min TTL)
    MN-->>API: presigned URL
    API-->>Client: {upload_url, object_key}

    Client->>MN: PUT {upload_url} — binary direct upload
    MN-->>Client: 200 OK (etag)

    Client->>API: POST /api/listings or /api/streams/thumbnail
    Note right of Client: {object_key: "..."} — no binary
    API->>API: save object_key
```

**Rule:** The API never receives binary data. All media flows client → MinIO directly.

### 6.6 OTA Localization Flow

```mermaid
sequenceDiagram
    participant DEV as Developer (local)
    participant GIT as Git / VPS monorepo
    participant SYNC as sync_main.py (node1)
    participant RD as Redis (node1)
    participant APP as Flutter App

    DEV->>GIT: Add key to ARB file → git push
    GIT->>GIT: git pull (node1 VPS)
    GIT->>SYNC: sudo teqlif-restart → ExecStartPre
    SYNC->>RD: DEL pack:tr, DEL version:tr (each language)
    SYNC->>RD: SET pack:tr {json}, SET version:tr {hash}

    APP->>APP: App start / foreground
    APP->>RD: GET version:tr (cached hash check)
    alt Hash changed
        APP->>RD: GET pack:tr
        RD-->>APP: all translations JSON
        APP->>APP: LocalizationService.update()
    end
    APP->>APP: t('key') → updated translation
```

**Rule:** No translation is written directly to SQL. The ARB → push → `sync_main.py` chain is mandatory.

### 6.7 Redis HA Failover Flow

```mermaid
sequenceDiagram
    participant APP as All Clients (node1/3/4)
    participant HAP as HAProxy (127.0.0.1:6379)
    participant RD1 as Redis node1 (10.10.0.1:6379)
    participant RD2 as Redis node2 (10.10.0.2:6379)
    participant TIMER as redis-failover.timer (node2)
    participant TG as Telegram

    APP->>HAP: Redis commands
    HAP->>RD1: balance first (active)

    Note over RD1: node1 Redis crashes...
    HAP->>RD1: health check (fail × 3, 10s)
    HAP->>RD2: failover — backup activates
    APP->>HAP: Redis commands (uninterrupted)

    TIMER->>RD1: ICMP + Redis PING (3 failures)
    TIMER->>RD2: REPLICAOF NO ONE
    RD2->>RD2: promote to master
    TIMER->>TG: "🔴 node1 — Redis down"

    Note over RD1: node1 recovered
    Note over DEV: Manual switchback
    RD2->>RD1: REPLICAOF 10.10.0.1 6379
    TG->>TG: (manual notification)
```

---

## 7. Deployment View (V2.1)

### 7.1 Node Inventory

| Node | WG IP | Public IP | Type | Provider / Location | CPU | RAM | Disk | Role |
|---|---|---|---|---|---|---|---|---|
| **node1** | 10.10.0.1 | 193.70.46.74 | Bare metal | OVH Gravelines FR | Xeon E-2236 6c/12t | 32 GB ECC | 2×512 GB NVMe RAID-1 | Core — API, PG, Redis, MinIO |
| **node2** | 10.10.0.2 | 135.125.223.43 | Bare metal | OVH Saarbrücken DE | Xeon D-2123IT 4c/8t | 32 GB ECC | 2×4 TB HDD RAID-1 (~440 IOPS) | Backup + Redis replica + Mail |
| **node3** | 10.10.0.3 | 51.75.74.124 | KVM VPS | OVH Frankfurt DE | 6 vCPU (Haswell) | 11.4 GB | 98 GB SSD | LiveKit SFU — live1.teqlif.com |
| **node4** | 10.10.0.4 | 135.125.175.223 | KVM VPS | OVH Frankfurt DE | 6 vCPU (Haswell) | 11.4 GB | 98 GB SSD | LiveKit SFU — live2.teqlif.com |
| **node5** | 10.10.0.5 | 45.146.252.165 | KVM VPS | ZAP Münster DE | 4 vCPU EPYC 7763 | 7.8 GB | 49 GB SSD | Staging + AI Fallback |
| **node6** | 10.10.0.6 | 5.249.165.10 | KVM VPS | ZAP Virginia US | 4 vCPU EPYC 7763 | 3.8 GB | 49 GB SSD | AI Primary (Gemini, US) |
| **nodeData** | 10.10.0.10 | 51.91.14.87 | Bare metal | OVH Gravelines FR | Xeon D-2123IT 4c/8t | 31 GB ECC | 2×512 GB NVMe RAID-0 | ClickHouse · teqlif-tracking · Lambda ARQ |
| **nodeMonitor** | 10.10.0.99 | 94.16.105.135 | KVM VPS | Netcup Karlsruhe DE | 2 vCPU | 2 GB | 60 GB SSD | Prometheus · Loki · Alertmanager · Uptime Kuma (Grafana on-demand) |
| **node101** | 10.10.0.101 | 195.206.234.142 | KVM VPS | DELUXHOST Kerkrade NL | 2 vCPU | 2 GB | 1 TB HDD | Offsite DR (Restic REST Server) |

### 7.2 WireGuard Mesh Topology

```mermaid
flowchart LR
    INET["🌐 Internet"]

    INET -->|"api.teqlif.com\n(Cloudflare Proxy)"| N1
    INET -->|"live1.teqlif.com\n(DNS Only)"| N3
    INET -->|"live2.teqlif.com\n(DNS Only)"| N4
    INET -->|"tracking.teqlif.com\n(DNS Only)"| ND

    subgraph WG["WireGuard Mesh 10.10.0.0/24 — ChaCha20-Poly1305"]
        N1["⚡ node1\nCore\n10.10.0.1"]
        N2["🛡️ node2\nBackup\n10.10.0.2"]
        N3["📹 node3\nStream #1\n10.10.0.3"]
        N4["📹 node4\nStream #2\n10.10.0.4"]
        N5["🧪 node5\nStaging+AI\n10.10.0.5\nWG:443/UDP"]
        N6["🤖 node6\nAI Primary\n10.10.0.6"]
        ND["📊 nodeData\nClickHouse\n10.10.0.10"]
        NM["👁️ nodeMonitor\n10.10.0.99"]
        N101["💾 node101\nOffsite DR\n10.10.0.101"]

        N1 <--> N2 & N3 & N4 & N5 & N6 & ND & NM & N101
        N2 <--> N3 & N4 & N5 & N6 & ND & N101
    end
```

**Note:** node5 and node6 (ZAP Hosting) run WireGuard on port `443/UDP` — the provider DDoS filter blocks standard UDP 51820.

### 7.3 DNS Architecture

| Domain | DNS Mode | Target | Note |
|---|---|---|---|
| `teqlif.com` | Cloudflare Proxy | node1 | CDN + WAF |
| `api.teqlif.com` | Cloudflare Proxy | node1:443 | Rate limit + DDoS |
| `uploads.teqlif.com` | DNS Only | node1:443 | MinIO direct — CF SSL Bypass |
| `live1.teqlif.com` | DNS Only | node3:443 | WebRTC — CF doesn't support WebRTC |
| `live2.teqlif.com` | DNS Only | node4:443 | WebRTC — CF doesn't support WebRTC |
| `tracking.teqlif.com` | DNS Only | nodeData:443 | Direct event ingestion — bypasses node1 |
| `mail.teqlif.com` | DNS Only | node2 | MX + DKIM + SPF + DMARC |
| `staging.teqlif.com` | Cloudflare Proxy | node5 | Staging API |
| `api-staging.teqlif.com` | Cloudflare Proxy | node5 | Staging API |
| `staging.uploads.teqlif.com` | DNS Only | node5:9100 | Staging MinIO |
| `live-staging.teqlif.com` | DNS Only | node5:7890 | Staging LiveKit |

### 7.4 Systemd Deploy Flow

```
git push
  │
  └── on all nodes: sudo teqlif-restart
        │
        ├── git pull (update monorepo)
        │
        ├── systemctl stop teqlif-*.service
        │   (Wants=app, PartOf/BindsTo=workers)
        │
        ├── ExecStartPre[0]: alembic upgrade head
        │   (node1 only)
        │
        ├── ExecStartPre[1]: python sync_main.py
        │   (ARB → Redis pack + version)
        │
        ├── uvicorn FastAPI starts (lifespan)
        │
        └── teqlif-worker-*.service starts
```

**Rule:** `sudo teqlif-restart` is the single restart command on all nodes. Never use `systemctl restart teqlif-app.service` directly.

### 7.5 Backup Architecture

```
node1 PostgreSQL ──WAL stream──→ node2 pg_receivewal (RPO ≈ < 1 min)
node1 PostgreSQL ──pg_dump─────→ node2 /project/teqlif/backups/pg_dump/ (03:00 UTC)
nodeData ClickHouse ──WG:9000──→ node2 /project/teqlif/backups/clickhouse/ (03:20 UTC)
node2 Redis replica ──BGSAVE───→ node2 /project/teqlif/backups/redis/ (03:40 UTC)
node1 MinIO ────────mc mirror──→ node2 /project/teqlif/backups/minio/ (05:30 UTC)
nodeMonitor ────────rsync──────→ node2 /project/teqlif/backups/{loki,uptime_kuma,nodemonitor_config}/ (06:00–06:10 UTC)
All backup dirs ────restic─────→ node101 (06:30 UTC, WireGuard, offsite DR)

Weekly: pg_basebackup node1 → node2 (Sunday 08:30 UTC, enables PITR ~1 min RPO)
```

**Storage:** node2 HDD RAID-1, 2×4 TB. Single backup center. `pg_receivewal` streams PG WAL continuously (RPO ≈ < 1 min).

---

## 8. Crosscutting Concepts

### 8.1 Security Layers

| Layer | Component | Protection |
|---|---|---|
| L1 — Network Edge | Cloudflare WAF + Turnstile | DDoS (volumetric), bot filtering, CAPTCHA |
| L2 — Ingress | nginx rate limiting | 1800 req/min, 200 burst per IP; Fail2ban brute-force |
| L3 — Application | JWT (HS256) + AntiBotMiddleware | Token validation; fingerprint-based bot detection |
| L4 — Internal Network | WireGuard (ChaCha20-Poly1305) | All inter-service traffic encrypted; DB/Redis not exposed to internet |
| L5 — Data | MinIO bucket policy + presigned TTL | No perpetual URLs for media; each URL valid 5 min |
| L6 — Server | UFW + SSH key-only | Each node minimum ports open; root login disabled |

**Secret management:** `.env`, WireGuard private key, `alertmanager.yml` never enter Git. Stored under `/project/teqlif/config/` with 600 permissions.

### 8.2 Observability

**Center: nodeMonitor (10.10.0.99)**

```
All nodes
  ├── node-exporter :9100 ──scrape──→ Prometheus :9090 (nodeMonitor)
  │                                        └── Alertmanager 127.0.0.1:9093
  │                                              └── Telegram notification
  │
  ├── Promtail ──push──→ Loki :3100 (nodeMonitor)
  │                           └── Grafana :3000 (on-demand — disabled by default;
  │                                              start: sudo systemctl start grafana-server.service)
  │
  └── Metrics Agent (teqlif-metrics-agent.service)
        ├── Local service health check (HTTP + systemd)
        ├── CPU/RAM/Disk metrics (threshold: CPU>85%, RAM>88%, Disk>82%)
        ├── Writes all metrics to Redis node1 → EdgeOrchestrator reads
        └── Telegram alert: 🔴 service DOWN / ✅ recovered / ⚠️ backup stale
```

**Alert message format:**
- `🔴 node1 — PostgreSQL down` / `✅ node1 — PostgreSQL recovered`
- `🔴 node1 — CPU 91% (limit 85%)` / `✅ node1 — CPU normal (72%)`
- `⚠️ node1 — PostgreSQL backup stale (26h 30m)`

**Uptime Kuma (nodeMonitor):** 17 monitors:

| Group | Monitor | Type |
|---|---|---|
| Production API | api.teqlif.com/health | HTTP |
| Production API | api.teqlif.com WebSocket | TCP |
| Storage | uploads.teqlif.com/minio/health/live | HTTP |
| Streaming | node3 nginx :443 | TCP |
| Streaming | node4 nginx :443 | TCP |
| Staging | api-staging.teqlif.com/health | HTTP |
| AI Proxy | node6 AI Proxy :8001 | TCP |
| AI Proxy | node5 AI Proxy :8001 | TCP |
| Mail | mail.teqlif.com SMTP :25 | TCP |
| Mail | mail.teqlif.com IMAP :993 | TCP |
| Internal | node1 nginx :80 | TCP |
| Internal | node5 nginx :80 | TCP |
| Internal | nodeMonitor Prometheus :9090 | TCP |
| **nodeData** | **teqlif-tracking (tracking.teqlif.com/health)** | **HTTP** |
| **nodeData** | **ClickHouse HTTP :8123** | **TCP** |
| **nodeData** | **node-exporter :9100** | **TCP** |
| **nodeData** | **crowdsec-cf-sync** | **Push** |

**Sentry:** Backend (node1) and Staging (node5) application errors monitored in real time.

**teqlif-agent (CRDT Gossip Mesh):** Runs as `teqlif-agent.service` on every node (`/opt/teqlif-agent/agent.py`). Operates in parallel with `teqlif-metrics-agent`.

- **SQLite CRDT database** — local SQLite on each node (LWW semantics); resilient to network partitions
- **HTTP Gossip Mesh** — each node syncs with others over HTTP (60s cycle); no Redis or central coordinator required
- **Leader election** — highest-priority reachable node is leader; leader sends Telegram alerts
- **watchdog.py** — reads `teqlif:agent:job_ok` Redis hash; alerts if ARQ job is overdue by >50% of `watchdog_m`
- **healer.py** — monitors systemd services; auto `reset-failed` + `start` with 10-min cooldown on `failed` state
- **gossip.py** — HTTP delta sync to peer nodes every 60 seconds

### 8.3 OTA Localization (i18n)

- **Languages:** Turkish, English, Arabic, Russian
- **Source format:** ARB files (`documents/language/app_*.arb`)
- **Distribution:** `sync_main.py` → Redis `pack:{lang}` + `version:{lang}` keys
- **Client:** checks hash on app start or foreground; pulls if changed
- **Fallback:** bundled ARB used if Redis unreachable
- **Rule:** New strings added to ARB first, used with `tOr('key', 'fallback')`. Manual SQL writes are banned.
- **Cache invalidation:** When deleting manually, `pack` + `version` keys are deleted together.

### 8.4 Database Migration Strategy

- **Tool:** Alembic (async, asyncpg)
- **Trigger:** `sudo teqlif-restart` → ExecStartPre `alembic upgrade head`
- **Constraint — asyncpg multi-statement:** Each SQL command must be in a separate `op.execute()` call.
- **Constraint — revision ID:** ≤ 32 characters
- **Constraint — `CREATE INDEX CONCURRENTLY`:** Cannot run inside a transaction; mark migration with `transaction=False`.
- **Staging:** Use `pg_dump --schema-only` + `alembic stamp head`. Do not run `alembic upgrade head` directly on staging.
- **Connection:** `psql`, `pg_dump` require `-h 127.0.0.1` for TCP (instead of peer auth).

### 8.5 Scheduled Job Transitions

No delayed business logic is built with `asyncio.create_task + sleep`. Instead:
- Add a `scheduled_at` field to the DB
- ARQ poller queries this field
- No transition is lost on system restart

### 8.6 ML / AI Pipeline

| Model | Algorithm | Purpose | Refresh |
|---|---|---|---|
| **Listing Embedding** | MiniLM-L6-v2 (384 dim) | Listing text similarity; FAISS ANN search | On listing creation (ARQ) |
| **User Preference Embedding** | MiniLM-L6-v2 (384 dim) | User interest profile; updated after won auction | Purchase event |
| **Feed ALS** | Alternating Least Squares | Main feed personalization; matrix factorization | Sunday 01:30 |
| **SwipeLive ALS** | ALS (customized) | SwipeLive ranking | Sunday 05:15 |
| **BPR** | Bayesian Personalized Ranking | Ranking from implicit feedback | Mon/Wed/Fri 05:15 |
| **Item2Vec** | Word2Vec analog | Co-viewed/purchased listing similarities | Sunday 05:30 |
| **KMeans Cold Start** | K-Means clustering | Initial recommendations for new users | Wed+Sun 05:45 |
| **Thompson Sampling** | Beta distribution bandit | Explore/exploit balance (SwipeLive) | Real-time |
| **Quality Model** | RandomForest (sklearn) | Listing quality score (0–1) | Sunday 06:30 |
| **NSFW** | Image classifier | Listing image obscenity detection; auto-moderation | On listing creation |
| **pHash** | Perceptual hashing | Duplicate listing detection | On listing creation |
| **Churn** | GradientBoosting | Activity loss prediction; airdrop trigger | Monday 05:45 |
| **NER** | Turkish entity extraction | Brand/model from listing title/description | On listing creation |
| **FAISS Index** | IVFFlat (384 dim) | ANN embedding search | 2× daily (00:00, 12:00) |
| **User Interest** | Signal aggregation | Category interest score | 4× daily |
| **Influence Score** | Graph-based | User influence score (follow/interaction network) | Sunday 06:30 |
| **Trust Score** | Rule-based + ML | User trust score; badge effect | 03:20 |

**AI Description Chain:** `generate_listing_description()` → node6 Gemini (US, unrestricted) → node6 Groq → node5 Groq → node5 Gemini → local MiniLM fallback. Category-based prompt templates (`llm_templates.py`).

### 8.7 teqlik Economy

**Starting balance:** New user receives 100 teqlik.

| Transaction Type | Flow | Description |
|---|---|---|
| `airdrop` | Platform → User | Automatic gift to high churn-risk users |
| `welcome_bonus` | Platform → Referred | New user who used referral code |
| `referral_bonus` | Platform → Referrer | When referred user completes registration |
| `web_topup` | TRY → teqlik | Purchase via web |
| `send_gift` | User → System | Gift sent in live stream |
| `receive_gift` | System → Host | Standard 70% / PRO 95% commission |
| `spend_ai` | User → System | AI price estimation (PRO monthly free limit) |
| `spend_ai_desc` | User → System | AI listing description |
| `spend_ad_campaign` | User → System | Sponsored listing campaign |
| `spend_lead_gen` | User → System | Hot-lead notification |
| `spend_blast` | User → System | Bulk audience notification |
| `spend_retargeting` | User → System | Retargeting notification |
| `spend_boost` | User → System | Free boost (PRO credit) |
| `spend_boost_paid` | User → System | Paid boost |
| `spend_reactivation` | User → System | Reactivate an inactive listing |

**Atomic transaction guarantee:** `UPDATE users SET teqlik_balance = teqlik_balance - :cost WHERE id = :uid AND teqlik_balance >= :cost RETURNING teqlik_balance` — race condition protection in a single SQL.

**PRO credit system:** PRO users get monthly free usage for AI pricing, description, boost, etc. When the limit is exceeded, teqlik is charged (`credit_service.py`).

### 8.8 Background Jobs (ARQ)

**Two queues:** `default` (general) and `critical` (payment/money operations).

**Instant-triggered jobs:**
- `generate_listing_embedding_task` — new listing embedding
- `send_stream_started_notifications` — multicast push to followers
- `send_smart_auction_alerts` — viewer alert at auction end
- `notify_outbid_task` / `notify_auction_losers_task` — bid loss notifications
- `send_budget_match_notifications_task` — notify users matching budget
- `nsfw_check_task` / `compute_listing_phash_task` — content scanning
- `delayed_close_stream_task` — delayed close on host disconnect
- `delayed_call_timeout_task` / `invite_timeout_task` — call/co-host timeout

**Daily cron jobs (selected):**

| Time (UTC) | Job |
|---|---|
| 00:00/06:00/12:00/18:00 | Calculate user interest scores |
| 01:50 | PG buffer → ClickHouse sync |
| 03:00 | PostgreSQL dump (to node2) |
| 03:20 | Seller badge scores · User budget ceilings · Trust scores |
| 03:55/15:55 | Populate ForYou feed (2× daily) |
| 08:00 | Process churn & airdrop |
| 08:10 | Deactivate expired listings (push to owner) |
| 08:20 | Delete expired inactive listings (push to owner) |
| 08:30 | Hesitation retargeting |
| 09:00/13:00 | TCMB exchange rate refresh |
| 09:30 | **Listing expiry warning** — push 48 h and 24 h before expiry; Redis dedup |
| 10:30 | **Post-sale rating nudge** — buyer↔seller push after purchase; Redis TTL 30 d |
| 11:00 | Subscription expiry warnings |
| Every 5 min | Flush Redis interaction queue → PG + ClickHouse |
| Every 10 min | Sync ad campaign statuses |
| Every 15 min | Check search alerts · PRO expiry check |
| Hourly | Clean expired stories · Rebuild FAISS index |
| Weekly | Train ALS/BPR/Item2Vec/KMeans models |

### 8.9 Subscription System (In-App Purchase)

| Tier | Plan | Product ID | Platform |
|---|---|---|---|
| tier1 — PRO | Monthly | `teqlif_pro_1m` | iOS + Android |
| tier1 — PRO | Annual | `teqlif_pro_12m` | iOS + Android |
| tier2 — PRO Plus | Monthly | `teqlif_pro_plus_1m` | iOS + Android |
| tier2 — PRO Plus | Annual | `teqlif_pro_plus_12m` | iOS + Android |
| tier3 — Premium | Monthly | `teqlif_premium_1m` | iOS + Android |
| tier3 — Premium | Annual | `teqlif_premium_12m` | iOS + Android |
| tier4 — Premium Plus | Monthly | `teqlif_premium_plus_1m` | iOS + Android |
| tier4 — Premium Plus | Annual | `teqlif_premium_plus_12m` | iOS + Android |

**Architecture:**
- **Mobile:** `IapService` (`in_app_purchase` Flutter pkg) → `StorePayloadBuilder.forCurrentPlatform()` → Android: `{purchase_token, product_id, package_name}` JSON; iOS: JWS `serverVerificationData`
- **Backend:** `POST /api/wallet/verify-purchase` → `VerifyPurchaseCommand` → `GooglePlayVerifier` / `AppleVerifier` → update `user.user_type`
- **iOS sync:** `POST /api/wallet/subscription/sync` → `ReconcileSubscriptionCommand` → Apple Server API
- **Security (ADR §69):** `try_amount` is not taken from the client; server uses `_PRODUCT_TRY_PRICES` table
- **Single source of truth:** `kSubscriptionPlansByTier` in mobile `subscription_plan.dart`; `kProductTierMap` auto-derived

### 8.10 Stream Recording Lifecycle

```
recording → encoding → encoded → transferring → available → expired → archived
```

- **24-hour viewing window** (`expires_at = available_at + 24h`)
- **MinIO ILM:** `recordings/` prefix → 2-day TTL (independent of node2)
- **`archive_recordings_task`:** Does not transition until both conditions are met: `node2_confirmed_at IS NOT NULL` AND `transferred_at < NOW() - INTERVAL '2 days'`
- **Flutter:** `my_recordings_screen` → `recording_detail_screen` → 24h countdown timer
- **Tiered DM Archive:** Messages older than 1 year → MinIO `teqlif-dm` bucket → `dm-archive/{thread_id}/{year}.json.gz`; `has_archive` flag triggers "Load old messages" button in Flutter UI

### 8.11 CI/CD Pipeline (GitHub Actions)

| Workflow | Tetikleyici | Adımlar |
|----------|-------------|---------|
| `backend-ci` | push/PR → `main` (`backend/**` değişince) | ruff lint + ruff format check + pytest |
| `flutter-ci` | push/PR → `main` (`mobile/**` değişince) | flutter analyze + flutter test |
| `migration-check` | push/PR → `main` | `alembic heads` — tek migration head doğrulama |
| `security-scan` | push → `main` + haftalık (Pazartesi 03:00 UTC) | pip-audit (CVE) + trivy fs scan + gitleaks secret scan |

**Güvenlik taraması:**
- pip-audit: `--ignore-vuln PYSEC-2026-4298 PYSEC-2026-1325` (python-jose kaldırıldı; bu ignore'lar artık gereksiz)
- trivy: `severity: CRITICAL,HIGH`, `ignore-unfixed: true`, `scan-ref: backend/`

---

## 9. Architecture Decisions (ADR)

Detailed ADR document: `deploy/scale/V2.1/documents/teqlif_architectural_decisions.md`

| # | Decision | Rejected | Rationale |
|---|---|---|---|
| ADR-01 | **Gateway removed (V2.1)** | Nginx gateway server (V1.3) | Cloudflare → node1 direct; eliminated extra hop and SPOF |
| ADR-02 | **LiveKit nodes isolated** | Running on Core node (node1) | WebRTC high I/O and CPU consumption; node3/4 separate |
| ADR-03 | **ClickHouse moved to nodeData** | node2 HDD | NVMe ~30× faster 4k I/O; node2 HDD freed for backup |
| ADR-04 | **WireGuard port 443/UDP** | Default 51820/UDP | ZAP Hosting DDoS filter blocks standard UDP |
| ADR-05 | **Presigned Upload (V2.0+)** | Binary transfer via API | API uses no resources; client writes directly to MinIO |
| ADR-06 | **OTA Localization (Redis)** | Fixed in-app translations | 4 languages updated live without an App Store release |
| ADR-07 | **MVVM + Riverpod (Flutter)** | BLoC or setState | ViewModel independent of BuildContext; compile-time safe async state |
| ADR-08 | **ARQ two queues (general + critical)** | Single queue | Payment/money operations in critical queue; feed/analytics in general |
| ADR-09 | **Scheduled_at + Poller** | `asyncio.create_task + sleep` | Delayed transitions are not lost after restart |
| ADR-10 | **CSP: `data-*` + event delegation** | `innerHTML onclick=...` | XSS surface area zeroed; inline handlers banned |
| ADR-11 | **Stalwart SMTP (self-hosted)** | Brevo SaaS | Reduced dependency; mail.teqlif.com under our control; aiosmtplib → :465 |
| ADR-12 | **HAProxy + Redis replica HA** | Single Redis, Sentinel (V2.2 plan) | < 30 s automatic failover without Sentinel complexity |
| ADR-13 | **Multi-project isolation model** | Single-tenant node | Bare metal multi-project use; zero collision |
| ADR-14 | **`sudo teqlif-restart` (single command)** | Direct restart with service name | Standard across all nodes; ordering guarantee; worker reconnection |
| ADR-15 | **Declarative `watched_services` (teqlif-agent SSOT)** | Filesystem scan of `/etc/systemd/system/` | Prevents false positives from masked/DR-standby services and blind spots from missing units; `configs/<node>.yaml` is single source of truth |
| ADR-16 | **nginx per-project subdirectory isolation** | Flat `conf.d/*.conf` | Extends ADR-13: each project owns `/etc/nginx/conf.d/<project>/`; `00-shared/` for global configs; `sync_nginx()` touches only its own subdirectory; rollback isolated per project |
| ADR-17 | **nginx multi-project security baseline** | Ad-hoc per-file | `$remote_addr` after `real_ip_header`; `$global_blocked_ip` namespace-safe geo var; `00-shared/00-default-reject.conf` catches unknown hosts; Cloudflare mTLS on all CF-proxied blocks; `Connection ""` for upstream keepalive; `/static/` repeats all security headers (nginx inheritance rule) |
| ADR §63 | **ARQ workers use `After=` (not `BindsTo`)** | `BindsTo=teqlif.service` | Active jobs are not killed when FastAPI restarts |
| ADR §64 | **node-exporter textfile + SMART, Alertmanager inhibit_rules** | — | NVMe/HDD SMART metrics in Prometheus; NodeDown correctly suppresses only warning-level alerts |
| ADR §65 | **nginx 429, LiveKit webhook over WG, `/refresh` excluded from rate limit** | 503 default, Cloudflare webhook | No Http5xx false positives; no CGNAT session drops |
| ADR §66–69 | **CH parameterized query, MinIO IDOR, Redis cache flood, XSS/OTP** | f-string CH queries | Injection, IDOR, DoS, XSS surface zeroed |
| ADR §70 | **ClickHouse moved from node2 to nodeData** | node2 HDD ClickHouse | NVMe ~30× speed; node2 HDD freed for sequential backup I/O |

---

## 10. Quality Requirements

### 10.1 Quality Tree

```mermaid
flowchart TB
    Q["teqlif\nQuality Goals"]

    Q --> AVA["⚡ Availability"]
    Q --> PERF["🚀 Performance"]
    Q --> SEC["🔒 Security"]
    Q --> OPS["🔧 Operations"]

    AVA --> A1["LiveKit DNS Round Robin\nlive1 / live2"]
    AVA --> A2["AI Proxy Failover\nnode6 → node5"]
    AVA --> A3["Redis HA\nHAProxy + replica\n< 30 s failover"]

    PERF --> P1["Bid fan-out\n< 100 ms"]
    PERF --> P2["WebRTC capacity\nnode3+4 total ~4 Gbps"]
    PERF --> P3["OTA localization\nRedis < 5 ms"]

    SEC --> S1["Cloudflare DDoS\n+ Turnstile"]
    SEC --> S2["WireGuard internal isolation\nDB/Redis not on internet"]
    SEC --> S3["Presigned URL\n5 min TTL"]

    OPS --> O1["Single-command deploy\nsudo teqlif-restart"]
    OPS --> O2["OTA translation\nARB → Redis"]
    OPS --> O3["Centralized monitoring\nnodeMonitor\n(Grafana on-demand)"]
```

### 10.2 Quality Scenarios

| # | Scenario | Expected Behavior | RTO / RPO |
|---|---|---|---|
| S1 | node3 (LiveKit) crashes | New connections go to node4 after DNS TTL; active streams disconnect, client reconnects | RTO: DNS TTL (60 s) / RPO: 0 |
| S2 | node1 disk failure | node2 WAL stream restore from last point; pg_dump backup available | RTO: ~30–60 min / RPO: < 1 min |
| S3 | Bid storm (500 concurrent) | Redis rate limiter + PG `SELECT FOR UPDATE` — only first valid bid processed; no race condition | — |
| S4 | Gemini (US) rate limit / crash | node6 timeout → node5 Groq fallback; user unaffected | RTO: ~5 s |
| S5 | node1 Redis crash | HAProxy 3×10 s check → switch to node2; auto-promote timer → Telegram notification | RTO: ~30 s / RPO: async replica lag |
| S6 | Host BWE congestion | LiveKit `roomDeleted` → `_onRoomTerminatedByServer()` — no dialog, direct to SellerReport | User notices |
| S7 | Redis OTA cache corruption | Manual `DEL pack:{lang} version:{lang}` → re-run `sync_main.py` | ~1 min |

---

## 11. Risks and Technical Debt

| # | Risk / Debt | Impact | Current Mitigation | Permanent Solution |
|---|---|---|---|---|
| R1 | **node1 SPOF (Core)** | node1 HW failure stops API + DB completely | node2 WAL stream (RPO < 1 min); ~30 min manual failover | Patroni HA — nodeData NVMe a potential replica candidate; not yet implemented |
| R2 | **node2 HDD IOPS Limit** | Cannot match node1 NVMe (~5000 IOPS) as PG failover target | Used only as last resort | nodeData NVMe RAID-0 as CH node — backup split strategy under evaluation |
| R3 | **ZAP Hosting Noisy Neighbor** | node5/6 shared infrastructure; CPU throttling possible | node5/6 only for Staging + AI — no Core impact | Upgrade to dedicated VPS |
| R4 | **ZAP Panel Session Expiry** | ZAP panel requires login every 90 days; access locks if skipped | Calendar reminder | — |
| R5 | **MinIO Single Node** | Media inaccessible on node1 MinIO failure | node2 daily mc mirror | MinIO distributed mode (3+ nodes) or object storage replication |
| R6 | **Redis Replica Async Lag** | Last few writes may be lost at failover moment | Async replica (AOF+RDB node1) | Sync replica + WAIT command (latency tradeoff) |

---

## 12. Glossary

| Term | Description |
|---|---|
| **teqlik** | teqlif's native virtual currency. Users load TRY and buy teqlik; used for gifts to streamers, bids, AI, and ads. 100 teqlik signup bonus. |
| **SwipeLive** | Vertical scroll feed. PageView + AutomaticKeepAliveClientMixin keeps LiveKit connections alive without eviction. Ranked by ALS + Thompson Sampling. |
| **WAL Streaming** | PostgreSQL Write-Ahead Log continuous transfer. node1 → node2 pg_receivewal. Provides RPO < 1 min. |
| **LiveKit SFU** | Selective Forwarding Unit. node3 (live1) and node4 (live2) running v1.13.7. Flutter SDK v2.5.4. |
| **CQRS** | Command Query Responsibility Segregation. Codebase has `use_cases/commands/` (write) and `use_cases/queries/` (read) separation. |
| **WireGuard Mesh** | Fully-connected topology where all nodes communicate P2P over encrypted 10.10.0.0/24. |
| **ARQ** | Python async job queue. Runs on Redis; two queues: default (general) and critical (payment/money). |
| **presigned URL** | MinIO's S3-compatible temporary upload link (5 min TTL). Client bypasses the API and writes directly to MinIO. |
| **Metrics Agent** | `teqlif-metrics-agent.service` running on each node. Service health + resource metrics → Redis; sends Telegram alerts. |
| **OTA Localization** | ARB → `sync_main.py` → Redis. Translations updated live without an app release. |
| **HAProxy (Redis)** | Listens on `127.0.0.1:6379` on node1/3/4; prefers node1 Redis with `balance first`; 3 failed checks → switch to node2. |
| **auto-promote timer** | node2 `redis-failover.timer`. Runs every 10 s; 3 node1 Redis failures → `REPLICAOF NO ONE` → promote to master + Telegram. |
| **nodeMonitor** | Central monitoring node (10.10.0.99, Netcup Karlsruhe). Prometheus + Loki + Alertmanager + Uptime Kuma. Grafana on-demand (`sudo systemctl start grafana-server.service`; service kept disabled). |
| **nodeData** | 10.10.0.10, OVH Gravelines FR, NVMe RAID-0 (265k IOPS). Primary ClickHouse analytics node + teqlif-tracking event ingestion + Lambda ARQ pre-compute worker. No PostgreSQL. |
| **teqlif-restart** | Single restart command on all nodes. `sudo teqlif-restart`. Sequential: stop → git pull → alembic → sync_main → start. |
| **Unit of Work** | Transaction management pattern in FastAPI. Wraps multiple repository operations in a single `async with session.begin()`. |
| **Outbox Pattern** | Reliable event publishing. DB commit + event record are atomic; ARQ worker reads from outbox and distributes. |
| **Thompson Sampling** | ML ranking algorithm in SwipeLive. Beta distribution bandit; explore/exploit balance. |
| **MVVM** | Model-View-ViewModel. In Flutter, ViewModel is a Riverpod `AsyncNotifier`; no BuildContext; View listens with `ref.watch`. |
| **Stalwart** | Rust-based mail server on node2. `mail.teqlif.com`. SMTP 25/465/587 + IMAP 993. API connects via aiosmtplib. |
| **Co-host** | A second presentation partner invited by the broadcaster. Camera visible in stream; moderator privileges; invite/accept/remove flow. |
| **Hype Meter** | Real-time excitement indicator fed by heart events in stream chat. Decay loop broadcast via WebSocket. |
| **Direct Sale** | Fixed-price sale during a live stream outside of an auction. Start/stop/resume/end state machine. |
| **Lead Gen** | Buyer sends direct interest notification to seller; seller pushes to target audience. Charged in teqlik. |
| **Blast** | Bulk push notification to audience that has shown interest in a listing. Audience estimation endpoint available. |
| **Retargeting** | Automatic notification at 04:00 UTC to hesitant buyers (viewed but didn't purchase). Charged in teqlik. |
| **PRO** | Premium account tier. Monthly free AI pricing, description, and boost credits + stream analytics + competitor radar. |
| **pHash** | Perceptual Hash. Perceptual fingerprint of a listing image; used for duplicate listing detection. |
| **BPR** | Bayesian Personalized Ranking. Personalized ranking from implicit user feedback (view/like/purchase). |
| **ALS** | Alternating Least Squares. Matrix factorization collaborative filtering; separate models for Feed and SwipeLive. |
| **FAISS** | Fast Approximate nearest neighbor Search library (Meta). Used for 384-dimensional embeddings (IVFFlat). |
| **EdgeOrchestrator** | Multi-ML-node orchestration service. Coordinates distribution of ML workloads from node1 API to node5/6. |
| **AlertManager** | Background service running in node1 lifespan. 60-second cycle audits cluster metrics; sends Telegram on threshold breach; "recovered" on resolution. |
| **teqlif-agent** | CRDT gossip mesh agent running on every node. SQLite + HTTP gossip; modules: watchdog (ARQ job health), healer (auto-restart failed services), janitor (TTL/pipeline), gossip (delta sync). Leader node sends Telegram alerts. |
| **Lambda Architecture** | nodeData runs 6 pre-compute tasks nightly 00:05–00:50 UTC; CH → Redis `lambda:*` keys (TTL 25h). node1 API serves these during active hours without hitting ClickHouse. |
| **Recording** | Stream recording. `available` → 24h → `expired` → `archived` (requires `node2_confirmed_at`). MinIO ILM 2-day TTL on `recordings/` prefix. `my_recordings_screen`. |
| **StorePayloadBuilder** | Mobile IAP platform abstraction. iOS: JWS `serverVerificationData`; Android: `{purchase_token, product_id, package_name}` JSON. Factory: `StorePayloadBuilder.forCurrentPlatform()`. |
| **DM Archive** | DMs older than 1 year archived to MinIO `teqlif-dm` bucket. Hot (PG, 1 year) + Cold (MinIO, indefinite). `has_archive` flag shows "Load old messages" button in Flutter UI. |

---

<div align="center">

*This document reflects the current V2.1 architecture of the project following the ARC42 standard.*  
*Operational details: `deploy/scale/V2.1/documents/01_architecture.md`*  
*All architecture decisions: `deploy/scale/V2.1/documents/teqlif_architectural_decisions.md`*

</div>
