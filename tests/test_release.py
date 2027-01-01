import hashlib
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

import build
import release

@pytest.fixture
def commands(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest) -> list[list[str]]:
    failure = getattr(request, "param", None)
    calls = []
    keystore = tmp_path / "key.jks"
    keystore.touch()
    unsigned = tmp_path / "unsigned.apk"
    unsigned.touch()
    properties = tmp_path / "upload.properties"
    properties.write_text(
        "storeFile=key.jks\nstorePassword=test-store\nkeyAlias=upload\nkeyPassword=test-key\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("FP30X_UPLOAD_KEY_PROPERTIES", f"{properties}")
    monkeypatch.setattr(release, "OUTPUT", tmp_path / "github")
    monkeypatch.setattr(build, "ROOT", tmp_path)
    monkeypatch.setattr(build, "GRADLE_RELEASE_APK", unsigned)
    monkeypatch.setattr(build, "select_jdk", lambda: {"ANDROID_HOME": f"{tmp_path}"})
    monkeypatch.setattr(build, "require_tools", Mock())
    (tmp_path / "build-tools/36.0.0").mkdir(parents=True)

    def run(args: list[str | Path], environment: dict[str, str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        command = [f"{part}" for part in args]
        calls.append(command)
        stdout = ""

        if command[:2] == ["git", "rev-parse"]:
            stdout = "a" * 40 + "\n"

        assert "test-store" not in command and "test-key" not in command

        if command[1] == "sign":
            assert command[command.index("--ks") + 1] == f"{keystore}"
            assert command[command.index("--ks-key-alias") + 1] == "upload"
            assert command[command.index("--ks-pass") + 1] == "env:FP30X_STORE_PASSWORD"
            assert command[command.index("--key-pass") + 1] == "env:FP30X_KEY_PASSWORD"
            assert environment["FP30X_STORE_PASSWORD"] == "test-store"
            assert environment["FP30X_KEY_PASSWORD"] == "test-key"
            Path(command[command.index("--out") + 1]).write_bytes(b"signed")

        else:
            assert "FP30X_STORE_PASSWORD" not in environment
            assert "FP30X_KEY_PASSWORD" not in environment

        if failure == "dirty" and command[:2] == ["git", "status"]:
            stdout = "?? untracked.txt\n"

        if failure == "changed" and command[1] == "rev-parse" and calls.count(command) == 2:
            stdout = "b" * 40

        if failure == "verify" and command[1] == "verify":
            raise subprocess.CalledProcessError(1, command)

        if command[0] == "gh" and failure == command[1]:
            raise subprocess.CalledProcessError(1, command)

        return subprocess.CompletedProcess(command, 0, stdout)

    monkeypatch.setattr(build, "run", run)
    return calls

@pytest.mark.parametrize("publish", [False, True])
def test_release_assets(commands: list[list[str]], publish: bool) -> None:
    version = build.read_metadata().version_name

    assert release.main(["--publish"] if publish else []) == 0

    apk = release.OUTPUT / f"FP30X-Companion-{version}.apk"
    checksum = apk.with_suffix(".apk.sha256")
    assert apk.read_bytes() == b"signed"
    assert checksum.read_text() == f"{hashlib.sha256(b'signed').hexdigest()}  {apk.name}\n"
    github = [command for command in commands if command[0] == "gh"]

    if not publish:
        assert not github
        assert not any(command[0] == "git" for command in commands)
        return

    tag, create = github
    assert tag[:2] == ["gh", "api"]
    assert f"ref=refs/tags/v{version}" in tag
    assert "sha=" + "a" * 40 in tag
    assert create[:4] == ["gh", "release", "create", f"v{version}"]
    assert "--verify-tag" in create
    assert [Path(asset).name for asset in create[-2:]] == [apk.name, checksum.name]

@pytest.mark.parametrize(
    ("commands", "expected_github"),
    [("dirty", []), ("changed", []), ("verify", []), ("api", ["api"]), ("release", ["api", "release"])],
    indirect=["commands"],
)
def test_failed_release(commands: list[list[str]], expected_github: list[str], caplog: pytest.LogCaptureFixture) -> None:
    assert release.main(["--publish"]) == 1

    assert [command[1] for command in commands if command[0] == "gh"] == expected_github
    assert not list(release.OUTPUT.glob("*.apk"))

    if "release" in expected_github:
        assert "was created" in caplog.text

def test_missing_shared_key_stops_before_build(
    commands: list[list[str]], tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    (tmp_path / "key.jks").unlink()

    assert release.main([]) == 1

    assert not commands
    assert "Upload keystore is missing" in caplog.text
