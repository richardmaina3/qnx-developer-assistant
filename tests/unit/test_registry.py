import pytest

from qnx_dev_assistant import registry as reg
from qnx_dev_assistant.spec import SafetyClass, ToolSpec


def fake(name, toolset="core", safety=SafetyClass.OBSERVE):
    return ToolSpec(name=name, toolset=toolset, description="d", safety=safety, factory=lambda ctx: None,
                    qnx_tooling=("pidin",), success_metric="m")


SPECS = [fake("qnx_doctor"), fake("qnx_build", safety=SafetyClass.BUILD), fake("qnx_run", safety=SafetyClass.DEPLOY),
         fake("qnx_wipe", "extras", SafetyClass.DESTRUCTIVE), fake("qnx_size", "extras", SafetyClass.OBSERVE)]


def names(env):
    return [s.name for s in reg.select(SPECS, env)]


def test_default_is_core_with_deploy_cap():
    assert names({}) == ["qnx_doctor", "qnx_build", "qnx_run"]


def test_all_and_default_keywords_and_destructive_off_by_default():
    assert "qnx_wipe" not in names({"QNX_TOOLSETS": "all"})
    assert set(names({"QNX_TOOLSETS": "all", "QNX_MAX_SAFETY": "destructive"})) == {s.name for s in SPECS}
    assert names({"QNX_TOOLSETS": "default"}) == names({})


def test_safety_cap_removes_higher_classes():
    assert names({"QNX_MAX_SAFETY": "observe"}) == ["qnx_doctor"]
    assert names({"QNX_MAX_SAFETY": "build"}) == ["qnx_doctor", "qnx_build"]


def test_exclude_and_extra_toolset():
    assert names({"QNX_EXCLUDE_TOOLS": "qnx_run"}) == ["qnx_doctor", "qnx_build"]
    assert names({"QNX_TOOLSETS": "core,extras"}) == ["qnx_doctor", "qnx_build", "qnx_run", "qnx_size"]


@pytest.mark.parametrize("env,fragment", [
    ({"QNX_TOOLSETS": "bogus"}, "unknown toolset 'bogus'"),
    ({"QNX_EXCLUDE_TOOLS": "qnx_nope"}, "unknown tool 'qnx_nope'"),
    ({"QNX_MAX_SAFETY": "root"}, "unknown safety class 'root'"),
    ({"QNX_TOOLSETS": "extras", "QNX_MAX_SAFETY": "observe", "QNX_EXCLUDE_TOOLS": "qnx_size"}, "no tools"),
])
def test_bad_selection_raises_with_valid_names(env, fragment):
    with pytest.raises(reg.ConfigError, match=fragment) as exc:
        reg.select(SPECS, env)
    if "unknown" in fragment:
        assert "Valid:" in str(exc.value)


@pytest.mark.parametrize("value", ["0", "121", "300", "abc", "-5", "1.5", "60s"])
def test_a_run_limit_outside_1_to_120_is_a_configuration_error(value):
    with pytest.raises(reg.ConfigError, match="QNX_MAX_RUN_SECONDS must be a whole number"):
        reg.select(SPECS, {"QNX_MAX_RUN_SECONDS": value})


def test_a_good_or_missing_run_limit_changes_nothing_about_the_selection():
    for value in ("", "1", "60", "120", " 90 "):
        assert names({"QNX_MAX_RUN_SECONDS": value}) == names({})


def test_a_bad_run_limit_starts_degraded_and_the_doctor_lists_the_valid_range():
    r = reg.build_registry({"QNX_MAX_RUN_SECONDS": "500"}, all_specs=SPECS)
    assert r.degraded and [s.name for s in r.specs] == ["qnx_doctor"]
    assert "QNX_MAX_RUN_SECONDS" in r.config_error and r.valid["run_seconds"] == ("1 to 120",)


def test_bad_selection_starts_degraded_with_only_the_doctor():
    r = reg.build_registry({"QNX_TOOLSETS": "bogus"}, all_specs=SPECS)
    assert r.degraded and [s.name for s in r.specs] == ["qnx_doctor"]
    assert "unknown toolset" in r.config_error
    assert "core" in r.valid["toolsets"] and "qnx_run" in r.valid["tools"]


def test_good_selection_is_not_degraded():
    r = reg.build_registry({}, all_specs=SPECS)
    assert not r.degraded and r.config_error is None


def test_discovery_finds_the_real_tools_in_stable_order():
    specs = reg.discover()
    assert [s.name for s in specs] == sorted(s.name for s in specs)
    assert "qnx_doctor" in {s.name for s in specs}
    assert [s.name for s in reg.discover()] == [s.name for s in specs]


def test_real_default_registry_has_no_destructive_tools():
    assert all(s.safety < SafetyClass.DESTRUCTIVE for s in reg.build_registry({}).specs)


# ---- spec rules ------------------------------------------------------------
@pytest.mark.parametrize("kwargs", [
    {"name": "doctor"}, {"name": "qnx_X"}, {"toolset": "Bad"}, {"description": ""}, {"description": "x" * 401},
    {"qnx_tooling": ()}, {"success_metric": " "},
])
def test_spec_rejects_incomplete_or_malformed_specs(kwargs):
    base = dict(name="qnx_ok", toolset="core", description="d", safety=SafetyClass.OBSERVE, factory=lambda c: None,
                qnx_tooling=("pidin",), success_metric="m")
    with pytest.raises(ValueError):
        ToolSpec(**{**base, **kwargs})


def test_annotations_are_explicit_for_every_class():
    for safety in SafetyClass:
        a = fake("qnx_x", safety=safety).annotations()
        assert a.read_only_hint is (safety == SafetyClass.OBSERVE)
        assert a.destructive_hint is (safety == SafetyClass.DESTRUCTIVE)
        assert a.open_world_hint is False and a.idempotent_hint is not None


def test_only_destructive_tools_force_a_prompt():
    assert fake("qnx_x", safety=SafetyClass.DEPLOY).meta() is None
    assert fake("qnx_x", safety=SafetyClass.DESTRUCTIVE).meta() == {"anthropic/requiresUserInteraction": True}
