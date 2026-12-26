# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""
Track site PRs in tracking/seo/fixes.jsonl. No network or credentials.
Use add, merged, live, check and summary. Each event has an id, kind and date.
Flat and no-data keep a merged fix active. Other verdicts end the check.

A proposed row with check_days ([14, 28, 56]) is measured once per day count
after the fix went live (or merged, if no live date is known), by the first
check on or after it. One check measures the oldest day still open, so a
missed week is late, not lost. The fix stays active until the last one has a
value. Rows can carry more fields (pages, before, why, expected, undo).

Metric key                         Snapshot field
crawl.issues.<code>                crawl.json issues[].code, filter url by --page
crawl.issues_total                 count issues, filter url by --page
lighthouse.<page>.lcp_ms           lighthouse.json results[].metrics.lcp_ms
lighthouse.<page>.performance      results[].scores.performance (points)
gsc.clicks / gsc.impressions        gsc.json summary.clicks / impressions
gsc.indexed_count                  summary.indexed (inspections that passed)
gsc.page.<path>.impressions        sum queries[].impressions for matching page
gsc.page.<path>.clicks             sum queries[].clicks for matching page, only
                                   this site's host (also position)
gsc.page.<path>.position           mean queries[].position, weighted by
                                   impressions (lower is better)
ai.<engine>.mention_rate           ai.json summary[engine].mention_rate
ai.<engine>.citation_rate          summary[engine].citation_rate
ai.mention_rate / ai.citation_rate mean weighted by calls minus failed

Use paths like /about. Lighthouse already picks the median run per form
factor. Use the median across matching form factors. Bing has no ledger key.
"""

import argparse
import json
import math
import re
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import median, mode
from urllib.parse import urlsplit

from seo_diff import load_snapshot
from site_crawl import SEVERITY

NOISE = {"crawl": 0, "lcp_ms": 1000, "performance": 5, "gsc": 0.10, "ai": 0.05}
ACTIONS = {"moved": "keep", "worse": "propose revert", "no-effect": "propose revert or drop"}


def path_of(url):
    parts = urlsplit(url)
    path = parts.path.rstrip("/") or "/"
    return path + ("?" + parts.query if parts.query else "")


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def day_counts(text):
    days = sorted({int(day) for day in text.split(",")})
    if days[0] < 1 or days[-1] > 365:
        raise ValueError("Use day counts from 1 to 365")
    return days


def valid_metric(key):
    if key.startswith("crawl.issues."):
        return key.removeprefix("crawl.issues.") in SEVERITY
    if key in ("crawl.issues_total", "gsc.clicks", "gsc.impressions", "gsc.indexed_count"):
        return True
    # Paths and engine names can contain dots, including model versions.
    return any(re.fullmatch(pattern, key) for pattern in (
        r"lighthouse\./\S*\.(?:performance|lcp_ms)",
        r"gsc\.page\./\S*\.(?:impressions|clicks|position)",
        r"ai\.(?:[\w:/-]+(?:\.[\w:/-]+)*\.)?(?:mention_rate|citation_rate)",
    ))


def metric_value(snapshot, key, page=None):
    """Missing fields, unknown keys and unreadable measurements have no value."""
    source, _, name = key.partition(".")
    doc = snapshot.get(source + ".json")
    if not isinstance(doc, dict):
        return None
    try:
        if source == "crawl":
            issues = doc["issues"]
            if not isinstance(issues, list):
                return None
            if page:
                target = path_of(page)
                issues = [row for row in issues if row.get("url") and path_of(row["url"]) == target]
            if name == "issues_total":
                return len(issues)
            code = name.removeprefix("issues.")
            if name.startswith("issues.") and code in SEVERITY:
                return sum(row.get("code") == code for row in issues)
        if source == "lighthouse":
            path, _, field = name.rpartition(".")
            group = {"performance": "scores", "lcp_ms": "metrics"}.get(field)
            if path and group:
                values = [row.get(group, {}).get(field) for row in doc["results"]
                          if (row.get("page") or row.get("url"))
                          and path_of(row.get("page") or row.get("url")) == path_of(path)]
                valid = [v for v in values if number(v)]
                return median(valid) if valid else None
        if source == "gsc":
            if name in ("clicks", "impressions", "indexed_count"):
                summary = doc["summary"]
                value = summary.get(name, summary.get("indexed") if name == "indexed_count" else None)
                return value if number(value) else None
            path, _, field = name.removeprefix("page.").rpartition(".")
            if name.startswith("page.") and path and field in ("impressions", "clicks", "position"):
                rows = [row for row in doc["queries"]
                        if row.get("page") and path_of(row["page"]) == path_of(path)]
                if field != "impressions":
                    # A domain property mixes subdomains. Count only this site:
                    # the host of most sitemap URLs (images can sit elsewhere).
                    # Impressions keep all hosts, as in every baseline so far.
                    hosts = [urlsplit(row["url"]).hostname for row in doc.get("inspect") or []]
                    rows = [row for row in rows if hosts and urlsplit(row["page"]).hostname == mode(hosts)]
                if not rows or not all(number(row[field]) for row in rows):
                    return None
                if field != "position":
                    return sum(row[field] for row in rows)
                shown = sum(row["impressions"] for row in rows)
                return round(sum(row["position"] * row["impressions"] for row in rows) / shown, 2) if shown else None
        if source == "ai":
            engine, dot, field = name.rpartition(".")
            if field not in ("mention_rate", "citation_rate") or (dot and not engine):
                return None
            summary = doc["summary"]
            if engine:
                value = summary[engine][field]
                return value if number(value) else None
            total = count = 0
            for row in summary.values():
                weight = row["calls"] - row.get("failed", 0)
                if weight > 0 and number(row.get(field)):
                    total += Decimal(str(row[field])) * weight
                    count += weight
            return float(total / count) if count else None
    except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
        return None
    return None


def verdict(fix, value):
    if value is None:
        return "no-data"
    key = fix["metric"]
    source = key.split(".")[0]
    field = key.rsplit(".", 1)[1]
    floor = NOISE[field if source == "lighthouse" else source]
    baseline = Decimal(str(fix["baseline"]))
    noise = Decimal(str(floor)) * (abs(baseline) if source == "gsc" else 1)
    if source == "gsc" and field == "position":
        noise = max(noise, Decimal(1))  # one place, so 1.0 to 1.2 isn't a fall
    delta = Decimal(str(value)) - baseline
    if abs(delta) <= noise:
        return "no-effect" if fix.get("flats", 0) >= 2 else "flat"
    return "moved" if (delta > 0) == (fix["target"] == "up") else "worse"


def read_fixes(ledger):
    fixes = {}
    if not ledger.exists():
        return fixes
    with ledger.open(encoding="utf-8") as stream:
        for line in stream:
            row = json.loads(line)
            event = row["event"]
            if event == "proposed":
                fixes[row["id"]] = {**row, "state": "open", "flats": 0}
                continue
            fix = fixes[row["id"]]
            if event in ("merged", "live"):
                fix["state"] = "merged"
                fix["start"] = row.get("date", fix.get("start"))
            elif event == "checked":
                result = row["verdict"]
                fix["flats"] = fix["flats"] + 1 if result == "flat" else 0
                fix["last"] = row
                if row.get("check_date") and result != "no-data":
                    fix.setdefault("measured", []).append(row["check_date"])
                if result in ACTIONS and row.get("final", True):
                    fix["state"] = result
            else:
                raise ValueError(f"Unknown event: {event}")
    return fixes


def append(ledger, row):
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(row, allow_nan=False) + "\n")


def table(headers, rows):
    def line(cells):
        return "| " + " | ".join(str(c).replace("|", r"\|").replace("\n", " ")
                                  if c is not None else "-" for c in cells) + " |"
    return "\n".join([line(headers), line(["---"] * len(headers)), *map(line, rows)]) + "\n"


def check_dates(fix):
    start = date.fromisoformat(fix["start"])
    return [(start + timedelta(days=n)).isoformat() for n in sorted(fix["check_days"])]


def check(args, fixes):
    snapshot = load_snapshot(args.snapshot)
    rows = []
    dated = re.fullmatch(r"\d{4}-\d\d-\d\d", args.snapshot.name)
    for fix in fixes:
        last = fix.get("last", {})
        # Replay the same dated report on a retry, even for terminal verdicts.
        retry = dated and Path(last.get("snapshot", "")).name == args.snapshot.name
        if retry and last["verdict"] != "no-data":
            rows.append(last)
            continue
        if fix["state"] != "merged":
            continue
        due = None
        if fix.get("check_days"):
            today = args.snapshot.name if dated else date.today().isoformat()
            # One snapshot fills one check day, and an old one fills none.
            if today < last.get("day", "") or today == last.get("day") and last["verdict"] != "no-data":
                continue
            dates = check_dates(fix)
            due = next((d for d in dates if d <= today and d not in fix.get("measured", [])), None)
            if not due:
                continue
        value = metric_value(snapshot, fix["metric"], fix.get("page"))
        if retry and value is None:
            rows.append(last)
            continue
        row = {k: fix[k] for k in ("id", "kind", "metric", "baseline", "target")}
        row.update(event="checked", date=date.today().isoformat(), snapshot=str(args.snapshot),
                   value=value, verdict=verdict(fix, value))
        if due:
            row.update(day=today, check_date=due, final=due == dates[-1])
            if row["verdict"] in ("flat", "no-effect"):
                row["verdict"] = "no-effect" if row["final"] else "flat"
        append(args.ledger, row)
        rows.append(row)
    fields = ("id", "metric", "baseline", "value", "verdict")
    report = table(fields, [[r[k] + (" (early)" if k == "verdict" and not r.get("final", True) else "")
                             if isinstance(r[k], str) else r[k] for k in fields] for r in rows])
    args.out.parent.mkdir(parents=True, exist_ok=True)
    output = json.dumps(rows, indent=2) + "\n" if args.out.suffix == ".json" else report
    args.out.write_text(output, encoding="utf-8")
    print(report, end="")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Record and check site fixes.")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("add", "merged", "live", "check", "summary"):
        sub = commands.add_parser(command)
        sub.add_argument("--ledger", required=True, type=Path)
        sub.add_argument("--kind", choices=("seo", "aeo"), required=command == "add")
        if command in ("add", "merged", "live"):
            sub.add_argument("--id", required=True)
        if command == "add":
            sub.add_argument("--pr", required=True)
            sub.add_argument("--metric", required=True)
            sub.add_argument("--baseline", type=float, required=True)
            sub.add_argument("--target", choices=("up", "down"), required=True)
            sub.add_argument("--page")
            sub.add_argument("--snapshot")
            sub.add_argument("--note")
            sub.add_argument("--check-days", type=day_counts, metavar="14,28,56",
                             help="measure only this many days after it goes live")
        if command in ("merged", "live"):
            sub.add_argument("--date", type=date.fromisoformat, default=date.today())
        if command == "check":
            sub.add_argument("--snapshot", required=True, type=Path)
            sub.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        fixes = read_fixes(args.ledger)
        selected = [f for f in fixes.values() if not args.kind or f["kind"] == args.kind]
        if args.command == "add":
            if args.id in fixes or not re.fullmatch(r"[a-zA-Z0-9_-]+", args.id):
                raise ValueError("Use a new fix slug")
            if not number(args.baseline):
                raise ValueError("Use a finite baseline")
            if not valid_metric(args.metric):
                raise ValueError(f"Unknown metric: {args.metric}")
            if args.snapshot is not None:
                value = metric_value(load_snapshot(Path(args.snapshot)), args.metric, args.page)
                if not number(value):
                    raise ValueError(f"No numeric snapshot value for {args.metric}")
            row = {k: v for k, v in vars(args).items()
                   if k not in ("ledger", "command") and v is not None}
            append(args.ledger, dict(row, event="proposed", date=date.today().isoformat()))
        elif args.command in ("merged", "live"):
            fix = fixes.get(args.id)
            states = ("open",) if args.command == "merged" else ("open", "merged")
            if fix not in selected or fix["state"] not in states:
                raise ValueError("Expected an open fix of this kind")
            append(args.ledger, dict(id=args.id, kind=fix["kind"], event=args.command, date=str(args.date)))
        elif args.command == "check":
            if args.out.resolve() == args.ledger.resolve():
                raise ValueError("Output must differ from ledger")
            check(args, selected)
        else:
            rows = [[f["id"], f["kind"], f["state"], ACTIONS.get(f["state"], ""), f["pr"]]
                    for f in selected]
            print(table(("id", "kind", "state", "action", "PR"), rows), end="")
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
