import hashlib
import os
import sqlite3
from contextlib import asynccontextmanager
from dataclasses import dataclass
from errno import ENOSPC
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Path as PathParam, Query, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool

from app import transfers
from app.blobs import DownloadResponse, check_upload_space, cleanup_blob, retry_pending_cleanup, write_upload_chunk
from app.database import upgrade_database
from app.sessions import (
    SESSION_LIFETIME_SECONDS,
    close_session,
    open_session,
    playback_owner,
    playback_ticket,
    session_owner,
    token_digest,
)
from app.storage import (
    STORAGE_DIR,
    create_folder,
    delete_empty_folder,
    delete_upload,
    download_target,
    list_folders,
    list_uploads,
    register_upload,
    resolve_folder,
    update_upload,
    validate_filename,
)

WEB_DIR = Path(__file__).resolve().parents[1] / "web"
FolderId = Annotated[int | None, Query(ge=1, le=2**63 - 1)]
bearer = HTTPBearer(auto_error=False)
login_slots = BoundedSemaphore(2)
VIDEO_TYPES = {"mp4": "video/mp4", "webm": "video/webm"}
PLAYBACK_COOKIE = "homecloud_playback"
MediaFileId = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


class LoginCredentials(BaseModel):
    username: str = Field(min_length=1, max_length=32)
    password: SecretStr = Field(min_length=1, max_length=128)


class FileUpdate(BaseModel):
    filename: str | None = None
    folder_id: int | None = Field(default=None, ge=1, le=2**63 - 1)


@dataclass(frozen=True)
class ActiveSession:
    user_id: int
    token_hash: str


def require_session(
    authorization: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> ActiveSession:
    if authorization is not None and len(authorization.credentials) == 43:
        token_hash = token_digest(authorization.credentials)
        user_id = session_owner(STORAGE_DIR / "uploads.sqlite3", token_hash)
        if user_id is not None:
            return ActiveSession(user_id, token_hash)
    raise HTTPException(status_code=401, detail="Sign in to continue.", headers={"WWW-Authenticate": "Bearer"})


CurrentSession = Annotated[ActiveSession, Depends(require_session)]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await run_in_threadpool(upgrade_database, STORAGE_DIR / "uploads.sqlite3")
    await run_in_threadpool(retry_pending_cleanup, STORAGE_DIR)
    await run_in_threadpool(transfers.cleanup_expired, STORAGE_DIR)
    yield


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=WEB_DIR), name="web")


@app.exception_handler(transfers.TransferError)
async def transfer_error(request: Request, error: transfers.TransferError) -> JSONResponse:
    status = {
        transfers.TransferNotFound: 404,
        transfers.TransferConflict: 409,
        transfers.InsufficientSpace: 507,
    }.get(type(error), 400)
    return JSONResponse({"detail": error.args[0]}, status_code=status)


@app.exception_handler(RequestValidationError)
async def hide_invalid_credentials(request: Request, error: RequestValidationError) -> JSONResponse:
    if request.scope.get("endpoint") is login:
        return JSONResponse({"detail": "Invalid login input."}, status_code=422)
    return await request_validation_exception_handler(request, error)


@app.get("/", include_in_schema=False)
def home() -> FileResponse:
    return FileResponse(
        WEB_DIR / "index.html",
        headers={
            "Content-Security-Policy": "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; object-src 'none'",
            "Cache-Control": "no-cache",
        },
    )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "online"}


@app.post("/login")
def login(credentials: LoginCredentials) -> JSONResponse:
    if not login_slots.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Too many login requests. Try again shortly.")
    try:
        token = open_session(
            STORAGE_DIR / "uploads.sqlite3", credentials.username, credentials.password.get_secret_value()
        )
    finally:
        login_slots.release()
    if token is None:
        raise HTTPException(status_code=401, detail="Invalid username or password.")
    return JSONResponse(
        {"access_token": token, "token_type": "bearer", "expires_in": SESSION_LIFETIME_SECONDS},
        headers={"Cache-Control": "no-store"},
    )


@app.post("/logout", status_code=204)
def logout(session: CurrentSession) -> Response:
    close_session(STORAGE_DIR / "uploads.sqlite3", session.token_hash)
    return Response(status_code=204)


@app.get("/folders")
def folders(session: CurrentSession) -> list[dict[str, int | str]]:
    return list_folders(STORAGE_DIR, session.user_id)


@app.post("/folders", status_code=201)
def add_folder(name: str, session: CurrentSession) -> dict[str, int | str]:
    if not validate_filename(name):
        raise HTTPException(status_code=400, detail="Enter a plain folder name.")
    folder_id = create_folder(STORAGE_DIR, session.user_id, name)
    if folder_id is None:
        raise HTTPException(status_code=409, detail="A folder with that name already exists.")
    return {"id": folder_id, "name": name}


@app.delete("/folders/{folder_id}", status_code=204)
def remove_folder(folder_id: Annotated[int, PathParam(ge=1, le=2**63 - 1)], session: CurrentSession) -> Response:
    result = delete_empty_folder(STORAGE_DIR, session.user_id, folder_id)
    if result == "missing":
        raise HTTPException(status_code=404, detail="Folder not found.")
    if result == "root":
        raise HTTPException(status_code=409, detail="The root folder cannot be deleted.")
    if result == "not_empty":
        raise HTTPException(status_code=409, detail="The folder must be empty.")
    return Response(status_code=204)


@app.post(
    "/uploads",
    status_code=201,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
        },
    },
)
async def upload(
    request: Request, filename: str, session: CurrentSession, folder_id: FolderId = None
) -> dict[str, str | int]:
    if not validate_filename(filename):
        raise HTTPException(status_code=400, detail="Enter a plain filename.")
    target_folder = await run_in_threadpool(resolve_folder, STORAGE_DIR, session.user_id, folder_id)
    if target_folder is None:
        raise HTTPException(status_code=404, detail="Folder not found.")

    blob_dir = STORAGE_DIR / "blobs"
    blob_path = None
    saved = False
    size = 0
    hasher = hashlib.sha256()
    try:
        await run_in_threadpool(blob_dir.mkdir, parents=True, exist_ok=True)
        await run_in_threadpool(check_upload_space, blob_dir)
        with NamedTemporaryFile(dir=blob_dir, prefix="file-", delete=False) as output:
            blob_path = Path(output.name)
            async for chunk in request.stream():
                size += len(chunk)
                if size > transfers.MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Upload exceeds 100 MiB.")
                if chunk:
                    hasher.update(chunk)
                    await run_in_threadpool(write_upload_chunk, blob_dir, output, chunk)
            await run_in_threadpool(os.fsync, output.fileno())

        saved_name = await run_in_threadpool(
            register_upload, STORAGE_DIR, session.user_id, filename, blob_path.name, target_folder, hasher.hexdigest()
        )
        if saved_name is None:
            raise HTTPException(status_code=404, detail="Folder not found.")
        saved = True
        await run_in_threadpool(cleanup_blob, STORAGE_DIR, blob_path.name)
        return {"id": blob_path.name, "filename": saved_name, "size": size}
    except OSError as error:
        if error.errno == ENOSPC:
            raise HTTPException(status_code=507, detail="The server has insufficient free storage.") from error
        raise
    except sqlite3.OperationalError as error:
        if getattr(error, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
            raise HTTPException(status_code=507, detail="The server has insufficient free storage.") from error
        raise
    finally:
        if blob_path is not None and not saved:
            blob_path.unlink(missing_ok=True)


@app.get("/files")
def files(session: CurrentSession, folder_id: FolderId = None) -> list[dict[str, str]]:
    target_folder = resolve_folder(STORAGE_DIR, session.user_id, folder_id)
    if target_folder is None:
        raise HTTPException(status_code=404, detail="Folder not found.")
    return list_uploads(STORAGE_DIR, target_folder)


@app.get("/files/{file_id}", response_class=FileResponse)
def download(file_id: str, session: CurrentSession) -> FileResponse:
    target = download_target(STORAGE_DIR, session.user_id, file_id)
    if target is None or not validate_filename(target[1]):
        raise HTTPException(status_code=404, detail="File not found.")

    filename, blob_id = target
    return DownloadResponse(STORAGE_DIR, blob_id, filename)


def video_target(owner_id: int, file_id: str) -> tuple[str, str, str]:
    target = download_target(STORAGE_DIR, owner_id, file_id)
    if target is None or not validate_filename(target[1]):
        raise HTTPException(404, "File not found.")
    filename, blob_id = target
    _, dot, extension = filename.rpartition(".")
    video_type = VIDEO_TYPES.get(extension.lower()) if dot else None
    if video_type is None:
        raise HTTPException(415, "Playback is available for MP4 and WebM files.")
    return filename, blob_id, video_type


@app.post("/files/{file_id}/playback", status_code=204)
def authorize_playback(file_id: MediaFileId, request: Request, session: CurrentSession) -> Response:
    video_target(session.user_id, file_id)
    is_local_http = (
        request.url.scheme == "http"
        and request.url.hostname in {"localhost", "127.0.0.1", "::1"}
        and request.client is not None
        and request.client.host in {"127.0.0.1", "::1"}
    )
    response = Response(status_code=204, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        PLAYBACK_COOKIE,
        playback_ticket(file_id, session.token_hash),
        max_age=SESSION_LIFETIME_SECONDS,
        path=f"/files/{file_id}/playback",
        httponly=True,
        secure=not is_local_http,
        samesite="strict",
    )
    return response


@app.head("/files/{file_id}/playback", response_class=FileResponse, include_in_schema=False)
@app.get("/files/{file_id}/playback", response_class=FileResponse)
def stream_video(file_id: MediaFileId, request: Request) -> FileResponse:
    ticket = request.cookies.get(PLAYBACK_COOKIE, "")
    owner_id = playback_owner(STORAGE_DIR / "uploads.sqlite3", file_id, ticket)
    if owner_id is None:
        raise HTTPException(401, "Reopen the player to continue.")
    filename, blob_id, video_type = video_target(owner_id, file_id)
    return DownloadResponse(STORAGE_DIR, blob_id, filename, video_type=video_type)


@app.patch("/files/{file_id}")
def change_file(file_id: str, changes: FileUpdate, session: CurrentSession) -> dict[str, str | int]:
    if changes.filename is None and changes.folder_id is None:
        raise HTTPException(status_code=400, detail="Provide a filename or destination folder ID.")
    if changes.filename is not None and not validate_filename(changes.filename):
        raise HTTPException(status_code=400, detail="Enter a plain filename.")

    updated = update_upload(STORAGE_DIR, session.user_id, file_id, changes.filename, changes.folder_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="File or folder not found.")
    return updated


@app.delete("/files/{file_id}", status_code=204)
def remove_file(file_id: str, session: CurrentSession) -> Response:
    blob_id = delete_upload(STORAGE_DIR, session.user_id, file_id)
    if blob_id is None:
        raise HTTPException(status_code=404, detail="File not found.")
    cleanup_blob(STORAGE_DIR, blob_id)
    return Response(status_code=204)

class TransferStart(BaseModel):
    filename: str
    size: int = Field(ge=0, le=transfers.MAX_UPLOAD_BYTES)
    folder_id: int | None = Field(default=None, ge=1, le=2**63 - 1)


@app.post("/transfers", status_code=201)
def start_transfer(body: TransferStart, session: CurrentSession):
    if not validate_filename(body.filename):
        raise HTTPException(400, "Enter a plain filename.")
    folder = resolve_folder(STORAGE_DIR, session.user_id, body.folder_id)
    return transfers.create(STORAGE_DIR, session.user_id, folder, body.filename, body.size)


@app.get("/transfers/{transfer_id}")
def transfer_status(transfer_id: str, session: CurrentSession):
    return transfers.status(STORAGE_DIR, session.user_id, transfer_id)


@app.put("/transfers/{transfer_id}/chunks")
async def append_transfer(transfer_id: str, offset: Annotated[int, Query(ge=0)], request: Request, session: CurrentSession):
    await run_in_threadpool(transfers.status, STORAGE_DIR, session.user_id, transfer_id)
    chunk = bytearray()
    async for part in request.stream():
        if len(chunk) + len(part) > transfers.CHUNK_BYTES:
            raise HTTPException(413, "Chunk exceeds 4 MiB.")
        chunk.extend(part)
    return await run_in_threadpool(transfers.append, STORAGE_DIR, session.user_id, transfer_id, offset, chunk)


@app.post("/transfers/{transfer_id}/complete")
def complete_transfer(transfer_id: str, session: CurrentSession):
    return transfers.complete(STORAGE_DIR, session.user_id, transfer_id)
