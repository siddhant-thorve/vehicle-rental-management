# Administrator Guide: Categories, Tariffs, and Access

## Managing current tariffs

Vehicle categories and tariff records are owned by the Catalog & Pricing
Service (local default port `8005`). The AI Assistant does not connect to its
database directly.

- List categories: `GET /vehicle-categories`
- Get a category: `GET /vehicle-categories/{category_id}`
- List tariffs, optionally filtered by category: `GET /tariffs`
- Read the latest tariff for a category: `GET /tariffs/category/{category_id}`
- Create a tariff: authenticated administrator `POST /tariffs`

Tariff fields in the current API include:

- `category_id`
- `hourly_rate`, `daily_rate`, and `weekly_rate`
- `free_km_per_day`
- `extra_km_rate` and `extra_hour_rate`
- `deposit_amount`
- `effective_from`

Rate inputs must be positive; `deposit_amount` may be zero or positive. The
Catalog API verifies the category exists before creating a tariff. To answer a
question about actual current prices, query the live Catalog Service API; this
guide intentionally contains no hard-coded rate amounts.

The Booking Service quote endpoint calculates a rental estimate using the
current tariff and requested duration. Its pricing helper selects the cheapest
weekly/daily/hourly combination that covers the requested hours. The quote
includes the deposit in its total upfront amount. The minimum rental duration
is four hours.

## Access boundaries

- Admins can read shared and role-specific project guides and use admin-only
  reports.
- Customer records and bookings remain protected by the business services.
- Branch staff are constrained to their authenticated branch for branch
  operations.
- Root `documents/admin/` content is indexed only for administrators (and
  admins can also see other role guides).
- Never place API keys, JWT signing secrets, or real customer data in RAG
  documents. Use Doppler for secrets and authorized APIs for private business
  data.

## Cancellation

The cancellation rule and refund timing are documented in
`shared/rental_cancellation_policy.md`. The chatbot can explain the rule but
does not cancel bookings or issue refunds.
