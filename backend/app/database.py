from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import settings

if settings.database_url:
    if settings.use_pgbouncer:
        # CACHE-22: PgBouncer 1.21+ `max_prepared_statements` ile prepared statement
        # desteği sunduğundan asyncpg statement cache'i yeniden etkinleştirildi.
        # Eski `prepared_statement_cache_size: 0` workaround'u kaldırıldı.
        engine = create_async_engine(
            settings.database_url,
            echo=False,
            poolclass=NullPool,
        )
    else:
        engine = create_async_engine(
            settings.database_url,
            echo=False,
            pool_size=settings.db_pool_size,
            max_overflow=settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout,
            pool_recycle=settings.db_pool_recycle,
            pool_pre_ping=True,
        )
    AsyncSessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
else:
    # nodeData gibi PG'siz node'larda DATABASE_URL boş — engine başlatılmaz
    engine = None

    def AsyncSessionLocal(*_a, **_kw):  # type: ignore[misc]
        raise RuntimeError("Bu node'da PostgreSQL yapılandırılmamış (DATABASE_URL boş)")


class Base(DeclarativeBase):
    pass


async def init_extensions() -> None:
    """pgvector extension'ını aktifleştirir. Uygulama startup'ında bir kez çalışır."""
    import logging

    _log = logging.getLogger(__name__)
    if engine is None:
        return
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
            row = await conn.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))
            if not row.fetchone():
                _log.critical(
                    "[DB] pgvector extension aktif değil — "
                    "'postgresql-17-pgvector' paketi eksik olabilir. "
                    "Vector(384) sorguları çalışmayacak."
                )
    except Exception as exc:
        _log.critical(
            "[DB] pgvector extension oluşturulamadı: %s — "
            "bootstrap_node1.sh'da 'postgresql-17-pgvector' kurulu olmalı. "
            "Vector(384) sorguları 500 hatası verecek.",
            exc,
        )


async def get_db():
    if AsyncSessionLocal is None:
        raise RuntimeError("Bu node'da PostgreSQL yapılandırılmamış (DATABASE_URL boş)")
    async with AsyncSessionLocal() as session:
        try:
            yield session
        finally:
            await session.close()


async def get_uow(db: AsyncSession = Depends(get_db)):
    """
    FastAPI Depends helper'ı — router endpoint'lerine hazır UoW enjekte eder.

    get_db'ye bağımlıdır; aynı request'te get_current_user (veya başka bağımlılıklar)
    tarafından açılan session yeniden kullanılır — iki ayrı bağlantı açılmaz.
    Kullanım:
        async def my_endpoint(uow: SqlAlchemyUnitOfWork = Depends(get_uow)):
    """
    from app.core.uow import SqlAlchemyUnitOfWork

    try:
        yield SqlAlchemyUnitOfWork.from_session(db)
    except Exception:
        await db.rollback()
        raise
