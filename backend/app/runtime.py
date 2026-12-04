"""Process-wide singletons shared by the API and the ingestion gateway."""
from .config import settings
from .store import Store

store = Store(settings.data_dir, settings.database_url)
