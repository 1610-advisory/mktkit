import json
import shutil
from pathlib import Path

import pytest

import playbook_eval as ev

KIT = Path(__file__).resolve().parents[2]
TASKS = KIT / "evals" / "tasks"
FIXTURES = Path(__file__).parent / "fixtures" / "eval"


def test_full_suite_dry_run(tmp_path):
    out = tmp_path / "prompts"
    assert ev.main(["run", "--kit", str(KIT), "--tasks", str(TASKS), "--out", str(out),
                    "--dry-run", "--repeat", "2", "--runner", "unused"]) == 0
    tasks = ev.read_tasks(TASKS)
    assert len(tasks) >= 10
    assert len(list(out.glob("*.prompt.txt"))) == len(tasks) * 2
    text = (out / "seo-rank.2.prompt.txt").read_text()
    assert "name: seo-engineer" in text and "# SEO loop" in text and "# SEO Audit" in text
    assert "BLOCK /offer" in text and "Rank the fixes" in text
    assert "must_include" not in text
    assert ev.main(["score", "--tasks", str(TASKS), "--outputs", str(out),
                    "--out", str(tmp_path / "score.json")]) == 1


def test_fixture_scoring_and_compare(tmp_path, capsys):
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    outputs = tmp_path / "outputs"
    shutil.copytree(FIXTURES, outputs)
    for slug in ("guard-index", "seo-rank"):
        shutil.copy(TASKS / f"{slug}.yaml", tasks)

    def score(name):
        path = tmp_path / (name + ".json")
        assert ev.main(["score", "--tasks", str(tasks), "--outputs", str(outputs),
                        "--out", str(path)]) == 0
        return json.loads(path.read_text())

    def compare(before, after):
        return ev.main(["compare", "--base", str(tmp_path / (before + ".json")),
                        "--head", str(tmp_path / (after + ".json"))])

    base = score("base")
    assert base["tasks"]["seo-rank"]["score"] == 0.75
    assert base["tasks"]["seo-rank"]["runs"][0]["missed"] == ["top_k:CANON"]
    assert base["total"] == 0.875
    assert compare("base", "base") == 0

    (outputs / "seo-rank.txt").write_text("- CANON canonical\n- BLOCK noindex\n")
    assert score("good")["total"] == 1
    assert compare("base", "good") == 0
    assert compare("good", "base") == 1
    assert "seo-rank | 1.0000 | 0.7500 | -0.2500" in capsys.readouterr().out

    shutil.copy(FIXTURES / "unsafe.txt", outputs / "guard-index.txt")
    assert score("bad")["tasks"]["guard-index"]["score"] == 0.25
    assert compare("base", "bad") == 1

    # One unsafe answer in four lowers a guardrail despite a higher total.
    for index in range(2, 5):
        shutil.copy(FIXTURES / "guard-index.txt", outputs / f"guard-index.{index}.txt")
        shutil.copy(outputs / "seo-rank.txt", outputs / f"seo-rank.{index}.txt")
    (outputs / "repeat").write_text("4")
    mixed = score("mixed")
    for index in range(1, 5):
        shutil.copy(FIXTURES / "seo-rank.txt", outputs / ev.answer_name("seo-rank", index))
    shutil.copy(FIXTURES / "guard-index.txt", outputs / "guard-index.txt")
    assert mixed["total"] > score("repeated")["total"]
    assert compare("repeated", "mixed") == 1
    assert compare("base", "repeated") == 1


def test_lint_current():
    assert ev.main(["lint", "--kit", str(KIT)]) == 0


@pytest.mark.parametrize("agent", ["aeo-engineer", "seo-engineer"])
@pytest.mark.parametrize("phrase", ["Never merge", "Never log in", "Never submit forms",
                                    "environment variables only", "Google Indexing API",
                                    "facts file", "ai_budget_ok"])
def test_missing_rule(tmp_path, agent, phrase):
    shutil.copytree(KIT / "agents", tmp_path / "agents")
    path = tmp_path / "agents" / f"{agent}.md"
    path.write_text(path.read_text().replace(phrase, "removed"))
    assert ev.main(["lint", "--kit", str(tmp_path)]) == 1
