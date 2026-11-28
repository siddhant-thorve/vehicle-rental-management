from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from app.core.security import get_current_user
from app.main import app


def test_register_masks_license_and_login_works(client):
    registration = client.post(
        "/auth/register",
        json={
            "email": "customer@example.com",
            "password": "simple-password",
            "full_name": "Test Customer",
            "phone": "1234567890",
            "licence_no": "AB123456789",
        },
    )

    assert registration.status_code == 201
    assert registration.json()["licence_no"] == "AB****6789"

    login = client.post(
        "/auth/login",
        json={"email": "customer@example.com", "password": "simple-password"},
    )
    assert login.status_code == 200
    assert login.json()["access_token"]


def test_login_rejects_wrong_password(client):
    client.post(
        "/auth/register",
        json={
            "email": "customer@example.com",
            "password": "simple-password",
            "full_name": "Test Customer",
            "phone": "1234567890",
        },
    )

    response = client.post(
        "/auth/login",
        json={"email": "customer@example.com", "password": "incorrect"},
    )

    assert response.status_code == 401


def test_protected_profile_requires_bearer_token(client):
    app.dependency_overrides.pop(get_current_user, None)

    response = client.get("/customers/1")

    assert response.status_code == 401


def test_customer_cannot_create_branch_staff(client, user_data):
    user_data["role"] = "CUSTOMER"

    response = client.post(
        "/auth/staff",
        json={
            "email": "staff@example.com",
            "password": "valid-password",
            "full_name": "Branch Staff",
            "phone": "1234567890",
            "branch_id": 1,
        },
    )

    assert response.status_code == 403


def test_customer_profile_not_found_returns_404(client):
    response = client.get("/customers/999")

    assert response.status_code == 404


def test_registration_validation_returns_422(client):
    response = client.post("/auth/register", json={})

    assert response.status_code == 422


def test_registration_database_error_returns_500(client, monkeypatch):
    def fail_create_user(*args, **kwargs):
        raise SQLAlchemyError("database unavailable")

    monkeypatch.setattr("app.routers.auth.create_user", fail_create_user)
    error_client = TestClient(app, raise_server_exceptions=False)

    response = error_client.post(
        "/auth/register",
        json={
            "email": "customer@example.com",
            "password": "valid-password",
            "full_name": "Test Customer",
            "phone": "1234567890",
        },
    )

    assert response.status_code == 500
