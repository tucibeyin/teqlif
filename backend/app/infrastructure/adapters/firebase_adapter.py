import asyncio
from typing import Any

from app.core.circuit_breaker import CircuitOpenError, fcm_breaker
from app.core.exceptions import ServiceException
from app.core.logger import capture_exception, get_logger
from app.core.ports.push_notification_port import PushNotificationPort

logger = get_logger(__name__)


class _FCMTokenError(Exception):
    """FCM token geçersiz veya kayıtsız — ARQ retry yapılmaz."""


class FirebaseAdapter(PushNotificationPort):
    """
    FCM V1 REST API'yi google-auth ile doğrudan çağıran Adapter.

    firebase_admin.messaging kullanmaz; AuthorizedSession token yönetimini
    tamamen üstlenir. di.py'de project_id ve sa_path ile initialize edilir.
    """

    FCM_SEND_URL = "https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"

    def __init__(self, project_id: str | None, sa_path: str | None):
        self._project_id = project_id
        self._sa_path = sa_path
        self._session = None  # paylaşılan AuthorizedSession — ilk çağrıda kurulur
        if sa_path and project_id:
            logger.info("[FirebaseAdapter] hazır | project=%s", project_id)
        else:
            logger.warning("[FirebaseAdapter] sa_path veya project_id yok — push devre dışı")

    def _get_session(self):
        """İlk çağrıda credentials yükler ve AuthorizedSession oluşturur; sonraki çağrılarda paylaşır."""
        if self._session is None and self._sa_path and self._project_id:
            import google.auth.transport.requests
            from google.oauth2 import service_account

            creds = service_account.Credentials.from_service_account_file(
                self._sa_path,
                scopes=["https://www.googleapis.com/auth/cloud-platform"],
            )
            self._session = google.auth.transport.requests.AuthorizedSession(creds)
            logger.info("[FirebaseAdapter] AuthorizedSession oluşturuldu")
        return self._session

    async def send_notification(
        self,
        token: str,
        title: str,
        body: str,
        data: dict[str, Any] | None = None,
        is_silent: bool = False,
        ttl: int | None = None,
        android_channel_id: str | None = None,
        content_available: bool = False,
    ) -> bool:
        if not token:
            logger.error("[FirebaseAdapter] send_notification çağrıldı ama token boş")
            return False

        if not self._sa_path or not self._project_id:
            logger.error("[FirebaseAdapter] sa_path/project_id eksik — push devre dışı")
            return False

        try:
            async with fcm_breaker:
                msg = self._build_message(token, title, body, data, is_silent, ttl, content_available)
                message_id = await asyncio.to_thread(self._send_http, msg)
                logger.info(
                    "[FirebaseAdapter] Push başarılı | message_id=%s | token=%s…",
                    message_id,
                    token[:12],
                )
                return True

        except CircuitOpenError:
            logger.warning("[FirebaseAdapter] Circuit AÇIK — push atlandı | token=%s…", token[:12])
            return False
        except _FCMTokenError:
            logger.warning(
                "[FirebaseAdapter] Geçersiz/kayıtsız token (event fırlatılıyor) | token=%s…",
                token[:12],
            )
            from app.core.event_bus import event_bus
            from app.core.events import TokenInvalidatedEvent

            event_bus.publish(TokenInvalidatedEvent(token=token))
            return False
        except Exception as exc:
            logger.error(
                "[FirebaseAdapter] Push başarısız | token=%s… | hata=%s",
                token[:12],
                exc,
                exc_info=True,
            )
            capture_exception(exc)
            raise ServiceException(f"Push notification failed: {exc}") from exc

    def _build_message(
        self,
        token: str,
        title: str,
        body: str,
        data: dict[str, Any] | None,
        is_silent: bool,
        ttl: int | None,
        content_available: bool = False,
    ) -> dict:
        formatted_data = {k: str(v) for k, v in data.items()} if data else {}
        # title/body her zaman data payload'a eklenir; android background handler
        # notification bloğuna erişemez, message.data['title'] okur.
        if title:
            formatted_data["title"] = title
        if body:
            formatted_data["body"] = body

        msg: dict = {"token": token, "data": formatted_data}

        # Top-level notification bloğu kasıtlı olarak gönderilmiyor:
        # Android sisteminin foreground'da da banner göstermesini engeller.
        # title/body data payload'da zaten var (yukarıda eklendi).
        # iOS için bildirim gösterimi aşağıda APNs aps.alert ile yapılır.

        android: dict = {"priority": "high"}
        if ttl is not None:
            android["ttl"] = f"{ttl}s"
        msg["android"] = android

        # iOS: APNs alert ile foreground dışında bildirim göster.
        # Foreground'da Flutter setForegroundNotificationPresentationOptions(alert:false) bastırır.
        # is_silent=True (VoIP) için yok — o akış apns_service.py'den PushType.VOIP ile gidiyor.
        # content_available=True: aps["content-available"]=1 → iOS background app'i uyandırır;
        # FirebaseMessagingBackgroundHandler çalışır — CallKit endCall() için gerekli.
        if not is_silent:
            aps: dict = {
                "sound": "default",
                "alert": {"title": title, "body": body or ""},
            }
            if content_available:
                aps["content-available"] = 1
            msg["apns"] = {
                "headers": {
                    "apns-priority": "10",
                    "apns-push-type": "alert",
                },
                "payload": {"aps": aps},
            }

        return msg

    def _send_http(self, msg: dict) -> str:
        """FCM V1 REST API'ye senkron POST. asyncio.to_thread içinde çalışır. Paylaşılan session kullanır."""
        session = self._get_session()

        url = self.FCM_SEND_URL.format(project_id=self._project_id)
        resp = session.post(url, json={"message": msg}, timeout=30)

        if resp.status_code == 200:
            return resp.json().get("name", "")

        # Hata kodunu parse et
        try:
            error_obj = resp.json().get("error", {})
            fcm_status = error_obj.get("status", "")
        except Exception:
            fcm_status = ""

        if resp.status_code in (400, 404):
            raise _FCMTokenError(f"Token geçersiz | http={resp.status_code} | fcm_status={fcm_status}")

        resp.raise_for_status()
        return ""

    def _get_bearer_token(self) -> str:
        """OAuth2 Bearer token döner; gerekirse yeniler. aiohttp paralel gönderim için kullanılır."""
        import google.auth.transport.requests

        s = self._get_session()
        if s is None:
            return ""
        if not s.credentials.valid:
            try:
                s.credentials.refresh(google.auth.transport.requests.Request())
            except Exception as exc:
                logger.error("[FirebaseAdapter] Bearer token yenileme başarısız: %s", exc)
                return ""
        return s.credentials.token or ""

    _MULTICAST_CHUNK = 5_000  # tek gather dalgasındaki max coroutine sayısı

    async def send_multicast(self, tokens: list[str], title: str, body: str, data: dict[str, Any] | None = None) -> dict:
        """FCM V1 — aiohttp + asyncio.Semaphore(50) ile paralel gönderim.

        Eski sıralı requests döngüsü 10.000 token için ~25 dk harcıyordu;
        yeni implementasyon ~5-10 saniyede tamamlanır.
        gather çağrısı 5.000'lik chunk'lara bölünür — 500K+ takipçili
        influencer'larda tek seferde yüz binlerce coroutine nesnesi
        oluşturulmasının neden olacağı heap şişmesini önler.
        """
        if not tokens:
            return {"success": 0, "failure": 0}

        if not self._sa_path or not self._project_id:
            logger.error("[FirebaseAdapter] send_multicast: sa_path/project_id eksik")
            return {"success": 0, "failure": len(tokens)}

        import aiohttp

        access_token = await asyncio.to_thread(self._get_bearer_token)
        if not access_token:
            logger.error("[FirebaseAdapter] send_multicast: access token alınamadı")
            return {"success": 0, "failure": len(tokens)}

        url = self.FCM_SEND_URL.format(project_id=self._project_id)
        req_headers = {
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json",
        }
        semaphore = asyncio.Semaphore(50)

        async def _send_one(token_str: str) -> bool:
            msg = self._build_message(token_str, title, body, data, False, None, None)
            async with semaphore:
                try:
                    async with session.post(
                        url,
                        json={"message": msg},
                        timeout=aiohttp.ClientTimeout(total=30),
                    ) as resp:
                        return resp.status == 200
                except Exception as exc:
                    logger.debug("[FirebaseAdapter] Multicast token hatası: %s", exc)
                    return False

        success = 0
        failure = 0
        connector = aiohttp.TCPConnector(limit=50)
        async with aiohttp.ClientSession(headers=req_headers, connector=connector) as session:
            for i in range(0, len(tokens), self._MULTICAST_CHUNK):
                chunk = tokens[i : i + self._MULTICAST_CHUNK]
                chunk_results = await asyncio.gather(
                    *[_send_one(t) for t in chunk],
                    return_exceptions=True,
                )
                success += sum(1 for r in chunk_results if r is True)
                failure += sum(1 for r in chunk_results if r is not True)

        logger.info(
            "[FirebaseAdapter] Multicast tamamlandı | total=%d success=%d failure=%d",
            len(tokens),
            success,
            failure,
        )
        return {"success": success, "failure": failure}
