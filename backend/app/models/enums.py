import enum


class ListingStatus(str, enum.Enum):
    ACTIVE = "active"
    PASSIVE = "passive"
    SOLD = "sold"
    SUSPENDED = "suspended"
    EXPIRED = "expired"
    DELETED = "deleted"


class UserStatus(str, enum.Enum):
    ACTIVE = "active"
    PASSIVE = "passive"
    BANNED = "banned"
    DELETED = "deleted"
    INACTIVE = "inactive"  # sistem kullanıcısı (id=0) için


class CategoryStatus(str, enum.Enum):
    ACTIVE = "active"
    PASSIVE = "passive"


class SearchAlertStatus(str, enum.Enum):
    ACTIVE = "active"
    PAUSED = "paused"
    DELETED = "deleted"


class StreamStatus(str, enum.Enum):
    PENDING = "pending"
    SCHEDULED = "scheduled"
    LIVE = "live"
    ENDED = "ended"
    CANCELLED = "cancelled"
