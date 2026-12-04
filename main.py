from errno import ENOSPC
from pathlib import Path
from tempfile import NamedTemporaryFile

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.concurrency import run_in_threadpool

from storage import STORAGE_DIR, find_upload_name, list_uploads, register_upload, validate_filename

MAX_UPLOAD_BYTES = 100 * 1024 * 1024

app = FastAPI()


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "online"}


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
async def upload(request: Request, filename: str) -> dict[str, str | int]:
    if not validate_filename(filename):
        raise HTTPException(status_code=400, detail="Enter a plain filename.")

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

        saved_name = await run_in_threadpool(register_upload, STORAGE_DIR, filename, blob_path.name)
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
def files() -> list[dict[str, str]]:
    return list_uploads(STORAGE_DIR)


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
