"""First-run checks with a throwaway terminal and no Docker, network or real credentials."""

import json
import os
import pty
import shutil
import stat
import subprocess
import sys
import termios
from pathlib import Path

import httpx
import pytest

from paperzilla_lite import cli
from paperzilla_lite.config import SUBJECT_NAMES, SUBJECTS, Profile
from paperzilla_lite.matching import ModelError, probe


def guided_setup(tmp_path, answers, *args):
    script = tmp_path / "setup"
    if not script.exists():
        shutil.copy2(Path(__file__).parents[1] / "setup", script)
    docker = tmp_path / "docker"
    docker.write_text(
        '#!/bin/sh\nprintf "%s\\n" "$*" >> calls\n'
        'if [ "$*" = "compose port lite 8765" ]; then echo 127.0.0.1:18765; fi\n'
    )
    docker.chmod(0o700)
    env = {"HOME": str(tmp_path), "PATH": f"{tmp_path}:/bin:/usr/bin", "COMPOSE_PROFILES": "https"}
    master, slave = pty.openpty()
    try:
        attrs = termios.tcgetattr(slave)
        attrs[3] &= ~termios.ECHO
        termios.tcsetattr(slave, termios.TCSANOW, attrs)
        os.write(master, answers.encode())
        return subprocess.run(
            [str(script), *args], env=env, stdin=slave, capture_output=True, timeout=5, text=True
        )
    finally:
        os.close(slave)
        os.close(master)


def test_guided_install_and_rerun(tmp_path):
    fake_key = "synthetic-$cost#test"
    result = guided_setup(tmp_path, f"\n\nexample-model\n{fake_key}\n")
    assert result.returncode == 0, result.stderr
    env = tmp_path / ".env"
    calls = (tmp_path / "calls").read_text()
    assert fake_key not in result.stderr + result.stdout + calls
    assert "compose run --rm --no-deps lite setup" in calls
    assert "connect --verify-https --host-port 18765" in calls
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    initial = env.read_text()
    assert f"LLM_API_KEY='{fake_key}'" in initial
    assert "PUBLIC_URL=http://127.0.0.1:8765" in initial
    assert "COMPOSE_PROFILES" not in initial
    assert guided_setup(tmp_path, "").returncode == 0
    assert env.read_text() == initial


def test_key_missing_recovery_and_local_provider(tmp_path):
    failure = guided_setup(tmp_path, "\n\nexample-model\n\n")
    assert failure.returncode != 0 and not (tmp_path / ".env").exists()
    assert (
        guided_setup(tmp_path, "\nhttp://host.docker.internal:1234/v1\nlocal\n\n").returncode == 0
    )


@pytest.mark.parametrize(
    "hostname",
    [
        "https://server.org",
        "server.org/mcp",
        "localhost",
        "192.0.2.3",
        "bad..domain.org",
        "*.domain.org",
        "host.local",
        "x.$(id).com",
        "x.org:80",
    ],
)
def test_invalid_public_host_does_not_save_or_start(tmp_path, hostname):
    result = guided_setup(tmp_path, hostname + "\n\nmodel\nfake\n")
    assert result.returncode != 0 and "hostname only" in result.stderr
    assert not (tmp_path / ".env").exists()
    assert "compose up" not in (tmp_path / "calls").read_text()


def test_https_is_explicit_and_persistent(tmp_path):
    result = guided_setup(tmp_path, "Papers.Example.org\n\nmodel\nprivate-test-key\n")
    assert result.returncode == 0, result.stderr
    assert "private-test-key" not in result.stderr + result.stdout
    original = (tmp_path / ".env").read_text()
    assert "PUBLIC_URL=https://papers.example.org\n" in original
    assert "COMPOSE_PROFILES=https\n" in original
    assert guided_setup(tmp_path, "").returncode == 0
    assert (tmp_path / ".env").read_text() == original
    calls = (tmp_path / "calls").read_text()
    assert calls.index("lite setup") < calls.index("compose up")
    assert guided_setup(tmp_path, "", "--connect").returncode == 0
    later = (tmp_path / "calls").read_text()[len(calls) :]
    assert "connect --verify-https" in later
    assert "lite setup" not in later and "compose up" not in later


@pytest.mark.parametrize("hostname", ["", "papers.example.org"])
def test_compose_uses_the_installed_profile(tmp_path, hostname):
    docker = shutil.which("docker")
    if not docker or subprocess.run([docker, "compose", "version"], capture_output=True).returncode:
        pytest.skip("Compose CLI not installed")
    root = Path(__file__).parents[1]
    for name in ("compose.yaml", "Caddyfile"):
        shutil.copy2(root / name, tmp_path)
    assert guided_setup(tmp_path, f"{hostname}\n\nmodel\nfake\n").returncode == 0
    services = json.loads(
        subprocess.check_output(
            [docker, "compose", "config", "--format", "json"],
            cwd=tmp_path,
            env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]},
        )
    )["services"]
    assert services["lite"]["ports"][0]["host_ip"] == "127.0.0.1"
    assert ("caddy" in services) == bool(hostname)
    if hostname:
        assert services["caddy"]["environment"] == {"PUBLIC_URL": f"https://{hostname}"}
        assert {str(p["published"]) for p in services["caddy"]["ports"]} == {"80", "443"}
        assert any(
            v["target"] == "/data" and v["type"] == "volume" for v in services["caddy"]["volumes"]
        )


def test_private_tunnel_uses_published_port(store, monkeypatch, capsys):
    from dataclasses import replace

    cfg = replace(store.cfg, origin="http://127.0.0.1:9876")

    def request(self, url):
        assert url.startswith("http://127.0.0.1:8765/")
        return httpx.Response(200, json={"resource": cfg.origin + "/mcp"})

    monkeypatch.setattr(cli.httpx.Client, "get", request)
    cli.connect(cfg, 8765, host_port=18765)
    captured = capsys.readouterr().out
    assert "-L 127.0.0.1:9876:127.0.0.1:18765 user@host" in captured
    assert "http://127.0.0.1:9876/mcp" in captured


def test_oauth_first_and_verify_public_endpoint(store, monkeypatch, capsys):
    seen = []

    def request(self, url):
        seen.append(url)
        if len(seen) == 2:
            return httpx.Response(502)
        return httpx.Response(200, json={"resource": store.cfg.origin + "/mcp"})

    monkeypatch.setattr(cli.httpx.Client, "get", request)
    monkeypatch.setattr(cli.time, "sleep", lambda delay: None)
    cli.connect(store.cfg, 8765, verify_https=True)
    captured = capsys.readouterr().out
    assert "OAuth" in captured and "https://lite.example/mcp" in captured
    assert "SSH" not in captured and "Codex" not in captured
    assert seen[0].startswith("http://127.0.0.1:8765/")
    assert seen[1:] == ["https://lite.example/.well-known/oauth-protected-resource/mcp"] * 2


def test_wrong_public_discovery_does_not_report_success(store, monkeypatch, capsys):
    def request(self, url):
        if url.startswith("https://"):
            return httpx.Response(200, json={"resource": "https://other.example/mcp"})
        return httpx.Response(200, json={"resource": store.cfg.origin + "/mcp"})

    monkeypatch.setattr(cli.httpx.Client, "get", request)
    monkeypatch.setattr(cli.time, "sleep", lambda delay: None)
    with pytest.raises(SystemExit, match="setup --connect"):
        cli.connect(store.cfg, 8765, verify_https=True)
    assert "Connect your agent" not in capsys.readouterr().out


def test_existing_owner_is_preserved(monkeypatch, store):
    async def verified(cfg):
        assert cfg == store.cfg

    store.put(password="original")
    with store.db(True) as db:
        db.execute("INSERT INTO grants VALUES('first','client','agent',1)")
    monkeypatch.setattr(cli.Settings, "load", lambda: store.cfg)
    monkeypatch.setattr(cli, "check", verified)
    monkeypatch.setattr(sys, "argv", ["lite", "setup"])
    monkeypatch.setattr(cli.os, "umask", lambda mask: None)
    cli.main()
    assert store.get("password") == "original"
    with store.db() as db:
        assert db.execute("SELECT COUNT(*) FROM grants").fetchone()[0] == 1


@pytest.mark.parametrize("code,fix", [(401, "LLM_API_KEY"), (404, "LLM_MODEL"), (429, "quota")])
async def test_provider_recovery_keeps_details_private(store, code, fix):
    def upstream(req):
        return httpx.Response(code, text="private provider details")

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        with pytest.raises(ModelError) as fail:
            await probe(client, store.cfg)
    message = str(fail.value)
    assert fix in message and "private provider" not in message and store.cfg.key not in message


def test_human_inputs_and_taxonomy(profile):
    assert set(SUBJECT_NAMES) == set(SUBJECTS)
    for code in SUBJECTS:
        settings = profile.model_dump()
        settings["subjects"] = [code]
        assert Profile.model_validate(settings).subjects == [code]
    settings.update(subjects=["Digital Libraries", "cs.dl"], timezone="new york", morning="8:15 PM")
    saved = Profile.model_validate(settings)
    assert (saved.subjects, saved.timezone, saved.morning) == (
        ["cs.DL"],
        "America/New_York",
        "20:15",
    )


def test_password_retry_does_not_repeat_model_call(monkeypatch):
    values = iter(
        [
            "short",
            "first-fake-password",
            "second-fake-password",
            "long-test-secret",
            "long-test-secret",
        ]
    )
    monkeypatch.setattr(cli.getpass, "getpass", lambda prompt: next(values))
    assert cli.PasswordHasher().verify(cli.new_password(), "long-test-secret")
