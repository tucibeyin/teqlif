from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class MessageOut(BaseModel):
    id: int
    sender_id: int
    receiver_id: int
    sender_username: str
    content: str
    content_type: Literal["text", "voice", "image", "video", "file"] = "text"
    media_url: str | None = None
    thumbnail_url: str | None = None
    duration_secs: int | None = None
    file_name: str | None = None
    file_size: int | None = None
    is_read: bool
    is_delivered: bool = False
    created_at: datetime

    model_config = {"from_attributes": True}


class ConversationOut(BaseModel):
    user_id: int
    username: str
    full_name: str
    profile_image_thumb_url: str | None = None
    last_message: str
    last_message_type: str = "text"
    last_at: datetime
    unread_count: int
    has_archive: bool = False
    # Avatar durum alanları
    has_story: bool = False
    is_live: bool = False
    active_stream_id: int | None = None


class MessageRequestOut(ConversationOut):
    pass


class SendMessageIn(BaseModel):
    receiver_id: int
    content: str = Field(..., min_length=1, max_length=1000)
    listing_id: int | None = None


MediaContentType = Literal["voice", "image", "video", "file"]
