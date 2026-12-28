# Production deployment and recovery

## Deploy on one Linux amd64 host

Use Docker with Compose v2, a DNS name that resolves to the host, and inbound
TCP ports 80 and 443. Point any AAAA record to a working IPv6 listener. This
configuration assumes Caddy receives requests directly. Keep one API worker
and replica so sync and the media cache have a single owner.

From the repository root, create an owner-only environment file.

```sh
umask 077
cp deploy/production.env.example .env.production
chmod 600 .env.production
```

Set the DNS name and operational email in that file. On a new install,
generate separate values for all three secrets with `openssl rand -hex 32`.
Use hexadecimal database passwords so the application URL needs no escaping.
For an existing database, retain its original `APP_SECRET_KEY` to decrypt MEGA
sessions. Changing a database password in the file alone does not rotate a
role in an existing PostgreSQL volume.

Run these commands from a POSIX shell. The helper always selects the separate
production project and file.

```sh
cloudway() {
  docker compose --env-file .env.production -f docker-compose.production.yml "$@"
}

cloudway up -d --build
cloudway ps
cloudway exec api python -m app.create_user
```

Open `https://YOUR_DOMAIN` and sign in. The operator command reads passwords
without echoing them. Public signup and API documentation are disabled in
this deployment. The API applies Alembic migrations before serving traffic.
The PostgreSQL bootstrap script creates a separate application role when a
fresh volume is initialized. Keep the development stack and its volume
separate. Move existing data with a logical dump and restore.

Caddy obtains TLS certificates and redirects HTTP to HTTPS. It routes the web
and API through one origin and leaves byte ranges available to the browser.
The API trusts forwarded addresses from Caddy's assigned IP. If the default
edge subnet overlaps another network, change both edge settings together.
See [Caddy automatic HTTPS](https://caddyserver.com/docs/automatic-https)
and [reverse proxy headers](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy).

The production web build uses a per-request script nonce, including for the
theme script. It renders pages on demand. Inline CSS remains allowed for
dynamic layout styles. Next.js serves hashed static assets independently.
See [Next.js content security policy](https://nextjs.org/docs/app/guides/content-security-policy).

## Monitor and update

Use `cloudway ps` and `cloudway logs --tail=100 api backup proxy`. Inspect
dependency readiness through the API container.

```sh
cloudway exec api python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/api/v1/ready').read().decode())"
```

Monitor host disk space and backup health. Use encrypted host storage for
database, MEGA and media volumes and restrict Docker access to operators.
List `/backups` regularly or connect container health to your alerting system.
A failed backup is retried after five minutes. The backup container becomes
unhealthy if its latest dump is more than one interval plus an hour old.

Before updating, record the deployed commit and take an on-demand dump.
Rebuild with `cloudway up -d --build`. A rollback across a schema change can
require restoring the pre-upgrade dump with the corresponding code revision.

Browser thumbnails can be reused for five minutes within the same cookie
session. Previously fetched previews are revalidated at the provider after
one day. A startup and hourly sweep removes cached thumbnail rows seven days
after they were fetched by default. Set `THUMBNAIL_RETENTION_DAYS` to adjust it.
Pinned media and original MEGA files are outside thumbnail retention.

## Backups

The backup container writes compressed PostgreSQL archives into its own
volume. It runs on startup when due and defaults to one backup per day with
14 archives retained. Incomplete dumps stay hidden from retention and
recovery. A readable archive listing is checked before publishing each dump.
Configure the interval and archive count in `.env.production`.

```sh
cloudway exec backup sh /usr/local/bin/cloudway-backup once
cloudway exec backup ls -lt /backups
cloudway cp backup:/backups/ARCHIVE.dump ./backups/ARCHIVE.dump
```

Create the local `backups` directory with restricted permissions before
copying. Copy archives regularly to encrypted off-host storage and keep a
separate secure copy of the original application secret. The Compose job
writes local archives. Off-host storage and alert delivery are configured
through your hosting environment. Archives contain account metadata,
password hashes, app sessions and encrypted MEGA credentials. PostgreSQL
dumps exclude the MEGAcmd runtime and offline media cache volumes. Reconnect
MEGA accounts if necessary after recovery.

## Restore into a fresh database

Restore only an archive from your deployment that you trust. Use an unused
database name and leave the live database in place during the restore drill.
These commands use the PostgreSQL 17 tools packaged with the deployment.
See [pg_dump](https://www.postgresql.org/docs/17/app-pgdump.html) and
[pg_restore](https://www.postgresql.org/docs/17/app-pgrestore.html).

```sh
cloudway exec postgres createdb -U postgres -O cloudway cloudway_recovery
cloudway exec backup pg_restore --single-transaction --no-owner --no-privileges \
  --dbname=cloudway_recovery /backups/ARCHIVE.dump
cloudway exec backup psql -X -d cloudway_recovery -c 'SELECT version_num FROM alembic_version'
```

Compare the restored revision and record counts with expectations. For a
production cutover, stop API and backup traffic before switching databases.
Preserve the previous database under a distinct name.

```sh
cloudway stop proxy web api backup
cloudway exec postgres psql -X -v ON_ERROR_STOP=1 -U postgres -d postgres \
  -c 'ALTER DATABASE cloudway RENAME TO cloudway_before_restore' \
  -c 'ALTER DATABASE cloudway_recovery RENAME TO cloudway'
cloudway up -d
```

Check API readiness, sign in, confirm expected library data, and request a
new backup. Keep the existing MEGA and media volumes unless you intend to
rebuild them. When recovering from a security incident, revoke restored app
sessions and reconnect affected provider accounts before reopening access.
