import httpx
from fastapi import HTTPException

from app.core.config import (
    BOOKING_SERVICE_URL,
    CATALOG_SERVICE_URL,
    FLEET_SERVICE_URL,
    OPERATIONS_SERVICE_URL,
)


class ApiRepository:
    def __init__(self):
        self.services = {
            "fleet-service": FLEET_SERVICE_URL,
            "booking-service": BOOKING_SERVICE_URL,
            "catalog-service": CATALOG_SERVICE_URL,
            "rental-operations-service": OPERATIONS_SERVICE_URL,
        }

    async def get_json(
        self,
        service: str,
        path: str,
        token: str,
        params: dict | None = None,
    ):
        base_url = self.services[service]
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.get(
                    f"{base_url}{path}",
                    params=params,
                    headers={"Authorization": f"Bearer {token}"},
                )
        except httpx.TimeoutException as exc:
            raise HTTPException(
                status_code=503, detail=f"{service} request timed out"
            ) from exc
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=503, detail=f"{service} is unavailable"
            ) from exc

        if response.status_code in {401, 403}:
            raise HTTPException(
                status_code=response.status_code,
                detail=f"{service} denied access to this data",
            )
        if response.status_code == 404:
            raise HTTPException(
                status_code=503,
                detail=f"The required data endpoint is unavailable on {service}",
            )
        if response.is_error:
            raise HTTPException(
                status_code=503,
                detail=f"{service} could not provide the requested data",
            )
        try:
            return response.json()
        except ValueError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"{service} returned an invalid response",
            ) from exc

    async def get_all(
        self,
        service: str,
        path: str,
        token: str,
        params: dict | None = None,
    ) -> list[dict]:
        page = 1
        results: list[dict] = []
        query = dict(params or {})
        while page <= 50:
            query.update({"page": page, "size": 100})
            response = await self.get_json(service, path, token, query)
            if not isinstance(response, list):
                raise HTTPException(
                    status_code=502,
                    detail=f"{service} returned an unexpected data shape",
                )
            results.extend(item for item in response if isinstance(item, dict))
            if len(response) < 100:
                return results
            page += 1
        raise HTTPException(
            status_code=502,
            detail=f"{service} returned more data than the supported query limit",
        )

