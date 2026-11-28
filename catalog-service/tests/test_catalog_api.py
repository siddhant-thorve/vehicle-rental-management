from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.main import app


def test_create_category_and_tariff(client):
    category = client.post(
        "/vehicle-categories",
        json={
            "name": "Compact",
            "description": "Small city vehicle",
            "seating_capacity": 4,
        },
    )

    assert category.status_code == 201
    category_id = category.json()["id"]

    tariff = client.post(
        "/tariffs",
        json={
            "category_id": category_id,
            "hourly_rate": 100,
            "daily_rate": 1000,
            "weekly_rate": 5000,
            "free_km_per_day": 100,
            "extra_km_rate": 10,
            "extra_hour_rate": 50,
            "deposit_amount": 2000,
        },
    )

    assert tariff.status_code == 201
    assert (
        client.get(f"/tariffs/category/{category_id}").json()["daily_rate"]
        == "1000.00"
    )


def test_tariff_requires_existing_category(client):
    response = client.post(
        "/tariffs",
        json={
            "category_id": 999,
            "hourly_rate": 100,
            "daily_rate": 1000,
            "weekly_rate": 5000,
            "free_km_per_day": 100,
            "extra_km_rate": 10,
            "extra_hour_rate": 50,
            "deposit_amount": 2000,
        },
    )

    assert response.status_code == 404


def test_customer_cannot_create_category(client, user_data):
    user_data.update(role="CUSTOMER")

    response = client.post(
        "/vehicle-categories",
        json={"name": "Economy", "seating_capacity": 4},
    )

    assert response.status_code == 403


def test_category_not_found_returns_404(client):
    response = client.get("/vehicle-categories/999")

    assert response.status_code == 404


def test_category_validation_returns_422(client):
    response = client.post("/vehicle-categories", json={})

    assert response.status_code == 422


def test_category_database_error_returns_500(client, monkeypatch):
    def fail_create_category(*args, **kwargs):
        raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(
        "app.routers.catalog.repositories.create_category",
        fail_create_category,
    )
    error_client = TestClient(app, raise_server_exceptions=False)

    response = error_client.post(
        "/vehicle-categories",
        json={"name": "Economy", "seating_capacity": 4},
    )

    assert response.status_code == 500
