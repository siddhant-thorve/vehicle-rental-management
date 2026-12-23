import asyncio

from app.services.database_assistant import DatabaseAssistant
from app.vector_store.models import UserContext


class CatalogRepository:
    async def get_json(self, service, path, token, params=None):
        assert service == "catalog-service"
        if path == "/vehicle-categories":
            return [{"id": 7, "name": "SUV", "description": "Sport utility vehicle"}]
        if path == "/tariffs/category/7":
            return {
                "id": 11,
                "category_id": 7,
                "hourly_rate": "300",
                "daily_rate": "2500",
                "weekly_rate": "15000",
                "free_km_per_day": "200",
                "extra_km_rate": "12",
                "extra_hour_rate": "200",
                "deposit_amount": "5000",
                "effective_from": "2026-01-01T00:00:00Z",
                "internal_field": "must not be forwarded",
            }
        raise AssertionError(f"Unexpected endpoint {path}")


def test_tariff_question_reads_current_catalog_response():
    assistant = DatabaseAssistant(CatalogRepository())
    customer = UserContext(id=12, email="customer@example.test", role="CUSTOMER")

    result = asyncio.run(
        assistant.context("What is the current daily rate for an SUV?", customer, "token")
    )

    assert result["source"] == "catalog-service:/tariffs/category/7"
    assert result["data"]["current_tariff"]["daily_rate"] == "2500"
    assert "internal_field" not in result["data"]["current_tariff"]
    assert "Daily rate: 2,500.00" in result["direct_answer"]
    assert "### Current tariff — SUV" in result["direct_answer"]
    assert "Effective from: 01 Jan 2026" in result["direct_answer"]

