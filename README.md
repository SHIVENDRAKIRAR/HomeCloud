# HomeCloud

HomeCloud is a self-hosted file storage prototype. A laptop runs the FastAPI server, stores file contents on its disk, and uses SQLite to track filenames, folder ownership, and login sessions.

## Start on Windows

Open PowerShell in the HomeCloud folder. For a fresh checkout, install the pinned dependencies in a virtual environment once.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Start the server from the HomeCloud folder.

```powershell
.\.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8001
```

If the dependencies in `requirements.txt` are already installed in the Python interpreter you use for development, you can also start it this way.

```powershell
python -m uvicorn main:app --host 127.0.0.1 --port 8001
```

Look for `Uvicorn running on http://127.0.0.1:8001`. HomeCloud applies pending SQLite migrations during startup. Press `Ctrl+C` to stop the server, and rerun the command to load code changes.

| Open on | Address |
| --- | --- |
| HomeCloud web interface | `http://localhost:8001/` |
| Health check | `http://localhost:8001/health` |
| Laptop, interactive API docs | `http://localhost:8001/docs` |

The health endpoint should display `{"status":"online"}`. Test sign-in on the laptop. Use HTTPS before sending a password or session token from another device.

## Create a local account and sign in

Run the account command on the host. Enter and confirm a password of 15 to 128 characters when prompted. HomeCloud stores a salted scrypt hash. Run the second command once to assign the files from the pre-login prototype to the chosen account. It preserves file IDs and moves only metadata.

```powershell
.\.venv\Scripts\python.exe -m accounts localuser
.\.venv\Scripts\python.exe -m accounts localuser --claim-existing
```

Open `/` and sign in with your local account. Select a folder, choose **Upload file**, and pick a file. The browser sends the file's original name, including the extension. **Download** saves the name shown in the file list. Signing out invalidates the session, and refreshing the page requires signing in again.

### Quick browser test

Open [HomeCloud on your laptop](http://localhost:8001/). Use a small disposable file for this walkthrough.

1. In **My files**, upload the same PDF twice. Look for both the original name and the numbered copy.
2. Under **New folder**, enter a fresh name and choose **Add**. HomeCloud opens the empty folder. Select **My files** to return to the uploads.
3. On the numbered copy, choose **Rename**, enter `sample.pdf`, and save. Choose **Move**, select your new folder, and choose **Move file**. The destination opens automatically.
4. Choose **Download** and open the PDF. Choose **Delete** on that test copy and confirm. With the folder empty, choose **Delete empty folder** and confirm. HomeCloud returns to **My files**, where the original upload is still listed.

Use the **Refresh** button inside HomeCloud to reload the folder list and files while staying signed in.

### Test an interrupted upload

Choose a disposable file larger than 8 MiB and within the 100 MiB limit. After the progress bar advances, interrupt the connection, then reconnect and choose **Retry upload** on the same page. You can also stop and restart Uvicorn while the upload is incomplete. Keep the page open so the browser retains the selected file and transfer ID. Completed downloads should match the original SHA-256.

HomeCloud accepts up to 4 MiB per chunk. The progress bar shows bytes committed by the server. Incomplete transfers are eligible for cleanup after 24 hours without a committed chunk. Cleanup runs at server startup and when a new transfer is created.

To test the API directly, open `/docs` and call **POST /login**. Copy the returned `access_token` into **Authorize** to use the folder and file endpoints. **POST /logout** invalidates that token on the server. Sessions expire after eight hours.

## Test upload and download

Keep the server running. In a second PowerShell window, run this test. It puts the source and downloaded copy in a temporary directory.

```powershell
$base = 'http://localhost:8001'
$credential = Get-Credential -UserName 'localuser' -Message 'Enter your HomeCloud account password'
$body = @{
    username = $credential.UserName
    password = $credential.GetNetworkCredential().Password
} | ConvertTo-Json
$session = Invoke-RestMethod -Method Post -Uri "$base/login" -ContentType 'application/json' -Body $body
$headers = @{ Authorization = "Bearer $($session.access_token)" }

$testDir = Join-Path $env:TEMP ('HomeCloud-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $testDir | Out-Null
$original = Join-Path $testDir 'roundtrip.txt'
$downloaded = Join-Path $testDir 'downloaded.txt'
Set-Content -Path $original -Value 'HomeCloud round-trip test'

$upload = Invoke-RestMethod -Method Post -Uri "$base/uploads?filename=roundtrip.txt" -Headers $headers -ContentType 'application/octet-stream' -InFile $original
$upload
Invoke-RestMethod -Uri "$base/files" -Headers $headers
Invoke-WebRequest -UseBasicParsing -Uri "$base/files/$($upload.id)" -Headers $headers -OutFile $downloaded
Get-FileHash -Path $original, $downloaded -Algorithm SHA256
Invoke-RestMethod -Method Post -Uri "$base/logout" -Headers $headers
```

The upload returns `id`, `filename`, and `size`. The list includes the uploaded file. Both SHA-256 hashes should match. If the name is already taken, HomeCloud saves the next free name, such as `roundtrip (1).txt`.

### Test a folder

In `/docs`, authorize first, then call **POST /folders** with `name=School`. Use **GET /folders** to find the saved folder ID. Use that value as `folder_id` in **POST /uploads** and **GET /files**. Omitting `folder_id` selects your root folder. Reusing a filename in another folder keeps the same name. Uploading it again in the same folder adds a numbered suffix.

Use **DELETE /folders/{folder_id}** to remove an empty folder you own. Move or delete its files first. The root folder stays in place.

### Rename or move a file

In the web interface, choose **Rename** beside a file, edit its name, and choose **Save**. The editor selects the part before the last extension. To fix a PDF uploaded under an extensionless name, enter the full name, such as `notes.pdf`. A name change keeps the same file ID and contents.

Use **PATCH /files/{file_id}** with the file's existing ID. Send `filename` to rename it, `folder_id` to move it, or both together. Use **GET /folders** to find your root folder's ID if you want to move a file back to the root.

```json
{ "filename": "notes.txt", "folder_id": 2 }
```

If the destination already has that name, HomeCloud adds a numbered suffix. The download ID stays the same.

### Duplicate file contents

Upload the same file twice under one account. Both entries appear in the browser and download independently. HomeCloud hashes the uploaded bytes with SHA-256 and stores one disk copy per account and hash. A duplicate still transfers its bytes to the server, which computes the hash and discards the extra staged copy. Entries created before this migration keep their original storage. Deleting the last entry releases the shared copy after any active downloads finish.

### Play and seek through a video

Upload an MP4 or WebM that your browser can decode. Choose **Play** and drag the timeline to a later point. The browser can request the required byte ranges from HomeCloud. Use **Download** to save the complete file.

Playback uses the same signed-in account. Open the player on localhost or over HTTPS. If the server restarts, close and reopen the player to renew playback access. HomeCloud serves the original video format, so codec support depends on your browser.

### Delete a file

Use **DELETE /files/{file_id}** with an ID you own. The file disappears from your list immediately and new download requests return `404`. A download already underway can finish. HomeCloud then removes the stored bytes. If disk cleanup fails, HomeCloud retries it on the next startup.

## Files and troubleshooting

| Path | Purpose |
| --- | --- |
| `main.py` | Health, session, folder, and file endpoints |
| `accounts.py` and `sessions.py` | Local account creation, password verification, and session storage |
| `storage.py` | Filename validation, duplicate numbering, and SQLite queries |
| `web/` | Browser sign-in, folder navigation, upload progress, video playback and file management |
| `database.py` and `migrations/` | Startup migration runner and versioned schema changes |
| `data/blobs/` | Uploaded bytes under server-generated IDs |
| `data/uploads.sqlite3` | Maps display names to file IDs |

- **`WinError 10048`** means the selected port is in use. Choose another port, such as `8002`, in both the server command and the URLs.
- **`401` on a file or folder route** means you need to log in and authorize the request with a valid bearer token.
- **`413` during upload** means the file exceeded the 100 MiB per-upload limit. **`507`** means there was insufficient disk space. HomeCloud stops the upload if it would leave less than 64 MiB free and removes the partial file.
- The current prototype supports folders directly under each account's root.
