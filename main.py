from contextlib import asynccontextmanager
from errno import ENOSPC
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from database import upgrade_database
from storage import (
    ROOT_FOLDER_ID,
    STORAGE_DIR,
    create_folder,
    find_upload_name,
    folder_exists,
    list_folders,
    list_uploads,
    register_upload,
    validate_filename,
)

MAX_UPLOAD_BYTES = 100 * 1024 * 1024
FolderId = Annotated[int, Query(ge=1, le=2**63 - 1)]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await run_in_threadpool(upgrade_database, STORAGE_DIR / "uploads.sqlite3")
    yield


app = FastAPI(lifespan=lifespan)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "online"}


@app.get("/folders")
def folders() -> list[dict[str, int | str]]:
    return list_folders(STORAGE_DIR)


@app.post("/folders", status_code=201)
def add_folder(name: str) -> dict[str, int | str]:
    if not validate_filename(name):
        raise HTTPException(status_code=400, detail="Enter a plain folder name.")
    folder_id = create_folder(STORAGE_DIR, name)
    if folder_id is None:
        raise HTTPException(status_code=409, detail="A folder with that name already exists.")
    return {"id": folder_id, "name": name}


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
async def upload(request: Request, filename: str, folder_id: FolderId = ROOT_FOLDER_ID) -> dict[str, str | int]:
    if not validate_filename(filename):
        raise HTTPException(status_code=400, detail="Enter a plain filename.")
    if not await run_in_threadpool(folder_exists, STORAGE_DIR, folder_id):
        raise HTTPException(status_code=404, detail="Folder not found.")

    blob_dir = STORAGE_DIR / "blobs"
    blob_path = None
    saved = False
    size = 0
    try:
        await run_in_threadpool(blob_dir.mkdir, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=blob_dir, prefix="file-", delete=False) as output:
            blob_path = Path(output.name)
            async for chunk in request.stream():
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Upload exceeds 100 MiB.")
                await run_in_threadpool(output.write, chunk)

        saved_name = await run_in_threadpool(register_upload, STORAGE_DIR, filename, blob_path.name, folder_id)
        saved = True
        return {"id": blob_path.name, "filename": saved_name, "size": size}
    except OSError as error:
        if error.errno == ENOSPC:
            raise HTTPException(status_code=507, detail="The server disk is full.") from error
        raise
    finally:
        if blob_path is not None and not saved:
            blob_path.unlink(missing_ok=True)


@app.get("/files")
def files(folder_id: FolderId = ROOT_FOLDER_ID) -> list[dict[str, str]]:
    if not folder_exists(STORAGE_DIR, folder_id):
        raise HTTPException(status_code=404, detail="Folder not found.")
    return list_uploads(STORAGE_DIR, folder_id)


@app.get("/files/{file_id}", response_class=FileResponse)
def download(file_id: str) -> FileResponse:
    filename = find_upload_name(STORAGE_DIR, file_id)
    if filename is None:
        raise HTTPException(status_code=404, detail="File not found.")

    blob_dir = (STORAGE_DIR / "blobs").resolve()
    blob_path = (blob_dir / file_id).resolve()
    if blob_path.parent != blob_dir or not blob_path.is_file():
        raise HTTPException(status_code=404, detail="File not found.")

    return FileResponse(blob_path, filename=filename, media_type="application/octet-stream")
