from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel


class CallParticipantOut(BaseModel):
    user_id: int
    username: str
    avatar: str | None = None
    role: str  # initiator | callee | guest
    status: str  # invited | ringing | joined | left | rejected | timeout | removed

    model_config = {"from_attributes": True}


class InviteToCallRequest(BaseModel):
    invitee_id: int


class InviteToCallResponse(BaseModel):
    participant_id: int
    invitee_id: int
    status: str  # "invited"


class AcceptGroupInviteResponse(BaseModel):
    livekit_token: str
    livekit_url: str
    room_name: str
    participants: list[CallParticipantOut]


class CallOut(BaseModel):
    id: int
    caller_id: int
    callee_id: int
    room_name: str
    status: str
    had_video: bool
    max_participants: int
    started_at: datetime
    accepted_at: datetime | None = None
    ended_at: datetime | None = None
    duration_seconds: int | None = None

    model_config = {"from_attributes": True}
