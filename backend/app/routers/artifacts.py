from fastapi import APIRouter, Depends, HTTPException, Request, Response

from backend.app.repositories.store import DatabaseStore, get_store
from backend.app.services.artifact_storage import ARTIFACT_TYPES, managed_directory, open_artifact, valid_run_id


router = APIRouter(prefix="/api/runs", tags=["Artifacts"])


@router.get("/{run_id}/artifacts/{filename}")
def get_artifact(run_id: str, filename: str, request: Request, store: DatabaseStore = Depends(get_store)):
    unavailable = HTTPException(status_code=404, detail="Run evidence is missing or expired")
    root = request.app.state.artifact_root
    if filename not in ARTIFACT_TYPES or not valid_run_id(run_id):
        raise unavailable
    if not managed_directory(root, run_id, store.get_finished_artifact_dir(run_id)):
        raise unavailable

    media_type, maximum_size = ARTIFACT_TYPES[filename]
    try:
        with open_artifact(root, filename, run_id=run_id) as file:
            content = file.read(maximum_size + 1)
            if not 0 < len(content) <= maximum_size:
                raise unavailable
    except OSError:
        raise unavailable from None

    disposition = "inline" if filename == "failure.png" else "attachment"
    return Response(content, media_type=media_type, headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'{disposition}; filename="{filename}"',
        "X-Content-Type-Options": "nosniff",
    })
