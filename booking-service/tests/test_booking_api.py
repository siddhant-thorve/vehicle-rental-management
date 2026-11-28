from types import SimpleNamespace


from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.security import get_current_user
from app.main import app


def _mock_booking_services(monkeypatch):
    vehicle = {
        "id": 10,
        "branch_id": 1,
        "category_id": 2,
        "status": "AVAILABLE",
    }
    tariff = {
        "hourly_rate": "100",
        "daily_rate": "1000",
        "weekly_rate": "5000",
        "deposit_amount": "2000",
    }

    def fake_get(url, **kwargs):
        body = vehicle if "/vehicles/" in url else tariff
        return type(
            "ServiceResponse",
            (),
            {"status_code": 200, "json": staticmethod(lambda: body)},
        )()

    monkeypatch.setattr("app.routers.bookings.httpx.get", fake_get)


def test_quote_uses_catalog_tariff(client, monkeypatch):
    tariff = {
        "hourly_rate": 100,
        "daily_rate": 1000,
        "weekly_rate": 5000,
        "deposit_amount": 2000,
    }
    monkeypatch.setattr(
        "app.routers.bookings.httpx.get",
        lambda *args, **kwargs: SimpleNamespace(
            status_code=200,
            json=lambda: tariff,
        ),
    )

    response = client.post(
        "/bookings/quote",
        json={
            "category_id": 1,
            "pickup_at": "2026-11-27T10:00:00+05:30",
            "drop_at": "2026-11-27T15:00:00+05:30",
        },
    )

    assert response.status_code == 200
    assert response.json()["deposit_amount"] == "2000"


def test_quote_rejects_rentals_under_four_hours(client):
    response = client.post(
        "/bookings/quote",
        json={
            "category_id": 1,
            "pickup_at": "2026-11-27T10:00:00+05:30",
            "drop_at": "2026-11-27T12:00:00+05:30",
        },
    )

    assert response.status_code == 400


def test_booking_endpoint_requires_bearer_token(client):
    app.dependency_overrides.pop(get_current_user, None)

    response = client.get("/bookings/me")

    assert response.status_code == 401


def test_admin_cannot_create_customer_booking(client, user_data):
    user_data.update(role="ADMIN")

    response = client.post(
        "/bookings",
        json={
            "vehicle_id": 10,
            "branch_id": 1,
            "category_id": 2,
            "pickup_at": "2027-01-01T10:00:00+00:00",
            "drop_at": "2027-01-01T15:00:00+00:00",
        },
    )

    assert response.status_code == 403


def test_missing_booking_returns_404(client):
    response = client.get("/bookings/999")

    assert response.status_code == 404


def test_booking_validation_returns_422(client):
    response = client.post("/bookings", json={})

    assert response.status_code == 422


def test_booking_database_error_returns_500(client, monkeypatch):
    _mock_booking_services(monkeypatch)

    def fail_create_booking(*args, **kwargs):
        raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(
        "app.routers.bookings.repositories.create_booking",
        fail_create_booking,
    )
    error_client = TestClient(app, raise_server_exceptions=False)

    response = error_client.post(
        "/bookings",
        json={
            "vehicle_id": 10,
            "branch_id": 1,
            "category_id": 2,
            "pickup_at": "2027-01-01T10:00:00+00:00",
            "drop_at": "2027-01-01T15:00:00+00:00",
        },
    )

    assert response.status_code == 500
