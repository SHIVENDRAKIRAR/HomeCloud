# HomeCloud

HomeCloud turns a computer into a private file server. Sign in from a browser to organize files, resume an interrupted upload, or seek through a video. FastAPI serves the web interface and HTTP API. SQLite tracks accounts, sessions, folders and file references. File contents live on the host's disk.

## Quick start on Windows

Install Git and Python 3.11 or newer. The host needs free disk space for uploads and must stay awake while serving files. From PowerShell:

```powershell
git clone https://github.com/SHIVENDRAKIRAR/HomeCloud.git
cd HomeCloud
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m accounts localuser
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8001
```

The account command prompts twice for a password of 15–128 characters. Both account setup and server startup apply pending database migrations. Keep the server terminal open.

Open [HomeCloud](http://localhost:8001/), sign in, and choose **Upload file**. Upload the same small file twice to see the numbered name, then download either entry. Use **Add** to create a folder and **Move** to organize a file. The interactive API reference is at [/docs](http://localhost:8001/docs). The [health check](http://localhost:8001/health) returns `{"status":"online"}`.

## Private access from a phone

Start the server with the loopback command above. Install Tailscale on the host and phone, sign in on both, and connect them to the same private network. In a second terminal on the host, run:

```powershell
tailscale serve --bg http://127.0.0.1:8001
```

Follow any HTTPS setup prompt and open the private HTTPS URL printed by Tailscale on the phone. Sign in with a HomeCloud account. Tailscale provides the network path. HomeCloud checks which files that account owns. Use the private HTTPS URL for remote credentials and video playback. [Tailscale Serve documentation](https://tailscale.com/docs/features/tailscale-serve)

## Storage and transfer behavior

- **Uploads** are limited to 100 MiB each. The browser sends chunks of up to 4 MiB. After an interruption, keep the same page open, reconnect and choose **Retry upload**. The server remembers the committed byte offset across restarts. Refreshing the page loses the browser's file selection and login. Inactive transfers become eligible for cleanup after 24 hours. The server checks on startup and when creating a transfer.
- **Duplicate contents** share a disk copy within one account for uploads made since the deduplication migration. Each file has its own name and stable download ID. Uploading a duplicate still uses network bandwidth and temporary disk space. The server reserves 64 MiB of free space during writes.
- **Folders** sit one level below each account's root. Files can be renamed, moved or deleted. A folder must be empty before deletion. Deleting the last reference schedules the stored bytes for cleanup once active downloads finish.
- **Video** playback supports browser-decodable MP4 and WebM files. The player requests byte ranges as needed. Reopen the player after a server restart. The web download button buffers the file in the browser before saving it.
- **Operation** assumes one host and one Uvicorn worker. Active downloads and the playback signing key are process-local. Disk checks protect available capacity, while the host's filesystem permissions protect stored data.

## Data, backup and troubleshooting

`data/uploads.sqlite3` contains the metadata, including login sessions and resumable upload offsets. `data/blobs/` contains published and staged bytes under server-generated IDs. To make a consistent backup, stop the server and copy the entire `data/` directory. Restore the directory as a unit before starting HomeCloud. Back up before upgrading an existing installation.

Accounts are created on the host. For a database from the early unauthenticated prototype, the host administrator can explicitly assign previously unowned files and folders to an existing account:

```powershell
.\.venv\Scripts\python.exe -m accounts localuser --claim-existing
```

| Symptom | What to check |
| --- | --- |
| Port 8001 is occupied | Choose another port in the Uvicorn command, browser URL and Tailscale target. |
| A request returns 401 | Sign in again. Sessions expire after eight hours. API clients send the bearer token returned by `POST /login`. |
| An upload returns 413 or 507 | Check the upload or chunk size for 413 and the host's free disk space for 507. |
| A remote URL cannot connect | Check the local health endpoint, then the Tailscale connection on both devices and the URL from `tailscale serve status`. |

## Development

Run the regression suite from the repository root. Tests create disposable databases and files.

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Start with `main.py` for HTTP routes, `transfers.py` for resumable writes, `storage.py` for ownership and logical files, and `blobs.py` for streaming and deletion. Account and session logic live in `accounts.py` and `sessions.py`. The browser client is in `web/` and schema migrations are in `migrations/`.
