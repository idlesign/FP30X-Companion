#!/usr/bin/env python3
"""Build a signed Android APK locally and optionally publish it to GitHub."""

import argparse
import logging
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import build

REPOSITORY = "idlesign/FP30X-Companion"
OUTPUT = build.OUTPUTS / "github"
logger = logging.getLogger(__name__)

def get_clean_commit(environment: dict[str, str]) -> str:
    """Return HEAD only if there are no pending changes."""
    commit = build.run(["git", "rev-parse", "--verify", "HEAD"], environment, capture=True)
    status = build.run(["git", "status", "--porcelain", "--untracked-files=normal"], environment, capture=True)

    if status.stdout:
        raise build.BuildError("Commit all changes before publishing.")

    return commit.stdout.strip()

def find_build_tools(environment: dict[str, str]) -> Path:
    """Use the newest stable Build Tools installed in the project's SDK."""
    properties = build.ROOT / "local.properties"
    local = build.read_properties(properties) if properties.is_file() else {}
    sdk = local.get("sdk.dir") or environment.get("ANDROID_HOME") or environment.get("ANDROID_SDK_ROOT")

    if not sdk:
        raise build.BuildError("Set ANDROID_HOME or sdk.dir in local.properties.")

    directory = Path(sdk).expanduser() / "build-tools"
    versions = [path for path in directory.glob("*") if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", path.name)]

    if not versions:
        raise build.BuildError(f"No stable Android SDK Build Tools found in {directory}.")

    return max(versions, key=lambda path: build.version_parts(path.name))

def build_release(directory: Path, version: str, environment: dict[str, str]) -> tuple[Path, Path]:
    """Test the app and sign the APK with the Google Play upload key."""
    signing = build.read_signing_config()
    tools = find_build_tools(environment)
    signer = tools / "apksigner"
    aligner = tools / "zipalign"
    build.require_tools(environment, (f"{signer}", f"{aligner}"))
    build.run([build.ROOT / "gradlew", "test", "assembleRelease"], environment)

    aligned = directory / "aligned.apk"
    apk = directory / f"FP30X-Companion-{version}.apk"
    build.run([aligner, "-P", "16", "4", build.require_release_apk(), aligned], environment)
    build.run([
        signer, "sign", "--ks", signing.store_file.resolve(), "--ks-key-alias", signing.key_alias,
        "--ks-pass", "env:FP30X_STORE_PASSWORD", "--key-pass", "env:FP30X_KEY_PASSWORD",
        "--out", apk, aligned,
    ], signing.get_signing_environment(environment))
    build.run([signer, "verify", "--verbose", apk], environment)

    checksum = apk.with_suffix(".apk.sha256")
    checksum.write_text(f"{build.sha256(apk)}  {apk.name}\n", encoding="ascii")
    return apk, checksum

def publish_release(assets: tuple[Path, Path], version: str, commit: str, environment: dict[str, str]) -> None:
    """Create a new tag at the tested commit, never reusing an existing tag."""
    tag = f"v{version}"
    build.run([
        "gh", "api", "--hostname", "github.com", "--method", "POST", f"repos/{REPOSITORY}/git/refs",
        "--raw-field", f"ref=refs/tags/{tag}", "--raw-field", f"sha={commit}", "--silent",
    ], environment)

    try:
        build.run([
            "gh", "release", "create", tag, "--repo", f"github.com/{REPOSITORY}",
            "--verify-tag", "--title", f"FP-30X Companion {version}", "--generate-notes", *assets,
        ], environment)

    except (OSError, subprocess.CalledProcessError) as error:
        raise build.BuildError(f"Tag {tag} was created. Check the release on GitHub before retrying: {error}") from error

def main(argv: list[str] | None = None) -> int:
    """Build the current Gradle version without incrementing it."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        allow_abbrev=False,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"""{build.BUILD_HELP}

Run ./release.py to test, sign and verify the current version without changing it.
The APK and SHA-256 checksum go to build/outputs/github/. No store files are needed.

To publish, set versionName (X.Y.Z), increment versionCode in app/build.gradle.kts,
commit and push. Authenticate GitHub CLI (gh), then run ./release.py --publish.
This creates a new vX.Y.Z tag at HEAD and a public release with generated notes.
Existing tags are not overwritten. Only the APK and checksum are uploaded.""",
    )
    parser.add_argument("--publish", action="store_true", help="Tag the clean, pushed HEAD and publish using gh.")
    options = parser.parse_args(argv)
    logging.basicConfig(format="%(levelname)s: %(message)s")

    try:
        environment = build.select_jdk()
        commit = get_clean_commit(environment) if options.publish else None
        version = build.read_metadata().version_name

        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise build.BuildError("Expected versionName in X.Y.Z format.")

        OUTPUT.mkdir(parents=True, exist_ok=True)

        with TemporaryDirectory(dir=OUTPUT) as directory:
            assets = build_release(Path(directory), version, environment)

            if commit is not None and get_clean_commit(environment) != commit:
                raise build.BuildError("HEAD changed during the build. Publication cancelled.")

            if commit is not None:
                publish_release(assets, version, commit, environment)

            for asset in assets:
                print(asset.replace(OUTPUT / asset.name))

    except (OSError, build.BuildError, subprocess.CalledProcessError) as error:
        logger.error("%s", error)
        return 1

    return 0

if __name__ == "__main__":
    raise SystemExit(main())
