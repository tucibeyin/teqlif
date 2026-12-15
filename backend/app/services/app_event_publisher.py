"""
Merkezi uygulama olay yayıncısı (AppEventPublisher).

Kullanıcıya özel WS push çağrıları bu servisten geçer.
Tutarlı payload şeması + tek import noktası sağlar.
"""

from app.constants import ws_types
from app.core.ws_manager import ws_manager

_DM_CHANNEL = "dm_broadcast"


async def push_to_notif_channel(user_id: int, payload: dict) -> None:
    """Belirli bir kullanıcının bildirim WS kanalına mesaj yayınlar."""
    await ws_manager.publish(_DM_CHANNEL, f"notif:{user_id}", payload)


async def push_badge_refresh(user_id: int) -> None:
    """Kullanıcıya rozet sayısını yenile sinyali gönderir."""
    await push_to_notif_channel(user_id, {"type": ws_types.BADGE_REFRESH})
