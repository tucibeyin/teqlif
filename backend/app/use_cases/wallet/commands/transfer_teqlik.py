from sqlalchemy import text

from app.core.exceptions import BadRequestException, ForbiddenException, InsufficientFundsException, NotFoundException
from app.core.logger import fire_and_forget, get_logger
from app.core.uow import AbstractUnitOfWork
from app.models.teqlik_transaction import TeqlikTransaction

logger = get_logger(__name__)


class TransferTeqlikCommand:
    """CQRS Command: Kullanıcılar arası teqlik (bakiye) transferi yapar."""

    def __init__(self, uow: AbstractUnitOfWork):
        self.uow = uow

    async def execute(self, sender_id: int, receiver_id: int, amount: int) -> dict:
        logger.info(
            "[TransferTeqlikCommand] Başlatıldı | sender=%s receiver=%s amount=%s", sender_id, receiver_id, amount
        )

        if amount <= 0:
            logger.warning("[TransferTeqlikCommand] Geçersiz miktar | amount=%s", amount)
            raise BadRequestException(code="TRANSFER_AMOUNT_POSITIVE")

        if sender_id == receiver_id:
            logger.warning("[TransferTeqlikCommand] Kendine transfer hatası | sender=%s", sender_id)
            raise ForbiddenException(code="SELF_TRANSFER_FORBIDDEN")

        async with self.uow:
            sender = await self.uow.users.get(id=sender_id)
            if sender is None:
                raise NotFoundException(code="SENDER_NOT_FOUND")
            if sender.teqlik_balance < amount:
                raise InsufficientFundsException()

            receiver = await self.uow.users.get(id=receiver_id)
            if receiver is None:
                raise NotFoundException(code="RECEIVER_NOT_FOUND")

            # Deterministik kilit sırası: her zaman küçük id'li satır önce güncellenir.
            # A→B ve B→A eşzamanlı çalışsa bile aynı sırayla kilit talep ederler →
            # döngüsel bekleme (deadlock / 40P01) matematiksel olarak imkânsız hale gelir.
            if sender_id < receiver_id:
                # sender küçük — önce sender'ı düşür, sonra receiver'ı artır
                result = await self.uow.session.execute(
                    text(
                        "UPDATE users SET teqlik_balance = teqlik_balance - :amt "
                        "WHERE id = :uid AND teqlik_balance >= :amt "
                        "RETURNING teqlik_balance"
                    ),
                    {"amt": amount, "uid": sender_id},
                )
                if result.fetchone() is None:
                    raise InsufficientFundsException()
                await self.uow.session.execute(
                    text("UPDATE users SET teqlik_balance = teqlik_balance + :amt WHERE id = :uid"),
                    {"amt": amount, "uid": receiver_id},
                )
            else:
                # receiver küçük — önce receiver'ı artır (kilit al), sonra sender'dan düş (kilit + bakiye kontrol)
                await self.uow.session.execute(
                    text("UPDATE users SET teqlik_balance = teqlik_balance + :amt WHERE id = :uid"),
                    {"amt": amount, "uid": receiver_id},
                )
                result = await self.uow.session.execute(
                    text(
                        "UPDATE users SET teqlik_balance = teqlik_balance - :amt "
                        "WHERE id = :uid AND teqlik_balance >= :amt "
                        "RETURNING teqlik_balance"
                    ),
                    {"amt": amount, "uid": sender_id},
                )
                if result.fetchone() is None:
                    raise InsufficientFundsException()

            t1_data = {
                "user_id": sender_id,
                "amount": -amount,
                "transaction_type": "transfer_out",
                "reference_id": receiver_id,
            }
            t2_data = {
                "user_id": receiver_id,
                "amount": amount,
                "transaction_type": "transfer_in",
                "reference_id": sender_id,
            }

            await self.uow.transactions.create(obj_in=t1_data)
            await self.uow.transactions.create(obj_in=t2_data)

        logger.info(
            "[TransferTeqlikCommand] Başarılı | sender=%s receiver=%s amount=%s", sender_id, receiver_id, amount
        )

        try:
            from app.utils.telegram import send_telegram_message as _tg

            fire_and_forget(_tg(f"💸 Transfer\n#{sender_id} → #{receiver_id} | {amount} teqlik"))
        except Exception:
            pass

        return {"status": "success", "amount": amount}
