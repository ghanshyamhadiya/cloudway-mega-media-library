#!/bin/sh
(
set -eu

# The official entrypoint runs initialization only for a new database volume.
psql -X --set ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
\getenv app_password CLOUDWAY_DB_PASSWORD
CREATE ROLE cloudway LOGIN PASSWORD :'app_password';
ALTER DATABASE cloudway OWNER TO cloudway;
REVOKE CONNECT ON DATABASE cloudway FROM PUBLIC;
SQL
)
