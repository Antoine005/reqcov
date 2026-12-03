import os
import re
import textwrap

import pytest

from reqcov.cli import main
from reqcov.config import Config
from reqcov.coverage import analyze
from reqcov.junit import parse_junit
from reqcov.links import scan_files
from reqcov.report import render_markdown, to_json
from reqcov.requirements import parse_markdown, parse_yaml

ID = r"[A-Z][A-Z0-9_]*-\d+"
EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "examples")


# --------------------------------------------------------------------------- parsers

def test_markdown_headings_and_metadata():
    text = textwrap.dedent(
        """
        # Doc
        ## SRS-1 — Title one
        Body line.
        Parent: SYS-1, SYS-2
        Verification: analysis
        Status: draft
        Tags: safety, ui
        ### [SRS-2] Title two
        **Parent:** SYS-1
        ## Not a requirement
        text
        **SRS-3**: bold form
        - SRS-4: list form. Verification: inspection. Parent: SRS-1
        """
    )
    reqs = {r.id: r for r in parse_markdown("f.md", text, re.compile(ID), [])}
    assert set(reqs) == {"SRS-1", "SRS-2", "SRS-3", "SRS-4"}
    r1 = reqs["SRS-1"]
    assert r1.title == "Title one" and r1.text == "Body line."
    assert r1.parents == ["SYS-1", "SYS-2"] and r1.verification == "analysis"
    assert r1.status == "draft" and r1.tags == ["safety", "ui"] and r1.level == "SRS"
    assert reqs["SRS-2"].parents == ["SYS-1"] and reqs["SRS-2"].title == "Title two"
    assert reqs["SRS-3"].title == "bold form"
    assert reqs["SRS-4"].verification == "inspection" and reqs["SRS-4"].parents == ["SRS-1"]
    assert reqs["SRS-4"].title == "list form"


def test_yaml_list_and_doorstop_forms():
    lst = "requirements:\n  - id: HLR-1\n    title: A\n    parent: SYS-9\n  - id: HLR-2\n    text: B text\n    verification: none\n"
    reqs = parse_yaml("r.yml", lst, re.compile(ID), [])
    assert [r.id for r in reqs] == ["HLR-1", "HLR-2"]
    assert reqs[0].parents == ["SYS-9"] and reqs[1].verification == "none" and reqs[1].title == "B text"

    doorstop = "active: true\nderived: false\nlevel: 1.2\nlinks:\n- SYS001: abc123\nnormative: true\ntext: |\n  The thing shall work.\n"
    reqs = parse_yaml("REQ001.yml", doorstop, re.compile(r"[A-Z]+\d+"), [])
    assert len(reqs) == 1 and reqs[0].id == "REQ001" and reqs[0].parents == ["SYS001"]
    assert reqs[0].title == "The thing shall work."


def test_marker_scanning(tmp_path):
    (tmp_path / "t.py").write_text(
        textwrap.dedent(
            """
            @pytest.mark.req("SRS-1", "SRS-2")
            def test_a():
                pass

            # @verifies SRS-3
            def test_b():
                pass

            def test_c():
                # @req SRS-4
                assert True
            """
        )
    )
    (tmp_path / "s.c").write_text("/* @implements SRS-1 */\nvoid f(void) {}\n")
    refs = scan_files(str(tmp_path), ["t.py"], "test", ["req", "verifies", "implements"], ID)
    got = {(r.req_id, r.symbol) for r in refs}
    assert got == {("SRS-1", "test_a"), ("SRS-2", "test_a"), ("SRS-3", "test_b"), ("SRS-4", "test_c")}
    src = scan_files(str(tmp_path), ["s.c"], "source", ["req", "verifies", "implements"], ID)
    assert [(r.req_id, r.symbol, r.kind) for r in src] == [("SRS-1", "f", "source")]


def test_junit_parsing(tmp_path):
    p = tmp_path / "j.xml"
    p.write_text(
        '<testsuites><testsuite name="s"><testcase classname="m" name="test_a"/>'
        '<testcase classname="m" name="test_b"><failure message="boom"/></testcase>'
        '<testcase classname="m" name="test_c"><skipped/></testcase></testsuite></testsuites>'
    )
    res = {r.name: r.status for r in parse_junit(str(p))}
    assert res == {"test_a": "passed", "test_b": "failed", "test_c": "skipped"}


# --------------------------------------------------------------------------- end to end

def _cfg(root, **rules):
    cfg = Config.load(root=root)
    for k, v in rules.items():
        setattr(cfg.rules, k, v)
    cfg.report.formats = []
    return cfg


@pytest.mark.parametrize(
    ("threshold", "junit", "expected"),
    [
        ("100", None, 1),
        ("100", "<testsuite>", 1),
        ("100", '<testsuite tests="0"/>', 1),
        ("100", '<testsuite><testcase name="test_output"/></testsuite>', 0),
        ("null", None, 0),
        ("0", None, 0),
    ],
    ids=["missing", "malformed", "empty", "verified", "static-only", "zero-threshold"],
)
def test_check_verification_threshold(tmp_path, capsys, threshold, junit, expected):
    (tmp_path / "requirements.md").write_text("## REQ-1 Correct output\n")
    (tmp_path / "test_output.py").write_text(
        '# @verifies REQ-1\ndef test_output():\n    assert True\n'
    )
    (tmp_path / "reqcov.yml").write_text(
        "requirements: [requirements.md]\n"
        "tests: [test_output.py]\n"
        "junit: [result.xml]\n"
        f"rules: {{min_test_coverage: 100, min_verified: {threshold}}}\n"
        "report: {formats: []}\n"
    )
    if junit is not None:
        (tmp_path / "result.xml").write_text(junit)

    assert main(["check", "--root", str(tmp_path)]) == expected
    output = capsys.readouterr()
    assert ("no JUnit test results were loaded" in output.out + output.err) == bool(expected)


def test_pytest_example_has_intentional_gap():
    root = os.path.join(EXAMPLES, "pytest-project")
    rep = analyze(_cfg(root))
    s = to_json(rep)["summary"]
    assert s["total"] == 8 and s["uncovered"] == 1 and s["n/a"] == 2
    assert rep.requirements["SRS-13"].verification_status == "uncovered"
    assert rep.requirements["SRS-12"].verification_status == "verified"  # parametrised test matched
    assert len(rep.requirements["SRS-12"].results) == 4
    assert [t.name for t in rep.orphan_tests] == ["test_default_setpoint"]
    assert {f.code for f in rep.errors} == {"COVERAGE"}
    assert rep.requirements["SRS-10"].sources[0].symbol == "update"
    assert "SRS-10" in rep.requirements["SYS-1"].children


def test_ceedling_example_propagates_failure():
    root = os.path.join(EXAMPLES, "ceedling-unity")
    rep = analyze(_cfg(root))
    assert rep.test_coverage_pct() == 100.0
    assert rep.requirements["LLR-12"].verification_status == "failing"
    assert rep.requirements["HLR-2"].verification_status == "failing"
    assert {f.code for f in rep.errors} == {"TEST_FAILED"}
    md = render_markdown(rep)
    assert md.startswith("<!-- reqcov -->") and "TEST_FAILED" in md


def test_googletest_example_passes():
    root = os.path.join(EXAMPLES, "googletest")
    rep = analyze(_cfg(root))
    assert not rep.errors
    assert rep.requirements["SWR-2"].results[0].full_name == "RingBuffer::PushOnFullFails"
    assert rep.requirements["SWR-4"].verification_status == "n/a"


def test_rules_unknown_id_and_orphans(tmp_path):
    (tmp_path / "reqs.md").write_text("## R-1 — a\n## R-2 — b\n")
    (tmp_path / "test_x.py").write_text("# @req R-1, R-9\ndef test_x():\n    pass\n")
    cfg = Config.from_dict({"requirements": ["reqs.md"], "tests": ["test_*.py"], "sources": [], "rules": {"min_test_coverage": 50}}, root=str(tmp_path))
    cfg.report.formats = []
    rep = analyze(cfg)
    assert [u.req_id for u in rep.unknown_ids] == ["R-9"]
    assert {f.code for f in rep.errors} == {"UNKNOWN_ID"}
    assert rep.test_coverage_pct() == 50.0


def test_cli_writes_reports_and_exit_codes(tmp_path, capsys):
    root = os.path.join(EXAMPLES, "googletest")
    out = tmp_path / "rep"
    assert main(["check", "--root", root, "--out", str(out), "-q"]) == 0
    assert {p.name for p in out.iterdir()} == {"index.html", "matrix.csv", "coverage.json", "summary.md"}
    html = (out / "index.html").read_text()
    assert "Traceability matrix" in html and "SWR-1" in html
    root2 = os.path.join(EXAMPLES, "pytest-project")
    assert main(["check", "--root", root2, "--out", str(tmp_path / "rep2"), "-q"]) == 1
    assert main(["report", "--root", root2, "--out", str(tmp_path / "rep3"), "-q"]) == 0


def test_cli_init(tmp_path):
    assert main(["init", "--root", str(tmp_path)]) == 0
    assert (tmp_path / "reqcov.yml").exists()
    cfg = Config.load(root=str(tmp_path))
    assert cfg.rules.require_parent_for == ["SRS"]


# --------------------------------------------------------------------------- delta

def _baseline_of(root):
    return to_json(analyze(_cfg(root)))


def test_delta_detects_regression_improvement_added_removed(tmp_path):
    from reqcov.delta import compute_delta

    root = os.path.join(EXAMPLES, "pytest-project")
    rep = analyze(_cfg(root))
    base = _baseline_of(root)
    same = compute_delta(rep, base)
    assert same.pct_change == 0 and not same.has_changes

    # simulate a base where SRS-13 had a test, SRS-11 had none, SRS-99 existed and SRS-14 did not
    for r in base["requirements"]:
        if r["id"] == "SRS-13":
            r["status"] = "covered"
        if r["id"] == "SRS-11":
            r["status"] = "uncovered"
    base["requirements"] = [r for r in base["requirements"] if r["id"] != "SRS-14"]
    base["requirements"].append({"id": "SRS-99", "title": "gone", "status": "covered"})
    base["summary"]["test_coverage_pct"] = 100.0
    base["git_sha"] = "abc1234"
    d = compute_delta(rep, base)
    assert [c.req_id for c in d.regressed] == ["SRS-13"]
    assert [c.req_id for c in d.improved] == ["SRS-11"]
    assert [c.req_id for c in d.added] == ["SRS-14"]
    assert [c.req_id for c in d.removed] == ["SRS-99"]
    assert d.pct_change < 0 and d.base_sha == "abc1234"

    rep.delta = d
    md = render_markdown(rep)
    assert "▼" in md and "vs `abc1234`" in md and "Regressed (1)" in md
    js = to_json(rep)["delta"]
    assert js["regressed"][0]["req_id"] == "SRS-13" and js["base_sha"] == "abc1234"


def test_delta_ignores_results_missing_on_one_side():
    from reqcov.delta import compute_delta

    root = os.path.join(EXAMPLES, "pytest-project")
    rep = analyze(_cfg(root))  # with JUnit: SRS-10/11/12 verified
    # a base analysed from git has no results: its tested requirements are only "covered"
    static = _baseline_of(root)
    for r in static["requirements"]:
        if r["status"] == "verified":
            r["status"] = "covered"
    assert not compute_delta(rep, static).has_changes
    # both sides with results: verified -> failing is a real change and is reported
    base = _baseline_of(root)
    for r in base["requirements"]:
        if r["id"] == "SRS-10":
            r["status"] = "failing"
    d = compute_delta(rep, base)
    assert [(c.req_id, c.before, c.after) for c in d.other] == [("SRS-10", "failing", "verified")]


def test_delta_rules_warn_or_fail(tmp_path):
    from reqcov.coverage import evaluate_rules
    from reqcov.delta import compute_delta

    root = os.path.join(EXAMPLES, "pytest-project")
    base = _baseline_of(root)
    for r in base["requirements"]:
        if r["id"] == "SRS-13":
            r["status"] = "covered"
    base["summary"]["test_coverage_pct"] = 100.0

    cfg = _cfg(root, min_test_coverage=0)
    rep = analyze(cfg, evaluate=False)
    rep.delta = compute_delta(rep, base)
    evaluate_rules(rep, cfg)
    assert {f.code for f in rep.warnings} >= {"REGRESSION", "COVERAGE_DROP"} and not rep.errors

    cfg = _cfg(root, min_test_coverage=0, fail_on_coverage_drop=True)
    rep = analyze(cfg, evaluate=False)
    rep.delta = compute_delta(rep, base)
    evaluate_rules(rep, cfg)
    assert {f.code for f in rep.errors} == {"REGRESSION", "COVERAGE_DROP"}


def test_cli_baseline_file_and_bad_baseline(tmp_path, capsys):
    import json

    root = os.path.join(EXAMPLES, "googletest")
    base = tmp_path / "base.json"
    base.write_text(json.dumps(_baseline_of(root)))
    out = tmp_path / "rep"
    assert main(["check", "--root", root, "--out", str(out), "--baseline", str(base), "-q"]) == 0
    assert json.loads((out / "coverage.json").read_text())["delta"]["test_coverage_change"] == 0
    # an unreadable baseline is reported and skipped, never fatal
    assert main(["check", "--root", root, "--out", str(tmp_path / "rep2"), "--baseline", str(tmp_path / "nope.json"), "-q"]) == 0
    assert "delta skipped" in capsys.readouterr().err


def test_baseline_from_git(tmp_path):
    import subprocess

    from reqcov.delta import baseline_from_git

    def git(*a):
        subprocess.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.com")
    git("config", "user.name", "t")
    (tmp_path / "reqs.md").write_text("## R-1 — a\n## R-2 — b\n")
    (tmp_path / "test_x.py").write_text("# @req R-1\ndef test_x():\n    pass\n")
    (tmp_path / "reqcov.yml").write_text("requirements: [reqs.md]\ntests: ['test_*.py']\nsources: []\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    # working tree now covers both: the delta against HEAD must show R-2 improved
    (tmp_path / "test_x.py").write_text("# @req R-1, R-2\ndef test_x():\n    pass\n")
    cfg = Config.load(root=str(tmp_path))
    cfg.report.formats = []
    base = baseline_from_git(cfg, "HEAD")
    assert base["summary"]["test_coverage_pct"] == 50.0
    rep = analyze(cfg)
    from reqcov.delta import compute_delta

    d = compute_delta(rep, base)
    assert [c.req_id for c in d.improved] == ["R-2"] and d.pct_change == 50.0
    with pytest.raises(RuntimeError):
        baseline_from_git(cfg, "no-such-ref")
