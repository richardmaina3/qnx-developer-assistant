import asyncio
import os
import subprocess

import pytest
from pydantic import TypeAdapter, ValidationError

from qnx_dev_assistant import validation as v
from qnx_dev_assistant.qnx import sdp_env, ssh
from qnx_dev_assistant.qnx.replay import ReplayRunner
from qnx_dev_assistant.qnx.runner import CommandRunner


# ---- parameter types -------------------------------------------------------
@pytest.mark.parametrize("tp,good,bad", [
    (v.Identifier, ["hello", "a.b_c-1"], ["", "1abc", "a b", "a;b", "a" * 65]),
    (v.TargetFile, ["/tmp/app", "/tmp/a.b-c"], ["/tmp/", "/etc/passwd", "/tmp/../etc/x", "/tmp/a/b", "/tmp/a b", "/tmp/a;rm"]),
    (v.TimeoutSeconds, [1, 300], [0, 301, -5]),
    (v.Arch, ["x86_64", "aarch64le"], ["arm", "x86_64; rm"]),
    (v.ProgramArgs, [["--n", "5"], []], [["a b"], ["a;b"], ["x"] * 9]),
])
def test_types_accept_good_and_reject_bad(tp, good, bad):
    adapter = TypeAdapter(tp)
    for value in good:
        adapter.validate_python(value)
    for value in bad:
        with pytest.raises(ValidationError):
            adapter.validate_python(value)


# ---- path confinement ------------------------------------------------------
def test_confine_accepts_paths_inside_root(tmp_path):
    (tmp_path / "proj").mkdir()
    assert v.confine_path(tmp_path, "proj") == (tmp_path / "proj").resolve()
    assert v.confine_path(tmp_path, tmp_path / "proj" / "new.c") == (tmp_path / "proj" / "new.c").resolve()
    assert v.confine_path(tmp_path, ".") == tmp_path.resolve()


@pytest.mark.parametrize("bad", ["..", "../x", "a/../../x", "\\\\server\\share\\x", "//server/share/x", "\\\\?\\C:\\x", "\\\\.\\COM1",
                                 "file.txt:stream", "CON", "sub/nul.txt", "aux", "C:\\Windows", "", "a\x00b"])
def test_confine_rejects_bad_paths(tmp_path, bad):
    with pytest.raises(v.PathRejected):
        v.confine_path(tmp_path, bad)


def test_confine_rejects_a_directory_link_that_leaves_the_root(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "root"
    root.mkdir()
    link = root / "link"
    try:
        if os.name == "nt":
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], capture_output=True)
            if r.returncode != 0:
                pytest.skip("cannot create a junction here")
        else:
            os.symlink(outside, link)
    except OSError:
        pytest.skip("cannot create a link here")
    with pytest.raises(v.PathRejected):
        v.confine_path(root, "link/secret.txt")


# ---- ssh templates ---------------------------------------------------------
def test_alias_default_and_validation():
    assert ssh.target_alias({}) == "qnx-qemu"
    assert ssh.target_alias({"QNX_TARGET_ALIAS": "board-1"}) == "board-1"
    for bad in ("a b", "a;b", "-oProxyCommand=x", "", "a/b"):
        with pytest.raises(ssh.TemplateError):
            ssh.target_alias({"QNX_TARGET_ALIAS": bad})


def test_render_validates_and_quotes():
    assert ssh.TEMPLATES["deploy"].render(path="/tmp/app") == "cat > /tmp/app && chmod 755 /tmp/app"
    for bad in ("/tmp/a b", "/tmp/x;reboot", "/etc/x", "/tmp/$(id)", "/tmp/`id`"):
        with pytest.raises(ssh.TemplateError):
            ssh.TEMPLATES["deploy"].render(path=bad)
    with pytest.raises(ssh.TemplateError):
        ssh.TEMPLATES["deploy"].render()
    with pytest.raises(ssh.TemplateError):
        ssh.TEMPLATES["echo_ok"].render(extra="x")


def test_ssh_argv_has_fixed_options_and_one_command_string():
    argv = ssh.ssh_argv("qnx-qemu", "pidin")
    assert argv == ["ssh", "-o", "BatchMode=yes", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=10", "qnx-qemu", "pidin"]
    with pytest.raises(ssh.TemplateError):
        ssh.ssh_argv("-oProxyCommand=evil", "x")


@pytest.mark.skipif(os.name != "nt", reason="PROGRAMDATA is a Windows OpenSSH requirement")
def test_ssh_environment_restores_programdata_for_a_reduced_environment():
    reduced = {"PATH": "x", "USERPROFILE": "C:\\Users\\u", "SYSTEMDRIVE": "D:"}
    assert ssh.ssh_environment(reduced)["PROGRAMDATA"] == "D:\\ProgramData"
    assert ssh.ssh_environment({**reduced, "ProgramData": "E:\\pd"}).get("PROGRAMDATA") is None


def test_ssh_run_uses_the_template_through_the_runner():
    fixture = {"calls": [{"argv": ssh.ssh_argv("qnx-qemu", "echo ok"), "returncode": 0, "stdout": "ok\n"}]}
    runner = ReplayRunner(fixture)
    result = asyncio.run(ssh.ssh_run(runner, "echo_ok", alias="qnx-qemu"))
    assert result.ok and result.stdout == "ok\n"
    with pytest.raises(ssh.TemplateError, match="unknown remote template"):
        asyncio.run(ssh.ssh_run(runner, "rm_everything", alias="qnx-qemu"))


# ---- SDP environment -------------------------------------------------------
def test_parse_env_handles_windows_set_output():
    text = "PATH=C:\\a;C:\\b\r\n=C:=C:\\x\r\nQNX_TARGET=C:\\qnx\\target\r\nEMPTY=\r\nnot a pair\r\n"
    env = sdp_env.parse_env(text)
    assert env == {"PATH": "C:\\a;C:\\b", "QNX_TARGET": "C:\\qnx\\target", "EMPTY": ""}


def test_missing_sdp_gives_a_clear_error(tmp_path):
    with pytest.raises(sdp_env.SdpNotFound, match="QNX_SDP_ROOT"):
        sdp_env.env_script(tmp_path)


@pytest.mark.skipif(os.name != "nt", reason="metacharacter check is for the Windows batch route")
def test_sdp_path_with_cmd_metacharacters_is_refused(tmp_path):
    bad = tmp_path / "a&b"
    bad.mkdir()
    (bad / "qnxsdp-env.bat").write_text("@echo off")
    with pytest.raises(sdp_env.SdpNotFound, match="not allowed"):
        sdp_env.env_script(bad)


def test_sdp_root_prefers_the_environment_variable():
    assert str(sdp_env.sdp_root({"QNX_SDP_ROOT": "X:\\sdp"})) == "X:\\sdp"


@pytest.mark.integration
@pytest.mark.skipif(not (sdp_env.sdp_root() / ("qnxsdp-env.bat" if os.name == "nt" else "qnxsdp-env.sh")).is_file(),
                    reason="no QNX SDP installed here")
def test_capture_real_sdp_environment():
    env = asyncio.run(sdp_env.capture_sdp_env(CommandRunner()))
    assert "QNX_TARGET" in env and "QNX_HOST" in env
    assert sdp_env.find_tool(env, "qcc"), "qcc not found on the captured PATH"
    assert sdp_env.find_tool(env, "make"), "make not found on the captured PATH"


def test_ssh_runs_from_the_temporary_folder_not_the_users_project():
    import asyncio
    import tempfile
    from qnx_dev_assistant.qnx.runner import RunResult

    class Capture:
        async def run(self, argv, **kwargs):
            self.kwargs = kwargs
            return RunResult(tuple(argv), 0, "ok", "", 0.0)

    runner = Capture()
    asyncio.run(ssh.ssh_run(runner, "echo_ok", alias="qnx-qemu"))
    assert runner.kwargs["cwd"] == tempfile.gettempdir()
