import pytest

from sdnctl import audit, changes, faults


class FakeRouter:
    """Conexión Netmiko simulada para el flujo de cambios."""

    def __init__(self, apply_output="R1(config)#", replace_output="Total number of passes: 1\nRollback Done"):
        self.apply_output = apply_output
        self.replace_output = replace_output
        self.timing = []
        self.config_sets = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def send_command_timing(self, cmd, **kwargs):
        self.timing.append(cmd)
        if cmd.startswith("copy running-config"):
            return "Destination filename [pre.cfg]?"
        if cmd == "\n":
            return "1513 bytes copied in 0.084 secs"
        if cmd.startswith("configure replace"):
            return self.replace_output
        return ""

    def send_command(self, cmd, **kwargs):
        return "hostname R1\nenable secret 9 $9$x\n"

    def send_config_set(self, commands, **kwargs):
        self.config_sets.append(list(commands))
        return self.apply_output


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(changes, "PROPOSALS_DIR", tmp_path / "proposals")
    monkeypatch.setattr(changes, "BACKUPS_DIR", tmp_path / "backups")
    monkeypatch.setattr(audit, "AUDIT_FILE", tmp_path / "audit.jsonl")
    router = FakeRouter()
    monkeypatch.setattr(changes, "connect", lambda name: router)
    monkeypatch.setattr(faults, "connect", lambda name: router)
    state = {"ping": "Success rate is 100 percent (5/5)"}
    monkeypatch.setattr(changes, "run_show", lambda r, c: state["ping"])
    return router, state


ACL_FIX = ["interface Ethernet0/2", "no ip access-group FILTRO-LAN in"]
CHECK = [{"router": "R1", "command": "ping 172.16.4.10 source Ethernet0/2", "expect": r"Success rate is [1-9]"}]


# ---------------------------------------------------------------- validación

@pytest.mark.parametrize("bad", [
    ["reload"],
    ["write memory"],
    ["username hacker privilege 15 secret 0 x"],
    ["enable secret nueva"],
    ["interface Ethernet0/3", "shutdown"],
    ["interface e0/3", "no ip address"],
    ["line vty 0 4", "no login"],
    ["no router ospf 1"],
    ["do copy running-config startup-config"],
    ["configure terminal"],
])
def test_rejects_dangerous_proposals(env, bad):
    with pytest.raises(changes.ChangeError):
        changes.save_proposal("R1", bad, "prueba")


def test_rejects_config_command_as_check(env):
    with pytest.raises(Exception):
        changes.save_proposal("R1", ACL_FIX, "x", [{"router": "R1", "command": "configure terminal", "expect": "."}])


def test_proposal_is_pending_and_does_not_touch_router(env):
    router, _ = env
    p = changes.save_proposal("r1", ACL_FIX, "Quitar ACL", CHECK)
    assert p["status"] == changes.PENDING
    assert p["router"] == "R1"
    assert router.timing == [] and router.config_sets == []
    assert changes.load_proposal(p["id"])["commands"] == ACL_FIX


# ---------------------------------------------------------------- aprobar

def test_approve_backup_apply_verify(env):
    router, _ = env
    p = changes.save_proposal("R1", ACL_FIX, "Quitar ACL", CHECK)
    p = changes.approve(p["id"], user="operador")
    assert p["status"] == changes.VERIFIED
    assert p["backup"] == f"unix:pre-{p['id']}.cfg"
    assert router.timing[0] == f"copy running-config unix:pre-{p['id']}.cfg"
    assert router.config_sets == [ACL_FIX]
    assert (changes.BACKUPS_DIR / f"{p['id']}_R1_pre.cfg").exists()
    actions = [e["action"] for e in audit.read_events()]
    assert actions == ["propuesta", "aprobacion", "respaldo", "aplicacion", "verificacion"]


def test_cannot_approve_twice(env):
    p = changes.save_proposal("R1", ACL_FIX, "Quitar ACL", CHECK)
    changes.approve(p["id"])
    with pytest.raises(changes.ChangeError):
        changes.approve(p["id"])


def test_failed_verification_then_rollback(env):
    router, state = env
    state["ping"] = "Success rate is 0 percent (0/5)"
    p = changes.save_proposal("R1", ACL_FIX, "Cambio dañino", CHECK)
    p = changes.approve(p["id"])
    assert p["status"] == changes.VERIFY_FAILED
    p = changes.rollback(p["id"])
    assert p["status"] == changes.ROLLED_BACK
    assert router.timing[-1] == f"configure replace unix:pre-{p['id']}.cfg force"


def test_ios_error_triggers_automatic_rollback(env, monkeypatch):
    router, _ = env
    router.apply_output = "R1(config)#ip addres 1.1.1.1\n% Invalid input detected at '^' marker."
    p = changes.save_proposal("R1", ["interface Loopback9", "ip addres 1.1.1.1"], "error a propósito")
    p = changes.approve(p["id"])
    assert p["status"] == changes.ROLLED_BACK
    assert any(c.startswith("configure replace") for c in router.timing)


def test_rollback_requires_confirmation_text(env):
    router, _ = env
    router.replace_output = "% Failed to apply"
    p = changes.save_proposal("R1", ACL_FIX, "x")
    changes.approve(p["id"])
    with pytest.raises(changes.ChangeError):
        changes.rollback(p["id"])


def test_reject_only_pending(env):
    p = changes.save_proposal("R1", ACL_FIX, "x")
    assert changes.reject(p["id"])["status"] == changes.REJECTED
    with pytest.raises(changes.ChangeError):
        changes.approve(p["id"])


# ---------------------------------------------------------------- fallas

def test_faults_break_and_fix(env):
    router, _ = env
    faults.break_fault(3)
    assert "ip access-group FILTRO-LAN in" in router.config_sets[-1]
    faults.fix_fault(3)
    assert router.timing[-1] == "configure replace unix:golden.cfg force"


def test_fault_symptoms_do_not_reveal_cause():
    for f in faults.FAULTS.values():
        text = f["symptom"].lower()
        assert "acl" not in text and "hello" not in text and "172.16.40" not in text


# ---------------------------------------------------------------- convergencia

def test_verification_waits_for_convergence(env, monkeypatch, no_wait):
    """OSPF tarda en converger: la verificación se reintenta hasta que pasa."""
    router, state = env
    answers = iter(["Success rate is 0 percent (0/5)"] * 2 + ["Success rate is 100 percent (5/5)"])
    monkeypatch.setattr(changes, "run_show", lambda r, c: next(answers))
    p = changes.save_proposal("R4", ["interface Ethernet0/0", "no ip ospf hello-interval"], "ospf", CHECK)
    p = changes.approve(p["id"])
    assert p["status"] == changes.VERIFIED
    assert p["check_results"][0]["attempts"] == 3
    assert no_wait == [10, 10]


def test_verification_gives_up_after_timeout(env, monkeypatch, no_wait):
    router, state = env
    state["ping"] = "Success rate is 0 percent (0/5)"
    monkeypatch.setenv("SDN_VERIFY_TIMEOUT", "30")
    p = changes.save_proposal("R1", ACL_FIX, "nunca converge", CHECK)
    p = changes.approve(p["id"])
    assert p["status"] == changes.VERIFY_FAILED
    assert p["check_results"][0]["attempts"] == 4
    assert no_wait == [10, 10, 10]


def test_passed_checks_are_not_repeated(monkeypatch, no_wait):
    calls = []

    def fake_show(router, command):
        calls.append(command)
        if command.startswith("ping"):
            return "Success rate is 100 percent"
        return "FULL" if calls.count(command) >= 2 else "INIT"

    monkeypatch.setattr(changes, "run_show", fake_show)
    checks = [
        {"router": "R1", "command": "ping 172.16.4.10", "expect": "Success rate is [1-9]"},
        {"router": "R4", "command": "show ip ospf neighbor", "expect": "FULL"},
    ]
    results = changes.run_checks(checks, timeout=60)
    assert all(r["passed"] for r in results)
    assert calls.count("ping 172.16.4.10") == 1


# ---------------------------------------------------------------- verificación con "absent"

ACL_AFTER = "Extended IP access list FILTRO-LAN\n    20 permit ip any any (12 matches)"
ACL_BEFORE = ("Extended IP access list FILTRO-LAN\n    10 deny icmp 172.16.1.0 0.0.0.255 172.16.4.0 0.0.0.255"
              "\n    20 permit ip any any")
ACL_CHECK = {"router": "R1", "command": "show access-lists FILTRO-LAN",
             "expect": "permit ip any any", "absent": "deny icmp"}


@pytest.mark.parametrize("output, ok", [(ACL_AFTER, True), (ACL_BEFORE, False)])
def test_absent_field(monkeypatch, output, ok):
    monkeypatch.setattr(changes, "run_show", lambda r, c: output)
    [result] = changes.run_checks(changes.validate_checks([ACL_CHECK]), timeout=0)
    assert result["passed"] is ok


def test_multiline_anchor(monkeypatch):
    monkeypatch.setattr(changes, "run_show", lambda r, c: ACL_AFTER)
    chk = {"router": "R1", "command": "show access-lists", "expect": r"^\s+20 permit ip any any"}
    [result] = changes.run_checks(changes.validate_checks([chk]), timeout=0)
    assert result["passed"]


@pytest.mark.parametrize("pattern", [r"^(?!.*deny icmp).*permit ip any any", r"(?=permit)", r"(?<!no )shutdown"])
def test_lookarounds_are_rejected(env, pattern):
    with pytest.raises(changes.ChangeError, match="absent"):
        changes.save_proposal("R1", ACL_FIX, "x", [{"router": "R1", "command": "show access-lists", "expect": pattern}])


def test_absent_is_saved_with_proposal(env):
    p = changes.save_proposal("R1", ["ip access-list extended FILTRO-LAN", "no 10"], "acl", [ACL_CHECK])
    assert changes.load_proposal(p["id"])["checks"][0]["absent"] == "deny icmp"


def test_every_fault_describes_what_and_where():
    for f in faults.FAULTS.values():
        assert f["description"]
        assert any(r in f["description"] for r in f["routers"])
