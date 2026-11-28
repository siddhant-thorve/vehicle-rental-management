from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from app.schemas.api import ReturnRequest
from app.services.operations import calculate_invoice


from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.main import app


def test_health_endpoint(client):
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["service"] == "rental-operations-service"


def test_invoice_calculation_uses_rental_and_tariff_data():
    booking = SimpleNamespace(
        estimated_amount=Decimal("100.00"),
        deposit_amount=Decimal("50.00"),
        drop_at=datetime(2026, 1, 2, 10, tzinfo=timezone.utc),
    )
    rental = SimpleNamespace(
        id=1,
        actual_pickup_at=datetime(2026, 1, 1, 10, tzinfo=timezone.utc),
        odometer_out=Decimal("100.00"),
    )
    request = ReturnRequest(
        odometer_in=Decimal("150.00"),
        fuel_in=Decimal("80"),
        fuel_charge=Decimal("10.00"),
        damage_charge=Decimal("0.00"),
    )
    tariff = {
        "free_km_per_day": 200,
        "extra_km_rate": 10,
        "extra_hour_rate": 50,
    }

    invoice = calculate_invoice(
        booking,
        rental,
        request,
        tariff,
        datetime(2026, 1, 2, 10, tzinfo=timezone.utc),
    )

    assert invoice.total_amount == Decimal("129.80")
    assert invoice.deposit_adjusted == Decimal("50.00")
    assert invoice.payable_amount == Decimal("79.80")


def test_customer_cannot_record_vehicle_pickup(client, user_data):
    user_data["role"] = "CUSTOMER"

    response = client.post(
        "/rentals/22/pickup",
        json={"odometer_out": 100, "fuel_out": 80},
    )

    assert response.status_code == 403


def test_missing_invoice_returns_404(client):
    response = client.get("/invoices/999")

    assert response.status_code == 404


def test_pickup_validation_returns_422(client):
    response = client.post("/rentals/22/pickup", json={})

    assert response.status_code == 422


def test_pickup_database_error_returns_500(client, monkeypatch):
    monkeypatch.setattr("app.routers.operations.fetch_booking", lambda _: _booking())

    def fail_record_pickup(*args, **kwargs):
        raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr(
        "app.routers.operations.record_pickup",
        fail_record_pickup,
    )
    error_client = TestClient(app, raise_server_exceptions=False)

    response = error_client.post(
        "/rentals/22/pickup",
        json={"odometer_out": 100, "fuel_out": 80},
    )

    assert response.status_code == 500
