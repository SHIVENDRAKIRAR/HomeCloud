# HomeCloud

HomeCloud turns a computer into a private file server. Sign in from a browser to organize files, resume an interrupted upload, or seek through a video. FastAPI serves the web interface and HTTP API. SQLite tracks accounts, sessions, folders and file references. File contents live on the host's disk.

## Quick start on Windows

Install Git and Python 3.11 or newer. Run these commands once in PowerShell.

```powershell
git clone https://github.com/SHIVENDRAKIRAR/HomeCloud.git
cd HomeCloud
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m app.accounts localuser
```

Choose a password of 15–128 characters when prompted. For each launch, run this from the HomeCloud folder.

```powershell
.\start.cmd
```

The launcher starts one Uvicorn worker on `127.0.0.1:8001`. It prefers `.venv313` if present, otherwise it uses `.venv`. Account setup and startup apply pending Alembic migrations. Keep the host awake and the terminal open. Press Ctrl+C to stop.

Open [HomeCloud](http://localhost:8001/), sign in, and choose **Upload file**. Upload the same small file twice to see the numbered name, then download either entry. Use **Add** to create a folder and **Move** to organize a file. The interactive API reference is at [/docs](http://localhost:8001/docs). The [health check](http://localhost:8001/health) returns `{"status":"online"}`.

## Private access from a phone

Start HomeCloud with `.\start.cmd`. Install Tailscale on the host and phone, sign in on both, and connect them to the same private network. In a second terminal on the host, run:

```powershell
tailscale serve --bg http://127.0.0.1:8001
```

Follow any HTTPS setup prompt and open the private HTTPS URL printed by Tailscale on the phone. Sign in with a HomeCloud account. Tailscale provides the network path. HomeCloud checks which files that account owns. Use the private HTTPS URL for remote credentials and video playback. [Tailscale Serve documentation](https://tailscale.com/docs/features/tailscale-serve)

## How HomeCloud stores files

```mermaid
flowchart TD
    Phone[Phone browser] -->|Private HTTPS| Serve[Tailscale Serve]
    Serve --> API
    Local[Local browser] -->|Loopback| API[FastAPI]
    API --> Auth[Accounts and sessions]
    API --> Files[Transfers and file operations]
    Auth --> DB[(SQLite)]
    Files -->|Ownership, names and offsets| DB
    Files -->|Staged and published bytes| Disk[(Host filesystem)]
```

### Recovering an interrupted upload

Keep the original tab open, reconnect and choose **Retry upload**. Refreshing the page clears the selected file and login.

1. The browser creates a transfer and sends chunks of up to **4 MiB**. The server limits each file to **100 MiB**.
2. The server flushes each chunk to disk with `fsync` before committing its new byte offset in SQLite.
3. On retry, the browser asks for the committed offset. The server rejects stale offsets and trims any uncommitted tail before writing again.
4. Once all bytes arrive, the server computes SHA-256 and publishes the file. Repeating completion returns the saved receipt while the transfer record exists.

Startup and new transfer creation clear records inactive for over 24 hours and remove unfinished bytes. Completed files remain available.

### Storage behavior and limits

- **Duplicate contents** share a disk copy within one account for uploads made since the deduplication migration. Before reusing a copy, HomeCloud checks its bytes against the digest. A matching re-upload can repair a missing or corrupted copy for all its references. Each file keeps its own name and download ID. Uploading a duplicate still uses network bandwidth and temporary disk space. The server reserves 64 MiB of free space during writes.
- **Folders** sit one level below each account's root. Files can be renamed, moved or deleted. A folder must be empty before deletion. Deleting the last reference schedules the stored bytes for cleanup once active downloads finish.
- **Video** playback supports browser-decodable MP4 and WebM files. The player requests byte ranges as needed. Reopen the player after a server restart. The web download button buffers the file in the browser before saving it.
- **Operation** assumes one host and one Uvicorn worker. Active downloads and the playback signing key are process-local. Disk checks protect available capacity, while the host's filesystem permissions protect stored data.

## Data, backup and troubleshooting

`data/uploads.sqlite3` contains the metadata, including login sessions and resumable upload offsets. `data/blobs/` contains published and staged bytes under server-generated IDs. To make a consistent backup, stop the server and copy the entire `data/` directory. Restore the directory as a unit before starting HomeCloud. Back up before upgrading an existing installation.

Accounts are created on the host. For a database from the early unauthenticated prototype, the host administrator can explicitly assign previously unowned files and folders to an existing account:

```powershell
.\.venv\Scripts\python.exe -m app.accounts localuser --claim-existing
```

| Symptom | What to check |
| --- | --- |
| Port 8001 is occupied | Run `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8002 --workers 1` and use port 8002 in the browser and Tailscale target. |
| A request returns 401 | Sign in again. Sessions expire after eight hours. API clients send the bearer token returned by `POST /login`. |
| An upload returns 413 or 507 | Check the upload or chunk size for 413 and the host's free disk space for 507. |
| A remote URL cannot connect | Check the local health endpoint, then the Tailscale connection on both devices and the URL from `tailscale serve status`. |

## Tests and measurements

From the repository root, run the regression suite and the optional local benchmark. Both use disposable data. Substitute `.venv313` for `.venv` if that is your environment.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -m benchmarks.run
```

The [GitHub Actions workflow](.github/workflows/tests.yml) runs the tests on Windows and Linux. The benchmark runs separately. On Windows with Python 3.13, five 16 MiB files reached median HTTP loopback speeds of **72.88 MiB/s upload** and **161.70 MiB/s download**. See the [workload and results](benchmarks/README.md) for restart recovery, concurrent transfers, memory measurements and deduplication.

## Code map

Start with `app/main.py` for HTTP routes, `app/transfers.py` for resumable writes, `app/storage.py` for ownership and logical files, and `app/blobs.py` for streaming and deletion. Account and session logic live in `app/accounts.py` and `app/sessions.py`. The browser client is in `web/` and schema migrations are in `migrations/`.
