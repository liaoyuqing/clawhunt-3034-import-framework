"""Model registry: importing this module registers all four tables."""

from app.db.base import Base
from app.db.models.import_batch import ImportBatch
from app.db.models.import_change_log import ImportChangeLog
from app.db.models.import_issue import ImportIssue
from app.db.models.import_row import ImportRow

IMPORT_TABLES: tuple[str, ...] = (
    "import_batch",
    "import_row",
    "import_issue",
    "import_change_log",
)

__all__ = [
    "IMPORT_TABLES",
    "Base",
    "ImportBatch",
    "ImportChangeLog",
    "ImportIssue",
    "ImportRow",
]
