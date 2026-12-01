import psycopg
from psycopg.rows import dict_row

SITE_LIMIT = 5


class DuplicateSite(ValueError):
    pass


class SiteLimitReached(ValueError):
    pass


class SiteStore:
    def __init__(self, database_url: str):
        self.database_url = database_url

    def connect(self):
        return psycopg.connect(
            self.database_url, connect_timeout=10, row_factory=dict_row
        )

    def initialize(self) -> None:
        with self.connect() as connection:
            # Serialize the first initialization across function instances.
            connection.execute("SELECT pg_advisory_xact_lock(1924117845)")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS sites (
                    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    url text NOT NULL UNIQUE
                )
            """)

    def list(self):
        with self.connect() as connection:
            return connection.execute(
                "SELECT id, url FROM sites ORDER BY id"
            ).fetchall()

    def add(self, url: str) -> None:
        with self.connect() as connection:
            # Keep the count and insert in the same lock across app instances.
            connection.execute("LOCK TABLE sites IN SHARE ROW EXCLUSIVE MODE")
            urls = connection.execute("SELECT url FROM sites").fetchall()
            if any(site["url"] == url for site in urls):
                raise DuplicateSite("This site is already saved.")
            if len(urls) >= SITE_LIMIT:
                raise SiteLimitReached(
                    f"Remove a site before adding more than {SITE_LIMIT}."
                )
            connection.execute("INSERT INTO sites (url) VALUES (%s)", (url,))

    def remove(self, site_id: int) -> None:
        with self.connect() as connection:
            connection.execute("DELETE FROM sites WHERE id = %s", (site_id,))
