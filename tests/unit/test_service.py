"""crossvet service: launchd agents on macOS, systemd user units on Linux, and a status check."""

from __future__ import annotations

import plistlib
import shutil
import subprocess

import httpx
import pytest

from crossvet import cli, service


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(service, "system", lambda: "macos")
    monkeypatch.setattr(service, "binary", lambda: "/opt/bin/crossvet")


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setattr(service.time, "sleep", lambda _: None)


def test_macos_agents_are_valid_plists(mac, tmp_path):
    files = service.units(8799, weekly=True)
    server, weekly = sorted(files)
    data = plistlib.loads(files[server].encode())
    assert data["ProgramArguments"] == ["/opt/bin/crossvet", "serve", "--host", "127.0.0.1", "--port", "8799"]
    assert data["KeepAlive"] is True and data["RunAtLoad"] is True and server.parent.name == "LaunchAgents"
    job = plistlib.loads(files[weekly].encode())
    assert job["StartCalendarInterval"]["Weekday"] == 1 and "KeepAlive" not in job
    assert "/opt/bin/crossvet tune auto" in job["ProgramArguments"][2] and "report --week --json >" in job["ProgramArguments"][2]


def test_the_running_command_is_installed_when_another_version_is_first_on_the_path(monkeypatch, tmp_path):
    old, new = tmp_path / "old" / "crossvet", tmp_path / "new" / "crossvet"
    for exe in (old, new):
        exe.parent.mkdir()
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
    monkeypatch.setenv("PATH", str(old.parent))
    monkeypatch.setattr("sys.argv", [str(new), "service", "install"])
    assert service.binary() == str(new)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["new/crossvet", "service", "install"])  # a service needs the full path
    assert service.binary() == str(new)
    monkeypatch.setattr(service, "_installed_commands", lambda: [])
    monkeypatch.setattr("sys.argv", [str(tmp_path / "cli.py")])  # python -m crossvet.cli: the command beside that Python
    monkeypatch.setattr("sys.executable", str(new.with_name("python")))
    assert service.binary() == str(new)
    monkeypatch.setattr("sys.executable", str(tmp_path / "python"))  # no command beside it: the one on the PATH
    assert service.binary() == str(old)
    monkeypatch.setattr("sys.executable", "")  # a Python that does not know its own path
    assert service.binary() == str(old)
    monkeypatch.setattr("sys.executable", str(old.with_name("python")))
    monkeypatch.setattr(service, "_installed_commands", lambda: [new])  # pip --user: not beside Python
    assert service.binary() == str(new)


def test_the_command_the_installer_recorded_is_found_and_a_package_without_a_record_is_not_an_error(monkeypatch, tmp_path):
    info = tmp_path / "lib" / "site-packages" / "crossvet-9.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: crossvet\nVersion: 9\n")
    (info / "RECORD").write_text("../../bin/crossvet,,\ncrossvet/__init__.py,,\n")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "crossvet").write_text("")
    (tmp_path / "lib" / "site-packages" / "crossvet").mkdir()
    (tmp_path / "lib" / "site-packages" / "crossvet" / "__init__.py").write_text("")
    monkeypatch.setattr("sys.path", [str(info.parent)])
    assert service._installed_commands() == [tmp_path / "bin" / "crossvet"]
    monkeypatch.setattr("sys.path", [])
    assert service._installed_commands() == []


def test_linux_units_escape_what_systemd_expands(monkeypatch):
    monkeypatch.setattr(service, "system", lambda: "linux")
    monkeypatch.setattr(service, "binary", lambda: "/usr/bin/crossvet")
    files = {p.name: text for p, text in service.units(8787, weekly=True).items()}
    assert 'ExecStart=/bin/sh -c "exec /usr/bin/crossvet serve --host 127.0.0.1 --port 8787"' in files["crossvet.service"]
    assert "\nWorkingDirectory=~\nRestart=on-failure\n" in files["crossvet.service"]  # a path here cannot be quoted
    assert "$$(date +%%F)" in files["crossvet-weekly.service"] and "OnCalendar=Mon" in files["crossvet-weekly.timer"]


ODD_NAMES = ["plain", "with space", "it's", 'say "hi"', "back\\slash", "100%done", "a $HOME b", "semi;colon", "caf\u00e9",
             "ends in a space ", "ends in a backslash\\"]


@pytest.fixture(params=ODD_NAMES)
def odd_place(request, monkeypatch, tmp_path):
    """A home folder and a ``crossvet`` command inside a folder with an awkward name; the command prints its arguments."""
    home = tmp_path / request.param
    exe = home / "bin" / "crossvet"
    exe.parent.mkdir(parents=True)
    exe.write_text('#!/bin/sh\necho "$@"\n')
    exe.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(service, "binary", lambda: str(exe))
    return home


@pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="needs systemd")
def test_systemd_accepts_the_units_whatever_the_folder_is_called(odd_place, monkeypatch, tmp_path):
    monkeypatch.setattr(service, "system", lambda: "linux")
    for name, text in {p.name: text for p, text in service.units(8787, weekly=True).items()}.items():
        if not name.endswith(".service"):
            continue
        unit = tmp_path / name
        unit.write_text(text)
        done = subprocess.run(["systemd-analyze", "verify", "--man=no", str(unit)], capture_output=True, text=True, check=False)
        for problem in ("Failed to resolve", "bad unit file", "not executable", "gnoring", "not absolute", "nbalanced"):
            assert problem not in done.stderr, done.stderr


def test_the_weekly_job_writes_its_report_whatever_the_folder_is_called(odd_place, monkeypatch):
    monkeypatch.setattr(service, "system", lambda: "macos")  # launchd gets the shell line as it is, so it can be run here
    weekly = next(text for p, text in service.units(8787, weekly=True).items() if "weekly" in p.name)
    done = subprocess.run(plistlib.loads(weekly.encode())["ProgramArguments"], capture_output=True, text=True, check=False)
    assert done.returncode == 0 and not done.stderr, done.stderr
    assert done.stdout.splitlines() == ["score run --limit 50", "tune auto"]
    report, = (odd_place / ".local/share/crossvet/weekly").iterdir()
    assert report.suffix == ".json" and report.read_text() == "report --week --json\n"


def test_install_without_loading_then_uninstall(mac, capsys):
    assert cli.main(["service", "install", "--weekly", "--no-load"]) == 0
    out = capsys.readouterr().out
    assert out.count("wrote ") == 2 and "not started" in out
    assert all(p.exists() for p in service.units(8787, True))
    assert "removed" in service.uninstall() and not any(p.exists() for p in service.units(8787, True))


def test_install_loads_with_launchctl(mac, monkeypatch):
    calls = []
    monkeypatch.setattr(service, "_run", lambda args: calls.append(args) or "")
    text = service.install(8787)
    assert ["launchctl", "bootstrap"] == calls[-1][:2] and "loaded com.github.j-zulick.crossvet.plist" in text


@pytest.mark.parametrize("name", ["macos", "linux"])
def test_a_service_that_could_not_be_started_is_a_failure(monkeypatch, capsys, name):
    monkeypatch.setattr(service, "system", lambda: name)
    monkeypatch.setattr(service, "_run", lambda args: "Input/output error" if {"bootstrap", "enable"} & set(args) else "")
    assert cli.main(["service", "install"]) == 1
    out, err = capsys.readouterr()
    assert "not started" in err and "Input/output error" in err and "Point your apps" not in out + err


def test_a_second_try_loads_the_service_while_the_older_copy_is_stopping(mac, monkeypatch):
    results = iter(["Input/output error", ""])
    monkeypatch.setattr(service, "_run", lambda args: next(results) if "bootstrap" in args else "")
    assert "loaded com.github.j-zulick.crossvet.plist" in service.install(8787)


def test_a_start_that_fails_without_a_message_is_a_failure_too(mac, monkeypatch, capsys):
    monkeypatch.setattr(service.subprocess, "run", lambda args, **kw: subprocess.CompletedProcess(args, 5, "", ""))
    assert cli.main(["service", "install"]) == 1 and "exit code 5" in capsys.readouterr().err


def test_status_says_whether_the_server_answers(mac):
    ok = service.status(8787, get=lambda url, timeout: httpx.Response(200, json={"version": "3.4.0"}))
    assert "not installed" in ok and "answering on 127.0.0.1:8787 (Crossvet 3.4.0)" in ok

    def down(url, timeout):
        raise httpx.ConnectError("refused")

    assert "not answering" in service.status(8787, get=down)


def test_other_systems_are_refused(monkeypatch):
    monkeypatch.setattr(service, "system", lambda: "windows")
    with pytest.raises(ValueError, match="macOS"):
        service.install()
