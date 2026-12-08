from eval.cases import ALL_DIMENSIONS, EVAL_CASES
from eval.runner import format_markdown_report, run_evaluation


def test_offline_evaluation_suite_passes_with_zero_api_calls() -> None:
    report = run_evaluation()

    assert len(EVAL_CASES) == 30
    assert report.total_cases == 30
    assert report.external_api_calls == 0
    assert report.failed == 0, f"Evaluation failures: {report.failures}"
    assert report.passed == 30
    assert report.overall_pass_rate == 1.0

    for dim in ALL_DIMENSIONS:
        assert dim in report.dimension_summary
        assert report.dimension_summary[dim]["total"] >= 1
        assert report.dimension_summary[dim]["pass_rate"] == 1.0

    md = format_markdown_report(report)
    assert "External LLM / Gemini API calls made:** `0`" in md
    assert "Live Gemini-generated response quality has NOT been evaluated by this offline suite." in md
