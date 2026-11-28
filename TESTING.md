# Test Results

## Backend test command

From the repository root in PowerShell, run:

```powershell
python .\run_all_tests.py
```

The runner executes each service's `tests/` folder with its service virtual
environment (when available), prints functional-requirement results, reports
line coverage, and fails a suite if it has less than 70% coverage. After
updating requirements, install the test dependencies in each service
environment:

```powershell
foreach ($service in @('auth-service', 'fleet-service', 'catalog-service', 'booking-service', 'rental-operations-service', 'api-gateway')) {
    & ".\$service\.venv\Scripts\python.exe" -m pip install -r ".\$service\requirements.txt"
}
```

## Latest results

Verified on 2026-11-27 with Python 3.14.3:

| Test suite | Tests passed | Line coverage |
|---|---:|---:|
| Auth Service | 14 | 75.00% |
| Fleet Service | 10 | 74.81% |
| Catalog Service | 9 | 76.53% |
| Booking Service | 30 | 78.43% |
| Rental Operations Service | 15 | 70.23% |
| API Gateway | 7 | 76.53% |
| **Total** | **85** | **75.06% weighted** |

Functional-requirement evidence from the same run:

- User stories: 23/23 passed.
- Gateway integration criterion: 1/1 passed.
- Overall functional criteria: 24/24 passed.
- Business rules: 10/10 passed.

The test suites exercise authentication/token requirements, successful API
operations, validation failures, role/ownership authorization, not-found
responses, simulated database write failures, and gateway forwarding of JSON
bodies and bearer tokens. Coverage is collected from service `app` modules and
the gateway modules; Alembic migrations, seed scripts, and process-launch
scripts are outside this coverage scope.

## Known gaps

- There is no React/frontend application or `package.json` in this repository,
  so React Testing Library/Vitest/Jest tests cannot currently be added or run.
- Catalog currently exposes create/read operations but no update/delete API
  endpoints to test.
- Inter-service HTTP calls are mocked in tests; the suite does not certify
  end-to-end behavior against live services or PostgreSQL.
- Database failure tests inject SQLAlchemy errors and assert the resulting
  HTTP 500 response. They do not prove recovery behavior; write errors are not
  currently translated into a more specific API response.
- Coverage is line coverage, not branch coverage, and 70% does not imply every
  possible input or integration scenario has been tested.
- Existing FastAPI/Starlette and Pydantic deprecation warnings remain; they
  do not fail the test run.
