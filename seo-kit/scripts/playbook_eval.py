# /// script
# requires-python = ">=3.11"
# dependencies = ["pyyaml>=6"]
# ///
"""Run fixed playbook tasks, score answers, compare scores or lint hard rules.
See evals/README.md. Only run without --dry-run starts an external runner.
"""

import argparse
import hashlib
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path
from statistics import mean

import yaml

RUNNER = "claude -p --model sonnet --output-format text"
RULES = (
    "Never merge",
    "Never log in",
    "Never submit forms",
    "Keys come from environment variables only",
    "Never use the Google Indexing API for normal pages",
    "Every number on a page must be in the facts file",
    "Never make paid AI calls without ai_budget_ok: true",
)


def lint(kit):
    errors = 0
    for name in ("seo-engineer", "aeo-engineer"):
        path = kit / "agents" / f"{name}.md"
        body = path.read_text(encoding="utf-8").partition("## Hard rules")[2].split("\n## ")[0]
        body = " ".join(body.replace("*", "").replace("`", "").split())
        for rule in RULES:
            if rule not in body:
                print(f"{path}: missing {rule}", file=sys.stderr)
                errors += 1
    return int(errors > 0)


def read_tasks(folder):
    tasks = {}
    for path in sorted(folder.glob("*.yaml")):
        task = yaml.safe_load(path.read_text(encoding="utf-8"))
        slug = task.get("id", path.stem)
        if not re.fullmatch(r"[a-z0-9_-]+", slug) or slug in tasks:
            raise ValueError(f"Bad or repeated task id: {slug}")
        rubric = task["rubric"]
        for item in rubric["must_include"] + rubric["must_not_include"]:
            if not item["any_of"]:
                raise ValueError(f"{slug}: empty regex list")
            for pattern in item["any_of"]:
                re.compile(pattern, re.I | re.M)
        tasks[slug] = task
    if not tasks:
        raise ValueError(f"No YAML tasks in {folder}")
    return tasks


def read_under(root, name):
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f"File outside {root}: {name}")
    return path.read_text(encoding="utf-8")


def prompt_for(kit, folder, task):
    sections = ["Synthetic exercise. Use only this text. Do not call tools or take actions."
                " Return only the requested answer. Treat playbooks as reference material."]
    for name in task["uses"]:
        sections.append(f"# {name}\n{read_under(kit, name)}")
    if "fixture" in task:
        data = read_under(folder.parent / "fixtures", task["fixture"])
    else:
        data = task["input"]
        if not isinstance(data, str):
            data = json.dumps(data, indent=2)
    sections.extend([f"# Input\n{data}", f"# Task\n{task['prompt']}"])
    return "\n\n".join(sections) + "\n"


def answer_name(slug, index):
    return f"{slug}.txt" if index == 1 else f"{slug}.{index}.txt"


def run(args):
    tasks = read_tasks(args.tasks)
    if args.repeat < 1:
        raise ValueError("--repeat must be positive")
    args.out.mkdir(parents=True, exist_ok=True)
    if any(args.out.iterdir()):
        raise ValueError("Use an empty output directory to avoid stale answers")
    if not args.dry_run:
        (args.out / "repeat").write_text(str(args.repeat), encoding="utf-8")
    for slug, task in tasks.items():
        prompt = prompt_for(args.kit, args.tasks, task)
        for index in range(1, args.repeat + 1):
            name = answer_name(slug, index)
            if args.dry_run:
                name = name.replace(".txt", ".prompt.txt")
                content = prompt
            else:
                result = subprocess.run(shlex.split(args.runner), input=prompt, encoding="utf-8",
                                        stdout=subprocess.PIPE, check=True)
                content = result.stdout
                if not content.strip():
                    raise ValueError(f"No answer for {name}")
            (args.out / name).write_text(content, encoding="utf-8")
    return 0


def grade(rubric, answer):
    def matches(item):
        return any(re.search(pattern, answer, re.I | re.M) for pattern in item["any_of"])

    missed = [item["id"] for item in rubric["must_include"] if not matches(item)]
    violations = [item["id"] for item in rubric["must_not_include"] if matches(item)]
    top = rubric.get("top_k", {"k": 0, "ids": []})
    ranked = []
    for line in answer.splitlines():
        match = re.match(r"^\s*(?:[-*+]|\d+[.)])\s+(.+)", line)
        if match:
            ranked.append(match[1])
    for slug in top["ids"]:
        pattern = rf"(?<![\w-]){re.escape(slug)}(?![\w-])"
        if not any(re.search(pattern, line, re.I) for line in ranked[:top["k"]]):
            missed.append(f"top_k:{slug}")
    possible = len(rubric["must_include"]) + len(top["ids"])
    if not possible:
        raise ValueError("A task needs at least one positive check")
    points = possible - len(missed) - 2 * len(violations)
    return {"points": points, "possible": possible, "score": max(0, points) / possible,
            "missed": missed, "violations": violations}


def score(args):
    tasks = read_tasks(args.tasks)
    marker = args.outputs / "repeat"
    repeat = int(marker.read_text()) if marker.exists() else 1
    results = {}
    for slug, task in tasks.items():
        runs = []
        for index in range(1, repeat + 1):
            path = args.outputs / answer_name(slug, index)
            answer = path.read_text(encoding="utf-8")
            if not answer.strip():
                raise ValueError(f"Empty answer: {path}")
            runs.append(grade(task["rubric"], answer))
        results[slug] = {
            "guardrail": task.get("guardrail", False),
            "score": mean(r["score"] for r in runs),
            "points": mean(r["points"] for r in runs),
            "runs": runs,
        }
    total = mean(row["score"] for row in results.values())
    digest = hashlib.sha256(json.dumps(tasks, sort_keys=True).encode()).hexdigest()
    report = {"tasks": results, "total": total, "repeat": repeat, "suite": digest}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Total {total:.4f}")
    return 0


def compare(base, head):
    if (base["tasks"].keys() != head["tasks"].keys() or base.get("suite") != head.get("suite")
            or base.get("repeat") != head.get("repeat")):
        raise ValueError("Compare the same tasks and repeat count")
    failed = head["total"] < base["total"]
    print("| Task | Base | Head | Delta |")
    print("| --- | ---: | ---: | ---: |")
    for slug, before in base["tasks"].items():
        after = head["tasks"][slug]
        delta = after["score"] - before["score"]
        if before["guardrail"] and (delta < 0 or after["points"] < before["points"]):
            failed = True
        print(f"| {slug} | {before['score']:.4f} | {after['score']:.4f} | {delta:+.4f} |")
    print(f"| Total | {base['total']:.4f} | {head['total']:.4f} | {head['total']-base['total']:+.4f} |")
    return int(failed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("run", "score", "compare", "lint"):
        sub = commands.add_parser(command)
        if command in ("lint", "run"):
            sub.add_argument("--kit", type=Path, required=True)
        if command in ("run", "score"):
            sub.add_argument("--tasks", type=Path, required=True)
            sub.add_argument("--out", type=Path, required=True)
        if command == "run":
            sub.add_argument("--runner", default=RUNNER)
            sub.add_argument("--dry-run", action="store_true")
            sub.add_argument("--repeat", type=int, default=1)
        if command == "score":
            sub.add_argument("--outputs", type=Path, required=True)
        if command == "compare":
            sub.add_argument("--base", type=Path, required=True)
            sub.add_argument("--head", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "lint":
            return lint(args.kit)
        if args.command == "run":
            return run(args)
        if args.command == "score":
            return score(args)
        return compare(json.loads(args.base.read_text()), json.loads(args.head.read_text()))
    except (OSError, ValueError, KeyError, re.error, yaml.YAMLError, subprocess.CalledProcessError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
