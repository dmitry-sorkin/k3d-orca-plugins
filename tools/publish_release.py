"""Prepare version drafts and publish Nightly builds from verified upstream wheels."""

import argparse
import json
import os
import re
import shutil
import subprocess
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import TypedDict
from urllib.parse import quote

from build_wheel import Nightly
from packaging.version import InvalidVersion, Version
from verify_wheel import verify

REPOSITORY = "dmitry-sorkin/k3d-orca-plugins"
URL = f"https://github.com/{REPOSITORY}"
API = f"repos/{REPOSITORY}"
HISTORY_SIZE = 20
INDEX = "nightly"
INDEX_MARKER = "<!-- k3d-nightly-index -->"
BUILD_MARKER = "<!-- k3d-nightly-build -->"
INSTALL = (
    "In OrcaSlicer, choose **Plugins → Install local plugin** and select the downloaded wheel."
)


class Asset(TypedDict):
    name: str
    state: str


class Release(TypedDict):
    """Fields used from GitHub's releases endpoint, including unpublished drafts."""

    tag_name: str
    target_commitish: str
    prerelease: bool
    draft: bool
    body: str | None
    author: dict[str, str]
    assets: list[Asset]


def gh(*args: str) -> str:
    """Pass arguments directly to the GitHub CLI. Never run release text as shell input."""
    executable = shutil.which("gh")
    if not executable:
        raise RuntimeError("The GitHub CLI is required")
    result = subprocess.run(  # noqa: S603 - fixed CLI with argument vector and no shell
        [executable, *args],
        stdout=subprocess.PIPE,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def releases() -> dict[str, Release]:
    pages: list[list[Release]] = json.loads(
        gh("api", f"{API}/releases?per_page=100", "--paginate", "--slurp"),
    )
    return {entry["tag_name"]: entry for page in pages for entry in page}


def previous_tag(entries: dict[str, Release]) -> str | None:
    """Start generated notes at the previous recommended version, never a nightly."""
    versions: dict[str, Version] = {}
    for tag, entry in entries.items():
        if tag.startswith("v") and not entry["draft"] and not entry["prerelease"]:
            with suppress(InvalidVersion):
                versions[tag] = Version(tag)
    return max(versions, key=versions.__getitem__, default=None)


def download(tag: str, filename: str) -> str:
    return f"{URL}/releases/download/{quote(tag, safe='')}/{quote(filename)}"


def create_release(
    tag: str,
    wheel: Path,
    previous: str | None,
    nightly: Nightly | None = None,
) -> None:
    """Attach the tested wheel and generated notes. Only Nightlies go public automatically."""
    flags = ["--generate-notes"]
    if previous:
        flags.extend(["--notes-start-tag", previous])
    title = f"K3D Kalibrators {tag.removeprefix('v')}"
    intro = ""
    if nightly:
        day = date.fromisoformat(tag.split("-")[1])
        title = f"Nightly {day} · {nightly.short_sha}"
        intro = (
            f"{BUILD_MARKER}\nExperimental build from [{nightly.short_sha}]({URL}/commit/{nightly.sha}). "
            f"[Recommended version]({URL}/releases/latest)\n\n"
        )
        flags.extend(["--target", nightly.sha, "--prerelease", "--latest=false"])
    else:
        flags.extend(["--verify-tag", "--draft"])
    notes = f"{intro}**[Download the plugin (.whl)]({download(tag, wheel.name)})**\n\n{INSTALL}\n"
    url = gh(
        "release",
        "create",
        tag,
        str(wheel),
        "--repo",
        REPOSITORY,
        "--title",
        title,
        "--notes",
        notes,
        *flags,
    )
    print(url)


def managed(entry: Release, marker: str) -> bool:
    return (
        entry["prerelease"]
        and not entry["draft"]
        and entry["author"]["login"] == "github-actions[bot]"
        and (entry["body"] or "").startswith(marker)
    )


@dataclass(frozen=True)
class PublishedNightly:
    tag: str
    build: Nightly
    filename: str

    @classmethod
    def parse(cls, entry: Release) -> "PublishedNightly | None":
        """Only fully published bot builds with a matching tag, commit and wheel can expire."""
        tag = entry["tag_name"]
        if not managed(entry, BUILD_MARKER) or len(entry["assets"]) != 1:
            return None
        asset = entry["assets"][0]
        if asset["state"] != "uploaded" or not re.fullmatch(r"nightly-\d{8}-[a-f0-9]{12}", tag):
            return None
        sha = entry["target_commitish"]
        if not re.fullmatch(r"[a-f0-9]{40}", sha) or not tag.endswith(sha[:12]):
            return None
        match = re.fullmatch(
            rf"k3d_kalibrators-[0-9a-z.]+\+nightly\.([1-9]\d*)\.g{sha[:12]}-py3-none-any\.whl",
            asset["name"],
        )
        if not match:
            return None
        return cls(tag, Nightly(int(match[1]), sha), asset["name"])


def history(entries: dict[str, Release]) -> list[PublishedNightly]:
    builds = [item for entry in entries.values() if (item := PublishedNightly.parse(entry))]
    return sorted(builds, key=lambda item: item.build.run_number, reverse=True)


def index_notes(builds: list[PublishedNightly]) -> str:
    """Link directly to each retained wheel so testers can roll back from one page."""
    newest, *older = builds
    notes = [
        INDEX_MARKER,
        f"**[Download the latest nightly (.whl)]({download(newest.tag, newest.filename)})**",
        "",
        f"Experimental build [{newest.tag}]({URL}/releases/tag/{newest.tag}). "
        f"[Get the recommended version]({URL}/releases/latest)",
        "",
        INSTALL,
        "Ignore the source archives below. They belong to the download page.",
    ]
    if older:
        notes.extend(["", "## Earlier nightly builds", ""])
        notes.extend(
            f"- [{item.tag}]({URL}/releases/tag/{item.tag}) · "
            f"[Download wheel]({download(item.tag, item.filename)})"
            for item in older
        )
    return "\n".join(notes)


def update_index(builds: list[PublishedNightly], index: Release | None) -> None:
    """Keep the index tag fixed. Only edit its notes, even on immutable repositories."""
    notes = index_notes(builds)
    if index:
        if not managed(index, INDEX_MARKER) or index["assets"]:
            raise ValueError("Refusing to edit an unrelated nightly release")
        if (index["body"] or "").splitlines() != notes.splitlines():
            gh("release", "edit", INDEX, "--repo", REPOSITORY, "--notes", notes)
    else:
        gh(
            "release",
            "create",
            INDEX,
            "--repo",
            REPOSITORY,
            "--target",
            builds[0].build.sha,
            "--title",
            "Nightly downloads",
            "--prerelease",
            "--latest=false",
            "--notes",
            notes,
        )


def expire(old: PublishedNightly) -> None:
    """Leave a moved or replaced tag alone even when its old release matches our pattern."""
    ref = gh("api", f"{API}/git/ref/tags/{old.tag}", "--jq", ".object.sha")
    if ref != old.build.sha:
        raise ValueError(f"Refusing to delete moved tag {old.tag}")
    gh("release", "delete", old.tag, "--repo", REPOSITORY, "--yes", "--cleanup-tag")


def publish_nightly(wheel: Path, build: Nightly, timestamp: str) -> None:
    """Retry index and retention work without uploading a second wheel for a commit."""
    day = datetime.fromisoformat(timestamp).astimezone(UTC).strftime("%Y%m%d")
    tag = f"nightly-{day}-{build.short_sha}"
    entries = releases()
    builds = history(entries)
    if tag not in entries:
        if (
            len(builds) >= HISTORY_SIZE
            and builds[HISTORY_SIZE - 1].build.run_number > build.run_number
        ):
            print("This workflow run has already aged out of nightly history.")
            return
        create_release(tag, wheel, previous_tag(entries), build)
        entries = releases()
        builds = history(entries)
    if not any(
        item.tag == tag and item.build == build and item.filename == wheel.name for item in builds
    ):
        raise ValueError(f"Could not verify published nightly {tag}")
    # A slow run or a retry must not move the download link back to an older build.
    update_index(builds[:HISTORY_SIZE], entries.get(INDEX))
    for old in builds[HISTORY_SIZE:]:
        expire(old)


def prepare_tag_draft(wheel: Path, tag: str, sha: str) -> None:
    """Prepare a draft for maintainer review without overwriting an existing release."""
    verify(wheel, tag)
    if gh("api", f"{API}/commits/{quote(tag, safe='')}", "--jq", ".sha") != sha:
        raise ValueError("Release tag no longer points at the tested commit")
    entries = releases()
    if existing := entries.get(tag):
        if existing["draft"] and not any(
            asset["name"] == wheel.name and asset["state"] == "uploaded"
            for asset in existing["assets"]
        ):
            raise ValueError(f"Check the existing draft for {tag}. Missing upload for {wheel.name}")
        print(f"Leaving the existing release for {tag} unchanged.")
        return
    previous = previous_tag(entries)
    if previous and Version(tag) <= Version(previous):
        raise ValueError(f"Release {tag} does not advance {previous}")
    create_release(tag, wheel, previous)


def publish(directory: Path) -> None:
    """Require the same trusted push context as the write-enabled workflow job."""
    if (
        os.environ.get("GITHUB_REPOSITORY") != REPOSITORY
        or os.environ.get("GITHUB_EVENT_NAME") != "push"
    ):
        raise ValueError("Only upstream pushes can publish releases")
    event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    ref = os.environ["GITHUB_REF"]
    if event["deleted"] or ref != event["ref"]:
        raise ValueError("Expected a live push ref")
    (wheel,) = directory.glob("*.whl")
    if ref == "refs/heads/main":
        nightly = Nightly.from_environment()
        if event["after"] != nightly.sha:
            raise ValueError("Nightly does not match the pushed commit")
        verify(wheel, nightly=nightly)
        publish_nightly(wheel, nightly, event["head_commit"]["timestamp"])
    elif ref.startswith("refs/tags/v"):
        prepare_tag_draft(wheel, ref.removeprefix("refs/tags/"), os.environ["GITHUB_SHA"])
    else:
        raise ValueError("Expected main or a version tag")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    publish(parser.parse_args().directory)
