import asyncio

import pytest
from fastapi import HTTPException

from app.services.database_assistant import DatabaseAssistant
from app.vector_store.models import UserContext


class NoCallRepository:
    async def get_json(self, *args, **kwargs):
        raise AssertionError("This request should be rejected before calling an API")

    async def get_all(self, *args, **kwargs):
        raise AssertionError("This request should be rejected before calling an API")


class FleetRepository:
    def __init__(self, vehicles):
        self.vehicles = vehicles
        self.calls = []

    async def get_all(self, service, path, token, params=None):
        self.calls.append((service, path, params))
        return self.vehicles


class BookingRepository:
    def __init__(self, bookings):
        self.bookings = bookings
        self.calls = []

    async def get_json(self, service, path, token, params=None):
        self.calls.append((service, path, params))
        return self.bookings


class LocationFleetRepository:
    def __init__(self, branches, vehicles):
        self.branches = branches
        self.vehicles = vehicles
        self.calls = []

    async def get_all(self, service, path, token, params=None):
        self.calls.append((service, path, params))
        if path == "/branches":
            return self.branches
        if path == "/vehicles":
            return self.vehicles
        raise AssertionError(f"Unexpected Fleet Service path: {path}")


class TariffRepository:
    async def get_json(self, service, path, token, params=None):
        if path == "/vehicle-categories":
            return [
                {"id": 1, "name": "Compact"},
                {"id": 2, "name": "SUV"},
            ]
        if path == "/tariffs":
            return [
                {
                    "category_id": 1,
                    "hourly_rate": "120.00",
                    "daily_rate": "1800.00",
                    "weekly_rate": "8500.00",
                    "effective_from": "2026-11-26T10:09:26.761982+05:30",
                },
                {
                    "category_id": 2,
                    "hourly_rate": "250.00",
                    "daily_rate": "2500.00",
                    "weekly_rate": "14000.00",
                    "effective_from": "2026-11-26T10:09:26.761982+05:30",
                },
            ]
        raise AssertionError(f"Unexpected Catalog Service path: {path}")


class VehicleTariffRepository(TariffRepository):
    async def get_all(self, service, path, token, params=None):
        assert service == "fleet-service"
        assert path == "/vehicles"
        assert params == {"status": "AVAILABLE"}
        return [
            {
                "id": 8,
                "registration_no": "ABC-123",
                "category_id": 1,
                "make": "Toyota",
                "model": "Innova",
                "status": "AVAILABLE",
            },
            {
                "id": 9,
                "registration_no": "XYZ-789",
                "category_id": 2,
                "make": "Honda",
                "model": "City",
                "status": "BOOKED",
            },
        ]


def test_customer_cannot_query_another_customer_booking():
    assistant = DatabaseAssistant(NoCallRepository())
    customer = UserContext(id=3, email="customer@example.test", role="CUSTOMER")

    with pytest.raises(HTTPException) as error:
        asyncio.run(assistant.context("What is customer 42's booking?", customer, "token"))

    assert error.value.status_code == 403


def test_live_query_support_preserves_policy_vs_personal_booking_distinction():
    assert not DatabaseAssistant.supports("What is the cancellation policy?")
    assert DatabaseAssistant.supports("Can I cancel my booking?")
    assert DatabaseAssistant.supports(
        "Does my confirmed booking qualify under the cancellation policy?"
    )
    assert DatabaseAssistant.supports(
        "What is the cancellation policy for my booking?"
    )


def test_customer_with_no_bookings_gets_clear_answer():
    repository = BookingRepository([])
    assistant = DatabaseAssistant(repository)
    customer = UserContext(id=3, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        assistant.context("Show my bookings", customer, "token")
    )

    assert repository.calls == [("booking-service", "/bookings/me", None)]
    assert result["direct_answer"] == (
        "**No bookings found.** There are no bookings linked to "
        "your signed-in customer account."
    )


def test_customer_booking_answer_summarizes_returned_bookings():
    repository = BookingRepository(
        [
            {
                "id": 12,
                "status": "CONFIRMED",
                "pickup_at": "2026-12-24T10:00:00+05:30",
                "drop_at": "2026-12-25T10:00:00+05:30",
                "estimated_amount": "5000.00",
                "customer_id": 3,
            }
        ]
    )
    assistant = DatabaseAssistant(repository)
    customer = UserContext(id=3, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        assistant.context("Show my bookings", customer, "token")
    )

    assert result["direct_answer"] == (
        "**I found 1 booking for your signed-in customer account:**\n\n"
        "**Booking #12** - **Confirmed**\n"
        "- **Pickup:** 24 Dec 2026, 10:00 AM (UTC+05:30)\n"
        "- **Drop-off:** 25 Dec 2026, 10:00 AM (UTC+05:30)\n"
        "- **Estimated amount:** 5,000.00"
    )
    assert "customer_id" not in result["direct_answer"]
    assert "customer_id" not in result["data"]["your_bookings"][0]


@pytest.mark.parametrize(
    ("role", "branch_id", "expected_title"),
    [
        ("BRANCH_STAFF", 4, "**Bookings for your assigned branch**"),
        ("ADMIN", None, "**Booking summary**"),
    ],
)
def test_staff_and_admin_booking_answers_are_formatted(
    role, branch_id, expected_title
):
    repository = BookingRepository(
        [{"status": "CONFIRMED"}, {"status": "CANCELLED"}]
    )
    assistant = DatabaseAssistant(repository)
    user = UserContext(
        id=3, email="user@example.test", role=role, branch_id=branch_id
    )

    result = asyncio.run(assistant.context("Show bookings", user, "token"))

    assert result["direct_answer"] == (
        f"{expected_title}\n\n"
        "- **Total bookings:** 2\n"
        "- **By status:** Cancelled: 1; Confirmed: 1"
    )


def test_customer_cannot_query_branch_booking_data():
    assistant = DatabaseAssistant(NoCallRepository())
    customer = UserContext(id=3, email="customer@example.test", role="CUSTOMER")

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            assistant.context("Show bookings for the Mumbai branch", customer, "token")
        )

    assert error.value.status_code == 403


def test_non_admin_cannot_query_revenue():
    assistant = DatabaseAssistant(NoCallRepository())
    staff = UserContext(
        id=3, email="staff@example.test", role="BRANCH_STAFF", branch_id=4
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(assistant.context("What was the revenue?", staff, "token"))

    assert error.value.status_code == 403


def test_branch_staff_available_vehicles_are_filtered_and_formatted():
    repository = FleetRepository(
        [
            {
                "id": 8,
                "registration_no": "ABC-123",
                "make": "Toyota",
                "model": "Innova",
                "status": "AVAILABLE",
            },
            {
                "id": 9,
                "registration_no": "XYZ-789",
                "make": "Honda",
                "model": "City",
                "status": "BOOKED",
            },
        ]
    )
    assistant = DatabaseAssistant(repository)
    staff = UserContext(
        id=3, email="staff@example.test", role="BRANCH_STAFF", branch_id=4
    )

    result = asyncio.run(
        assistant.context(
            "Which vehicles are available at my branch?", staff, "token"
        )
    )

    assert repository.calls == [
        ("fleet-service", "/vehicles", {"branch_id": 4, "status": "AVAILABLE"})
    ]
    assert result["direct_answer"] == (
        "Vehicles currently marked AVAILABLE in your assigned branch: "
        "Toyota Innova (registration ABC-123)"
    )
    assert result["data"]["vehicles"] == [
        {
            "id": 8,
            "registration_no": "ABC-123",
            "make": "Toyota",
            "model": "Innova",
            "status": "AVAILABLE",
        }
    ]


def test_branch_vehicle_count_has_direct_answer():
    repository = FleetRepository(
        [
            {"id": 8, "status": "AVAILABLE"},
            {"id": 9, "status": "BOOKED"},
        ]
    )
    assistant = DatabaseAssistant(repository)
    staff = UserContext(
        id=3, email="staff@example.test", role="BRANCH_STAFF", branch_id=4
    )

    result = asyncio.run(
        assistant.context("How many vehicles are at my branch?", staff, "token")
    )

    assert result["direct_answer"] == (
        "The Fleet Service returned 2 vehicles for your assigned branch. "
        "Status counts: AVAILABLE: 1, BOOKED: 1."
    )


def test_available_vehicle_count_is_filtered_to_requested_city():
    repository = LocationFleetRepository(
        [
            {"id": 1, "name": "Mumbai Central Branch", "city": "Mumbai"},
            {"id": 2, "name": "Delhi Airport Hub", "city": "Delhi"},
        ],
        [
            {"id": 8, "branch_id": 1, "status": "AVAILABLE"},
            {"id": 9, "branch_id": 1, "status": "BOOKED"},
            {"id": 10, "branch_id": 2, "status": "AVAILABLE"},
        ],
    )
    assistant = DatabaseAssistant(repository)
    customer = UserContext(id=3, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        assistant.context(
            "How many vehicles are available in Mumbai?", customer, "token"
        )
    )

    assert result["direct_answer"] == (
        "1 vehicle is currently marked AVAILABLE in Mumbai."
    )
    assert result["data"]["vehicle_count_in_api_result"] == 1


def test_branch_staff_cannot_query_available_vehicles_in_another_city():
    repository = LocationFleetRepository(
        [{"id": 1, "name": "Mumbai Central Branch", "city": "Mumbai"}],
        [],
    )
    assistant = DatabaseAssistant(repository)
    staff = UserContext(
        id=3, email="staff@example.test", role="BRANCH_STAFF", branch_id=4
    )

    with pytest.raises(HTTPException) as error:
        asyncio.run(
            assistant.context(
                "How many vehicles are available in Mumbai?", staff, "token"
            )
        )

    assert error.value.status_code == 403


def test_cheapest_vehicle_query_compares_current_category_daily_rates():
    assistant = DatabaseAssistant(TariffRepository())
    customer = UserContext(id=3, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        assistant.context("Which vehicle is cheapest?", customer, "token")
    )

    assert result["direct_answer"] == (
        "The lowest current daily tariff is for Compact: 1,800.00 per day. "
        "This is a category rate; the final rental price depends on the selected "
        "vehicle and rental details."
    )


def test_available_vehicles_and_tariffs_are_combined_as_readable_sections():
    assistant = DatabaseAssistant(VehicleTariffRepository())
    customer = UserContext(id=3, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        assistant.context(
            "What all vehicles are available and their tariff?", customer, "token"
        )
    )

    assert result["source"] == (
        "fleet-service:/vehicles + catalog-service:/tariffs"
    )
    assert "### Available vehicles" in result["direct_answer"]
    assert "Toyota Innova (registration ABC-123)" in result["direct_answer"]
    assert "daily rate: 1,800.00" in result["direct_answer"]
    assert "### Current tariffs by category" in result["direct_answer"]
    assert "- **Compact** — Hourly rate:" in result["direct_answer"]
    assert ";" not in result["direct_answer"]
    assert len(result["data"]["available_vehicles"]) == 1

