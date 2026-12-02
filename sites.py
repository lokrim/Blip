import psycopg
from psycopg.rows import dict_row

from checks import check_sites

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

            connection.execute("""
                CREATE TABLE IF NOT EXISTS check_runs (
                    id text PRIMARY KEY
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS site_checks (
                    site_id bigint NOT NULL REFERENCES sites(id) ON DELETE CASCADE,
                    run_id text NOT NULL REFERENCES check_runs(id),
                    checked_at timestamptz NOT NULL DEFAULT now(),
                    status text NOT NULL,
                    http_status integer,
                    latency_ms integer NOT NULL,
                    error_category text,
                    retry_outcome text NOT NULL,
                    PRIMARY KEY (site_id, run_id)
                )
            """)
            connection.execute("""
                CREATE INDEX IF NOT EXISTS site_checks_history
                    ON site_checks (site_id, checked_at DESC, run_id DESC)
            """)

    def dashboard_rows(self, since, now):
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT sites.id, sites.url, history.run_id, history.checked_at,
                       history.status, history.latency_ms, history.http_status,
                       history.error_category, history.retry_outcome
                FROM sites
                LEFT JOIN LATERAL (
                    SELECT * FROM site_checks
                    WHERE site_id = sites.id AND checked_at BETWEEN %(since)s AND %(now)s
                    UNION ALL
                    (SELECT * FROM site_checks
                     WHERE site_id = sites.id AND checked_at < %(since)s
                     ORDER BY checked_at DESC, run_id DESC LIMIT 1)
                ) AS history ON true
                ORDER BY sites.id, history.checked_at, history.run_id
            """,
                {"since": since, "now": now},
            ).fetchall()

    async def record_check_run(self, run_id: str) -> int | None:
        async with await psycopg.AsyncConnection.connect(
            self.database_url, connect_timeout=10, row_factory=dict_row
        ) as connection:
            # The claim and samples commit together. A failed run can be delivered again.
            claim = await connection.execute(
                """
                INSERT INTO check_runs (id) VALUES (%s) ON CONFLICT DO NOTHING
            """,
                (run_id,),
            )
            if not claim.rowcount:
                return None

            cursor = await connection.execute("SELECT id, url FROM sites ORDER BY id")
            sites = await cursor.fetchall()
            results = await check_sites([site["url"] for site in sites])
            recorded = 0
            for site, result in zip(sites, results, strict=True):
                # If a site was removed while probing, skip it. Lock any surviving row
                # against deletion until the foreign key check and commit complete.
                saved = await connection.execute(
                    """
                    INSERT INTO site_checks (
                        site_id, run_id, status, http_status, latency_ms,
                        error_category, retry_outcome
                    )
                    SELECT id, %s, %s, %s, %s, %s, %s
                    FROM (SELECT id FROM sites WHERE id = %s FOR KEY SHARE) AS site
                """,
                    (
                        run_id,
                        result.status,
                        result.attempt.http_status,
                        result.attempt.latency_ms,
                        result.attempt.error_category,
                        result.retry_outcome,
                        site["id"],
                    ),
                )
                recorded += saved.rowcount
            return recorded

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
