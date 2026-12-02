import enum


class ListingStatus(enum.StrEnum):
    ACTIVE = "active"
    PASSIVE = "passive"
    SOLD = "sold"
    SUSPENDED = "suspended"
    EXPIRED = "expired"
    DELETED = "deleted"


class UserStatus(enum.StrEnum):
    ACTIVE = "active"
    PASSIVE = "passive"
    BANNED = "banned"
    DELETED = "deleted"
    INACTIVE = "inactive"  # sistem kullanıcısı (id=0) için


class CategoryStatus(enum.StrEnum):
    ACTIVE = "active"
    PASSIVE = "passive"


class SearchAlertStatus(enum.StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    DELETED = "deleted"


class StreamStatus(enum.StrEnum):
    PENDING = "pending"
    SCHEDULED = "scheduled"
    LIVE = "live"
    ENDED = "ended"
    CANCELLED = "cancelled"
