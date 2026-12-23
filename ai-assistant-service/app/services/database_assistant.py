from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re
from typing import Optional

from fastapi import HTTPException

from app.repositories.api_repository import ApiRepository
from app.vector_store.models import UserContext


class DatabaseAssistant:
    def __init__(self, repository: ApiRepository):
        self.repository = repository

    @staticmethod
    def supports(question: str) -> bool:
        text = question.lower()
        document_only_terms = (
            "policy",
            "policies",
            "how do i",
            "how can i",
            "terms",
            "rules",
            "document",
            "manual",
            "cancellation",
            "cancel a booking",
            "how to set",
            "set tariff",
            "create tariff",
            "manage tariff",
            "configure tariff",
        )
        account_specific_query = (
            any(
                phrase in text
                for phrase in (
                    "my booking",
                    "my bookings",
                    "booking #",
                    "booking number",
                    "booking status",
                    "my rental",
                )
            )
            or re.search(
                r"\b(?:my|mine|own)\b.{0,50}\b(?:bookings?|rentals?)\b",
                text,
            )
            is not None
            or re.search(
                r"\b(?:bookings?|rentals?)\b.{0,50}\b(?:my|mine|own)\b",
                text,
            )
            is not None
        )
        if (
            any(term in text for term in document_only_terms)
            and not account_specific_query
        ):
            return False
        return any(
            term in text
            for term in (
                "how many",
                "count",
                "currently",
                "current status",
                "available",
                "availability",
                "booking",
                "bookings",
                "rental statistics",
                "branch statistics",
                "branch stats",
                "fleet statistics",
                "revenue",
                "utilisation",
                "utilization",
                "invoice",
                "show vehicles",
                "list vehicles",
                "which vehicles",
                "vehicle status",
                "fleet status",
                "tariff",
                "tariffs",
                "pricing",
                "price",
                "hourly rate",
                "daily rate",
                "weekly rate",
                "cheapest",
                "lowest price",
                "lowest priced",
                "rental rate",
                "how much",
                "cost of",
            )
        )

    async def context(
        self, question: str, user: UserContext, token: str
    ) -> Optional[dict]:
        text = question.lower()
        branch_statistics = "branch" in text and any(
            word in text for word in ("statistics", "stats", "fleet")
        )

        tariff_question = any(
            term in text
            for term in (
                "tariff",
                "tariffs",
                "pricing",
                "price",
                "hourly rate",
                "daily rate",
                "weekly rate",
                "cheapest",
                "lowest price",
                "lowest priced",
                "rental rate",
                "how much",
                "cost of",
            )
        )
        if tariff_question:
            tariff_context = await self._tariff_context(question, token)
            if self._asks_for_available_vehicles(text):
                vehicle_context = await self._vehicle_context(
                    question, user, token
                )
                return self._combine_vehicle_tariffs(
                    vehicle_context, tariff_context
                )
            return tariff_context

        if any(
            word in text for word in ("revenue", "invoice", "utilisation", "utilization")
        ):
            if user.role != "ADMIN":
                raise HTTPException(
                    status_code=403,
                    detail="This live report is available to admins only",
                )
            params = self._report_dates(text)
            if "revenue" in text or "invoice" in text:
                data = await self.repository.get_json(
                    "rental-operations-service",
                    "/reports/revenue",
                    token,
                    params,
                )
                safe_data = {
                    key: data[key]
                    for key in (
                        "from_date",
                        "to_date",
                        "invoice_count",
                        "total_revenue",
                        "total_deposit_adjusted",
                        "total_payable_amount",
                    )
                    if key in data
                }
                return {
                    "source": "rental-operations-service:/reports/revenue",
                    "data": safe_data,
                }
            return await self._utilisation_report(token, params, text)

        if branch_statistics and user.role == "ADMIN":
            return await self._utilisation_report(
                token, self._report_dates(text), text
            )

        if "rental statistics" in text and user.role == "ADMIN":
            return await self._utilisation_report(
                token, self._report_dates(text), text
            )

        if "booking" in text or "rental" in text:
            if user.role == "CUSTOMER":
                if any(
                    period in text
                    for period in ("this month", "last month", "this week")
                ):
                    raise HTTPException(
                        status_code=422,
                        detail=(
                            "The verified customer bookings API does not provide "
                            "a booking-created date filter."
                        ),
                    )
                if "rental statistics" in text or branch_statistics:
                    raise HTTPException(
                        status_code=403,
                        detail="Customers cannot access branch rental statistics",
                    )
                if "branch" in text and "my" not in text:
                    raise HTTPException(
                        status_code=403,
                        detail="Customers may query only their own booking data",
                    )
                if "customer" in text and "my" not in text:
                    raise HTTPException(
                        status_code=403,
                        detail="Customers may access only their own booking data",
                    )
                data = await self.repository.get_json(
                    "booking-service", "/bookings/me", token
                )
                if not isinstance(data, list):
                    raise HTTPException(
                        status_code=502,
                        detail="Booking service returned an unexpected data shape",
                    )
                safe_bookings = [
                    {
                        key: booking[key]
                        for key in (
                            "id",
                            "status",
                            "pickup_at",
                            "drop_at",
                            "estimated_amount",
                        )
                        if key in booking
                    }
                    for booking in data
                    if isinstance(booking, dict)
                ]
                if not safe_bookings:
                    direct_answer = (
                        "**No bookings found.** There are no bookings linked to "
                        "your signed-in customer account."
                    )
                else:
                    booking_lines = []
                    for booking in safe_bookings:
                        status = booking.get("status")
                        heading = f"**Booking #{booking.get('id', 'unknown')}**"
                        if status is not None:
                            heading += (
                                " - **"
                                + str(status).replace("_", " ").title()
                                + "**"
                            )
                        details = [heading]
                        for key, label, formatter in (
                            ("pickup_at", "Pickup", self._format_booking_datetime),
                            ("drop_at", "Drop-off", self._format_booking_datetime),
                            ("estimated_amount", "Estimated amount", self._format_booking_amount),
                        ):
                            value = booking.get(key)
                            if value is not None:
                                details.append(f"- **{label}:** {formatter(value)}")
                        booking_lines.append("\n".join(details))

                    booking_label = (
                        "booking" if len(safe_bookings) == 1 else "bookings"
                    )
                    direct_answer = (
                        f"**I found {len(safe_bookings)} {booking_label} for your "
                        "signed-in customer account:**\n\n"
                        + "\n\n".join(booking_lines)
                    )
                return {
                    "source": "booking-service:/bookings/me",
                    "data": {"your_bookings": safe_bookings},
                    "direct_answer": direct_answer,
                }

            if any(
                period in text for period in ("this month", "last month", "this week")
            ):
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "The verified branch bookings API supports a single date, "
                        "not a date range."
                    ),
                )
            if user.role == "ADMIN" and "branch" in text:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "The verified bookings API cannot filter admin results by "
                        "branch. Use the branch utilization report instead."
                    ),
                )
            if user.role == "BRANCH_STAFF" and "branch" in text:
                await self._verify_staff_branch(user, token, text)
            params = self._single_date(text)
            data = await self.repository.get_json(
                "booking-service",
                "/bookings/branch",
                token,
                params,
            )
            if not isinstance(data, list):
                raise HTTPException(
                    status_code=502,
                    detail="Booking service returned an unexpected data shape",
                )
            statuses = self._status_counts(data)
            if not data:
                direct_answer = (
                    "**No bookings found.** No bookings matched the requested query."
                )
            else:
                summary_title = (
                    "Bookings for your assigned branch"
                    if user.role == "BRANCH_STAFF"
                    else "Booking summary"
                )
                status_summary = "; ".join(
                    f"{status.replace('_', ' ').title()}: {count}"
                    for status, count in sorted(statuses.items())
                )
                direct_answer = (
                    f"**{summary_title}**\n\n"
                    f"- **Total bookings:** {len(data)}\n"
                    f"- **By status:** {status_summary}"
                )
            return {
                "source": "booking-service:/bookings/branch",
                "direct_answer": direct_answer,
                "data": {
                    "booking_count": len(data),
                    "status_counts": statuses,
                    "authorized_branch_id": user.branch_id
                    if user.role == "BRANCH_STAFF"
                    else None,
                },
            }

        if branch_statistics:
            if user.role == "BRANCH_STAFF":
                await self._verify_staff_branch(user, token, text)
                branch = await self.repository.get_json(
                    "fleet-service", f"/branches/{user.branch_id}", token
                )
                vehicles = await self.repository.get_all(
                    "fleet-service",
                    "/vehicles",
                    token,
                    {"branch_id": user.branch_id},
                )
                return {
                    "source": "fleet-service:/vehicles",
                    "data": {
                        "branch_id": user.branch_id,
                        "branch_name": branch.get("name"),
                        "city": branch.get("city"),
                        "vehicle_count": len(vehicles),
                        "status_counts": self._status_counts(vehicles),
                    },
                }

            branches = await self.repository.get_all(
                "fleet-service", "/branches", token
            )
            vehicles = await self.repository.get_all(
                "fleet-service", "/vehicles", token
            )
            branch_rows = []
            for branch in branches:
                branch_id = branch.get("id")
                branch_vehicles = [
                    vehicle
                    for vehicle in vehicles
                    if vehicle.get("branch_id") == branch_id
                ]
                branch_rows.append(
                    {
                        "branch_id": branch_id,
                        "branch_name": branch.get("name"),
                        "city": branch.get("city"),
                        "vehicle_count": len(branch_vehicles),
                        "status_counts": self._status_counts(branch_vehicles),
                    }
                )
            return {
                "source": "fleet-service:/branches + /vehicles",
                "data": {"branch_vehicle_statistics": branch_rows},
            }

        if any(word in text for word in ("vehicle", "fleet", "branch", "available")):
            return await self._vehicle_context(question, user, token)
        return None

    @staticmethod
    def _asks_for_available_vehicles(question: str) -> bool:
        names_vehicles = any(
            word in question for word in ("vehicle", "car", "fleet")
        )
        asks_availability = any(
            word in question for word in ("available", "availability")
        )
        return names_vehicles and asks_availability

    async def _vehicle_context(
        self, question: str, user: UserContext, token: str
    ) -> dict:
        text = question.lower()
        params = (
            {"branch_id": user.branch_id}
            if user.role == "BRANCH_STAFF"
            else {}
        )
        availability_query = "available" in text or "availability" in text
        explicit_location = self._has_explicit_location(text)
        matching_branches = []
        if explicit_location:
            branches = await self.repository.get_all(
                "fleet-service", "/branches", token
            )
            matching_branches = [
                branch
                for branch in branches
                if any(
                    self._contains_phrase(text, branch.get(field))
                    for field in ("city", "name")
                )
            ]
            if not matching_branches:
                return {
                    "source": "fleet-service:/branches",
                    "direct_answer": (
                        "I couldn't find a Fleet Service branch matching "
                        "that location."
                    ),
                    "data": {"vehicles": []},
                }
            if user.role == "BRANCH_STAFF" and not any(
                branch.get("id") == user.branch_id for branch in matching_branches
            ):
                raise HTTPException(
                    status_code=403,
                    detail=(
                        "Branch staff may view vehicles for their assigned "
                        "branch only"
                    ),
                )
        if availability_query:
            params["status"] = "AVAILABLE"
        vehicles = await self.repository.get_all(
            "fleet-service", "/vehicles", token, params
        )
        if matching_branches:
            branch_ids = {branch.get("id") for branch in matching_branches}
            vehicles = [
                vehicle
                for vehicle in vehicles
                if vehicle.get("branch_id") in branch_ids
            ]
        if availability_query:
            vehicles = [
                vehicle
                for vehicle in vehicles
                if str(vehicle.get("status", "")).upper() == "AVAILABLE"
            ]

        vehicle_fields = (
            "id",
            "registration_no",
            "category_id",
            "make",
            "model",
            "status",
        )
        vehicle_details = [
            {key: vehicle[key] for key in vehicle_fields if key in vehicle}
            for vehicle in vehicles
        ]
        location = (
            "your assigned branch"
            if user.role == "BRANCH_STAFF"
            else "the fleet"
        )
        if matching_branches:
            cities = sorted(
                {
                    str(branch["city"])
                    for branch in matching_branches
                    if branch.get("city")
                }
            )
            if cities:
                location = ", ".join(cities)
        if availability_query:
            labels = [self._vehicle_label(vehicle) for vehicle in vehicle_details]
            count_question = any(
                phrase in text for phrase in ("how many", "count", "number of")
            )
            if count_question:
                count_label = "vehicle" if len(vehicles) == 1 else "vehicles"
                verb = "is" if len(vehicles) == 1 else "are"
                direct_answer = (
                    f"{len(vehicles)} {count_label} {verb} currently marked "
                    f"AVAILABLE in {location}."
                )
            else:
                direct_answer = (
                    f"Vehicles currently marked AVAILABLE in {location}: "
                    + ", ".join(labels)
                    if labels
                    else f"No vehicles are currently marked AVAILABLE in {location}."
                )
        else:
            status_counts = self._status_counts(vehicles)
            status_summary = ", ".join(
                f"{status}: {count}" for status, count in sorted(status_counts.items())
            )
            direct_answer = (
                f"The Fleet Service returned {len(vehicles)} vehicles for "
                f"{location}."
            )
            if status_summary:
                direct_answer += f" Status counts: {status_summary}."
        return {
            "source": "fleet-service:/vehicles",
            "direct_answer": direct_answer,
            "data": {
                "vehicle_count_in_api_result": len(vehicles),
                "status_counts": self._status_counts(vehicles),
                "vehicles": vehicle_details,
                "authorized_branch_id": user.branch_id
                if user.role == "BRANCH_STAFF"
                else None,
                "note": "Counts cover the returned vehicle API records only.",
            },
        }

    @staticmethod
    def _vehicle_label(vehicle: dict) -> str:
        name = " ".join(
            str(vehicle[field]).strip()
            for field in ("make", "model")
            if vehicle.get(field)
        )
        registration = vehicle.get("registration_no")
        identifier = (
            f"registration {registration}"
            if registration
            else f"ID {vehicle.get('id', 'unknown')}"
        )
        return f"{name} ({identifier})" if name else f"Vehicle ({identifier})"

    async def _tariff_context(self, question: str, token: str) -> dict:
        categories = await self.repository.get_json(
            "catalog-service", "/vehicle-categories", token
        )
        if not isinstance(categories, list):
            raise HTTPException(
                status_code=502,
                detail="Catalog service returned an unexpected category response",
            )

        text = question.lower()
        category_id_match = re.search(
            r"\bcategory(?:\s+id)?\s*#?\s*(\d+)\b", text
        )
        category = None
        if category_id_match:
            category_id = int(category_id_match.group(1))
            category = next(
                (
                    item
                    for item in categories
                    if isinstance(item, dict) and item.get("id") == category_id
                ),
                {"id": category_id, "name": f"Category {category_id}"},
            )
        else:
            category = next(
                (
                    item
                    for item in categories
                    if isinstance(item, dict)
                    and item.get("name")
                    and str(item["name"]).lower() in text
                ),
                None,
            )

        tariff_fields = (
            "id",
            "category_id",
            "hourly_rate",
            "daily_rate",
            "weekly_rate",
            "free_km_per_day",
            "extra_km_rate",
            "extra_hour_rate",
            "deposit_amount",
            "effective_from",
        )
        if category is not None:
            category_id = int(category["id"])
            tariff = await self.repository.get_json(
                "catalog-service",
                f"/tariffs/category/{category_id}",
                token,
            )
            if not isinstance(tariff, dict):
                raise HTTPException(
                    status_code=502,
                    detail="Catalog service returned an unexpected tariff response",
                )
            category_name = str(category.get("name") or f"category {category_id}")
            return {
                "source": f"catalog-service:/tariffs/category/{category_id}",
                "data": {
                    "category": {
                        "id": category_id,
                        "name": category.get("name"),
                    },
                    "current_tariff": {
                        key: tariff[key] for key in tariff_fields if key in tariff
                    },
                },
                "direct_answer": (
                    f"### Current tariff — {category_name}\n\n"
                    + self._format_tariff_item(category_name, tariff)
                ),
            }

        tariffs = await self.repository.get_json(
            "catalog-service", "/tariffs", token
        )
        if not isinstance(tariffs, list):
            raise HTTPException(
                status_code=502,
                detail="Catalog service returned an unexpected tariff list",
            )
        names = {
            item.get("id"): item.get("name")
            for item in categories
            if isinstance(item, dict)
        }
        current_tariffs = [
            {
                "category_name": names.get(item.get("category_id")),
                **{key: item[key] for key in tariff_fields if key in item},
            }
            for item in tariffs[:100]
            if isinstance(item, dict)
        ]
        cheapest_query = any(
            phrase in text for phrase in ("cheapest", "lowest price", "lowest priced")
        )
        direct_answer = (
            self._cheapest_tariff_answer(current_tariffs, text)
            if cheapest_query
            else (
                "### Current tariffs by category\n\n"
                + "\n".join(
                    self._format_tariff_item(
                        str(
                            item.get("category_name")
                            or f"Category {item.get('category_id', 'unknown')}"
                        ),
                        item,
                    )
                    for item in current_tariffs
                )
                if current_tariffs
                else "The Catalog Service returned no current tariff records."
            )
        )
        return {
            "source": "catalog-service:/tariffs",
            "data": {
                "current_tariffs": current_tariffs,
                "note": "These rates are read from the current Catalog service response.",
            },
            "direct_answer": direct_answer,
        }

    def _combine_vehicle_tariffs(
        self, vehicle_context: dict, tariff_context: dict
    ) -> dict:
        vehicle_data = vehicle_context.get("data", {})
        tariff_data = tariff_context.get("data", {})
        vehicles = vehicle_data.get("vehicles", [])
        tariffs = tariff_data.get("current_tariffs", [])
        if not tariffs and isinstance(tariff_data.get("current_tariff"), dict):
            category = tariff_data.get("category", {})
            tariffs = [
                {
                    "category_id": category.get("id"),
                    "category_name": category.get("name"),
                    **tariff_data["current_tariff"],
                }
            ]

        tariffs_by_category = {
            str(item.get("category_id")): item
            for item in tariffs
            if isinstance(item, dict)
        }
        lines = ["### Available vehicles", ""]
        if vehicles:
            for vehicle in vehicles:
                category_id = vehicle.get("category_id")
                tariff = tariffs_by_category.get(str(category_id), {})
                category_name = tariff.get("category_name")
                if category_name:
                    detail = str(category_name)
                    if tariff.get("daily_rate") is not None:
                        detail += (
                            " — daily rate: "
                            + self._format_tariff_value(tariff["daily_rate"])
                        )
                else:
                    detail = f"Category {category_id}"
                lines.append(
                    f"- **{self._vehicle_label(vehicle)}** — {detail}"
                )
        else:
            lines.append(
                "- "
                + vehicle_context.get(
                    "direct_answer", "No available vehicles were returned."
                )
            )

        lines.extend(["", "### Current tariffs by category", ""])
        if tariffs:
            for item in tariffs:
                category_name = str(
                    item.get("category_name")
                    or f"Category {item.get('category_id', 'unknown')}"
                )
                lines.append(self._format_tariff_item(category_name, item))
        else:
            lines.append("- No current tariff records were returned.")

        return {
            "source": (
                f"{vehicle_context['source']} + {tariff_context['source']}"
            ),
            "data": {
                "available_vehicles": vehicles,
                "current_tariffs": tariffs,
                "authorized_branch_id": vehicle_data.get("authorized_branch_id"),
            },
            "direct_answer": "\n".join(lines),
        }

    @staticmethod
    def _format_tariff_value(value: object) -> str:
        try:
            return f"{Decimal(str(value)):,.2f}"
        except (InvalidOperation, ValueError):
            return str(value)

    @staticmethod
    def _format_effective_date(value: object) -> str:
        value_text = str(value)
        try:
            effective_date = datetime.fromisoformat(
                value_text.replace("Z", "+00:00")
            )
        except ValueError:
            return value_text
        return effective_date.strftime("%d %b %Y")

    @classmethod
    def _format_tariff_item(cls, category_name: str, tariff: dict) -> str:
        amount_fields = (
            ("hourly_rate", "Hourly rate"),
            ("daily_rate", "Daily rate"),
            ("weekly_rate", "Weekly rate"),
            ("deposit_amount", "Deposit"),
        )
        amounts = [
            f"{label}: {cls._format_tariff_value(tariff[key])}"
            for key, label in amount_fields
            if tariff.get(key) is not None
        ]
        if not amounts:
            return f"- **{category_name}** — No rate details were returned."

        lines = [f"- **{category_name}** — " + " | ".join(amounts)]
        included_fields = (
            ("free_km_per_day", "Free km/day"),
            ("extra_km_rate", "Extra km rate"),
            ("extra_hour_rate", "Extra hour rate"),
        )
        included = [
            f"{label}: {cls._format_tariff_value(tariff[key])}"
            for key, label in included_fields
            if tariff.get(key) is not None
        ]
        if included:
            lines.append("  - " + " | ".join(included))
        if tariff.get("effective_from") is not None:
            lines.append(
                "  - Effective from: "
                + cls._format_effective_date(tariff["effective_from"])
            )
        return "\n".join(lines)

    @staticmethod
    def _cheapest_tariff_answer(tariffs: list[dict], question: str) -> str:
        rate_key = (
            "hourly_rate"
            if any(word in question for word in ("hourly", "per hour"))
            else "weekly_rate"
            if any(word in question for word in ("weekly", "per week"))
            else "daily_rate"
        )
        available_rates = [
            (Decimal(str(item[rate_key])), item)
            for item in tariffs
            if item.get(rate_key) is not None
        ]
        if not available_rates:
            fallback_rate = next(
                (
                    key
                    for key in ("daily_rate", "hourly_rate", "weekly_rate")
                    if any(item.get(key) is not None for item in tariffs)
                ),
                None,
            )
            if fallback_rate is None:
                return "The Catalog Service returned no current rates to compare."
            rate_key = fallback_rate
            available_rates = [
                (Decimal(str(item[rate_key])), item)
                for item in tariffs
                if item.get(rate_key) is not None
            ]
        rate, tariff = min(available_rates, key=lambda item: item[0])
        category = tariff.get("category_name") or (
            f"category {tariff.get('category_id', 'unknown')}"
        )
        interval = {
            "hourly_rate": ("hourly", "hour"),
            "daily_rate": ("daily", "day"),
            "weekly_rate": ("weekly", "week"),
        }[rate_key]
        return (
            f"The lowest current {interval[0]} tariff is for {category}: "
            f"{rate:,.2f} per {interval[1]}. This is a category rate; the final "
            "rental price depends on the selected vehicle and rental details."
        )

    @staticmethod
    def _has_explicit_location(question: str) -> bool:
        return bool(
            re.search(
                r"\b(?:in|near|at)\s+(?!(?:my|our|the|this|that|all|fleet)\b)[a-z]",
                question,
            )
        )

    @staticmethod
    def _contains_phrase(question: str, value: object) -> bool:
        if not value:
            return False
        pattern = r"(?<!\w)" + re.escape(str(value).casefold()) + r"(?!\w)"
        return re.search(pattern, question.casefold()) is not None

    @staticmethod
    def _format_booking_datetime(value: object) -> str:
        timestamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        offset = timestamp.strftime("%z")
        timezone = f" (UTC{offset[:3]}:{offset[3:]})" if offset else ""
        return timestamp.strftime("%d %b %Y, %I:%M %p") + timezone

    @staticmethod
    def _format_booking_amount(value: object) -> str:
        return f"{Decimal(str(value)):,.2f}"

    async def _utilisation_report(
        self, token: str, params: dict[str, str], question: str
    ) -> dict:
        data = await self.repository.get_json(
            "rental-operations-service",
            "/reports/utilisation",
            token,
            params,
        )
        branches = data.get("branches", [])
        matches = [
            row
            for row in branches
            if isinstance(row, dict)
            and any(
                location
                and location.lower() in question
                for location in (
                    str(row.get("city", "")),
                    str(row.get("branch_name", "")),
                )
            )
        ]
        if matches:
            data = {**data, "branches": matches}
        return {
            "source": "rental-operations-service:/reports/utilisation",
            "data": data,
        }

    async def _verify_staff_branch(
        self, user: UserContext, token: str, question: str
    ) -> None:
        branches = await self.repository.get_all(
            "fleet-service", "/branches", token
        )
        requested = [
            branch
            for branch in branches
            if any(
                location
                and str(location).lower() in question
                for location in (branch.get("name"), branch.get("city"))
            )
        ]
        if requested and not any(
            branch.get("id") == user.branch_id for branch in requested
        ):
            raise HTTPException(
                status_code=403,
                detail="Branch staff may view statistics for their assigned branch only",
            )

    @staticmethod
    def _single_date(text: str) -> dict[str, str]:
        if "today" in text:
            return {"date": date.today().isoformat()}
        for value in text.split():
            try:
                return {"date": date.fromisoformat(value.strip(".,?!")).isoformat()}
            except ValueError:
                continue
        return {}

    @staticmethod
    def _status_counts(records: list[dict]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for record in records:
            state = str(record.get("status", "UNKNOWN"))
            counts[state] = counts.get(state, 0) + 1
        return counts

    @staticmethod
    def _report_dates(text: str) -> dict[str, str]:
        today = date.today()
        if "this month" in text:
            return {"from": today.replace(day=1).isoformat(), "to": today.isoformat()}
        if "last month" in text:
            this_month = today.replace(day=1)
            last_day = this_month.fromordinal(this_month.toordinal() - 1)
            return {
                "from": last_day.replace(day=1).isoformat(),
                "to": last_day.isoformat(),
            }
        return {}

