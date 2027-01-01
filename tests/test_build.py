from pathlib import Path

import pytest

import build

@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    staging = tmp_path / "staging"
    package = staging / "package"
    monkeypatch.setattr(build, "PUB_SOURCE", tmp_path / "pub")
    monkeypatch.setattr(build, "PUBLICATION_OUTPUT", staging)
    monkeypatch.setattr(build, "PACKAGE", package)
    monkeypatch.setattr(build, "RELEASE", package / "release")
    return tmp_path

@pytest.mark.parametrize("with_local_files", [False, True])
def test_default_build_ignores_store_files(workspace: Path, with_local_files: bool) -> None:
    build.PACKAGE.mkdir(parents=True)
    (build.PACKAGE / "stale.txt").touch()

    if with_local_files:
        build.PUB_SOURCE.mkdir()
        (build.PUB_SOURCE / "private.txt").touch()

    build.prepare_package(store_package=False)

    assert list(build.PACKAGE.iterdir()) == [build.RELEASE]
    assert not list(build.RELEASE.iterdir())

def test_store_package_includes_only_submission_files(workspace: Path) -> None:
    compliance = build.PUB_SOURCE / "compliance"
    compliance.mkdir(parents=True)
    (compliance / "privacy-policy.html").write_text("policy", encoding="utf-8")
    (compliance / "privacy-policy.md").write_text("local policy", encoding="utf-8")
    (compliance / "private.md").touch()
    (build.PUB_SOURCE / ".env").touch()

    build.prepare_package(store_package=True)

    assert (build.PACKAGE / "compliance/privacy-policy.html").read_text() == "policy"
    assert (build.PACKAGE / "compliance/privacy-policy.md").read_text() == "local policy"
    assert (build.PACKAGE / "source/fp30x-companion-icon-master.png").is_file()
    assert not (build.PACKAGE / "compliance/private.md").exists()
    assert not (build.PACKAGE / ".env").exists()

def test_missing_store_files_stop_before_version_change(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    gradle = workspace / "build.gradle.kts"
    original = build.APP_GRADLE.read_bytes()
    gradle.write_bytes(original)
    monkeypatch.setattr(build, "APP_GRADLE", gradle)

    with pytest.raises(build.BuildError, match="Publication sources are incomplete"):
        build.release_build({}, build.read_metadata(), store_package=True)

    assert gradle.read_bytes() == original
