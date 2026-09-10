import asyncio
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.evaluation import AgentEvaluator, EvaluationCase, EvaluationReport, EvaluationRunner
from app.evaluation.metrics import keyword_coverage, task_success_rate, tool_usage_accuracy
from app.evaluation.runner import load_cases
from app.memory import MemoryManager
from app.models import task as task_models  # noqa: F401
from app.schemas.agent import AgentRunResponse, AgentStep


def make_response() -> AgentRunResponse:
    return AgentRunResponse(
        task_id=1,
        task_type="security_analysis",
        result="SQL injection impacts database security and requires validation.",
        steps=[AgentStep(name="Search", status="done", detail="tool=knowledge_search")],
        sources=[],
        report_id=None,
    )


def test_case_loading() -> None:
    cases = load_cases(Path("tests/evaluation_cases/basic_cases.json"))

    assert len(cases) == 4
    assert cases[0].id == "rag-question"
    assert "knowledge_search" in cases[0].expected_tools


def test_metrics_calculation() -> None:
    response = make_response()

    assert task_success_rate(response) == 0.0
    assert task_success_rate(response, verified=True) == 1.0
    assert tool_usage_accuracy(response, ["knowledge_search"]) == 1.0
    assert keyword_coverage(response.result, ["SQL", "database"]) == 1.0


def test_evaluator_scoring() -> None:
    case = EvaluationCase(
        id="case-1",
        name="SQL case",
        input_task="Explain SQL injection",
        expected_tools=["knowledge_search"],
        expected_keywords=["SQL", "database"],
        expected_features=["validation"],
        expected_answers=[make_response().result],
    )
    memory = MemoryManager()
    task_memory = memory.save_task(
        task_id="1",
        task_type="security_analysis",
        status="completed",
        reflection_result={"success": True, "score": 0.9, "issues": [], "suggestions": []},
        retry_count=0,
    )

    result = AgentEvaluator().evaluate(case, make_response(), task_memory=task_memory)

    assert result.success is True
    assert result.status == "passed"
    assert result.score == 100.0
    assert result.metrics["reflection_score"] == 0.9


def test_runner_executes_batch(monkeypatch) -> None:
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)
    db = SessionLocal()
    async def fake_run(self, request):
        self.memory_manager.save_task(
            task_id="1",
            task_type="security_analysis",
            status="completed",
            reflection_result={"success": True, "score": 0.8, "issues": [], "suggestions": []},
            retry_count=0,
        )
        return make_response()

    monkeypatch.setattr("app.evaluation.runner.AgentService.run", fake_run)

    cases = [
        EvaluationCase(
            id="case-1",
            name="SQL case",
            input_task="Explain SQL injection",
            expected_tools=["knowledge_search"],
            expected_keywords=["SQL"],
            expected_features=[],
            expected_answers=[make_response().result],
        )
    ]
    results = asyncio.run(EvaluationRunner(db).run_cases(cases))

    assert len(results) == 1
    assert results[0].case_id == "case-1"
    assert results[0].success is True
    assert results[0].metrics["reflection_score"] == 0.8
    db.close()
    engine.dispose()


def test_report_generation() -> None:
    report = EvaluationReport(
        results=[
            AgentEvaluator().evaluate(
                EvaluationCase(
                    id="case-1",
                    name="SQL case",
                    input_task="Explain SQL injection",
                    expected_tools=["knowledge_search"],
                    expected_keywords=["SQL"],
                    expected_features=[],
                ),
                make_response(),
                task_memory=MemoryManager().save_task(
                    task_id="1",
                    task_type="security_analysis",
                    status="completed",
                    reflection_result={"success": True, "score": 0.9, "issues": [], "suggestions": []},
                ),
            )
        ]
    )

    markdown = report.to_markdown()

    assert "# Agent Evaluation Report" in markdown
    assert "Total Cases: 1" in markdown
    assert "Average Score" in markdown
