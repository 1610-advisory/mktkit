import json
from pathlib import Path

import pytest

import fix_ledger as ledger


@pytest.mark.parametrize("key, page, expected", [
    ("crawl.issues_total", None, 2),
    ("crawl.issues_total", "/missing/", 1),
    ("crawl.issues_total", "/about", 0),
    ("crawl.issues.title_too_long", "/", 1),
    ("crawl.issues.broken_internal_link", "/missing/", 1),
    ("crawl.issues.broken_internal_link", "/about", 0),
    ("crawl.issues.missing_title", None, 0),
    ("crawl.issues.unknown", None, None),
    ("lighthouse./.lcp_ms", None, 2100),
    ("lighthouse./.performance", None, 85),
    ("gsc.clicks", None, 140),
    ("gsc.impressions", None, 1800),
    ("gsc.indexed_count", None, 12),
    ("ai.openai.mention_rate", None, 0.5),
    ("ai.mention_rate", None, 0.25),
    ("ai.citation_rate", None, 0.15),
    ("ai.unknown.mention_rate", None, None),
    ("unknown", None, None),
])
def test_snapshot(key, page, expected):
    data = ledger.load_snapshot(Path(__file__).parent / "fixtures" / "curr")
    assert ledger.metric_value(data, key, page) == expected


def test_crawl_without_url():
    data = {"crawl.json": {"issues": [
        {"code": "missing_title"}, {"code": "missing_title", "url": None},
        {"code": "missing_title", "url": "https://example.com/"},
    ]}}
    for key in ("crawl.issues_total", "crawl.issues.missing_title"):
        assert ledger.metric_value(data, key) == 3
        assert ledger.metric_value(data, key, "/") == 1


def add_metric(path, key, *args):
    return ledger.main(["add", "--ledger", str(path), "--id", "example", "--kind", "seo",
                        "--pr", "https://example.com/pr", "--metric", key,
                        "--target", "up", "--baseline", "100", *args])


@pytest.mark.parametrize("key", [
    "unknown", "crawl.issues.unknown", "crawl.issues_total.extra", "gsc.unknown",
    "gsc.page..impressions", "gsc.page./offer.clicks", "lighthouse..performance",
    "lighthouse./.unknown", "ai..mention_rate", "ai.openai.calls",
])
def test_add_rejects_unknown_metric_without_snapshot(tmp_path, key):
    path = tmp_path / "ledger"
    assert add_metric(path, key) == 1
    assert not path.exists()


@pytest.mark.parametrize("key", [
    "lighthouse./a.b.performance", "ai.openrouter:vendor/a.b.mention_rate",
    "gsc.page./a.b.impressions", "ai.citation_rate", "crawl.issues.missing_title",
])
def test_add_accepts_valid_syntax_without_snapshot(tmp_path, key):
    assert add_metric(tmp_path / "ledger", key) == 0


def test_add_requires_numeric_snapshot_value(tmp_path):
    path = tmp_path / "ledger"
    snapshot = ["--snapshot", str(tmp_path)]
    (tmp_path / "gsc.json").write_text('{"summary":{"clicks":"12","impressions":false}}')
    for key in ("gsc.clicks", "gsc.impressions", "gsc.indexed_count", "ai.unknown.mention_rate"):
        assert add_metric(path, key, *snapshot) == 1
        assert not path.exists()
    (tmp_path / "gsc.json").write_text('{"summary":{"clicks":0}}')
    assert add_metric(path, "gsc.clicks", *snapshot) == 0
    assert json.loads(path.read_text())["snapshot"] == str(tmp_path)


def test_dotted_paths_and_engine_names():
    data = {
        "gsc.json": {"queries": [
            {"page": "https://example.com/a.b/", "impressions": 4},
            {"page": "/a.b", "impressions": 6},
            {"page": "/", "impressions": 8},
        ]},
        "lighthouse.json": {"results": [
            {"page": "/a.b", "scores": {"performance": 70}},
            {"page": "/a.b", "scores": {"performance": 80}},
        ]},
        "ai.json": {"summary": {
            "openrouter:a.b": {"calls": 5, "failed": 2, "mention_rate": 1},
            "other": {"calls": 1, "mention_rate": 0},
            "failed": {"calls": 2, "failed": 2, "mention_rate": None},
        }},
    }
    assert ledger.metric_value(data, "gsc.page./a.b.impressions") == 10
    assert ledger.metric_value(data, "gsc.page./missing.impressions") is None
    assert ledger.metric_value(data, "lighthouse./a.b.performance") == 75
    assert ledger.metric_value(data, "ai.openrouter:a.b.mention_rate") == 1
    assert ledger.metric_value(data, "ai.mention_rate") == 0.75


@pytest.mark.parametrize("key, baseline, target, value, expected", [
    ("lighthouse./.lcp_ms", 3000, "down", 2000, "flat"),
    ("lighthouse./.lcp_ms", 3000, "down", 1999, "moved"),
    ("lighthouse./.performance", 80, "up", 75, "flat"),
    ("lighthouse./.performance", 80, "up", 74, "worse"),
    ("ai.mention_rate", 0.3, "up", 0.35, "flat"),
    ("ai.citation_rate", 0.4, "up", 0.46, "moved"),
    ("gsc.clicks", 100, "up", 110, "flat"),
    ("gsc.clicks", 100, "up", 89, "worse"),
    ("gsc.clicks", 0, "up", 1, "moved"),
    ("crawl.issues_total", 1, "down", 0, "moved"),
    ("unknown", 1, "up", None, "no-data"),
])
def test_noise(key, baseline, target, value, expected):
    fix = dict(metric=key, baseline=baseline, target=target)
    assert ledger.verdict(fix, value) == expected


def test_events(tmp_path, capsys):
    path = tmp_path / "fixes.jsonl"
    out = tmp_path / "checks.json"

    def run(command, *args):
        return ledger.main([command, "--ledger", str(path), *args])

    def add(slug, kind):
        return run("add", "--kind", kind, "--pr", "https://example.com/pr",
                   "--metric", "crawl.issues_total", "--target", "down",
                   "--baseline", "1", "--id", slug, "--note", "title")

    def check(day, count):
        directory = tmp_path / f"2026-12-{day:02}"
        directory.mkdir(exist_ok=True)
        if count is not None:
            (directory / "crawl.json").write_text(json.dumps({"issues": [{}] * count}))
        assert run("check", "--kind", "seo", "--snapshot", str(directory), "--out", str(out)) == 0
        return [row["verdict"] for row in json.loads(out.read_text())]

    assert add("title", "seo") == add("entity", "aeo") == 0
    assert add("title", "seo") == 1
    assert check(1, 1) == []
    assert run("merged", "--id", "title", "--date", "2026-12-01") == 0
    assert run("merged", "--id", "entity") == 0
    before = path.read_text()
    assert json.loads(before.splitlines()[2])["date"] == "2026-12-01"
    assert check(2, 1) == ["flat"]
    assert check(3, None) == ["no-data"]
    assert check(4, 1) == check(4, 1) == ["flat"]
    assert check(5, 1) == ["flat"]
    assert check(6, 1) == ["no-effect"]
    assert check(7, 0) == []
    assert path.read_text().startswith(before)
    assert len(path.read_text().splitlines()) == 9
    assert run("summary") == 0
    summary = capsys.readouterr().out
    assert "propose revert or drop" in summary and "entity | aeo | merged" in summary
    with path.open("a") as stream:
        stream.write('{"id":"entity","event":"live"}\n')
    md = tmp_path / "checks.md"
    assert run("check", "--snapshot", str(tmp_path / "2026-12-07"), "--out", str(md)) == 0
    assert "| moved |" in md.read_text()
    assert run("summary", "--kind", "aeo") == 0
    assert "keep" in capsys.readouterr().out


@pytest.mark.parametrize("metric, expected", [
    ("gsc.clicks", "worse"),
    ("gsc.impressions", "no-data"),
])
def test_retry_with_late_snapshot(tmp_path, metric, expected):
    ledger_path = tmp_path / "fixes.jsonl"
    snapshot = tmp_path / "2026-12-21"
    snapshot.mkdir()
    out = tmp_path / "report.json"
    args = ["--ledger", str(ledger_path)]
    assert ledger.main(["add", *args, "--id", "example", "--kind", "seo",
                        "--pr", "https://example.com/pr", "--metric", metric,
                        "--target", "up", "--baseline", "100"]) == 0
    assert ledger.main(["merged", *args, "--id", "example"]) == 0
    check = ["check", *args, "--snapshot", str(snapshot), "--out", str(out)]
    (snapshot / "gsc.json").write_text("{")
    assert ledger.main(check) == 0
    assert json.loads(out.read_text())[0]["verdict"] == "no-data"
    (snapshot / "gsc.json").write_text('{"summary":{"clicks":70}}')
    assert ledger.main(check) == 0
    before = ledger_path.read_text()
    assert ledger.main(check) == 0
    assert ledger_path.read_text() == before
    assert json.loads(out.read_text())[0]["verdict"] == expected
    assert ledger.main(check[:-1] + [str(ledger_path)]) == 1
    assert ledger_path.read_text() == before


@pytest.mark.parametrize("last, end", [(80, "moved"), (100, "no-effect"), (150, "worse")])
def test_check_days(tmp_path, capsys, last, end):
    path, out = tmp_path / "fixes.jsonl", tmp_path / "out.json"
    args = ["--ledger", str(path)]
    assert ledger.main(["add", *args, "--id", "a", "--kind", "seo", "--pr", "x", "--metric",
                        "gsc.clicks", "--target", "down", "--baseline", "100",
                        "--check-days", "14,28,56"]) == 0
    assert ledger.main(["merged", *args, "--id", "a", "--date", "2026-12-20"]) == 0
    assert ledger.main(["live", *args, "--id", "a", "--date", "2026-12-25"]) == 0

    def check(day, clicks):
        snapshot = tmp_path / day
        snapshot.mkdir(exist_ok=True)
        body = {} if clicks is None else {"summary": {"clicks": clicks}}
        (snapshot / "gsc.json").write_text(json.dumps(body))
        assert ledger.main(["check", *args, "--snapshot", str(snapshot), "--out", str(out)]) == 0
        return [(row["check_date"], row["verdict"], row["final"]) for row in json.loads(out.read_text())]

    assert check("2027-01-07", 50) == []  # 14 days after the merge, not after it went live
    assert check("2027-01-11", None) == [("2027-01-08", "no-data", False)]
    assert check("2027-01-18", 50) == [("2027-01-08", "moved", False)]
    assert "moved (early)" in capsys.readouterr().out
    assert check("2027-01-19", 50) == []
    # No run came between +28 and +56: both are still measured, oldest first.
    assert check("2027-02-22", 100) == [("2027-01-22", "flat", False)]
    assert check("2027-02-15", 50) == []  # an older snapshot measures nothing
    assert ledger.main(["check", *args, "--snapshot", str(tmp_path / "2027-02-22"), "--out", str(out)]) == 0
    assert len(json.loads(out.read_text())) == 1  # the same one again only repeats its result
    assert check("2027-03-01", last) == [("2027-02-19", end, True)]
    assert check("2027-03-08", 50) == []
    assert ledger.read_fixes(path)["a"]["state"] == end
    assert ledger.main(["live", *args, "--id", "a"]) == 1  # closed is closed


def test_undated_snapshot_fills_one_check_day(tmp_path):
    path, args = tmp_path / "fixes.jsonl", ["--ledger", str(tmp_path / "fixes.jsonl")]
    ledger.main(["add", *args, "--id", "a", "--kind", "seo", "--pr", "x", "--metric", "gsc.clicks",
                 "--target", "up", "--baseline", "100", "--check-days", "14,28"])
    ledger.main(["live", *args, "--id", "a", "--date", "2020-01-01"])
    (tmp_path / "gsc.json").write_text('{"summary": {"clicks": 200}}')
    for _ in range(3):
        assert ledger.main(["check", *args, "--snapshot", str(tmp_path), "--out", str(tmp_path / "o.json")]) == 0
    fix = ledger.read_fixes(path)["a"]
    assert (fix["measured"], fix["state"]) == (["2020-01-15"], "merged")


def test_corrected_live_date_starts_again(tmp_path):
    path, args = tmp_path / "fixes.jsonl", ["--ledger", str(tmp_path / "fixes.jsonl")]
    ledger.main(["add", *args, "--id", "a", "--kind", "seo", "--pr", "x", "--metric", "gsc.clicks",
                 "--target", "up", "--baseline", "100", "--check-days", "28,56"])

    def check(day):
        (tmp_path / day).mkdir(exist_ok=True)
        (tmp_path / day / "gsc.json").write_text('{"summary": {"clicks": 200}}')
        ledger.main(["check", *args, "--snapshot", str(tmp_path / day), "--out", str(tmp_path / "o.json")])
        fix = ledger.read_fixes(path)["a"]
        return fix["measured"], fix["state"]

    ledger.main(["live", *args, "--id", "a", "--date", "2026-12-29"])
    assert check("2027-01-26") == (["2027-01-26"], "merged")
    ledger.main(["live", *args, "--id", "a", "--date", "2026-12-29"])  # the same date again: no effect
    assert ledger.read_fixes(path)["a"]["measured"] == ["2027-01-26"]
    ledger.main(["live", *args, "--id", "a", "--date", "2026-12-01"])  # it was live 28 days earlier
    assert check("2027-02-01") == (["2026-12-29"], "merged")
    assert check("2027-02-08") == (["2026-12-29", "2027-01-26"], "moved")


def test_live_date_leaves_weekly_checks_alone(tmp_path):
    path, args = tmp_path / "fixes.jsonl", ["--ledger", str(tmp_path / "fixes.jsonl")]
    ledger.main(["add", *args, "--id", "a", "--kind", "seo", "--pr", "x", "--metric", "gsc.clicks",
                 "--target", "up", "--baseline", "100"])
    ledger.main(["merged", *args, "--id", "a", "--date", "2026-12-01"])
    for day in ("2026-12-07", "2026-12-14", "2026-12-21"):
        (tmp_path / day).mkdir()
        (tmp_path / day / "gsc.json").write_text('{"summary": {"clicks": 100}}')
        ledger.main(["check", *args, "--snapshot", str(tmp_path / day), "--out", str(tmp_path / "o.json")])
        if day == "2026-12-14":
            assert ledger.main(["live", *args, "--id", "a", "--date", "2026-12-02"]) == 0
    assert ledger.read_fixes(path)["a"]["state"] == "no-effect"
