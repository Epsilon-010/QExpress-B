from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.shared.infrastructure.database import get_session


def test_health_reports_ok_when_the_database_answers(client: TestClient) -> None:
    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_reports_503_as_a_problem_when_the_database_is_down(client: TestClient) -> None:
    class BrokenSession(Session):
        def execute(self, *args: object, **kwargs: object) -> None:  # type: ignore[override]
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    def broken_session() -> Session:
        return BrokenSession()

    client.app.dependency_overrides[get_session] = broken_session  # type: ignore[attr-defined]

    response = client.get("/api/v1/health")

    assert response.status_code == 503
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json() == {
        "type": "about:blank",
        "title": "Service Unavailable",
        "status": 503,
        "detail": "The database is not available",
    }
