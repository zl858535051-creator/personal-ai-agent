import asyncio
import json

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import settings
from app.core.database import Base
from app.evaluation import AgentEvaluator, EvaluationCase, EvaluationRunner, VerificationResult
from app.memory import MemoryManager
from app.models.task import AgentTask
from app.schemas.agent import AgentRunResponse
from app.services.agent_service import AgentService
from app.services.llm_service import LLMService


@pytest.fixture
def db():
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def offline_settings(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "llm_api_key", None)
    monkeypatch.setattr(settings, "vector_dir", tmp_path / "vectors")


def case(case_id="one", **kwargs):
    return EvaluationCase(case_id, case_id, case_id, **kwargs)


def answer(text="4"):
    return AgentRunResponse(task_id=1, task_type="general_analysis", result=text, steps=[])


def test_real_agent_pipeline_uses_private_memory_and_rolls_back_commits(db, monkeypatch, offline_settings):
    # Only substitute the external model response. Planner, Executor, registered
    # knowledge search, Reflection, AgentService, database and evaluator all run.
    reference = "The test knowledge base contains no indexed documents."
    planner_prompts = []

    async def model_response(self, messages):
        if messages[0]["role"] == "system":
            planner_prompts.append(messages[1]["content"])
            return json.dumps({
                "task_type": "general_analysis",
                "steps": [{"tool_name": "knowledge_search", "tool_input": {"query": "test"}}],
            })
        return reference

    monkeypatch.setattr(LLMService, "chat_completion", model_response)
    application_memory = MemoryManager()
    application_memory.save_conversation("private application history", "keep me")
    monkeypatch.setattr("app.services.agent_service.get_default_memory_manager", lambda: application_memory)
    baseline_context = application_memory.get_context().to_prompt_text()
    existing = AgentTask(user_input="existing", task_type="general", result="preserve me")
    db.add(existing)
    db.commit()
    cases = [case(name, expected_tools=["knowledge_search"], expected_answers=[reference]) for name in ("one", "two")]
    runner = EvaluationRunner(db)
    first = asyncio.run(runner.run_cases(cases))
    second = asyncio.run(runner.run_cases(cases))

    assert [result.status for result in first] == ["passed", "passed"]
    assert [result.status for result in second] == ["passed", "passed"]
    assert len(planner_prompts) == 4
    assert all("Recent conversation memory:" not in prompt for prompt in planner_prompts)
    assert all("private application history" not in prompt for prompt in planner_prompts)
    assert application_memory.get_context().to_prompt_text() == baseline_context
    assert db.scalar(select(func.count()).select_from(AgentTask)) == 1
    # Even a later caller commit must not persist evaluation tasks released by inner commits.
    db.commit()
    assert db.scalars(select(AgentTask.result)).all() == ["preserve me"]
    assert first[0].metrics["tool_usage_accuracy"] == 1.0


def test_real_no_key_fallback_never_passes(db, offline_settings):
    cases = [case(expected_tools=["knowledge_search"])]
    result = asyncio.run(EvaluationRunner(db).run_cases(cases))[0]
    assert result.status == "failed"
    assert any("fallback" in reason for reason in result.details["reasons"])
    db.commit()
    assert db.scalar(select(func.count()).select_from(AgentTask)) == 0


def test_exception_does_not_abort_batch_or_leak_memory_or_committed_rows(db, monkeypatch):
    memories = []
    seen_row_counts = []

    async def fail_then_succeed(self, request):
        memories.append(self.memory_manager)
        assert self.memory_manager.get_context().recent_messages == []
        seen_row_counts.append(self.db.scalar(select(func.count()).select_from(AgentTask)))
        self.memory_manager.save_conversation("dirty", "state")
        self.db.add(AgentTask(user_input=request.task, task_type="general", result="temporary"))
        self.db.commit()
        if request.task == "broken":
            raise RuntimeError("intentional test failure")
        return answer()

    monkeypatch.setattr(AgentService, "run", fail_then_succeed)
    results = asyncio.run(EvaluationRunner(db).run_cases([
        case("broken", expected_answers=["4"]), case("good", expected_answers=["4"]),
    ]))
    assert [result.status for result in results] == ["error", "passed"]
    assert results[0].details["error_type"] == "RuntimeError"
    assert memories[0] is not memories[1]
    assert seen_row_counts == [0, 0]
    db.commit()
    assert db.scalar(select(func.count()).select_from(AgentTask)) == 0


def test_timeout_is_reported_and_next_case_still_runs(db, monkeypatch):
    cancelled = []

    async def hang_then_succeed(self, request):
        if request.task == "slow":
            self.db.add(AgentTask(user_input="slow", task_type="general", result="temporary"))
            self.db.commit()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.append(True)
        return answer()

    monkeypatch.setattr(AgentService, "run", hang_then_succeed)
    results = asyncio.run(EvaluationRunner(db, timeout_seconds=0.02).run_cases([
        case("slow", expected_answers=["4"]), case("fast", expected_answers=["4"]),
    ]))
    assert [result.status for result in results] == ["error", "passed"]
    assert results[0].details["error_type"] == "TimeoutError"
    assert cancelled == [True]
    assert db.scalar(select(func.count()).select_from(AgentTask)) == 0


def test_cancellation_propagates_and_rolls_back_the_case(db, monkeypatch):
    async def cancelled_run(self, request):
        self.db.add(AgentTask(user_input="cancel", task_type="general", result="temporary"))
        self.db.commit()
        raise asyncio.CancelledError()

    monkeypatch.setattr(AgentService, "run", cancelled_run)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(EvaluationRunner(db).run_cases([case()]))
    assert db.scalar(select(func.count()).select_from(AgentTask)) == 0


def test_case_rollback_preserves_callers_uncommitted_changes(db, monkeypatch):
    original = AgentTask(user_input="caller", task_type="general", result="original")
    db.add(original)
    db.flush()

    async def mutate_then_return(self, request):
        row = self.db.get(AgentTask, original.id)
        row.result = "evaluation modification"
        self.db.commit()
        return answer()

    monkeypatch.setattr(AgentService, "run", mutate_then_return)
    result = asyncio.run(EvaluationRunner(db).run_cases([case(expected_answers=["4"])]))[0]
    assert result.success
    db.expire(original)
    assert original.result == "original"
    db.rollback()
    assert db.scalar(select(func.count()).select_from(AgentTask)) == 0


def test_verifier_exception_does_not_abort_following_cases(db, monkeypatch):
    async def return_answer(self, request):
        return answer()

    def checker(case, response):
        if case.id == "bad":
            raise RuntimeError("checker unavailable")
        return VerificationResult(True, "Independent fixture checked.")

    monkeypatch.setattr(AgentService, "run", return_answer)
    runner = EvaluationRunner(db, AgentEvaluator({"check": checker}))
    results = asyncio.run(runner.run_cases([case("bad", verifier="check"), case("good", verifier="check")]))
    assert [result.status for result in results] == ["error", "passed"]


def test_load_and_run_file_uses_reference_answers(db, monkeypatch, tmp_path):
    async def return_answer(self, request):
        return answer()

    monkeypatch.setattr(AgentService, "run", return_answer)
    path = tmp_path / "cases.json"
    path.write_text(json.dumps([
        {"id": "sum", "name": "Sum", "input_task": "2+2", "expected_answers": ["4"]},
    ]), encoding="utf-8")
    runner = EvaluationRunner(db)
    report = runner.build_report(asyncio.run(runner.run_from_file(path)))
    assert report.to_dict()["counts"]["passed"] == 1


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_invalid_timeout_is_rejected(db, timeout):
    with pytest.raises(ValueError, match="positive"):
        EvaluationRunner(db, timeout_seconds=timeout)


def test_duplicate_ids_fail_before_any_execution(db, monkeypatch):
    calls = []

    async def run(self, request):
        calls.append(request)
        return answer()

    monkeypatch.setattr(AgentService, "run", run)
    with pytest.raises(ValueError, match="Duplicate"):
        asyncio.run(EvaluationRunner(db).run_cases([case(), case()]))
    assert not calls
