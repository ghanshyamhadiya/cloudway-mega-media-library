<div align="center">

# Cloudway

**A self-hosted media library for your MEGA accounts**

Search across accounts, stream video and audio, and keep offline copies on your Cloudway server.

<p>
  <img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white">
  <img alt="Next.js" src="https://img.shields.io/badge/Next.js-111111?style=flat-square&logo=nextdotjs&logoColor=white">
  <img alt="React" src="https://img.shields.io/badge/React-146C83?style=flat-square&logo=react&logoColor=white">
  <img alt="Tailwind CSS" src="https://img.shields.io/badge/Tailwind%20CSS-087F98?style=flat-square&logo=tailwindcss&logoColor=white">
  <img alt="Python" src="https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white">
</p>
<p>
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-007F73?style=flat-square&logo=fastapi&logoColor=white">
  <img alt="PostgreSQL" src="https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white">
  <img alt="Docker" src="https://img.shields.io/badge/Docker-176BB2?style=flat-square&logo=docker&logoColor=white">
  <img alt="Caddy" src="https://img.shields.io/badge/Caddy-1F88C0?style=flat-square&logo=caddy&logoColor=white">
  <img alt="MEGAcmd" src="https://img.shields.io/badge/MEGAcmd-C62528?style=flat-square&logo=mega&logoColor=white">
  <img alt="FFmpeg" src="https://img.shields.io/badge/FFmpeg-25752F?style=flat-square&logo=ffmpeg&logoColor=white">
</p>

[Get started](#get-started) · [How to use it](#how-to-use-it) · [How it works](#how-it-works) · [Production and backups](#production-and-backups)

</div>

![Cloudway library with a grid of demo media](docs/images/library.png)

<sub>Library screenshot with demo data · [Player](docs/images/player.png) · [Mini-player](docs/images/dock.png) · [Light theme](docs/images/library-light.png)</sub>

| Library | Playback | Account management |
| --- | --- | --- |
| Search, filter, and browse across MEGA accounts | Resume playback, seek through cached media, and minimize the player | Connect multiple MEGA accounts and check connection status |
| Save favorites and find unfinished media in Continue Watching | Keep offline copies and manage them in Downloads | Sync in the background with progress, retries, and optional schedules |

## Get started

**For a local trial**, use an amd64 system with Git and Docker Compose v2. Start Docker and have a MEGA account ready. Use these steps on a trusted machine. For a public server, use the [production setup](#production-and-backups).

```sh
git clone https://github.com/ghanshyamhadiya/cloudway-mega-media-library.git
cd cloudway-mega-media-library
```

If you already have a checkout, run `git pull --ff-only origin main` from your local `main` branch and keep your existing `.env`.

On a fresh checkout, copy the template. In PowerShell run `Copy-Item .env.example .env`. In a POSIX shell run `cp .env.example .env`. Edit `.env` and replace `APP_SECRET_KEY` with a unique random value of at least 32 characters. Keep both database URLs pointed at `postgres:5432` for this Compose setup.

```sh
docker compose up -d --build --wait
docker compose ps
```

Open [Cloudway](http://localhost:3000). The API applies database migrations on startup. Check [API readiness](http://localhost:8000/api/v1/ready) if the page or playback has trouble. To stop the stack and keep its data, run `docker compose down`.

For native Windows development, prerequisites, and troubleshooting, see the [setup guide](SETUP.md).

## How to use it

```mermaid
flowchart LR
    A["1. Create an app account"] --> B["2. Connect MEGA in Accounts"]
    B --> C["3. Run Sync selected in Files"]
    C --> D["4. Open media in Library"]
    D --> E["Optional: Keep offline"]
```

- **Accounts** connects your MEGA accounts and lets you set a sync schedule. Schedules start off.
- **Files** queues a sync and shows how many files and folders each run has found.
- **Library** is where you play media, star favorites, and resume from **Continue watching**.
- **Downloads** shows copies saved on the Cloudway server. Use **Download** to save a file to your device.

## How it works

```mermaid
flowchart LR
    V["Browser"] --> W["Next.js web app"]
    V -->|"Search and playback"| A["FastAPI"]
    A -->|"Metadata and sync jobs"| P[("PostgreSQL")]
    A -->|"Buffered media"| D[("Disk cache")]
    A -->|"List and read files"| M["MEGAcmd + FFmpeg bridge"]
    M --> C["MEGA"]
```

Cloudway indexes MEGA files with read-only access. The disk cache helps with replay and seeking. Cold playback still depends on the connection and MEGA’s transfer quota. Keep one API worker and replica because the sync worker and media cache share local state. [Playback benchmarks](docs/playback-performance.md)

## Production and backups

Use `docker-compose.production.yml` on a Linux amd64 host with a domain name and ports 80 and 443 available. The stack uses Caddy for HTTPS and includes daily PostgreSQL backups with 14 archives retained by default. Production accounts are created by the operator. Copy archives to encrypted off-host storage and keep the original application secret for recovery. [Production setup and restore runbook](docs/production-runbook.md)

## End-to-end check

| Check | What to verify |
| --- | --- |
| App and sync | Sign in, connect MEGA, queue sync, and see the indexed files in Library. |
| Live playback | Open an authorized test video, check time to first frame and buffering, then seek forward and back. Compare uncached and cached seeks. |
| Favorites and offline media | Star a file, resume a partially watched video, and save a copy through **Keep offline**. Check **Downloads**. |
| Backup recovery | Make a dump and restore it into a separate database. Check the migration revision and expected records before any cutover. |

[Automated checks](SETUP.md#7-tests-and-quality-checks) · [Live playback procedure](docs/playback-performance.md#live-acceptance-still-pending) · [Restore procedure](docs/production-runbook.md#restore-into-a-fresh-database)

## Project links

[Architecture](docs/deployment-architecture.md) · [Security model](docs/security-model.md) · [API design](docs/api-spec.md) · [Contributor notes](AGENTS.md)

**License:** No license has been chosen. All rights are reserved by the project owner.
