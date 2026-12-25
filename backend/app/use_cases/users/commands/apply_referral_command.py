from sqlalchemy.ext.asyncio import AsyncSession

from app.models.user import User


class ApplyReferralCommand:
    def __init__(self, db: AsyncSession):
        self._db = db

    async def execute(self, user: User, referral_code: str) -> dict:
        from app.services.referral_service import apply_referral
        return await apply_referral(self._db, user, referral_code)
