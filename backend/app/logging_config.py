import logging
import os
from logging.handlers import TimedRotatingFileHandler

from pythonjsonlogger import jsonlogger

LOGS_DIR = os.path.join(os.path.dirname(__file__), "..", "logs")

# JSON alanları: timestamp, level, logger, message + varsa exc_info + user_id
_JSON_FIELDS = "%(asctime)s %(levelname)s %(name)s %(user_id)s %(message)s"

from app.core.log_context import user_id_var


class UserIdFilter(logging.Filter):
    def filter(self, record):
        record.user_id = user_id_var.get() or "guest"
        return True


def _make_json_handler(path: str, level: int) -> TimedRotatingFileHandler:
    handler = TimedRotatingFileHandler(
        path,
        when="midnight",
        interval=1,
        backupCount=7,
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(
        jsonlogger.JsonFormatter(
            _JSON_FIELDS,
            datefmt="%Y-%m-%dT%H:%M:%SZ",
            rename_fields={"asctime": "timestamp", "levelname": "level", "name": "logger"},
            json_ensure_ascii=False,
        )
    )
    handler.addFilter(UserIdFilter())
    return handler


def setup_logging() -> logging.Logger:
    os.makedirs(LOGS_DIR, exist_ok=True)

    log_node = os.getenv("LOG_NODE", "node")

    console_fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] [%(user_id)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.WARNING)
    console_handler.setFormatter(console_fmt)
    console_handler.addFilter(UserIdFilter())

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(_make_json_handler(os.path.join(LOGS_DIR, f"{log_node}-app.log"), logging.INFO))
    root.addHandler(_make_json_handler(os.path.join(LOGS_DIR, f"{log_node}-error.log"), logging.ERROR))
    root.addHandler(console_handler)

    # arq log'ları ayrı dosyaya — root'a propagate etme (double-write önlemi)
    worker_logger = logging.getLogger("arq")
    worker_logger.addHandler(_make_json_handler(os.path.join(LOGS_DIR, f"{log_node}-worker.log"), logging.INFO))
    worker_logger.propagate = False

    # uvicorn access logları nginx tarafından zaten yazılıyor — journald'a tekrar basma
    logging.getLogger("uvicorn.access").propagate = False
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)

    return logging.getLogger("teqlif")
