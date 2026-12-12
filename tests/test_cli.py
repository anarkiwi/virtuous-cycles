import json
import subprocess
import sys

import pytest

from virtuous_cycles import budget
from virtuous_cycles.cli import main

CONFIG = """
[[metric]]
name = "cost"
adapter = "json"
budget = "budgets/cost.json"
select = ["f*", "g"]
[metric.options]
file = "values.json"
path = "cost.*"

[[metric]]
name = "cov"
adapter = "json"
direction = "higher"
budget = "budgets/cov.json"
[metric.options]
file = "values.json"
path = "cov.*"
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    for var, val in {
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@t",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@t",
    }.items():
        monkeypatch.setenv(var, val)
    (tmp_path / "virtuous-cycles.toml").write_text(CONFIG)
    put(tmp_path, {"f1": 2, "f2": 4, "g": 1, "skip": 99}, {"a": 80})
    monkeypatch.chdir(tmp_path)
    return tmp_path


def put(root, cost, cov):
    (root / "values.json").write_text(json.dumps({"cost": cost, "cov": cov}))


def run(*argv):
    return main(["-q", *argv])


def git(root, *argv):
    return subprocess.run(
        ["git", "-C", str(root), *argv], check=True, capture_output=True, text=True
    )


def test_check_fails_until_budgeted(project, capsys):
    assert run("check") == 1
    assert "cost: f1: 2 has no budget" in capsys.readouterr().out
    assert run("tighten") == 0
    assert budget.load(project / "budgets/cost.json", "lower") == {
        "f1": 2,
        "f2": 4,
        "g": 1,
    }
    assert run("check") == 0
    assert capsys.readouterr().out.endswith("ok\n")


def test_regressions_and_ratchet(project, capsys):
    run("tighten")
    put(project, {"f1": 3, "f2": 1, "g": 1}, {"a": 70, "b": 5})
    capsys.readouterr()
    assert run("check") == 1
    out = capsys.readouterr().out
    assert "cost: f1: 3 worse than budget 2" in out
    assert "cov: a: 70 worse than budget 80" in out
    assert "cov: b: 5 has no budget" in out
    assert "f2" not in out
    put(project, {"f1": 2, "f2": 1}, {"a": 90})
    run("tighten")
    assert budget.load(project / "budgets/cost.json") == {"f1": 2, "f2": 1}
    assert budget.load(project / "budgets/cov.json") == {"a": 90}


def test_report(project, capsys):
    run("tighten")
    put(project, {"f1": 1, "f2": 5, "h": 0}, {"a": 80, "new": 1})
    capsys.readouterr()
    assert run("report", "--json") == 0
    status = {
        (r["metric"], r["key"]): r["status"]
        for r in json.loads(capsys.readouterr().out)
    }
    assert status == {
        ("cost", "f1"): "better",
        ("cost", "f2"): "worse",
        ("cost", "g"): "gone",
        ("cov", "a"): "ok",
        ("cov", "new"): "new",
    }
    assert run("-m", "cost", "report") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["metric", "key", "value", "budget", "status"]
    assert lines[3].split() == ["cost", "g", "-", "1", "gone"]
    assert len(lines) == 4


def test_check_against_ref(project, capsys):
    git(project, "init", "-q")
    run("check", "--against", "HEAD")
    assert "virtuous-cycles:" in capsys.readouterr().err
    run("tighten")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "budgets")
    assert run("check", "--against", "HEAD") == 0
    put(project, {"f1": 5, "f2": 4, "g": 1}, {"a": 80})
    run("tighten")
    data = json.loads((project / "budgets/cost.json").read_text())
    data["budgets"]["f1"] = 5
    (project / "budgets/cost.json").write_text(json.dumps(data))
    capsys.readouterr()
    assert run("check", "--against", "HEAD") == 1
    assert "cost: f1: budget loosened 2 -> 5 since HEAD" in capsys.readouterr().out
    assert run("check") == 0
    assert run("check", "--against", "no-such-ref") == 2


def test_check_against_direction_change_and_absent_file(project, capsys):
    git(project, "init", "-q")
    run("tighten")
    (project / "budgets/cov.json").write_text(budget.dumps({"a": 80}, "lower"))
    git(project, "add", "-A")
    git(project, "commit", "-qm", "budgets")
    (project / "budgets/cov.json").write_text(budget.dumps({"a": 80}, "higher"))
    capsys.readouterr()
    assert run("-m", "cov", "check", "--against", "HEAD") == 1
    assert "direction changed" in capsys.readouterr().out
    (project / "budgets/cost.json").rename(project / "budgets/cost2.json")
    (project / "virtuous-cycles.toml").write_text(
        CONFIG.replace("cost.json", "cost2.json")
    )
    assert run("-m", "cost", "check", "--against", "HEAD") == 0


def test_config_errors(tmp_path, capsys):
    assert main(["-c", str(tmp_path / "missing.toml"), "check"]) == 2
    (tmp_path / "virtuous-cycles.toml").write_text(
        CONFIG.replace('"json"', '"nope"', 1)
    )
    assert main(["-q", "-c", str(tmp_path / "virtuous-cycles.toml"), "report"]) == 2
    assert "unknown adapter 'nope'" in capsys.readouterr().err


def test_merge_driver_in_real_merge(project):
    git(project, "init", "-q", "-b", "main")
    git(
        project,
        "config",
        "merge.virtuous-cycles.driver",
        f"{sys.executable} -m virtuous_cycles.cli merge-driver %O %A %B %P",
    )
    (project / ".gitattributes").write_text("budgets/*.json merge=virtuous-cycles\n")
    path = project / "budgets/cost.json"
    budget.save(path, {"f1": 5, "f2": 5, "g": 5, "gone": 1}, "lower")
    git(project, "add", "-A")
    git(project, "commit", "-qm", "base")
    git(project, "checkout", "-qb", "side")
    budget.save(path, {"f1": 3, "f2": 5, "g": 4, "gone": 1, "side": 2}, "lower")
    git(project, "commit", "-qam", "side")
    git(project, "checkout", "-q", "main")
    budget.save(path, {"f1": 4, "f2": 2, "g": 5, "main": 7}, "lower")
    git(project, "commit", "-qam", "main")
    git(project, "merge", "-q", "--no-edit", "side")
    assert budget.load(path, "lower") == {
        "f1": 3,
        "f2": 2,
        "g": 4,
        "main": 7,
        "side": 2,
    }


def test_merge_driver_conflicts(tmp_path):
    base, ours, theirs = (tmp_path / n for n in ("o", "a", "b"))
    base.write_text("")
    ours.write_text(budget.dumps({"k": 1}, "lower"))
    theirs.write_text(budget.dumps({"k": 2}, "higher"))
    assert main(["merge-driver", str(base), str(ours), str(theirs)]) == 1
    theirs.write_text(budget.dumps({"k": 0, "j": 1}, "lower"))
    assert main(["merge-driver", str(base), str(ours), str(theirs), "x.json"]) == 0
    assert budget.load(ours, "lower") == {"k": 0, "j": 1}


def test_limits_fail_check_within_budget(project, capsys):
    run("tighten")
    with open(project / "virtuous-cycles.toml", "a", encoding="utf-8") as f:
        f.write('[metric.limits]\n"*" = 50\n"a" = 85\n')
    with open(project / "virtuous-cycles.toml", encoding="utf-8") as f:
        text = f.read()
    (project / "virtuous-cycles.toml").write_text(
        text.replace(
            'path = "cost.*"\n',
            'path = "cost.*"\n[metric.limits]\n"f*" = 3\n"f2" = 9\n',
        )
    )
    capsys.readouterr()
    assert run("check") == 1
    out = capsys.readouterr().out.splitlines()
    assert sorted(out) == [
        "cost: f2: 4 over limit 3",
        "cov: a: 80 over limit 85",
    ]
    assert run("report", "--json") == 0
    status = {
        (r["metric"], r["key"]): r["status"]
        for r in json.loads(capsys.readouterr().out)
    }
    assert status == {
        ("cost", "f1"): "ok",
        ("cost", "f2"): "over",
        ("cost", "g"): "ok",
        ("cov", "a"): "over",
    }
    put(project, {"f1": 2, "f2": 3, "g": 1}, {"a": 85})
    assert run("check") == 0


def tolerate(root, table):
    path = root / "virtuous-cycles.toml"
    text = path.read_text().replace(
        'path = "cost.*"\n', f'path = "cost.*"\n[metric.tolerance]\n{table}\n'
    )
    path.write_text(text)


def statuses(capsys):
    capsys.readouterr()
    assert run("report", "--json") == 0
    return {
        (r["metric"], r["key"]): r["status"]
        for r in json.loads(capsys.readouterr().out)
    }


def test_tolerance_glob_precedence_in_check_and_report(project, capsys):
    run("tighten")
    tolerate(project, '"f*" = 0.5\n"f2" = 0.25')
    put(project, {"f1": 3, "f2": 5, "g": 1}, {"a": 80})
    capsys.readouterr()
    assert run("check") == 0
    assert statuses(capsys) == {
        ("cost", "f1"): "ok",
        ("cost", "f2"): "ok",
        ("cost", "g"): "ok",
        ("cov", "a"): "ok",
    }
    put(project, {"f1": 4, "f2": 6, "g": 2}, {"a": 80})
    capsys.readouterr()
    assert run("check") == 1
    assert capsys.readouterr().out.splitlines() == [
        "cost: f1: 4 worse than budget 2",
        "cost: f2: 6 worse than budget 4",
        "cost: g: 2 worse than budget 1",
    ]


def test_tolerance_exact_bound_then_one_over(project, capsys):
    run("tighten")
    tolerate(project, '"f2" = 0.25')
    put(project, {"f1": 2, "f2": 5, "g": 1}, {"a": 80})
    capsys.readouterr()
    assert run("check") == 0
    put(project, {"f1": 2, "f2": 6, "g": 1}, {"a": 80})
    capsys.readouterr()
    assert run("check") == 1
    assert capsys.readouterr().out.splitlines() == ["cost: f2: 6 worse than budget 4"]


def test_tolerance_higher_direction(project, capsys):
    run("tighten")
    path = project / "virtuous-cycles.toml"
    path.write_text(
        path.read_text().replace(
            'path = "cov.*"\n', 'path = "cov.*"\n[metric.tolerance]\n"a" = 0.25\n'
        )
    )
    put(project, {"f1": 2, "f2": 4, "g": 1}, {"a": 60})
    capsys.readouterr()
    assert run("check") == 0
    put(project, {"f1": 2, "f2": 4, "g": 1}, {"a": 59})
    capsys.readouterr()
    assert run("check") == 1
    assert capsys.readouterr().out.splitlines() == ["cov: a: 59 worse than budget 80"]


def test_tighten_never_raises_budget_after_tolerated_rise(project):
    run("tighten")
    tolerate(project, '"f2" = 0.25')
    put(project, {"f1": 2, "f2": 5, "g": 1}, {"a": 80})
    assert run("tighten") == 0
    assert budget.load(project / "budgets" / "cost.json", "lower")["f2"] == 4
    assert run("check") == 0
    put(project, {"f1": 2, "f2": 6, "g": 1}, {"a": 80})
    assert run("check") == 1


def accept(root, entries):
    path = root / "virtuous-cycles.toml"
    path.write_text(
        CONFIG.replace(
            'budget = "budgets/cost.json"\n',
            'budget = "budgets/cost.json"\naccepted = "budgets/cost.accepted.json"\n',
        )
    )
    if entries is not None:
        (root / "budgets/cost.accepted.json").write_text(json.dumps(entries))


def loosen_f1(root, now):
    git(root, "init", "-q")
    run("tighten")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "budgets")
    put(root, {"f1": now, "f2": 4, "g": 1}, {"a": 80})
    data = json.loads((root / "budgets/cost.json").read_text())
    data["budgets"]["f1"] = now
    (root / "budgets/cost.json").write_text(json.dumps(data))


def test_accepted_loosening_passes(project, capsys):
    loosen_f1(project, 5)
    accept(project, {"f1": {"from": 2, "to": 5, "reason": "joins two arms"}})
    capsys.readouterr()
    assert run("check", "--against", "HEAD") == 0
    assert capsys.readouterr().out.splitlines() == [
        "cost: f1: budget loosened 2 -> 5, accepted: joins two arms",
        "ok",
    ]


@pytest.mark.parametrize(
    "entries,expected",
    [
        (
            {"f1": {"from": 2, "to": 4, "reason": "r"}},
            ["cost: f1: budget loosened 2 -> 5 since HEAD"],
        ),
        (
            {"f2": {"from": 4, "to": 5, "reason": "r"}},
            [
                "cost: f1: budget loosened 2 -> 5 since HEAD",
                "cost: f2: accepted loosening 4 -> 5 is stale against HEAD",
            ],
        ),
        (
            {"f1": {"from": 3, "to": 5, "reason": "r"}},
            [
                "cost: f1: budget loosened 2 -> 5 since HEAD",
                "cost: f1: accepted loosening 3 -> 5 is stale against HEAD",
            ],
        ),
        (None, ["cost: f1: budget loosened 2 -> 5 since HEAD"]),
    ],
)
def test_unaccepted_loosening_fails(project, capsys, entries, expected):
    loosen_f1(project, 5)
    accept(project, entries)
    capsys.readouterr()
    assert run("-m", "cost", "check", "--against", "HEAD") == 1
    assert capsys.readouterr().out.splitlines() == expected


def test_accepted_entry_stale_once_merged(project, capsys):
    loosen_f1(project, 5)
    accept(project, {"f1": {"from": 2, "to": 5, "reason": "r"}})
    git(project, "add", "-A")
    git(project, "commit", "-qm", "loosen")
    capsys.readouterr()
    assert run("-m", "cost", "check", "--against", "HEAD") == 1
    assert capsys.readouterr().out.splitlines() == [
        "cost: f1: accepted loosening 2 -> 5 is stale against HEAD"
    ]
    (project / "budgets/cost.accepted.json").write_text("{}")
    capsys.readouterr()
    assert run("-m", "cost", "check", "--against", "HEAD") == 0


def test_accepted_entry_stale_when_ref_lacks_budget(project, capsys):
    git(project, "init", "-q")
    (project / "README").write_text("x")
    git(project, "add", "README")
    git(project, "commit", "-qm", "init")
    run("tighten")
    accept(project, {"f1": {"from": 2, "to": 5, "reason": "r"}})
    capsys.readouterr()
    assert run("-m", "cost", "check", "--against", "HEAD") == 1
    assert capsys.readouterr().out.splitlines() == [
        "cost: f1: accepted loosening 2 -> 5 is stale against HEAD"
    ]
    accept(project, {})
    capsys.readouterr()
    assert run("-m", "cost", "check", "--against", "HEAD") == 0
