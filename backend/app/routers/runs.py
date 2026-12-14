
from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from pydantic import ValidationError

from backend.app.schemas import RunCreate, RunDetail, RunRecord

from backend.app.repositories.store import (
    DatabaseStore,
    get_store,
)
from backend.app.services.runner_service import RunnerBusy
from backend.app.services.artifact_storage import available_artifacts
from runner.agent.safety import SafetyViolation


router = APIRouter(
    prefix="/api/runs",
    tags=["Runs"],
)


@router.post("", response_model=RunRecord, status_code=status.HTTP_202_ACCEPTED)
def create_run(
    data: RunCreate,
    request: Request,
    response: Response,
    store: DatabaseStore = Depends(get_store),
):
    try:
        case = store.get_case(data.test_case_id)
    except ValidationError:
        raise HTTPException(status_code=422, detail="Saved test case is invalid") from None
    if case is None:
        raise HTTPException(status_code=404, detail="Test case not found")

    try:
        run = request.app.state.runner_service.submit(store, case)
    except SafetyViolation as exc:
        raise HTTPException(status_code=403, detail=exc.rule) from None
    except RunnerBusy:
        raise HTTPException(status_code=409, detail="The local runner is busy") from None

    response.headers["Location"] = f"/api/runs/{run.id}"
    return run


# GET all test runs
@router.get(
    "",
    response_model=list[RunRecord],
)
def list_runs(
    store: DatabaseStore = Depends(get_store),
):
    return store.list_runs()


# GET one test run by ID
@router.get(
    "/{run_id}",
    response_model=RunDetail,
)
def get_run(
    run_id: str,
    request: Request,
    store: DatabaseStore = Depends(get_store),
):
    record = store.get_run(run_id)

    if record is None:
        raise HTTPException(
            status_code=404,
            detail="Run not found",
        )

    if record.status in {"passed", "failed", "inconclusive"}:
        record.artifacts = available_artifacts(request.app.state.artifact_root, run_id, record.artifact_dir)
    return record
