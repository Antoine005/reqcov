"""Per-spec scopes (GitHub Spec Kit) and requirement drift detection (issue #4)."""
import json
import os
import shutil

from reqcov.cli import main
from reqcov.config import Config
from reqcov.coverage import analyze
from reqcov.drift import normalize
from reqcov.report import to_json

EXAMPLES = os.path.join(os.path.dirname(__file__), "..", "examples")

AUTH = "- **FR-001**: System MUST lock an account after five consecutive failed sign-in attempts.\n"
BILLING = "- **FR-001**: System MUST compute an invoice total as the sum of its line items.\n"
JUNIT = (
    '<testsuite><testcase classname="tests.test_auth" name="test_lockout"/>'
    '<testcase classname="tests.test_billing" name="test_invoice_total">'
    '<failure message="wrong total"/></testcase></testsuite>'
)


def _project(tmp_path, scoped=True, auth_test=None, billing_test=None, extra=""):
    (tmp_path / "specs" / "001-user-auth").mkdir(parents=True)
    (tmp_path / "specs" / "002-billing").mkdir(parents=True)
    (tmp_path / "specs" / "001-user-auth" / "spec.md").write_text("## Requirements\n\n" + AUTH)
    (tmp_path / "specs" / "002-billing" / "spec.md").write_text("## Requirements\n\n" + BILLING)
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_auth.py").write_text(
        auth_test or '@pytest.mark.req("001-user-auth/FR-001")\ndef test_lockout():\n    pass\n'
    )
    (tmp_path / "tests" / "test_billing.py").write_text(
        billing_test or '@pytest.mark.req("002-billing/FR-001")\ndef test_invoice_total():\n    pass\n'
    )
    (tmp_path / "junit.xml").write_text(JUNIT)
    req = '  - path: specs/*/spec.md\n    scope: "{dir}"\n' if scoped else "  - specs/*/spec.md\n"
    (tmp_path / "reqcov.yml").write_text(
        f"requirements:\n{req}tests: [tests/*.py]\njunit: [junit.xml]\nreport: {{formats: []}}\n{extra}"
    )
    return Config.load(root=str(tmp_path))


def _codes(report):
    return [f.code for f in report.findings]


# --------------------------------------------------------------------------- scopes

def test_issue_4_without_scopes_ids_collide(tmp_path):
    """The reproduction from issue #4: FR-001 twice, the auth requirement shows the billing failure."""
    rep = analyze(_project(tmp_path, scoped=False, auth_test='@pytest.mark.req("FR-001")\ndef test_lockout():\n    pass\n',
                           billing_test='@pytest.mark.req("FR-001")\ndef test_invoice_total():\n    pass\n'))
    assert "DUPLICATE_ID" in _codes(rep)
    assert rep.requirements["FR-001"].verification_status == "failing"


def test_scoped_ids_keep_features_apart(tmp_path):
    rep = analyze(_project(tmp_path))
    assert "DUPLICATE_ID" not in _codes(rep)
    auth, billing = rep.requirements["001-user-auth/FR-001"], rep.requirements["002-billing/FR-001"]
    assert auth.verification_status == "verified"
    assert billing.verification_status == "failing"
    assert (auth.requirement.scope, auth.requirement.local_id, auth.requirement.level) == ("001-user-auth", "FR-001", "FR")
    failed = [f for f in rep.findings if f.code == "TEST_FAILED"]
    assert len(failed) == 1 and failed[0].message.startswith("002-billing/FR-001")


def test_declared_scope_resolves_short_ids(tmp_path):
    auth = 'pytestmark = pytest.mark.spec("001-user-auth")\n\n@pytest.mark.req("FR-001")\ndef test_lockout():\n    pass\n'
    billing = '# @spec 002-billing\n\n# @verifies FR-001\ndef test_invoice_total():\n    pass\n'
    rep = analyze(_project(tmp_path, auth_test=auth, billing_test=billing))
    assert not rep.unknown_ids and not rep.ambiguous_ids
    assert rep.requirements["001-user-auth/FR-001"].verification_status == "verified"
    assert rep.requirements["002-billing/FR-001"].verification_status == "failing"
    assert rep.requirements["001-user-auth/FR-001"].tests[0].req_id == "001-user-auth/FR-001"


def test_scope_map_declares_a_scope(tmp_path):
    cfg = _project(tmp_path, auth_test='@pytest.mark.req("FR-001")\ndef test_lockout():\n    pass\n',
                   extra='scope_map:\n  "tests/test_auth.py": 001-user-auth\n')
    rep = analyze(cfg)
    assert rep.requirements["001-user-auth/FR-001"].verification_status == "verified"


def test_short_id_in_several_scopes_is_ambiguous_never_guessed(tmp_path):
    rep = analyze(_project(tmp_path, billing_test='@pytest.mark.req("FR-001")\ndef test_invoice_total():\n    pass\n'))
    amb = [f for f in rep.findings if f.code == "AMBIGUOUS_ID"]
    assert len(amb) == 1 and amb[0].severity == "error"
    assert "001-user-auth/FR-001, 002-billing/FR-001" in amb[0].message
    assert not rep.requirements["002-billing/FR-001"].tests  # not attached anywhere
    assert to_json(rep)["ambiguous_ids"][0]["candidates"] == ["001-user-auth/FR-001", "002-billing/FR-001"]


def test_short_id_defined_in_one_scope_resolves(tmp_path):
    cfg = _project(tmp_path)
    (tmp_path / "specs" / "002-billing" / "spec.md").write_text("- **FR-002**: Totals MUST be rounded.\n")
    (tmp_path / "tests" / "test_billing.py").write_text('@pytest.mark.req("FR-002")\ndef test_round():\n    pass\n')
    rep = analyze(cfg)
    assert rep.requirements["002-billing/FR-002"].has_test and not rep.ambiguous_ids


def test_declared_scope_is_never_left_for_another(tmp_path):
    auth = '# @spec 001-user-auth\n# @req FR-009\ndef test_lockout():\n    pass\n'
    rep = analyze(_project(tmp_path, auth_test=auth))
    unknown = [f for f in rep.findings if f.code == "UNKNOWN_ID"]
    assert len(unknown) == 1 and "FR-009" in unknown[0].message


def test_file_declaring_two_scopes_is_reported(tmp_path):
    auth = '# @spec 001-user-auth\n# @spec 002-billing\n@pytest.mark.req("001-user-auth/FR-001")\ndef test_lockout():\n    pass\n'
    rep = analyze(_project(tmp_path, auth_test=auth))
    assert "SCOPE_CONFLICT" in _codes(rep)


def test_coverage_json_scope_keys_are_additive(tmp_path):
    data = to_json(analyze(_project(tmp_path)))
    assert data["schema"] == 1
    req = next(r for r in data["requirements"] if r["id"] == "001-user-auth/FR-001")
    assert (req["scope"], req["local_id"], req["level"]) == ("001-user-auth", "FR-001", "FR")
    unscoped = to_json(analyze(_cfg_example("pytest-project")))
    assert "scope" not in unscoped["requirements"][0] and "ambiguous_ids" not in unscoped
    assert "drift" not in unscoped["requirements"][0] and "suspect" not in unscoped["summary"]


def _cfg_example(name):
    cfg = Config.load(root=os.path.join(EXAMPLES, name))
    cfg.report.formats = []
    return cfg


# --------------------------------------------------------------------------- drift

def test_normalize_ignores_formatting_only():
    a = normalize("", "- **FR-1**: System MUST lock an account\nafter *five* attempts.")
    b = normalize("", "* FR-1: System MUST lock an account after five   attempts.")
    assert a == b
    assert normalize("", "lock after five") != normalize("", "lock after three")
    assert normalize("", "the max_attempts setting") == "the max_attempts setting"


def _drift_project(tmp_path, extra=""):
    _project(tmp_path, extra="drift:\n  file: reqcov-confirmed.yml\n" + extra)
    return str(tmp_path)


def _check(root):
    return main(["check", "--root", root, "--no-report", "-q"])


def test_wording_change_makes_a_requirement_suspect(tmp_path, capsys):
    root = _drift_project(tmp_path)
    (tmp_path / "junit.xml").write_text(JUNIT.replace('<failure message="wrong total"/>', ""))
    assert main(["confirm", "--all", "--root", root]) == 0
    assert _check(root) == 0

    spec = tmp_path / "specs" / "001-user-auth" / "spec.md"
    spec.write_text(spec.read_text().replace("five", "three"))  # the tests still pass
    rep = analyze(Config.load(root=root))
    suspect = [f for f in rep.findings if f.code == "SUSPECT"]
    assert len(suspect) == 1 and suspect[0].severity == "error"
    assert "001-user-auth/FR-001" in suspect[0].message and "five" in suspect[0].message
    assert rep.requirements["002-billing/FR-001"].drift == "confirmed"
    assert to_json(rep)["summary"]["suspect"] == 1
    assert _check(root) == 1

    capsys.readouterr()
    assert main(["confirm", "001-user-auth/FR-001", "--root", root]) == 0
    assert "confirmed 1" in capsys.readouterr().out
    assert "three consecutive" in (tmp_path / "reqcov-confirmed.yml").read_text()
    assert _check(root) == 0


def test_formatting_change_is_not_suspect(tmp_path):
    root = _drift_project(tmp_path)
    main(["confirm", "--all", "--root", root])
    spec = tmp_path / "specs" / "001-user-auth" / "spec.md"
    spec.write_text(spec.read_text().replace("after five consecutive", "after *five*\n  consecutive"))
    rep = analyze(Config.load(root=root))
    assert rep.requirements["001-user-auth/FR-001"].drift == "confirmed"


def test_confirm_writes_nothing_when_nothing_changed(tmp_path, capsys):
    root = _drift_project(tmp_path)
    main(["confirm", "--all", "--root", root])
    path = tmp_path / "reqcov-confirmed.yml"
    path.write_text(path.read_text().replace("# Requirements confirmed", "# Hand-edited comment. Requirements confirmed"))
    before = path.read_text()
    capsys.readouterr()
    assert main(["confirm", "--all", "--root", root]) == 0
    assert "nothing to confirm" in capsys.readouterr().out
    assert path.read_text() == before


def test_unconfirmed_and_removed_requirements(tmp_path):
    root = _drift_project(tmp_path)
    rep = analyze(Config.load(root=root))
    new = [f for f in rep.findings if f.code == "UNCONFIRMED"]
    assert len(new) == 2 and all(f.severity == "info" for f in new)

    root = str(tmp_path)
    (tmp_path / "reqcov.yml").write_text((tmp_path / "reqcov.yml").read_text() + "rules: {fail_on_unconfirmed: true}\n")
    assert all(f.severity == "error" for f in analyze(Config.load(root=root)).findings if f.code == "UNCONFIRMED")

    main(["confirm", "--all", "--root", root])
    shutil.rmtree(tmp_path / "specs" / "002-billing")
    rep = analyze(Config.load(root=root))
    assert rep.stale_confirmations == ["002-billing/FR-001"]
    assert "CONFIRMED_REMOVED" in _codes(rep)
    main(["confirm", "--all", "--root", root])
    assert "002-billing" not in (tmp_path / "reqcov-confirmed.yml").read_text()


def test_confirm_command_errors(tmp_path, capsys):
    _project(tmp_path)
    assert main(["confirm", "--all", "--root", str(tmp_path)]) == 2  # drift is off
    root = _drift_project(tmp_path / "d")
    assert main(["confirm", "--root", root]) == 2  # no ids
    assert main(["confirm", "FR-001", "--root", root]) == 1  # ambiguous short id
    assert "several scopes" in capsys.readouterr().err
    assert main(["confirm", "FR-777", "--root", root]) == 1
    assert not os.path.exists(os.path.join(root, "reqcov-confirmed.yml"))


def test_malformed_confirmation_file_is_an_error(tmp_path):
    root = _drift_project(tmp_path)
    (tmp_path / "reqcov-confirmed.yml").write_text("requirements: [1, 2]\n")
    assert "CONFIRMED_FILE" in _codes(analyze(Config.load(root=root)))


# --------------------------------------------------------------------------- example

def test_speckit_example_is_clean():
    rep = analyze(_cfg_example("speckit-project"))
    assert not rep.errors, [f.message for f in rep.errors]
    assert len(rep.requirements) == 6 and rep.counts()["verified"] == 6
    assert rep.drift_counts() == {"suspect": 0, "unconfirmed": 0}
    data = json.loads(json.dumps(to_json(rep)))
    assert {r["local_id"] for r in data["requirements"]} == {"FR-001", "FR-002", "SC-001"}
