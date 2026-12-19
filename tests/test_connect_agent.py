"""Run the release's installer in a disposable HOME, without Docker, Codex or a network."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
LABEL = "org.paperzilla.lite.mcp=true"


@pytest.fixture
def laptop(tmp_path):
    download = tmp_path / "Extracted ZIP"
    download.mkdir()
    shutil.copy2(ROOT / "connect-agent", download)
    shutil.copytree(ROOT / "skills", download / "skills")
    tools = tmp_path / "bin"
    tools.mkdir()

    def stub(name, lines):
        path = tools / name
        path.write_text("#!/bin/sh\nset -eu\n" + lines)
        path.chmod(0o700)

    stub(
        "codex",
        """
case "$2" in
    get) test -f "$HOME/registration" ;;
    add) printf '%s\\0' "$@" > "$HOME/registration" ;;
    *) exit 99 ;;
esac
""",
    )
    stub(
        "ssh",
        """
printf '%s\\n' "$@" > "$HOME/ssh-args"
for command in "$@"; do :; done
exec /bin/sh -c "$command"
""",
    )
    stub(
        "docker",
        """
case "$1" in
    ps) printf '%s\\n' "$@" > "$HOME/filters"; printf '%s\\n' "$CONTAINERS" ;;
    exec) printf '%s\\n' "$@" > "$HOME/exec"; exit "$DOCKER_STATUS" ;;
    *) exit 99 ;;
esac
""",
    )

    def run(*args, containers="abc012", status=0):
        env = dict(
            HOME=str(tmp_path),
            PATH=f"{tools}:/usr/bin:/bin",
            CONTAINERS=containers,
            DOCKER_STATUS=str(status),
        )
        return subprocess.run(
            [download / "connect-agent", *args],
            env=env,
            cwd=download,
            timeout=5,
            capture_output=True,
            text=True,
        )

    return run


def registration(home):
    return (home / "registration").read_bytes().decode().rstrip("\0").split("\0")


def test_ssh_across_folders_with_optional_skill(tmp_path, laptop):
    result = laptop("--client", "codex", "--ssh", "reader@desktop", "--skill")
    assert result.returncode == 0, result.stderr
    args = registration(tmp_path)
    assert args[:4] == ["mcp", "add", "paperzilla-lite", "--"]
    assert args[-2] == "reader@desktop"
    assert LABEL in (tmp_path / "filters").read_text()
    assert "org.paperzilla.lite.mcp" in (ROOT / "compose.yaml").read_text()
    assert (tmp_path / "exec").read_text().split() == [
        "exec",
        "abc012",
        "paperzilla-lite",
        "connect",
    ]
    assert "Extracted ZIP" not in repr(args)
    skill = tmp_path / ".agents/skills/paperzilla-lite"
    assert (skill / "SKILL.md").is_file() and (skill / "agents/openai.yaml").is_file()
    assert not (tmp_path / ".codex/config.toml").exists()
    # Codex later runs the recorded command from an unrelated directory.
    # After an update the container ID is different.
    subprocess.run(
        args[4:],
        cwd=tmp_path,
        check=True,
        timeout=5,
        env=dict(
            HOME=str(tmp_path),
            PATH=f"{tmp_path}/bin:/bin:/usr/bin",
            CONTAINERS="abc345",
            DOCKER_STATUS="0",
        ),
    )
    assert (tmp_path / "exec").read_text().split() == [
        "exec",
        "-i",
        "abc345",
        "paperzilla-lite",
        "stdio",
    ]


@pytest.mark.parametrize("containers,status", [("", 0), ("abc123\ndef456", 0), ("abc123", 1)])
def test_no_install_if_unreachable_or_ambiguous(tmp_path, laptop, containers, status):
    result = laptop(
        "--client", "codex", "--ssh", "mini", "--skill", containers=containers, status=status
    )
    assert result.returncode != 0
    assert not (tmp_path / "registration").exists()
    assert not (tmp_path / ".agents").exists()


@pytest.mark.parametrize("url", ["http://127.0.0.1:8765/mcp", "https://papers.example.org/mcp"])
def test_url_only(tmp_path, laptop, url):
    assert laptop("--client", "codex", "--url", url).returncode == 0
    assert registration(tmp_path) == ["mcp", "add", "paperzilla-lite", "--url", url]
    assert not (tmp_path / "ssh-args").exists()
    assert not (tmp_path / ".agents").exists()


def test_generic_url_supplies_json_without_touching_a_client(tmp_path, laptop):
    url = "https://papers.example.org/mcp"
    result = laptop("--url", url, "--skill")
    assert result.returncode == 0
    assert json.loads(result.stdout) == {
        "mcpServers": {"paperzilla-lite": {"type": "http", "url": url}}
    }
    assert "Codex" not in result.stderr
    assert (tmp_path / ".agents/skills/paperzilla-lite/SKILL.md").exists()
    assert not (tmp_path / "registration").exists()


def test_generic_ssh_supplies_a_working_stdio_command(tmp_path, laptop):
    result = laptop("--ssh", "user@host")
    assert result.returncode == 0, result.stderr
    entry = json.loads(result.stdout)["mcpServers"]["paperzilla-lite"]
    assert entry["command"] == "ssh" and entry["args"][-2] == "user@host"
    assert not (tmp_path / "registration").exists()
    subprocess.run(
        [entry["command"], *entry["args"]],
        check=True,
        timeout=5,
        env=dict(
            HOME=str(tmp_path),
            PATH=f"{tmp_path}/bin:/bin:/usr/bin",
            CONTAINERS="abc345",
            DOCKER_STATUS="0",
        ),
    )
    assert (tmp_path / "exec").read_text().split() == [
        "exec",
        "-i",
        "abc345",
        "paperzilla-lite",
        "stdio",
    ]


@pytest.mark.parametrize(
    "args",
    [
        ("--client", "other", "--url", "https://example.org/mcp"),
        ("--client", "codex", "--skill"),
        ("--ssh", "-V"),
        ("--ssh", "invalid alias"),
        ("--url", "http://example.org/mcp"),
        ("--url", "https://name:pass@example.org/mcp"),
        ("--ssh", "mini", "--url", "https://example.org/mcp"),
    ],
)
def test_bad_options_leave_no_config(tmp_path, laptop, args):
    assert laptop(*args).returncode != 0
    assert not (tmp_path / "registration").exists()
    assert not (tmp_path / "ssh-args").exists()


def test_preserve_existing_settings(tmp_path, laptop):
    original = tmp_path / "registration"
    original.write_text("custom setup")
    assert laptop("--client", "codex", "--ssh", "other", "--skill").returncode != 0
    assert original.read_text() == "custom setup"
    assert laptop("--skill").returncode == 0
    assert laptop("--skill").returncode == 0
    path = tmp_path / ".agents/skills/paperzilla-lite/SKILL.md"
    path.write_text("my edits")
    assert laptop("--skill").returncode != 0
    assert path.read_text() == "my edits"
