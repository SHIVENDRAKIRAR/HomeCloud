# HomeCloud

HomeCloud is a self-hosted file storage prototype. A laptop runs the FastAPI server, stores file contents on its disk, and uses SQLite to track filenames and IDs. A phone or another computer can connect over the same Wi-Fi.

## Start on Windows

Open PowerShell in the HomeCloud folder. For a fresh checkout, install the pinned dependencies in a virtual environment once.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Start the server from the HomeCloud folder.

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 0.0.0.0 --port 8001
```

If the dependencies in `requirements.txt` are already installed in the Python interpreter you use for development, you can also start it this way.

```powershell
python -m uvicorn main:app --host 0.0.0.0 --port 8001
```

Look for `Uvicorn running on http://0.0.0.0:8001`. HomeCloud applies any pending SQLite migrations during startup. Keep that terminal open. Press `Ctrl+C` to stop the server, and rerun the command to load code changes.

| Open on | Address |
| --- | --- |
| Laptop | `http://localhost:8001/health` |
| Laptop, interactive API docs | `http://localhost:8001/docs` |
| Phone on the same Wi-Fi | `http://<laptop-wifi-ip>:8001/docs` |

The health endpoint should display `{"status":"online"}`. Run `ipconfig` on Windows and use the **IPv4 Address** under the active **Wi-Fi** adapter for the phone URL. `0.0.0.0` is the server's listen address. Use `localhost` or the laptop's actual Wi-Fi address in the browser.

## Test upload and download

Keep the server running. In a second PowerShell window, run this test. It puts the source and downloaded copy in a temporary directory.

```powershell
$base = 'http://localhost:8001'
$testDir = Join-Path $env:TEMP ('HomeCloud-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $testDir | Out-Null
$original = Join-Path $testDir 'roundtrip.txt'
$downloaded = Join-Path $testDir 'downloaded.txt'
Set-Content -Path $original -Value 'HomeCloud round-trip test'

$upload = curl.exe -fsS --data-binary "@$original" "$base/uploads?filename=roundtrip.txt" | ConvertFrom-Json
$upload
curl.exe -fsS "$base/files"
curl.exe -fsS "$base/files/$($upload.id)" -o $downloaded
Get-FileHash -Path $original, $downloaded -Algorithm SHA256
```

The upload returns `id`, `filename`, and `size`. The list includes the uploaded file. Both SHA-256 hashes should match. If the name is already taken, HomeCloud saves the next free name, such as `roundtrip (1).txt`.

To test on your phone, open `/docs`, expand **POST /uploads**, tap **Try it out**, enter a filename, choose a small test file, and tap **Execute**. Copy the returned ID, then open `http://<laptop-wifi-ip>:8001/files/<id>` to download it.

### Test a folder

In `/docs`, call **POST /folders** with `name=School`. Use **GET /folders** or open `http://localhost:8001/folders` to find the saved folder ID. Use that value as `folder_id` in **POST /uploads** and **GET /files**. Omitting `folder_id` selects the root folder. Reusing a filename in another folder keeps the same name. Uploading it again in the same folder adds a numbered suffix.

## Create a local account

Run this on the host in PowerShell from the HomeCloud folder. Enter and confirm the password at the prompts.

```powershell
.\.venv\Scripts\python.exe -m accounts localuser
```

The username uses 3 to 32 letters, numbers, underscores, or hyphens. Use a password of 15 to 128 characters. HomeCloud stores a salted scrypt hash. Creating an account prepares it for the login feature. The current HTTP routes do not yet use the account.

## Files and troubleshooting

| Path | Purpose |
| --- | --- |
| `main.py` | Health, upload, list, and download endpoints |
| `storage.py` | Filename validation, duplicate numbering, and SQLite queries |
| `database.py` and `migrations/` | Startup migration runner and versioned schema changes |
| `data/blobs/` | Uploaded bytes under server-generated IDs |
| `data/uploads.sqlite3` | Maps display names to file IDs |

- **`WinError 10048`** means the selected port is in use. Choose another port, such as `8002`, in both the server command and the URLs.
- **`404` at `/`** is expected. Use `/health`, `/docs`, or `/files`.
- **Phone connection refused** usually means the server is stopped or the address or port is wrong. Check the laptop URL first, then verify the active Wi-Fi IPv4 address and that both devices are on the same network.
- The current prototype supports folders directly under the root, has a 100 MiB upload limit, and has no authentication. Use test files on a trusted network. To restrict it to laptop-only testing, use `--host 127.0.0.1`.
