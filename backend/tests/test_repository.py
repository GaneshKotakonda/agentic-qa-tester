from unittest.mock import patch

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.db import build_engine, initialize_database
from backend.app.models import TestCaseRow as CaseRow
from backend.app.repositories.store import DatabaseStore
from backend.app.schemas import TestCaseCreate as CaseCreate


@pytest.fixture
def session():
    engine = build_engine("sqlite://")
    initialize_database(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def make_case():
    return CaseCreate.model_validate({
        "name": "All actions", "base_url": "http://localhost:5173", "mode": "structured",
        "steps": [
            {"action": "goto", "path": "/login"},
            {"action": "fill", "target": {"by": "label", "value": "Email"}, "value": "sample"},
            {"action": "click", "target": {"by": "role", "value": "button", "name": "Login"}},
            {"action": "assert_visible", "target": {"by": "test_id", "value": "heading"}},
            {"action": "assert_text", "target": {"by": "test_id", "value": "heading"}, "assertion": {"expected": "Welcome"}},
            {"action": "wait_for_url", "path": "/dashboard"},
        ],
        "success_step": {"action": "assert_visible", "target": {"by": "test_id", "value": "heading"}},
    })


def test_all_actions_round_trip(session):
    store = DatabaseStore(session)
    created = store.create_case(make_case())
    session.expire_all()
    loaded = store.get_case(created.id)
    assert loaded == created
    assert [step.action for step in loaded.steps] == [
        "goto", "fill", "click", "assert_visible", "assert_text", "wait_for_url",
    ]
    assert loaded.success_step.action == "assert_visible"


def test_invalid_response_rolls_back_insert(session):
    store = DatabaseStore(session)
    with patch.object(store, "_case", side_effect=ValueError("invalid response")):
        with pytest.raises(ValueError):
            store.create_case(make_case())
    assert session.scalar(select(func.count()).select_from(CaseRow)) == 0


def test_database_failure_rolls_back(session):
    store = DatabaseStore(session)
    with patch.object(session, "flush", side_effect=IntegrityError("insert", {}, Exception())):
        with pytest.raises(IntegrityError):
            store.create_case(make_case())
    assert session.scalar(select(func.count()).select_from(CaseRow)) == 0


def test_malformed_action_remains_rejected():
    data = make_case().model_dump(mode="json", exclude_unset=True)
    data["steps"][0]["target"] = None
    with pytest.raises(ValidationError):
        CaseCreate.model_validate(data)


def test_legacy_null_fields_are_readable(session):
    data = make_case()
    values = data.model_dump(mode="json")
    row = CaseRow(id="legacy", project_id="local-demo", name=values["name"],
                  base_url=values["base_url"], mode=values["mode"], goal=values["goal"],
                  steps=values["steps"], success_step=values["success_step"])
    session.add(row)
    session.commit()
    loaded = DatabaseStore(session).get_case("legacy")
    assert len(loaded.steps) == 6
