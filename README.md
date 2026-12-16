# HomeCloud

[![Regression tests](https://github.com/SHIVENDRAKIRAR/HomeCloud/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/SHIVENDRAKIRAR/HomeCloud/actions/workflows/tests.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003B57?logo=sqlite&logoColor=white)

**Self-hosted file storage with resumable uploads, per-account deduplication and seekable video playback.**

Run HomeCloud on a computer you own. Use a browser to organize files, pick up an interrupted upload or watch a video from your phone. Files stay on the host's disk. Optional Tailscale Serve provides private HTTPS access.

[Quick start](#quick-start) · [Architecture](#architecture) · [Upload recovery](#upload-recovery) · [Benchmarks](#benchmarks) · [Backup and recovery](#backup-and-recovery)

## Quick start

On Windows, install Git and Python 3.11 or newer. Run the following once in PowerShell to create a local account. Choose a password of 15–128 characters when prompted.

```powershell
git clone https://github.com/SHIVENDRAKIRAR/HomeCloud.git
cd HomeCloud
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.accounts localuser
```

Start the server from the project folder.

```powershell
.\start.cmd
```

Open **[HomeCloud](http://127.0.0.1:8001/)** and sign in as `localuser`. Upload the same file twice. Both entries have distinct names and download IDs, but share one verified disk copy. Delete either entry and the other remains available.

[Interactive API](http://127.0.0.1:8001/docs) · [Health check](http://127.0.0.1:8001/health) · Press **Ctrl+C** to stop the server.

### Private phone access

Keep the host awake and HomeCloud running. Connect both devices to the same Tailscale network, then run this in a second terminal on the host.

```powershell
tailscale serve --bg http://127.0.0.1:8001
```

Follow the HTTPS setup prompt, if shown. Open the printed HTTPS address on your phone and sign in. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) controls network reachability. HomeCloud checks which account owns each file.

## Architecture

```mermaid
flowchart TD
    Local[Local browser] -->|Loopback| API[FastAPI]
    Phone[Phone browser] -->|Private HTTPS| Serve[Tailscale Serve]
    Serve -->|Loopback| API
    API --> Auth[Accounts and sessions]
    API --> Transfers[Upload and recovery]
    API --> Files[File operations and streaming]
    Auth --> DB[(SQLite)]
    Transfers -->|Offsets and receipts| DB
    Files -->|Ownership and references| DB
    Transfers -->|Staged bytes| Disk[(Local disk)]
    Files -->|Read and delete| Disk
```

SQLite stores file names, ownership and references. The filesystem stores the bytes under server-generated IDs. Renaming or moving a file changes its metadata without copying its contents.

| Component | Responsibility |
| --- | --- |
| [Browser client](web/) and [HTTP routes](app/main.py) | Folder navigation, uploads, downloads and playback |
| [Accounts](app/accounts.py) and [sessions](app/sessions.py) | Password verification, bearer sessions and file-scoped playback tickets |
| [Transfers](app/transfers.py) | Chunk writes, committed offsets, retries and completion receipts |
| [Storage](app/storage.py) and [blobs](app/blobs.py) | Ownership checks, SHA-256 deduplication, range responses and deferred deletion |
| [Database](app/database.py) and [migrations](migrations/versions/) | Schema creation and upgrades through Alembic |

## Upload recovery

Suppose the server restarts after acknowledging **4 MiB of a 12 MiB file**. Keep the original tab open and choose **Retry upload**. The browser asks for the saved offset and sends only the remaining **8 MiB**.

1. The browser uploads chunks of up to 4 MiB. The server flushes each chunk and calls `fsync` before committing the offset in SQLite.
2. A retry at a stale offset returns `409 Conflict`. If a write reached disk before the offset was committed, the next write trims the uncommitted tail.
3. Once all bytes arrive, the server computes SHA-256 and publishes the file in a database transaction. Repeating completion returns the existing receipt while it remains available.

Refreshing the tab clears the browser's file selection and login. Inactive transfer records become eligible for cleanup after 24 hours. Cleanup runs at startup and when a new transfer begins.

### Shared files and playback

- **Deduplication** operates within an account. HomeCloud verifies the existing bytes before reusing them. A matching re-upload can repair a missing or damaged copy for every reference to it.
- **Deletion** removes the logical entry first. Physical cleanup waits until the last reference and active download are gone. Startup retries pending deletions.
- **Playback** uses a file-scoped HttpOnly cookie and HTTP byte ranges. A compatible browser can seek through MP4 and WebM files. Reopen the player after a server restart.

## Benchmarks

Recorded on Windows with Python 3.13.17 and one Uvicorn worker. Throughput uses five distinct 16 MiB files over HTTP loopback. Remote performance depends on the network and host.

| Workload | Observed result |
| --- | ---: |
| Median resumable upload | **72.88 MiB/s** |
| Median download | **161.70 MiB/s** |
| Four identical 8 MiB uploads in one account | 8 MiB of blob data for 32 MiB of logical files |
| Restart during a 12 MiB upload | 4 MiB retained, 8 MiB sent after restart |
| Four concurrent 5 MiB uploads | 4 of 4 download hashes matched |

[Measurement method, individual runs and memory observations](benchmarks/README.md)

### Reproduce the results

The [regression suite](tests/) runs on Windows and Linux through [GitHub Actions](.github/workflows/tests.yml). Run the tests and optional benchmark from the project root. Both use disposable storage.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m benchmarks.run
```

## Operating limits

| Setting | Behavior |
| --- | --- |
| Deployment | One host and one Uvicorn worker. Active downloads and the playback signing key are process-local. |
| File size | 100 MiB per upload. Writes reserve 64 MiB of free disk space. Duplicates still require transfer bandwidth and staging space. |
| Folders | One level below each account's root. Only empty folders can be deleted. |
| Sessions | Sign in again after eight hours. API clients use the bearer token returned by `POST /login`. |
| Downloads | The browser's Download action buffers the file in memory. Video playback can request individual ranges. |

## Backup and recovery

**Stop HomeCloud before copying the entire `data/` directory.** Restore it as a unit before restarting. The database and blob directory must describe the same point in time.

- `data/uploads.sqlite3` holds accounts, sessions, folders, transfer state and file references.
- `data/blobs/` holds staged and published bytes.

Protect backups like the original files. Back up before upgrading because account setup and server startup apply pending database migrations automatically.

<details>
<summary>Upgrading from the original account-free prototype</summary>

Create an account first. The host administrator can then assign all previously unowned files and folders to that account.

```powershell
.\.venv\Scripts\python.exe -m app.accounts localuser --claim-existing
```

</details>

<details>
<summary>Startup and connection troubleshooting</summary>

- **Python environment** — The launcher prefers `.venv313` when present and otherwise uses `.venv`. Use the same environment for account setup, tests and benchmarks.
- **Port 8001 in use** — Run `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8002 --workers 1`. Update the browser URL and Tailscale target to match.
- **Upload rejected** — Check the chunk size for `413` and the host's free disk space for `507`.
- **Phone cannot connect** — Check the local health endpoint, confirm both devices are connected and inspect `tailscale serve status`.

</details>
