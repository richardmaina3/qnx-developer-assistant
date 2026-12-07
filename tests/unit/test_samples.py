"""The sample programs in target/samples: complete QNX projects, consistent with each other and with the tests."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from qnx_dev_assistant.fixtures.capture import RUN_SCENARIOS

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "target" / "samples"
PROJECTS = ["run_modes", "message_server", "message_client", "log_writer"]
CPUS = {"x86_64": "o", "aarch64": "o-le"}


def test_the_samples_folder_holds_exactly_the_documented_projects_and_a_readme():
    assert sorted(p.name for p in SAMPLES.iterdir() if p.is_dir()) == sorted(PROJECTS)
    readme = (SAMPLES / "README.md").read_text(encoding="utf-8")
    assert all(f"`{name}`" in readme for name in PROJECTS) and "`<name>.use`" in readme  # the file the build fails without


@pytest.mark.parametrize("name", PROJECTS)
def test_each_sample_is_a_complete_recursive_make_project(name):
    root = SAMPLES / name
    assert (root / "Makefile").read_text(encoding="utf-8").startswith("LIST=OS\n")
    common = (root / "common.mk").read_text(encoding="utf-8")
    assert f"\nNAME={name}\n" in common
    assert common.rstrip().splitlines()[-1] == "include $(MKFILES_ROOT)/qtargets.mk"  # it must be the last include
    assert (root / "nto" / "Makefile").read_text(encoding="utf-8").startswith("LIST=CPU\n")
    for cpu, variant in CPUS.items():
        assert (root / "nto" / cpu / "Makefile").read_text(encoding="utf-8").startswith("LIST=VARIANT\n")
        assert (root / "nto" / cpu / variant / "Makefile").read_text(encoding="utf-8") == "include ../../../common.mk\n"
    assert (root / f"{name}.cpp").is_file()


@pytest.mark.parametrize("name", PROJECTS)
def test_each_sample_has_the_use_file_the_build_needs_and_it_expands_the_name_only_on_line_one(name):
    use = (SAMPLES / name / f"{name}.use").read_text(encoding="utf-8").splitlines()
    assert use[0].startswith("%C - ")
    assert not any("%C" in line for line in use[1:])  # the target's `use` expands %C on the first line only
    assert any(line.startswith(f"Syntax: {name}") for line in use)


@pytest.mark.parametrize("name", PROJECTS)
def test_sources_follow_the_house_style(name):
    source = (SAMPLES / name / f"{name}.cpp").read_text(encoding="utf-8")
    assert "iostream" not in source           # +59% binary size and nothing the lesson needs
    assert "using namespace" not in source
    assert not re.search(r"\b(malloc|free|new|delete)\b\s*[(\[A-Za-z]", re.sub(r"//.*", "", source))
    assert source.startswith("//")            # every sample opens with what it is and how to run it


def test_the_message_block_is_the_same_in_the_server_and_the_client():
    def block(name):
        text = (SAMPLES / name / f"{name}.cpp").read_text(encoding="utf-8")
        return re.search(r"namespace demo \{.*?\}  // namespace demo", text, re.S).group(0)
    assert block("message_server") == block("message_client")


def test_the_run_scenarios_name_programs_that_exist_in_the_samples():
    for scenario in (s for s in RUN_SCENARIOS.values() if not s.variant):  # the variants send a file that is not a sample program
        project, *_, program = scenario.binary.split("/")
        assert project == program and project in PROJECTS and scenario.binary.startswith(f"{project}/nto/x86_64/o/")


def test_the_samples_hold_no_machine_paths_or_personal_names():
    for path in SAMPLES.rglob("*"):
        built = "nto" in path.relative_to(SAMPLES).parts and path.name != "Makefile"   # build output (debug info holds the build path), not committed
        if path.is_file() and not built and path.suffix in {".cpp", ".use", ".md", ".mk", ""}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert not re.search(r"[A-Za-z]:\\|/home/|/Users/|OneDrive", text), path


@pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(), reason="needs git and a clone")
def test_git_keeps_every_makefile_and_source_and_ignores_the_build_output():
    def ignored(relative):
        return subprocess.run(["git", "check-ignore", "-q", relative], cwd=ROOT, capture_output=True).returncode == 0

    for name in PROJECTS:
        for kept in (f"Makefile", "common.mk", f"{name}.use", f"{name}.cpp", "nto/Makefile", "nto/x86_64/Makefile",
                     "nto/x86_64/o/Makefile", "nto/aarch64/o-le/Makefile"):
            assert not ignored(f"target/samples/{name}/{kept}"), f"{kept} of {name} would be left out of git"
        for output in (f"nto/x86_64/o/{name}", f"nto/x86_64/o/{name}.o", f"nto/x86_64/o/{name}.dep", f"nto/aarch64/o-le/{name}"):
            assert ignored(f"target/samples/{name}/{output}"), f"{output} of {name} is build output"
