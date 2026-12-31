# A database

```sh
git apply docs/database.md
uv lock
```

This adds PostgreSQL to the app: the address from `DATABASE_URL` (or the file `DATABASE_URL_FILE` names), a
bounded pool that is closed after the last request, and `app migrate`, which a hook runs before the pods of a
release start. The platform makes the database because of `database: {postgres: {}}`.

`db` is an `asyncpg.Pool`: pass it to `serve` and on to `new_app`. A query ends with its request: the timeout of the request cancels it. Never log its address.
A migration only adds: during a canary, and after a rollback, the version before runs on the new schema.
`/healthz` and `/readyz` do not ask the database: when it is away, requests have to fail as counted 5xx.

Written for the template as it was; when the app has changed, read the diff instead. It passed
`mise run conformance`, which starts a PostgreSQL of the platform's version and runs the hook twice.

```diff
diff --git a/.dockerignore b/.dockerignore
index 12d5f50..c846ef7 100644
--- a/.dockerignore
+++ b/.dockerignore
@@ -3,5 +3,6 @@
 !.python-version
 !pyproject.toml
 !uv.lock
+!migrations
 !service
 **/__pycache__
diff --git a/Containerfile b/Containerfile
index 7d809dc..161ca81 100644
--- a/Containerfile
+++ b/Containerfile
@@ -35,5 +35,6 @@ ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
 COPY --from=build /python /python
 COPY --from=build /app/.venv ./.venv
 COPY --from=build /app/service ./service
+COPY migrations ./migrations
 USER 65532:65532
 ENTRYPOINT ["/app/.venv/bin/python", "-m", "service"]
diff --git a/deploy/values.yaml b/deploy/values.yaml
index d2b7a66..25881d2 100644
--- a/deploy/values.yaml
+++ b/deploy/values.yaml
@@ -1,5 +1,32 @@
 # Values of charts/app (bnidp/platform). The platform provides the image (tag and digest), the host and the
 # platform labels: they are not set here.
+database:
+  postgres: {}
+
+hooks:
+  # Before the pods of a release: a migration that fails stops it.
+  migrate:
+    when: before
+    backoffLimit: 2
+    activeDeadlineSeconds: 120
+    containers:
+      migrate:
+        args: [migrate]
+        env: &env
+          PORT:
+            value: "8080"
+          METRICS_PORT:
+            value: "9090"
+          LOG_LEVEL:
+            value: info
+          SHUTDOWN_DELAY_SECS:
+            value: "5"
+          REQUEST_TIMEOUT_SECS:
+            value: "20"
+        resources: &resources
+          cpu: 50m
+          memory: 128Mi
+
 containers:
   app:
     ports:
@@ -7,18 +34,7 @@ containers:
         port: 8080
       metrics:
         port: 9090
-    env:
-      PORT:
-        value: "8080"
-      METRICS_PORT:
-        value: "9090"
-      LOG_LEVEL:
-        value: info
-      SHUTDOWN_DELAY_SECS:
-        value: "5"
-      # With the delay above it has to fit in terminationGracePeriodSeconds, 30 unless set.
-      REQUEST_TIMEOUT_SECS:
-        value: "20"
+    env: *env
     healthChecks:
       liveness:
         httpGet:
@@ -31,9 +47,7 @@ containers:
           port: http
         periodSeconds: 5
     # Memory is requested and the limit. CPU has no limit.
-    resources:
-      cpu: 50m
-      memory: 128Mi
+    resources: *resources
     securityContext:
       runAsNonRoot: true
       readOnlyRootFilesystem: true
diff --git a/migrations/0001_greetings.sql b/migrations/0001_greetings.sql
new file mode 100644
index 0000000..1a09209
--- /dev/null
+++ b/migrations/0001_greetings.sql
@@ -0,0 +1,5 @@
+CREATE TABLE greetings (
+    id         bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
+    name       text        NOT NULL,
+    created_at timestamptz NOT NULL DEFAULT now()
+);
diff --git a/pyproject.toml b/pyproject.toml
index edd51d8..7ba5805 100644
--- a/pyproject.toml
+++ b/pyproject.toml
@@ -5,6 +5,7 @@ description = "A Python service for the bnidp platform"
 license = "Apache-2.0"
 requires-python = "==3.15.*"
 dependencies = [
+  "asyncpg==0.32.0",
   "fastapi==0.168.5",
   "httptools==0.9.0",
   "opentelemetry-exporter-otlp-json-http==0.67b2",
@@ -16,6 +17,7 @@ dependencies = [
 
 [dependency-groups]
 dev = [
+    "asyncpg-stubs==0.32.0",
     "httpx2==2.18.2",
     "mypy==2.5.0",
     "pytest==9.2.0",
diff --git a/service/__main__.py b/service/__main__.py
index 959eef3..50e935f 100644
--- a/service/__main__.py
+++ b/service/__main__.py
@@ -12,13 +12,15 @@ from service.log import LOGGER, configure, log
 from service.metrics import new_metrics
 from service.observe import Observe
 from service.server import new_server
+from service.store import connect, migrate
 from service.traces import start_traces
 
 
 def main(arguments: list[str]) -> int:
     configure(logging.INFO, sys.stdout)
-    if arguments:
-        log(logging.ERROR, f"unknown arguments {arguments}", {})
+    migrating = arguments == ["migrate"]
+    if arguments and not migrating:
+        log(logging.ERROR, f"unknown arguments {arguments}; usage: service [migrate]", {})
         return 1
     try:
         config = read_config(os.environ)
@@ -28,12 +30,21 @@ def main(arguments: list[str]) -> int:
     configure(config.log_level, sys.stdout)
 
     stop_traces = start_traces(os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT"))
-    asyncio.run(serve(config), loop_factory=uvloop.new_event_loop)
+    asyncio.run(run(config, migrating), loop_factory=uvloop.new_event_loop)
     stop_traces()
     log(logging.INFO, "stopped", {})
     return 0
 
 
+async def run(config: Config, migrating: bool) -> None:
+    db = await connect(config.database_url)
+    if migrating:
+        await migrate(db)
+    else:
+        await serve(config)
+    await db.close()  # after serve: no request is open any more
+
+
 async def serve(config: Config) -> None:
     """Returns after SIGTERM, when every open request is answered."""
     metrics = new_metrics()
diff --git a/service/config.py b/service/config.py
index e7b7f60..a86199a 100644
--- a/service/config.py
+++ b/service/config.py
@@ -7,7 +7,7 @@ mise.toml for a laptop.
 
 import logging
 from collections.abc import Callable, Mapping
-from dataclasses import dataclass
+from dataclasses import dataclass, field
 from pathlib import Path
 
 LOG_LEVELS: Mapping[str, int] = {
@@ -27,6 +27,8 @@ class Config:
     port: int
     metrics_port: int
     log_level: int
+    # Address and password of the database; the platform sets it. Never logged.
+    database_url: str = field(repr=False)
     # How long to keep serving after SIGTERM with /readyz failing, so that the endpoint is removed from the
     # Service before connections are refused.
     shutdown_delay_secs: int
@@ -39,6 +41,7 @@ def read_config(env: Mapping[str, str]) -> Config:
         port=_parsed(env, "PORT", _port),
         metrics_port=_parsed(env, "METRICS_PORT", _port),
         log_level=_parsed(env, "LOG_LEVEL", _log_level),
+        database_url=setting(env, "DATABASE_URL"),
         shutdown_delay_secs=_parsed(env, "SHUTDOWN_DELAY_SECS", lambda text: _integer(text, 0, 3600)),
         request_timeout_secs=_parsed(env, "REQUEST_TIMEOUT_SECS", lambda text: _integer(text, 1, 3600)),
     )
diff --git a/service/store.py b/service/store.py
new file mode 100644
index 0000000..3178a2c
--- /dev/null
+++ b/service/store.py
@@ -0,0 +1,56 @@
+"""PostgreSQL: a bounded pool, and the migrations."""
+
+import asyncio
+import logging
+from pathlib import Path
+
+import asyncpg
+
+from service.log import log
+
+type Database = asyncpg.Pool[asyncpg.Record]
+
+_MIGRATIONS = Path(__file__).parent.parent / "migrations"
+
+
+class DatabaseUrlError(Exception):
+    """Without the URL, which has the password."""
+
+
+async def connect(url: str) -> Database:
+    """Fails when the database does not answer, so that a version that cannot reach it never gets ready."""
+    try:
+        return await asyncpg.create_pool(
+            url,
+            min_size=1,
+            # Of one pod. Postgres takes 100, and a canary doubles the pods.
+            max_size=5,
+            # A connection that is not used is not kept for ever: the database can move behind its name.
+            max_inactive_connection_lifetime=5 * 60,
+            timeout=5,
+        )
+    except asyncpg.exceptions.ClientConfigurationError:
+        raise DatabaseUrlError("DATABASE_URL is not the address of a database") from None
+
+
+async def migrate(db: Database) -> None:
+    """Applies the files of migrations/ that the database does not have yet, by name.
+
+    During a canary and after a rollback the version before runs on the new schema: a migration only adds.
+    What nothing uses any more goes in a later release.
+    """
+    files = await asyncio.to_thread(lambda: sorted(_MIGRATIONS.glob("*.sql")))
+    async with db.acquire() as connection, connection.transaction():
+        # One at a time; the lock ends with the transaction.
+        await connection.execute("SELECT pg_advisory_xact_lock(1)")
+        await connection.execute(
+            "CREATE TABLE IF NOT EXISTS migrations"
+            " (name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
+        )
+        for file in files:
+            added = await connection.fetchval(
+                "INSERT INTO migrations (name) VALUES ($1) ON CONFLICT DO NOTHING RETURNING name", file.name
+            )
+            if added is not None:
+                await connection.execute(await asyncio.to_thread(file.read_text, encoding="utf-8"))
+                log(logging.INFO, "migrated", {"file": file.name})
diff --git a/tests/test_app.py b/tests/test_app.py
index 9cb83d9..1d8dc15 100644
--- a/tests/test_app.py
+++ b/tests/test_app.py
@@ -136,7 +136,12 @@ def test_a_client_that_does_not_finish_its_headers_is_cut_off(
         free.bind(("127.0.0.1", 0))
         port = free.getsockname()[1]
     config = Config(
-        port=port, metrics_port=1, log_level=logging.INFO, shutdown_delay_secs=0, request_timeout_secs=1
+        port=port,
+        metrics_port=1,
+        log_level=logging.INFO,
+        database_url="postgresql://localhost/app",
+        shutdown_delay_secs=0,
+        request_timeout_secs=1,
     )
     running = server.new_server(Observe(new_app(lambda: service.ready), service.metrics, 1), config)
 
diff --git a/tests/test_config.py b/tests/test_config.py
index 1383c70..babc28f 100644
--- a/tests/test_config.py
+++ b/tests/test_config.py
@@ -9,6 +9,7 @@ COMPLETE = {
     "PORT": "8080",
     "METRICS_PORT": "9090",
     "LOG_LEVEL": "warn",
+    "DATABASE_URL": "postgresql://localhost/app",
     "SHUTDOWN_DELAY_SECS": "2",
     "REQUEST_TIMEOUT_SECS": "20",
 }
@@ -19,6 +20,7 @@ def test_complete() -> None:
         port=8080,
         metrics_port=9090,
         log_level=logging.WARNING,
+        database_url="postgresql://localhost/app",
         shutdown_delay_secs=2,
         request_timeout_secs=20,
     )
```
