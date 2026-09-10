# Backend

FastAPI service for the Personal AI Agent.

Supported runtime: Python 3.12.x. The repository root `.python-version`
records the patch version used for validation.

## Run

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate
# requirements.txt automatically applies the validated constraints.txt.
pip install -r requirements.txt
copy .env.example .env
uvicorn app.main:app --reload
```

Open `http://localhost:8000/docs` for API documentation.

## Test

```bash
# Includes runtime dependencies and applies constraints.txt.
pip install -r requirements-dev.txt
python -B -m pytest
```

ChromaDB is optional for local MVP usage because the vector layer has a JSON
fallback. Install it separately when your Python environment can build or
download `chroma-hnswlib`:

```bash
pip install -r requirements-vector.txt
```

## Evaluation

`AgentEvaluator` now separates four outcomes:

| Status | Meaning |
| --- | --- |
| `passed` | The independent answer check passed and all execution/tool constraints passed. |
| `failed` | An answer check or execution/tool constraint failed. |
| `unverified` | No independent answer check exists, or the checker cannot decide. |
| `error` | Execution timed out/raised, or the checker was missing/broken. |

The score is **100 for passed, 0 otherwise**. It is no longer a weighted sum
of keyword overlap, self-reflection and retry counts. Those metrics remain
diagnostics and cannot turn an incorrect or unverified answer into a pass.
The report includes all four outcomes in its success-rate denominator.

Each case needs either `expected_answers` or a registered `verifier` to prove
answer correctness. Reference comparison normalizes whitespace only; it keeps
case, signs, units and punctuation. Use a trusted verifier for structured output
or tasks that admit many correct answers. Do not use exact prose matching for
open-ended answers. A verifier returns `VerificationResult(True/False/None, reason)`.
Returning `True` alone is rejected. JSON files can name a pre-registered checker;
they cannot import or execute arbitrary Python code.

```python
from app.evaluation import AgentEvaluator, EvaluationCase
from app.schemas.agent import AgentRunResponse

case = EvaluationCase(
    id="addition", name="Addition", input_task="Return only 2 + 2.",
    expected_answers=["4"],
)
response = AgentRunResponse(
    task_id=1, task_type="general_analysis", result="5", steps=[],
)
result = AgentEvaluator().evaluate(case, response)
assert result.status == "failed"
assert result.score == 0
```

`expected_tools` is the exact set of required successful tool names. An empty
list means no tools should run. Missing, failed, unexpected, or unidentifiable
tool calls prevent a pass. Repeated calls do not add credit. The current executor
identifies successful calls with `detail="tool=<name>"`; other trace producers
must provide that same format. Only final-attempt steps are checked, so successful
self-correction is allowed. Known service error/fallback prefixes are rejected;
this compatibility guard is not a general semantic error detector.

To run cases through the real Agent service, supply a configured SQLAlchemy
session and registered checkers as needed:

```python
import asyncio
import json
from pathlib import Path
from app.evaluation import EvaluationRunner

# db is a session for an existing, initialized evaluation database/knowledge base.
# Use a dedicated evaluation environment and configure the model service there.
runner = EvaluationRunner(db, timeout_seconds=60)
results = asyncio.run(runner.run_from_file(Path("my_cases.json")))
report = runner.build_report(results)
print(report.to_markdown())
print(json.dumps(report.to_dict(), ensure_ascii=False, allow_nan=False))
```

Cases run sequentially with a new memory manager for every case. Database writes
are rolled back, including commits performed inside `AgentService`; existing
caller data and application conversation memory are preserved. The runner uses
SQLAlchemy savepoints and explicitly starts SQLite's legacy transaction when
needed. SQLite isolation is covered by tests; other database engines have not
been validated. The runner does not isolate files, external services or arbitrary
custom tool side effects, and must not share its session with concurrent work.
Async timeouts cover Agent execution, not synchronous verifiers or code that
blocks the event loop. Verifiers should be bounded, trusted local functions.

Execution exceptions and timeouts produce `error` results and the batch continues.
User cancellation propagates after database cleanup. Case IDs must be unique;
malformed fields and unknown field names fail validation before running a file.

**Migration:** the original `tests/evaluation_cases/basic_cases.json` contains
keyword-only examples, not validated reference answers. Such cases can no longer
pass on keyword overlap alone: they are `unverified` if execution constraints
pass, or `failed` when a constraint fails. Add independently reviewed references
or checkers before using them as a benchmark. `task_success_rate(response)` now
returns 0 unless the caller explicitly supplies independent verification.

Run the evaluation checks (PowerShell):

```powershell
python -B -m pytest tests/test_evaluation.py tests/test_evaluation_regressions.py tests/test_evaluation_verification.py tests/test_evaluation_runner.py -q
```

The integration tests run the real Planner, Executor, tool registry, empty knowledge
search, Reflection, AgentService and database. Only external model replies are
substituted for deterministic positive cases. A separate test runs the real
no-key fallback. These tests verify application behavior, not live-model quality.

Transaction references: [SQLAlchemy external transactions](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html#joining-a-session-into-an-external-transaction-such-as-for-test-suites),
[SQLite transaction behavior](https://docs.sqlalchemy.org/en/20/dialects/sqlite.html#serializable-isolation-savepoints-transactional-ddl).
