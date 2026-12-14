
import os

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    status,
)

from backend.app.schemas import (
    TestCaseCreate,
    TestCaseRecord,
)

from backend.app.repositories.store import (
    DatabaseStore,
    get_store,
)
from backend.app.services.run_policy import credentials, reject_raw_credentials
from runner.agent.safety import SafetyViolation


router = APIRouter(
    prefix="/api/test-cases",
    tags=["Test Cases"],
)


# CREATE a test case
@router.post(
    "",
    response_model=TestCaseRecord,
    status_code=status.HTTP_201_CREATED,
)
def create_test_case(
    data: TestCaseCreate,
    store: DatabaseStore = Depends(get_store),
):
    try:
        reject_raw_credentials(data, credentials(os.environ))
    except SafetyViolation as exc:
        raise HTTPException(status_code=422, detail=exc.rule) from None
    return store.create_case(data)


# GET all test cases
@router.get(
    "",
    response_model=list[TestCaseRecord],
)
def list_test_cases(
    store: DatabaseStore = Depends(get_store),
):
    return store.list_cases()


# GET one test case
@router.get(
    "/{case_id}",
    response_model=TestCaseRecord,
)
def get_test_case(
    case_id: str,
    store: DatabaseStore = Depends(get_store),
):
    record = store.get_case(case_id)

    if record is None:
        raise HTTPException(
            status_code=404,
            detail="Test case not found",
        )

    return record
