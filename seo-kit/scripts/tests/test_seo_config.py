import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import seo_config


def _write_config(root: Path, extra: str = "") -> Path:
    path = root / "tracking" / "seo" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(
        "\n".join(
            [
                "site: https://example.com/",
                "sitemap: https://example.com/sitemap.xml",
                "brand: Acme Corp",
                "domains: [example.com]",
                "facts_file: knowledge/corpus-numbers.md",
                "gsc_property: sc-domain:example.com",
                extra,
            ]
        ),
        encoding="utf-8",
    )
    return path


def test_load_config_repo_root_and_facts(tmp_path):
    path = _write_config(tmp_path)
    cfg = seo_config.load_config(path)
    assert cfg["repo_root"] == tmp_path.resolve()
    assert cfg["site"] == "https://example.com"
    assert cfg["facts_file"] == str((tmp_path / "knowledge" / "corpus-numbers.md").resolve())
    assert cfg["gsc_property"] == "sc-domain:example.com"
    assert isinstance(cfg["repo_root"], Path)


def test_missing_required_key(tmp_path):
    path = tmp_path / "tracking" / "seo" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("site: https://example.com\nsitemap: https://example.com/sitemap.xml\nbrand: Acme\n", encoding="utf-8")
    with pytest.raises(ValueError, match="domains"):
        seo_config.load_config(path)


def test_empty_domains(tmp_path):
    path = tmp_path / "tracking" / "seo" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(
        "site: https://example.com\nsitemap: https://example.com/sitemap.xml\nbrand: Acme\ndomains: []\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="domains"):
        seo_config.load_config(path)


def test_missing_file(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        seo_config.load_config(tmp_path / "nope.yaml")


def test_bad_site(tmp_path):
    path = tmp_path / "tracking" / "seo" / "config.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(
        "site: example.com\nsitemap: https://example.com/sitemap.xml\nbrand: Acme\ndomains: [example.com]\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="site"):
        seo_config.load_config(path)


def test_loop_defaults(tmp_path):
    cfg = seo_config.load_config(_write_config(tmp_path))
    assert cfg["loop"] == {"max_prs": 2, "pr_base": "main"}
    assert cfg["ai_budget_ok"] is False


def test_loop_override(tmp_path):
    cfg = seo_config.load_config(_write_config(
        tmp_path, "loop: {max_prs: 0, pr_base: stable}\nai_budget_ok: true"
    ))
    assert cfg["loop"] == {"max_prs": 0, "pr_base": "stable"}
    assert cfg["ai_budget_ok"] is True


@pytest.mark.parametrize("extra, key", [
    ("loop: []", "loop"),
    ("loop: {max_prs: true}", "loop.max_prs"),
    ("loop: {max_prs: '2'}", "loop.max_prs"),
    ("loop: {max_prs: -1}", "loop.max_prs"),
    ("loop: {max_prs: 3}", "loop.max_prs"),
    ("loop: {pr_base: false}", "loop.pr_base"),
    ("loop: {pr_base: ' '}", "loop.pr_base"),
    ("ai_budget_ok: 'false'", "ai_budget_ok"),
    ("ai_budget_ok: 1", "ai_budget_ok"),
])
def test_bad_loop_config(tmp_path, extra, key):
    with pytest.raises(ValueError, match=key):
        seo_config.load_config(_write_config(tmp_path, extra))


def test_paid_battery_stops_before_planning(tmp_path, capsys):
    import ai_visibility

    path = _write_config(tmp_path)
    assert ai_visibility.main([
        "--config", str(path), "--prompts", "unused", "--log", "unused", "--out", "unused",
    ]) == 1
    assert "ai_budget_ok" in capsys.readouterr().err
